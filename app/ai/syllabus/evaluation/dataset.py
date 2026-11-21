"""Ground-truth datasets for syllabus alignment evaluation.

An example names its expected topics by selector (a substring of the syllabus topic
title, optionally scoped to a unit number) rather than by UUID, because confirming a
syllabus version mints new UUIDs. Loading resolves every selector against the syllabus
version under evaluation and refuses the dataset if a selector is missing or ambiguous,
so a label can never silently point at nothing.

Labels are curated by hand. They are never produced by the providers under evaluation,
and an example whose correct label is genuinely arguable carries `human_review: true`
instead of a guess.
"""
import hashlib
import json
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import select
from sqlalchemy.orm import joinedload

from app.ai.syllabus.alignment import CoverageStatus, topic_scope
from app.models.syllabus import SyllabusTopic

DATASET_DIR = Path(__file__).parent / "datasets"

Category = Literal[
    "positive", "partial", "negative", "mention", "related", "mixed", "unusable",
    "terminology", "paraphrase", "prerequisite", "subtopic", "question", "example",
    "asr_error", "incorrect_content", "contradictory", "cross_unit", "overlap",
]
Difficulty = Literal["easy", "medium", "hard"]
Selector = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=200)]


class DatasetError(ValueError):
    """The dataset does not match the syllabus version under evaluation."""


class Expectation(BaseModel):
    """One curated label: what this transcript should be judged to do to one topic."""
    model_config = ConfigDict(extra="forbid")
    topic: Selector
    unit: int | None = None
    status: CoverageStatus
    # Spans that must appear in the transcript verbatim and should back a positive status.
    evidence: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=8)]] = Field(
        default_factory=list, max_length=6,
    )
    rationale: str = Field(min_length=10, max_length=600)
    human_review: bool = False

    @model_validator(mode="after")
    def check_evidence(self):
        if self.status == "not_covered" and self.evidence:
            raise ValueError("A not_covered expectation cannot carry supporting evidence")
        return self


class Example(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_-]{2,60}$")]
    category: Category
    difficulty: Difficulty
    transcript: str
    description: str = Field(min_length=10, max_length=600)
    expectations: list[Expectation] = Field(default_factory=list, max_length=40)
    # Topics the transcript must not be credited with. Every other topic of the version
    # defaults to not_covered, which is what makes false positives measurable.
    expects_failure: Literal["none", "value_error"] = "none"

    @model_validator(mode="after")
    def check_example(self):
        seen = set()
        for item in self.expectations:
            key = (item.unit, item.topic.casefold())
            if key in seen:
                raise ValueError(f"Example {self.id} labels {item.topic!r} twice")
            seen.add(key)
            for span in item.evidence:
                if span not in self.transcript:
                    raise ValueError(
                        f"Example {self.id}: expected evidence is not in its own transcript: {span!r}"
                    )
        if self.expects_failure != "none" and self.expectations:
            raise ValueError(f"Example {self.id} expects a failure, so it cannot label topics")
        return self


class Dataset(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_]{2,40}$")]
    version: str
    subject: str
    curated_by: str
    notes: str
    examples: list[Example] = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def check_ids(self):
        identifiers = [example.id for example in self.examples]
        if len(set(identifiers)) != len(identifiers):
            raise ValueError("Example ids must be unique")
        return self

    @property
    def digest(self) -> str:
        """Content hash, so a run records exactly which labels produced its numbers."""
        return hashlib.sha256(
            self.model_dump_json(exclude_none=False).encode("utf-8")
        ).hexdigest()[:16]

    def filtered(self, categories=None, ids=None, limit=None) -> list[Example]:
        chosen = [
            example for example in self.examples
            if (not categories or example.category in categories)
            and (not ids or example.id in ids)
        ]
        return chosen[:limit] if limit else chosen


def available_datasets() -> list[str]:
    return sorted(path.stem for path in DATASET_DIR.glob("*.json"))


def load_dataset(name: str) -> Dataset:
    path = DATASET_DIR / f"{name}.json"
    if not path.is_file():
        raise DatasetError(f"No dataset named {name!r}. Available: {available_datasets()}")
    return Dataset.model_validate_json(path.read_text(encoding="utf-8"))


class SyllabusIndex:
    """The topics of one confirmed syllabus version, addressable by selector."""

    def __init__(self, db, course_id: UUID, document_id):
        self.topics = list(db.scalars(topic_scope(course_id, document_id).options(
            joinedload(SyllabusTopic.unit)
        ).order_by(SyllabusTopic.position, SyllabusTopic.id)))
        if not self.topics:
            raise DatasetError(
                "The chosen course and syllabus version contain no topics to evaluate"
            )
        self.by_id = {topic.id: topic for topic in self.topics}

    def resolve(self, selector: str, unit: int | None) -> SyllabusTopic:
        needle = " ".join(selector.casefold().split())
        matches = [
            topic for topic in self.topics
            if needle in " ".join(topic.title.casefold().split())
            and (unit is None or (topic.unit is not None and topic.unit.unit_number == unit))
        ]
        if not matches:
            raise DatasetError(
                f"No topic in this syllabus version matches {selector!r}"
                + (f" in unit {unit}" if unit else "")
            )
        exact = [topic for topic in matches
                 if " ".join(topic.title.casefold().split()) == needle]
        if len(exact) == 1:
            return exact[0]
        if len(matches) > 1:
            raise DatasetError(
                f"Selector {selector!r} matches {len(matches)} topics: "
                + "; ".join(topic.title for topic in matches[:5])
            )
        return matches[0]


