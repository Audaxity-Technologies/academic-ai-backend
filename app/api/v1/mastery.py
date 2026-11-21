"""Student mastery, its evidence, and the teacher's aggregate view.

Every student route is scoped to the authenticated user's own rows. There is no student
identifier anywhere in a path or query here, so no URL can be edited to read someone
else's history: the only student a request can describe is the one holding the token.

The teacher routes use `CourseService.get_course`, which admits only the teacher who owns
the course, and they return counts with their sample size — never a student's record.
"""
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.database.dependencies.auth import get_current_user
from app.database.dependencies.database import get_db
from app.models.user import User
from app.schemas.topic_mastery import (
    CohortInsights, MappingDecision, MappingResult, MasteryOverview,
    QuestionMappingReport, RevisionQueueResponse, TopicMasteryResponse,
)
from app.services.course_service import CourseService
from app.services.mastery_report_service import (
    cohort_insights, mastery_overview, revision_queue, topic_detail,
)
from app.services.question_mapping_service import (
    backfill_course_mappings, course_question_mappings, decide_mapping,
)
from app.services.syllabus_coverage_service import checked_version

router = APIRouter(prefix="/courses", tags=["Student mastery"])


@router.get("/{course_id}/mastery", response_model=MasteryOverview)
def overview(course_id: UUID, version_id: UUID | None = None, legacy: bool = False,
             db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """What this student has demonstrated, per unit and topic, beside what was taught."""
    CourseService(db).get_course_for_user(course_id, user)
    version = checked_version(db, course_id, version_id, legacy)
    return mastery_overview(db, user, course_id, version)


@router.get("/{course_id}/mastery/topics/{topic_id}", response_model=TopicMasteryResponse)
def topic(course_id: UUID, topic_id: UUID, version_id: UUID | None = None,
          legacy: bool = False, db: Session = Depends(get_db),
          user: User = Depends(get_current_user)):
    """One topic in full, including the answers the estimate was derived from."""
    CourseService(db).get_course_for_user(course_id, user)
    version = checked_version(db, course_id, version_id, legacy)
    return topic_detail(db, user, course_id, version, topic_id)


@router.get("/{course_id}/mastery/revision-queue", response_model=RevisionQueueResponse)
def queue(course_id: UUID, version_id: UUID | None = None, legacy: bool = False,
          limit: int = Query(20, ge=1, le=100), db: Session = Depends(get_db),
          user: User = Depends(get_current_user)):
    """Topics due for review, topics the evidence says are weak, and topics not assessed."""
    CourseService(db).get_course_for_user(course_id, user)
    version = checked_version(db, course_id, version_id, legacy)
    return revision_queue(db, user, course_id, version, limit)


@router.get("/{course_id}/mastery/insights", response_model=CohortInsights)
def insights(course_id: UUID, version_id: UUID | None = None, legacy: bool = False,
             db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Per-topic aggregates across the class, for the teacher who owns the course."""
    course = CourseService(db).get_course(course_id, user)
    version = checked_version(db, course_id, version_id, legacy)
    return cohort_insights(db, course, version)


@router.get("/{course_id}/question-mappings", response_model=QuestionMappingReport)
def mappings(course_id: UUID, status: str | None = None,
             db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Which topic each practice question is attributed to, and how that was decided."""
    CourseService(db).get_course(course_id, user)
    return course_question_mappings(db, course_id, status=status)


@router.post("/{course_id}/question-mappings/{source_id}/{question_index}",
             response_model=MappingResult)
def decide(course_id: UUID, source_id: UUID, question_index: int, body: MappingDecision,
           db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Assign, approve or reject the topic a question is attributed to.

    A rejected question stays in the quiz and is still graded; it simply stops counting
    towards any topic's mastery.
    """
    CourseService(db).get_course(course_id, user)
    return decide_mapping(db, course_id, user.id, source_id, question_index,
                          body.topic_id, reject=body.reject)


@router.post("/{course_id}/question-mappings/backfill")
def backfill(course_id: UUID, db: Session = Depends(get_db),
             user: User = Depends(get_current_user)):
    """Record mappings for exams generated before this table existed.

    Writes only mapping rows. No exam, question or answer is read for anything but its
    existing topic reference, and nothing is modified.
    """
    CourseService(db).get_course(course_id, user)
    outcome = backfill_course_mappings(db, course_id)
    db.commit()
    return outcome
