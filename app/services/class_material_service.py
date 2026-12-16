"""Generating, storing and retrying teaching material for a planned class.

Generation takes tens of seconds and fails for reasons outside this process: a
provider rate limit, a timeout, an answer that does not validate. So the row exists
before the content does. A request marks the material `generating` and returns
immediately; the work happens in a background task and writes the result back.

The attempt token is the same guard the syllabus parser uses. Two teachers (or one
teacher and an impatient second click) can both ask to regenerate the same deck; both
runs will finish, and only the one that still owns the token is allowed to publish.
Without it the slower run would silently overwrite the newer one.

Honest limitation, recorded here because it matters for deployment: the background
task runs inside the web process, via FastAPI's BackgroundTasks. If the server is
restarted or redeployed mid-generation, that material is left in `generating` and the
teacher has to retry it. `reclaim_stalled` exists so a stuck row becomes a retryable
failure rather than a spinner forever. A durable queue with a separate worker is the
real fix and is a known gap, not something this service pretends to solve.
"""
import logging
from datetime import UTC, datetime, timedelta
import tempfile
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.ai.export.teaching_pdf import render_teaching_pdf
from app.ai.llm.llm_client import PROVIDERS_UNAVAILABLE_MESSAGE, ProvidersUnavailable
from app.ai.materials.generation import (
    UnusableMaterial,
    academic_level,
    generate_material,
)
from app.ai.materials.images import fetch_images
from app.ai.materials.ppt_builder import build_deck
from app.ai.materials.teaching_document import TopicBrief, build_teaching_document
from app.models.syllabus import SyllabusTopic
from app.models.syllabus_document import SyllabusDocument
from app.models.syllabus_unit import SyllabusUnit
from app.models.teaching_plan import (
    MATERIAL_FAILED,
    MATERIAL_GENERATING,
    MATERIAL_KINDS,
    MATERIAL_READY,
    ClassMaterial,
    PlannedClass,
    PlannedClassTopic,
)
from app.schemas.deck import DeckPlan
from app.services.storage import build_key, get_storage
from app.services.stored_files import stored_file_available

logger = logging.getLogger(__name__)

# Only for rows written before materials moved into the object store:
# `stored_file` reads those through the legacy path, and nothing writes
# here any more.
MATERIAL_DIR = Path("outputs/class_materials")
# How a material is named in a message a teacher reads ("ppt" is an internal key).
KIND_LABELS = {"ppt": "slides", "teaching_pdf": "teaching PDF"}
# A generation that has not reported back in this long is treated as lost. Longer than
# the slowest timeout in `generation.TIMEOUTS` plus provider retries, so a slow but
# live run is never cut off and declared failed while it is still working.
STALL_AFTER = timedelta(minutes=15)


class MaterialConflict(ValueError):
    """The material cannot be generated or fetched in the way that was asked."""


