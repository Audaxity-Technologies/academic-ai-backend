from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from app.core.constants import UserRole
from app.database.dependencies.auth import get_current_user
from app.database.dependencies.database import get_db
from app.models.user import User
from app.schemas.course import (
    CourseCreate,
    CourseResponse,
    CourseStudentEnrollment,
    CourseUpdate,
)
from app.schemas.course_invitation import (
    InvitationCreate,
    InvitationResponse,
)
from app.schemas.user import UserResponse
from app.services.course_invitation_service import CourseInvitationService
from app.services.course_service import CourseService
from app.services.recording_consent_service import (
    NOTICE_TEXT,
    RecordingConsentService,
)

from app.schemas.syllabus import (
    SyllabusTopicCreate,
    SyllabusTopicResponse,
    SyllabusTopicUpdate,
)
from app.services.syllabus_service import SyllabusService

router = APIRouter(
    prefix="/courses",
    tags=["Courses"],
)

NOT_THE_TEACHERS = "Only teachers can manage course enrollment"


@router.post(
    "/",
    response_model=CourseResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_course(
    data: CourseCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    service = CourseService(db)

    return service.create_course(
        data=data,
        teacher=current_user,
    )


@router.get(
    "/",
    response_model=list[CourseResponse],
)
def get_courses(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    service = CourseService(db)

    return service.list_courses(
        teacher=current_user,
    )


@router.get(
    "/{course_id}",
    response_model=CourseResponse,
)
def get_course(
    course_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    service = CourseService(db)

    return service.get_course_for_user(course_id=course_id, user=current_user)


@router.put(
    "/{course_id}",
    response_model=CourseResponse,
)
def update_course(
    course_id: UUID,
    data: CourseUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    service = CourseService(db)

    return service.update_course(
        course_id=course_id,
        data=data,
        teacher=current_user,
    )


@router.delete(
    "/{course_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_course(
    course_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    service = CourseService(db)

    service.delete_course(
        course_id=course_id,
        teacher=current_user,
    )


@router.post(
    "/{course_id}/students",
    response_model=InvitationResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def invite_student(
    course_id: UUID,
    request: CourseStudentEnrollment,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Invite an address to the course. The person joins by accepting.

    202, not 201: nobody is enrolled by this call. It used to enrol immediately
    and answer with the student's own record, which both skipped the student's
    consent and told the caller whether that address has an account and what the
    account holder is called.
    """
    course = CourseService(db).get_course(course_id, current_user)
    return CourseInvitationService(db).invite(
        course=course, email=str(request.email), teacher=current_user)


@router.get(
    "/{course_id}/invitations",
    response_model=list[InvitationResponse],
)
def list_course_invitations(
    course_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Who has been invited to this course, and what became of each invitation."""
    course = CourseService(db).get_course(course_id, current_user)
    service = CourseInvitationService(db)
    if current_user.role != UserRole.TEACHER:
        raise HTTPException(status.HTTP_403_FORBIDDEN, NOT_THE_TEACHERS)
    return service.for_course(course)


@router.delete(
    "/{course_id}/invitations/{invitation_id}",
    response_model=InvitationResponse,
)
def revoke_course_invitation(
    course_id: UUID,
    invitation_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Withdraw an invitation that has not been answered."""
    course = CourseService(db).get_course(course_id, current_user)
    if current_user.role != UserRole.TEACHER:
        raise HTTPException(status.HTTP_403_FORBIDDEN, NOT_THE_TEACHERS)
    return CourseInvitationService(db).revoke(invitation_id, course)


@router.get(
    "/{course_id}/students",
    response_model=list[UserResponse],
)
def list_course_students(
    course_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return CourseService(db).list_students(course_id, current_user)


@router.delete(
    "/{course_id}/students/{student_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def unenroll_student(
    course_id: UUID,
    student_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    CourseService(db).unenroll_student(
        course_id=course_id,
        student_id=student_id,
        teacher=current_user,
    )
    return Response(status_code=status.HTTP_204_NO_CONTENT)

@router.post(
    "/{course_id}/syllabus",
    response_model=SyllabusTopicResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_syllabus_topic(
    course_id: UUID,
    data: SyllabusTopicCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    service = SyllabusService(db)

    return service.create_topic(
        course_id=course_id,
        data=data,
        teacher=current_user,
    )


@router.get(
    "/{course_id}/syllabus",
    response_model=list[SyllabusTopicResponse],
)
def get_syllabus(
    course_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    service = SyllabusService(db)

    return service.list_topics(
        course_id=course_id,
        teacher=current_user,
    )


@router.put(
    "/{course_id}/syllabus/{topic_id}",
    response_model=SyllabusTopicResponse,
)
def update_syllabus_topic(
    course_id: UUID,
    topic_id: UUID,
    data: SyllabusTopicUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    service = SyllabusService(db)

    return service.update_topic(
        course_id=course_id,
        topic_id=topic_id,
        data=data,
        teacher=current_user,
    )


@router.delete(
    "/{course_id}/syllabus/{topic_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_syllabus_topic(
    course_id: UUID,
    topic_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    service = SyllabusService(db)

    service.delete_topic(
        course_id=course_id,
        topic_id=topic_id,
        teacher=current_user,
    )


@router.get("/{course_id}/recording-notice")
def recording_notice(
    course_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """What the class must be told, and whether it has been.

    Readable by students as well as the teacher: a person being recorded is
    entitled to read the same words their teacher confirmed.
    """
    service = RecordingConsentService(db)
    # Not `CourseService.get_course`: that answers for teachers and refuses
    # students, and a student being recorded is entitled to read this.
    service.course_for(course_id, current_user)
    notice = service.notice_for(course_id)
    return {
        "text": notice.notice_text if notice else NOTICE_TEXT,
        "acknowledged": notice is not None,
        "acknowledged_at": notice.acknowledged_at if notice else None,
    }


@router.post("/{course_id}/recording-notice", status_code=status.HTTP_201_CREATED)
def confirm_recording_notice(
    course_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """The teacher confirms the class has been told. Recording unlocks."""
    course = CourseService(db).get_course(course_id, current_user)
    notice = RecordingConsentService(db).acknowledge(course, current_user)
    return {"acknowledged": True, "acknowledged_at": notice.acknowledged_at}


@router.get("/{course_id}/recording-objections")
def recording_objections(
    course_id: UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Students who declined or withdrew, for the teacher to act on.

    Software cannot remove a voice from a recording of a room. A person can
    move a student, stop recording that class, or talk to the family — so the
    objection is put in front of the person who can act on it.
    """
    course = CourseService(db).get_course(course_id, current_user)
    if current_user.role != UserRole.TEACHER:
        raise HTTPException(status.HTTP_403_FORBIDDEN, NOT_THE_TEACHERS)
    service = RecordingConsentService(db)
    rows = service.objections(course.id)
    names = {student.id: student.full_name for student in course.students}
    return [
        {
            "student": names.get(row.user_id, "A student"),
            "decision": row.decision,
            "is_minor": row.is_minor,
            "decided_at": row.decided_at,
            "withdrawn_at": row.withdrawn_at,
        }
        for row in rows
    ]
