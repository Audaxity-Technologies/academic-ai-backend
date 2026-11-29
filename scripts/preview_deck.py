"""Generate a deck for one planned class without touching the database.

For comparing deck pipelines and for visual QA. It reads the class, its topics and
neighbours exactly as `class_material_service` does, runs the real planner against
the real model, retrieves images and renders the .pptx — then writes everything to an
output directory of your choice. No row is created or changed, so it is safe to run
against the demo data as often as needed.

    python scripts/preview_deck.py <planned_class_id> <out_dir> [--provider groq]
    python scripts/preview_deck.py <planned_class_id> <out_dir> --from-plan plan.json

`--from-plan` re-renders a saved plan with no model call, which is what makes
renderer iterations cheap and keeps the model's output constant between them.
"""
import argparse
import json
import sys
import time
from pathlib import Path
from uuid import UUID

from app.ai.materials.generation import build_context, describe_class
from app.database.session import SessionLocal
from app.models.teaching_plan import PlannedClass
from app.services.class_material_service import ClassMaterialService


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("planned_class_id", type=UUID)
    parser.add_argument("out", type=Path)
    parser.add_argument("--provider", default=None)
    parser.add_argument("--from-plan", type=Path, default=None)
    parser.add_argument("--no-images", action="store_true")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)

    from app.ai.materials.deck_planner import plan_deck
    from app.ai.materials.images import fetch_images
    from app.ai.materials.ppt_builder import build_deck
    from app.schemas.deck import DeckPlan

    db = SessionLocal()
    try:
        planned_class = db.get(PlannedClass, args.planned_class_id)
        if planned_class is None:
            print("no such planned class", file=sys.stderr)
            return 1
        service = ClassMaterialService(db)
        topics, unit_titles, total, previous = service._class_inputs(planned_class)
        following = service._next_class(planned_class)
        course = planned_class.plan.course

        if args.from_plan:
            content = json.loads(args.from_plan.read_text(encoding="utf-8"))
            meta = {"source": str(args.from_plan)}
        else:
            context = build_context(course, planned_class, topics, unit_titles, total)
            context += ("\n\nPREVIOUS CLASS\n" + describe_class(previous)
                        + "\n\nNEXT CLASS\n" + describe_class(following))
            started = time.monotonic()
            content, meta = plan_deck(context, topics, planned_class.duration_minutes,
                                      previous is not None, provider=args.provider)
            meta["seconds"] = round(time.monotonic() - started, 1)
            (args.out / "plan.json").write_text(
                json.dumps(content, indent=2, ensure_ascii=False), encoding="utf-8")
        (args.out / "meta.json").write_text(json.dumps(meta, indent=2),
                                            encoding="utf-8")

        plan = DeckPlan.model_validate(content)
        if args.from_plan:
            # The same deterministic arithmetic the planner applies, so a plan saved
            # before a fix renders as a freshly planned one would.
            from app.ai.materials.deck_planner import fit_agenda
            fit_agenda(plan.slides, planned_class.duration_minutes)
        if not args.no_images:
            plan = fetch_images(plan, args.out / "assets")
            (args.out / "plan.rendered.json").write_text(
                json.dumps(plan.model_dump(mode="json"), indent=2, ensure_ascii=False),
                encoding="utf-8")
        footer = " · ".join(filter(None, [
            f"{course.name} ({course.code})" if course.code else course.name,
            f"Class {planned_class.sequence} of {total}",
        ]))
        path = build_deck(plan, args.out / "deck.pptx", footer=footer,
                          asset_root=args.out / "assets")
        print(json.dumps({"deck": str(path), "slides": len(plan.slides),
                          "notes": plan.notes, **meta}, indent=2))
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