class ClassMaterialService:
    def __init__(self, db: Session):
        self.db = db

    # ---- reading -------------------------------------------------------------

    def list_materials(self, planned_class_id: UUID) -> list[ClassMaterial]:
        return list(self.db.scalars(
            select(ClassMaterial)
            .where(ClassMaterial.planned_class_id == planned_class_id)
            .order_by(ClassMaterial.kind)
        ))

    def get_material(self, planned_class_id: UUID, kind: str) -> ClassMaterial | None:
        return self.db.scalar(
            select(ClassMaterial).where(
                ClassMaterial.planned_class_id == planned_class_id,
                ClassMaterial.kind == kind,
            )
        )

    def summaries(self, planned_class_id: UUID) -> list[dict]:
        """Every kind this product can generate, with its current state.

        Kinds with no row report "absent" rather than being omitted, so the class
        workspace can offer every option without the client hardcoding the list.
        """
        existing = {row.kind: row for row in self.list_materials(planned_class_id)}
        report = []
        for kind in MATERIAL_KINDS:
            row = existing.get(kind)
            report.append({
                "kind": kind,
                "status": row.status if row else "absent",
                "error": row.error if row else None,
                "generated_at": row.generated_at if row else None,
                "has_file": bool(row and row.file_path),
            })
        return report

    # ---- generating ----------------------------------------------------------

    def claim(self, planned_class: PlannedClass, kind: str) -> tuple[ClassMaterial, UUID]:
        """Mark a material as generating and return the attempt token that owns it."""
        if kind not in MATERIAL_KINDS:
            raise MaterialConflict(f"Unknown material kind: {kind}")

        material = self.get_material(planned_class.id, kind)
        if material is not None:
            self.db.refresh(material, with_for_update=True)
            if (
                material.status == MATERIAL_GENERATING
                and material.updated_at
                and material.updated_at > datetime.now(UTC) - STALL_AFTER
            ):
                raise MaterialConflict(
                    f"This {kind} is already being generated. Wait for it to finish."
                )
        else:
            material = ClassMaterial(planned_class_id=planned_class.id, kind=kind)
            self.db.add(material)

        attempt = uuid4()
        material.attempt = attempt
        material.status = MATERIAL_GENERATING
        material.error = None
        self.db.commit()
        self.db.refresh(material)
        return material, attempt

    def _class_inputs(self, planned_class: PlannedClass):
        """The grounding for one class: its topics, their units, and the plan size."""
        links = list(self.db.scalars(
            select(PlannedClassTopic)
            .where(PlannedClassTopic.planned_class_id == planned_class.id)
            .options(joinedload(PlannedClassTopic.syllabus_topic))
            .order_by(PlannedClassTopic.position)
        ).unique())
        topics = [link.syllabus_topic for link in links if link.syllabus_topic]

        # Subtopics of an allocated topic are taught in the same class, so they are
        # part of the grounding even though only top-level topics are scheduled.
        if topics:
            children = list(self.db.scalars(
                select(SyllabusTopic)
                .where(SyllabusTopic.parent_id.in_([topic.id for topic in topics]))
                .order_by(SyllabusTopic.position)
            ))
            topics = [*topics, *children]

        unit_ids = {topic.syllabus_unit_id for topic in topics if topic.syllabus_unit_id}
        unit_titles = list(self.db.scalars(
            select(SyllabusUnit.title)
            .where(SyllabusUnit.id.in_(unit_ids))
            .order_by(SyllabusUnit.position)
        )) if unit_ids else []

        total = self.db.scalar(
            select(PlannedClass.sequence)
            .where(PlannedClass.teaching_plan_id == planned_class.teaching_plan_id)
            .order_by(PlannedClass.sequence.desc())
            .limit(1)
        ) or planned_class.sequence

        previous = self.db.scalar(
            select(PlannedClass)
            .where(
                PlannedClass.teaching_plan_id == planned_class.teaching_plan_id,
                PlannedClass.sequence < planned_class.sequence,
            )
            .options(
                joinedload(PlannedClass.topics).joinedload(
                    PlannedClassTopic.syllabus_topic
                )
            )
            .order_by(PlannedClass.sequence.desc())
            .limit(1)
        )
        return topics, unit_titles, total, previous

    def _build_teaching_document(self, planned_class, course, plan, unit_titles,
                                 total, previous):
        """Gather the context the teaching document needs, then build it.

        Section A of the document (course, unit, class, date, duration, topics,
        level, syllabus version) is assembled here from the database rather than
        asked of the model. The model has no business restating facts the rows
        already hold, and a model-written header is a header that can be wrong.
        """
        links = list(self.db.scalars(
            select(PlannedClassTopic)
            .where(PlannedClassTopic.planned_class_id == planned_class.id)
            .options(joinedload(PlannedClassTopic.syllabus_topic))
            .order_by(PlannedClassTopic.position)
        ).unique())

        briefs = []
        for link in links:
            topic = link.syllabus_topic
            if topic is None:
                continue
            children = list(self.db.scalars(
                select(SyllabusTopic.title)
                .where(SyllabusTopic.parent_id == topic.id)
                .order_by(SyllabusTopic.position)
            ))
            briefs.append(TopicBrief(
                title=topic.title, description=topic.description,
                number=topic.number,
                # The planner's own budget for this topic, so the depth asked for
                # matches the time the schedule actually gives it.
                minutes=link.allocated_minutes or max(
                    5, planned_class.duration_minutes // max(1, len(links))),
                subtopics=children,
            ))

        following = self.db.scalar(
            select(PlannedClass)
            .where(
                PlannedClass.teaching_plan_id == planned_class.teaching_plan_id,
                PlannedClass.sequence > planned_class.sequence,
            )
            .options(joinedload(PlannedClass.topics).joinedload(
                PlannedClassTopic.syllabus_topic))
            .order_by(PlannedClass.sequence)
            .limit(1)
        )
        version = self.db.scalar(
            select(SyllabusDocument.version)
            .where(SyllabusDocument.id == plan.syllabus_document_id)
        ) if plan.syllabus_document_id else None

        class_info = {
            "course": f"{course.name} ({course.code})" if course.code else course.name,
            "unit": "; ".join(unit_titles) or "Not stated",
            "class_label": f"Class {planned_class.sequence} of {total}",
            "scheduled_on": (planned_class.scheduled_on.isoformat()
                             if planned_class.scheduled_on else None),
            "duration": f"{planned_class.duration_minutes} minutes",
            "topics": "; ".join(brief.title for brief in briefs) or "None allocated",
            "level": academic_level(course),
            "syllabus_version": f"v{version}" if version else None,
            "objectives": list(planned_class.objectives or []),
            "kind": planned_class.kind,
        }
        return build_teaching_document(
            course, planned_class, briefs, unit_titles, total, class_info,
            previous_class=previous, next_class=following,
        )

    def _next_class(self, planned_class):
        """The class after this one in the same plan, with its topics loaded."""
        return self.db.scalar(
            select(PlannedClass)
            .where(
                PlannedClass.teaching_plan_id == planned_class.teaching_plan_id,
                PlannedClass.sequence > planned_class.sequence,
            )
            .options(joinedload(PlannedClass.topics).joinedload(
                PlannedClassTopic.syllabus_topic))
            .order_by(PlannedClass.sequence)
            .limit(1)
        )

    def run_generation(self, material_id: UUID, attempt: UUID) -> None:
        """Generate the content and publish it, if this attempt still owns the row."""
        material = self.db.get(ClassMaterial, material_id)
        if material is None:
            return
        planned_class = self.db.get(PlannedClass, material.planned_class_id)
        plan = planned_class.plan
        course = plan.course
        kind = material.kind

        try:
            topics, unit_titles, total, previous = self._class_inputs(planned_class)
            if kind == "teaching_pdf":
                content, meta = self._build_teaching_document(
                    planned_class, course, plan, unit_titles, total, previous
                )
            else:
                # The deck needs its neighbours for the recap and next-class slides
                # that are part of its fixed shape; the recap kind needs the previous
                # class by definition. Everything else is told nothing about them, so
                # it cannot drift into another class's material.
                neighbours = {}
                if kind in ("recap", "ppt"):
                    neighbours["previous_class"] = previous
                if kind == "ppt":
                    neighbours["next_class"] = self._next_class(planned_class)
                content, meta = generate_material(
                    kind, course, planned_class, topics, unit_titles, total,
                    **neighbours,
                )
            file_path = None
            # Generated into a temporary directory and then stored, so the file
            # outlives the process that made it. `file_path` holds a storage key;
            # rows written before this still hold a path and are still served.
            workspace = tempfile.TemporaryDirectory()
            scratch = Path(workspace.name)
            if kind == "teaching_pdf":
                footer = " · ".join(filter(None, [
                    f"{course.name} ({course.code})" if course.code else course.name,
                    f"Class {planned_class.sequence} of {total}",
                    "Audaxity",
                ]))
                made = render_teaching_pdf(
                    content, scratch / f"{material.id}.pdf", footer=footer,
                )
                file_path = self._store_material(material.id, Path(made))
            if kind == "ppt":
                footer = " · ".join(filter(None, [
                    f"{course.name} ({course.code})" if course.code else course.name,
                    f"Class {planned_class.sequence} of {total}",
                ]))
                # Images are retrieved after the plan is validated and before the
                # deck is drawn; what was found (and its licence) is stored with the
                # content so the credits survive a re-render.
                asset_dir = scratch / "assets" 
                plan = fetch_images(DeckPlan.model_validate(content), asset_dir)
                content = plan.model_dump(mode="json")
                made = build_deck(
                    plan,
                    scratch / f"{material.id}.pptx",
                    footer=footer,
                    asset_root=asset_dir,
                )
                file_path = self._store_material(material.id, Path(made))
            workspace.cleanup()
            self._publish(material_id, attempt, content, meta, file_path)
        except UnusableMaterial as exc:
            self._fail(material_id, attempt, str(exc))
        except ProvidersUnavailable:
            logger.exception("Generating %s for class %s failed", kind, planned_class.id)
            self._fail(material_id, attempt, PROVIDERS_UNAVAILABLE_MESSAGE)
        except Exception:
            logger.exception("Generating %s for class %s failed", kind, planned_class.id)
            self._fail(
                material_id, attempt,
                f"Making the {KIND_LABELS.get(kind, kind.replace('_', ' '))} failed "
                "part-way. Try again.",
            )

    def _publish(self, material_id: UUID, attempt: UUID, content: dict, meta: dict,
                 file_path: str | None) -> None:
        material = self.db.get(ClassMaterial, material_id)
        if material is None:
            return
        self.db.refresh(material, with_for_update=True)
        if material.attempt != attempt:
            # A newer generation has taken over. Discard this result rather than
            # overwriting the row the teacher is now waiting on.
            logger.info("Discarding superseded %s for material %s",
                        material.kind, material_id)
            self.db.rollback()
            return
        material.content = content
        material.file_path = file_path
        material.status = MATERIAL_READY
        material.error = None
        material.attempt = None
        material.model = meta.get("model")
        material.provider = meta.get("provider")
        material.prompt_version = meta.get("prompt_version")
        material.generated_at = datetime.now(UTC)
        self.db.commit()

    def _fail(self, material_id: UUID, attempt: UUID, message: str) -> None:
        self.db.rollback()
        material = self.db.get(ClassMaterial, material_id)
        if material is None:
            return
        self.db.refresh(material, with_for_update=True)
        if material.attempt != attempt:
            self.db.rollback()
            return
        material.status = MATERIAL_FAILED
        material.error = message[:1000]
        material.attempt = None
        self.db.commit()

    def reclaim_stalled(self, planned_class_id: UUID) -> int:
        """Turn generations lost to a restart into retryable failures.

        Called when a class workspace is opened. Without this a material left
        `generating` by a redeploy would show a spinner indefinitely and the teacher
        would have no way to ask for it again.
        """
        cutoff = datetime.now(UTC) - STALL_AFTER
        stalled = list(self.db.scalars(
            select(ClassMaterial).where(
                ClassMaterial.planned_class_id == planned_class_id,
                ClassMaterial.status == MATERIAL_GENERATING,
                ClassMaterial.updated_at < cutoff,
            )
        ))
        for material in stalled:
            material.status = MATERIAL_FAILED
            material.attempt = None
            material.error = (
                "Generation stopped before it finished, usually because the server "
                "restarted. Retry it."
            )
        if stalled:
            self.db.commit()
        return len(stalled)

    def _store_material(self, material_id: UUID, made: Path) -> str:
        """Keep a generated material and return its storage key."""
        key = build_key("class-materials", str(material_id), made.name)
        get_storage().put(key, made)
        return key

    def stored_file(self, material: ClassMaterial) -> str:
        """The stored value for a material, once it is known to exist.

        A stored value is still treated as untrusted: `serve_stored_file` refuses
        anything that points outside the storage root, exactly as the old
        containment check did for the materials directory.
        """
        if not material.file_path:
            raise MaterialConflict("This material has no downloadable file.")
        if not stored_file_available(material.file_path):
            raise MaterialConflict("The generated file is no longer available. Retry it.")
        return material.file_path


def run_material_generation(material_id: UUID, attempt: UUID) -> None:
    """Background entry point: owns its own session, like the alignment runner."""
    from app.database.session import SessionLocal

    with SessionLocal() as db:
        try:
            ClassMaterialService(db).run_generation(material_id, attempt)
        except Exception:
            logger.exception("Material generation task failed for %s", material_id)
