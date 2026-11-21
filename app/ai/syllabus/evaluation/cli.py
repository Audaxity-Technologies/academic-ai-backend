"""Command line entry point for syllabus alignment evaluation.

    python -m app.ai.syllabus.evaluation.cli datasets
    python -m app.ai.syllabus.evaluation.cli estimate --dataset dbms_v1
    python -m app.ai.syllabus.evaluation.cli evaluate --dataset dbms_v1 --limit 3
    python -m app.ai.syllabus.evaluation.cli evaluate --dataset dbms_v1 --provider groq
    python -m app.ai.syllabus.evaluation.cli evaluate --dataset dbms_v1 --compare-providers
    python -m app.ai.syllabus.evaluation.cli report --run-id <id>
    python -m app.ai.syllabus.evaluation.cli runs
    python -m app.ai.syllabus.evaluation.cli compare --run-a <id> --run-b <id>

Evaluation spends real provider calls, so `evaluate` always prints an estimate first
and asks for confirmation unless `--yes` is given.
"""
import argparse
import json
import sys
import time
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import func, select

from app.ai.syllabus.evaluation.dataset import (
    DatasetError, SyllabusIndex, available_datasets, dataset_statistics, load_dataset,
    load_resolutions, resolve_dataset,
)
from app.ai.syllabus.evaluation.report import (
    build_run, list_runs, load_run, provider_comparison, render_comparison, render_markdown,
    save_run,
)
from app.ai.syllabus.evaluation.runner import (
    DEFAULT_PROVIDER, estimate_cost, run_configuration, run_example,
)
from app.models.syllabus import SyllabusTopic
from app.models.syllabus_document import SyllabusDocument

PROVIDERS = ("default", "gemini", "groq", "ollama")


def resolve_target(db, course_id: str | None, version_id: str | None):
    """Pick the course and confirmed syllabus version to evaluate against."""
    if version_id:
        document = db.get(SyllabusDocument, UUID(version_id))
        if document is None or not document.confirmed_at:
            raise DatasetError(f"No confirmed syllabus version {version_id}")
        return document.course_id, document.id
    query = select(SyllabusDocument).where(SyllabusDocument.is_active.is_(True))
    if course_id:
        query = query.where(SyllabusDocument.course_id == UUID(course_id))
    documents = list(db.scalars(query))
    if not documents:
        raise DatasetError(
            "No active syllabus version found. Confirm one, or pass --version-id."
        )
    if len(documents) > 1:
        counts = {
            document.id: db.scalar(select(func.count()).select_from(SyllabusTopic).where(
                SyllabusTopic.syllabus_document_id == document.id)) or 0
            for document in documents
        }
        best = max(counts, key=counts.get)
        print(f"Several courses have an active syllabus; using {best} "
              f"({counts[best]} topics). Pass --course-id to choose another.", file=sys.stderr)
        document = next(item for item in documents if item.id == best)
        return document.course_id, document.id
    return documents[0].course_id, documents[0].id


def prepare(db, args):
    dataset = load_dataset(args.dataset)
    course_id, document_id = resolve_target(db, args.course_id, args.version_id)
    index = SyllabusIndex(db, course_id, document_id)
    categories = set(args.categories.split(",")) if args.categories else None
    ids = set(args.ids.split(",")) if args.ids else None
    chosen = dataset.filtered(categories, ids, args.limit)
    if not chosen:
        raise DatasetError("No examples match the chosen filters")
    resolutions = load_resolutions(dataset.name)
    resolved = resolve_dataset(dataset, index, chosen, resolutions)
    return dataset, resolved, index, course_id, document_id, resolutions


def providers_for(args) -> list[str]:
    if args.compare_providers:
        return list(args.compare or ["gemini", "groq"])
    return [args.provider or DEFAULT_PROVIDER]


def command_datasets(db, args):
    for name in available_datasets():
        dataset = load_dataset(name)
        print(f"{name}  v{dataset.version}  {len(dataset.examples)} examples  "
              f"digest {dataset.digest}")
        print(f"    {dataset.subject}")
    if args.verbose and available_datasets():
        dataset, resolved, *_ = prepare(db, args)
        print(json.dumps(dataset_statistics(dataset, resolved), indent=2))
    return 0