class Resolution(BaseModel):
    """A reviewer's decision on an arguable label, kept apart from the dataset itself."""
    model_config = ConfigDict(extra="forbid")
    example: str
    topic: Selector
    unit: int | None = None
    status: CoverageStatus
    decided_by: str = Field(min_length=2, max_length=120)
    note: str = Field(default="", max_length=600)


class Resolutions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dataset: str
    decisions: list[Resolution] = Field(default_factory=list, max_length=200)

    def key(self, example: str, topic: str, unit: int | None):
        return (example, " ".join(topic.casefold().split()), unit)

    @property
    def index(self) -> dict:
        return {self.key(item.example, item.topic, item.unit): item for item in self.decisions}

    @property
    def digest(self) -> str:
        return hashlib.sha256(
            self.model_dump_json().encode("utf-8")).hexdigest()[:16] if self.decisions else ""


def load_resolutions(name: str) -> Resolutions:
    """Reviewer decisions live beside the dataset but never overwrite it."""
    path = DATASET_DIR / "resolutions" / f"{name}.json"
    if not path.is_file():
        return Resolutions(dataset=name)
    return Resolutions.model_validate_json(path.read_text(encoding="utf-8"))


class ResolvedExpectation(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)
    topic_id: UUID
    topic_title: str
    unit_title: str | None
    status: CoverageStatus
    evidence: list[str]
    rationale: str
    # True while the label is arguable and unresolved: excluded from definitive scoring.
    human_review: bool
    # Set when a reviewer settled it; the dataset's own label is kept in original_status.
    original_status: CoverageStatus | None = None
    resolved_by: str | None = None
    resolution_note: str | None = None


class ResolvedExample(BaseModel):
    """An example bound to the real topic UUIDs of the version under evaluation."""
    model_config = ConfigDict(arbitrary_types_allowed=True)
    id: str
    category: Category
    difficulty: Difficulty
    transcript: str
    description: str
    expects_failure: str
    labelled: dict[UUID, ResolvedExpectation]
    # Every other topic of the version, which the dataset asserts must stay not_covered.
    implied_negatives: list[UUID]

    def expected_status(self, topic_id: UUID) -> CoverageStatus:
        item = self.labelled.get(topic_id)
        return item.status if item else "not_covered"


def resolve_dataset(dataset: Dataset, index: SyllabusIndex,
                    examples: list[Example] | None = None,
                    resolutions: "Resolutions | None" = None) -> list[ResolvedExample]:
    """Bind every selector to a topic UUID, failing loudly on any mismatch.

    A reviewer decision replaces an arguable label for scoring while the dataset's own
    label is preserved on the record, so resolving a label never rewrites the dataset
    and never touches historical runs.
    """
    decisions = (resolutions or Resolutions(dataset=dataset.name)).index
    resolved = []
    for example in examples if examples is not None else dataset.examples:
        labelled = {}
        for expectation in example.expectations:
            topic = index.resolve(expectation.topic, expectation.unit)
            if topic.id in labelled:
                raise DatasetError(
                    f"Example {example.id}: two selectors resolve to {topic.title!r}"
                )
            decision = decisions.get(
                (example.id, " ".join(expectation.topic.casefold().split()), expectation.unit))
            labelled[topic.id] = ResolvedExpectation(
                topic_id=topic.id, topic_title=topic.title,
                unit_title=topic.unit.title if topic.unit else None,
                status=decision.status if decision else expectation.status,
                evidence=list(expectation.evidence),
                rationale=expectation.rationale,
                human_review=expectation.human_review and decision is None,
                original_status=expectation.status if decision else None,
                resolved_by=decision.decided_by if decision else None,
                resolution_note=decision.note if decision else None,
            )
        resolved.append(ResolvedExample(
            id=example.id, category=example.category, difficulty=example.difficulty,
            transcript=example.transcript, description=example.description,
            expects_failure=example.expects_failure, labelled=labelled,
            implied_negatives=[topic.id for topic in index.topics if topic.id not in labelled],
        ))
    return resolved


def dataset_statistics(dataset: Dataset, resolved: list[ResolvedExample]) -> dict:
    categories: dict[str, int] = {}
    difficulties: dict[str, int] = {}
    statuses: dict[str, int] = {}
    review = resolved_count = 0
    for example in resolved:
        categories[example.category] = categories.get(example.category, 0) + 1
        difficulties[example.difficulty] = difficulties.get(example.difficulty, 0) + 1
        for item in example.labelled.values():
            statuses[item.status] = statuses.get(item.status, 0) + 1
            review += item.human_review
            resolved_count += item.resolved_by is not None
    return {
        "dataset": dataset.name, "dataset_version": dataset.version,
        "dataset_digest": dataset.digest, "curated_by": dataset.curated_by,
        "examples": len(resolved), "labelled_expectations": sum(
            len(example.labelled) for example in resolved),
        "implied_negatives": sum(len(example.implied_negatives) for example in resolved),
        "by_category": dict(sorted(categories.items())),
        "by_difficulty": dict(sorted(difficulties.items())),
        "by_expected_status": dict(sorted(statuses.items())),
        "needing_human_review": review,
        "resolved_by_reviewer": resolved_count,
    }


def write_dataset(dataset: Dataset, path: Path | None = None) -> Path:
    target = path or DATASET_DIR / f"{dataset.name}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(dataset.model_dump(mode="json"), indent=2, ensure_ascii=False),
                      encoding="utf-8")
    return target
