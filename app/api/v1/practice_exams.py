from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.database.dependencies.auth import get_current_user
from app.database.dependencies.database import get_db
from app.models.user import User
from app.schemas.practice_exam import (
    ExamCreate, ExamDetail, ExamSubmission, ExamSummary, ExamTopic, PracticePlan,
    SelfRating,
)
from app.services.practice_exam_service import PracticeExamService, detail, summarize
from app.core.ai_allowance import spend_ai_allowance

router = APIRouter(prefix="/practice-exams", tags=["Practice exams"])


@router.get("/topics", response_model=list[ExamTopic])
def topics(course_id: UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return [
        ExamTopic(id=topic.id, title=topic.title,
                  unit=topic.unit.title if topic.unit else None,
                  unit_id=topic.syllabus_unit_id)
        for topic in PracticeExamService(db, user).topics(course_id)
    ]


@router.post("/plan", response_model=PracticePlan)
def plan(body: ExamCreate, db: Session = Depends(get_db),
         user: User = Depends(get_current_user)):
    """What this request would ask about, and why, before anything is generated.

    Reads only. It calls no model and stores nothing, so a student can see which topics
    a mode picked and what set each difficulty before spending a generation on it.
    """
    return PracticeExamService(db, user).plan(body)


@router.get("", response_model=list[ExamSummary])
def list_exams(course_id: UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return [summarize(exam) for exam in PracticeExamService(db, user).list_exams(course_id)]


@router.post("", dependencies=[Depends(spend_ai_allowance)], response_model=ExamDetail, status_code=201)
def create_exam(body: ExamCreate, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return detail(PracticeExamService(db, user).create(body))


@router.get("/{exam_id}", response_model=ExamDetail)
def get_exam(exam_id: UUID, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return detail(PracticeExamService(db, user).get_exam(exam_id))


@router.post("/{exam_id}/submit", dependencies=[Depends(spend_ai_allowance)], response_model=ExamDetail)
def submit_exam(exam_id: UUID, body: ExamSubmission,
                db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Grade a submission. Submitting an already-graded set returns it unchanged."""
    return detail(PracticeExamService(db, user).submit(exam_id, body.answers))


@router.post("/{exam_id}/self-rating", response_model=ExamDetail)
def rate(exam_id: UUID, body: SelfRating, db: Session = Depends(get_db),
         user: User = Depends(get_current_user)):
    """Record the student's own read of one open response.

    Their judgement, kept as theirs: it is not a mark, it does not move `score`, and it
    never reaches the mastery estimate.
    """
    return detail(PracticeExamService(db, user).rate_response(exam_id, body))