def command_estimate(db, args):
    _, resolved, *_ = prepare(db, args)
    estimate = estimate_cost(resolved, providers_for(args))
    print(json.dumps({key: value for key, value in estimate.items()
                      if key != "per_example"}, indent=2))
    if args.verbose:
        for item in estimate["per_example"]:
            print(f"  {item['example']:<44} {item['characters']:>6} chars "
                  f"{item['chunks']:>3} chunks")
    return 0


def confirm(estimate, assume_yes: bool) -> bool:
    print(f"About to make up to {estimate['verifier_calls']} verifier calls "
          f"({estimate['worst_case_attempts']} attempts worst case) across "
          f"{estimate['examples']} examples and providers {estimate['providers']}.")
    if assume_yes:
        return True
    try:
        return input("Proceed? [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        print("No terminal available for confirmation; pass --yes to run.", file=sys.stderr)
        return False


def command_evaluate(db, args):
    dataset, resolved, index, course_id, document_id, resolutions = prepare(db, args)
    providers = providers_for(args)
    estimate = estimate_cost(resolved, providers)
    if not confirm(estimate, args.yes):
        print("Aborted.")
        return 1
    statistics = dataset_statistics(dataset, resolved)
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    runs, saved = {}, []
    for provider in providers:
        run_id = args.run_id or f"{dataset.name}-{stamp}"
        if len(providers) > 1:
            run_id = f"{run_id}-{provider}"
        print(f"\nEvaluating {len(resolved)} examples with provider {provider}…")
        results = []
        done = completed_examples(args.resume) if args.resume else set()
        if done:
            print(f"  resuming: {len(done)} examples already succeeded in {args.resume}")
        skipped = [example.id for example in resolved if example.id in done]
        for position, example in enumerate(
                [item for item in resolved if item.id not in done]):
            if position and args.delay:
                # Evaluation makes far denser calls than a real lecture ever would, so
                # pace them rather than trip the provider's rate limit.
                time.sleep(args.delay)
            result = run_example(db, example, course_id, document_id,
                                 None if provider == DEFAULT_PROVIDER else provider,
                                 timeout=args.timeout, max_retries=args.max_retries,
                                 run_id=run_id)
            results.append(result)
            detail = next((call["error"] for call in reversed(result.calls)
                           if call["error"]), result.error)
            print(f"  {example.id:<44} {result.status:<8} "
                  f"{result.chunks} chunks  {result.duration_ms:>8.0f} ms"
                  + (f"  {detail[:80]}" if detail else ""))
        configuration = run_configuration(statistics, course_id, document_id,
                                          [provider], index)
        configuration.update({
            "resolutions_digest": resolutions.digest,
            "resolved_labels": sum(item.resolved_by is not None
                                   for example in resolved
                                   for item in example.labelled.values()),
            "verification_timeout_seconds": args.timeout or configuration[
                "verification_timeout_seconds"],
            "verification_retries": args.max_retries or configuration["verification_retries"],
            "inter_example_delay_seconds": args.delay,
            "resumed_from": args.resume,
            "skipped_examples": skipped,
        })
        run = build_run(run_id, configuration, results, index)
        runs[provider] = run
        saved.append(run)
    comparison = provider_comparison(runs) if len(runs) > 1 else None
    for run in saved:
        directory = save_run(run, comparison)
        print(f"\nSaved {run['run_id']} to {directory}")
        classification = run["metrics"]["classification"]
        binary = classification.get("binary", {})
        headline = run["metrics"]["segments"]["headline"]
        print(f"  taught-call precision {headline.get('binary_precision')} · "
              f"recall {headline.get('binary_recall')} · "
              f"macro F1 {headline.get('macro_f1')}")
        print(f"  accuracy {classification.get('accuracy')} against a majority baseline of "
              f"{headline.get('majority_baseline_accuracy')} (lift "
              f"{headline.get('accuracy_lift_over_baseline')})")
        print(f"  false positives {binary.get('false_positive')} · "
              f"evidence validity {run['metrics']['evidence'].get('validity_rate')} · "
              f"failed examples {run['totals']['failed']} · skipped {len(skipped)}")
    return 0


def completed_examples(run_id: str) -> set[str]:
    """Example ids that already produced predictions in an earlier run."""
    try:
        previous = load_run(run_id)
    except FileNotFoundError:
        raise DatasetError(f"Cannot resume: no run {run_id!r}") from None
    return {item["example"] for item in previous.get("examples", [])
            if item["status"] in ("ok", "refused")}


def command_report(db, args):
    run = load_run(args.run_id)
    if args.json:
        print(json.dumps(run["metrics"], indent=2, default=str))
    else:
        print(render_markdown(run))
    return 0


def command_runs(db, args):
    rows = list_runs()
    if not rows:
        print("No evaluation runs recorded yet.")
        return 0
    for row in rows:
        print(f"{row['run_id']:<40} {row['created_at'][:19]}  {row['dataset']}  "
              f"{row['examples']} examples  accuracy "
              f"{'n/a' if row['accuracy'] is None else round(row['accuracy'], 4)}")
    return 0


def command_compare(db, args):
    result, markdown = render_comparison(load_run(args.run_a), load_run(args.run_b))
    print(markdown)
    if args.json:
        print(json.dumps(result, indent=2, default=str))
    return 0


COMMANDS = {
    "datasets": command_datasets, "estimate": command_estimate, "evaluate": command_evaluate,
    "report": command_report, "runs": command_runs, "compare": command_compare,
}
NEEDS_DATABASE = {"datasets", "estimate", "evaluate"}


def build_parser():
    parser = argparse.ArgumentParser(
        prog="python -m app.ai.syllabus.evaluation.cli",
        description="Evaluate the syllabus alignment engine against curated ground truth",
    )
    parser.add_argument("command", choices=sorted(COMMANDS))
    parser.add_argument("--dataset", default="dbms_v1")
    parser.add_argument("--course-id")
    parser.add_argument("--version-id")
    parser.add_argument("--provider", choices=PROVIDERS)
    parser.add_argument("--compare-providers", action="store_true",
                        help="Run the same examples through each provider separately")
    parser.add_argument("--compare", nargs="+", choices=PROVIDERS,
                        help="Providers to compare, default gemini and groq")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--categories", help="Comma separated dataset categories")
    parser.add_argument("--ids", help="Comma separated example ids")
    parser.add_argument("--run-id")
    parser.add_argument("--run-a")
    parser.add_argument("--run-b")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--yes", action="store_true", help="Skip the cost confirmation")
    parser.add_argument("--delay", type=float, default=2.0,
                        help="Seconds to wait between examples, to respect rate limits")
    parser.add_argument("--timeout", type=float,
                        help="Verification timeout in seconds for this run only")
    parser.add_argument("--max-retries", type=int,
                        help="Attempts per provider for this run only (bounded)")
    parser.add_argument("--resume", metavar="RUN_ID",
                        help="Skip examples that already succeeded in that run")
    return parser


def validate(args, parser):
    if args.command == "compare" and not (args.run_a and args.run_b):
        parser.error("compare needs --run-a and --run-b")
    if args.command == "report" and not args.run_id:
        parser.error("report needs --run-id")
    if args.provider and args.compare_providers:
        parser.error("choose either --provider or --compare-providers")
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be at least 1")
    if args.max_retries is not None and not 1 <= args.max_retries <= 5:
        parser.error("--max-retries must be between 1 and 5")
    if args.timeout is not None and not 1 <= args.timeout <= 300:
        parser.error("--timeout must be between 1 and 300 seconds")
    if args.delay is not None and args.delay < 0:
        parser.error("--delay cannot be negative")


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    validate(args, parser)
    if args.command not in NEEDS_DATABASE:
        return COMMANDS[args.command](None, args)
    from app.database.session import SessionLocal

    with SessionLocal() as db:
        try:
            return COMMANDS[args.command](db, args)
        except DatasetError as exc:
            print(f"Dataset error: {exc}", file=sys.stderr)
            return 2


if __name__ == "__main__":
    raise SystemExit(main())
