from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.constants import UserRole
from app.models.course import Course
from app.models.institution import MEMBERSHIP_ACTIVE, InstitutionMembership
from app.models.user import User
from app.repositories.course_repository import CourseRepository
from app.repositories.user_repository import UserRepository
from app.schemas.course import CourseCreate, CourseUpdate

# The columns that describe how a course is delivered, as opposed to what it is.
# Listed once so creation, update and the planner cannot drift apart.
DELIVERY_FIELDS = (
    "semester",
    "department",
    "start_date",
    "end_date",
    "classes_per_week",
    "class_duration_minutes",
)


# Said to the teacher, so it says what to do next. The same words cover an unknown
# email, a non-student account and someone from another institution, so the answer
# still reveals nothing about who has an account.
STUDENT_NOT_FOUND = ("No student who can join this course uses that email. Check the "
                     "address, or ask the student to sign up with it first.")


class CourseService:
    def __init__(self, db: Session):
        self.db = db
        self.repo = CourseRepository(db)
        self.user_repo = UserRepository(db)

    def create_course(
        self,
        data: CourseCreate,
        teacher: User,
    ) -> Course:
        if teacher.role != UserRole.TEACHER:
            raise HTTPException(status_code=403, detail="Only teachers can create courses")
        # A new course belongs to no institution until one adopts it, so the
        # scope that owns the code is the teacher's own set of courses.
        existing_course = self.repo.get_by_code_in_scope(
            data.code, institution_id=None, teacher_id=teacher.id)

        if existing_course:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="You already have a course with this code",
            )

        course = Course(
            name=data.name,
            code=data.code,
            description=data.description,
            teacher_id=teacher.id,
            is_active=True,
            **{field: getattr(data, field) for field in DELIVERY_FIELDS},
        )

        self.repo.create(course)
        self.db.commit()
        self.db.refresh(course)

        return course

    def validate_delivery(self, course: Course) -> None:
        """Re-check the term dates against the merged row, not just the payload.

        The schema validator only sees what was sent. A teacher who moves only the
        start date to after the existing end date sends a payload that is valid on
        its own and would otherwise produce a course that ends before it begins.
        """
        if (
            course.start_date
            and course.end_date
            and course.end_date < course.start_date
        ):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="The course end date cannot be before its start date.",
            )

    def get_course(
        self,
        course_id: UUID,
        teacher: User,
    ) -> Course:
        course = self.repo.get_by_id(course_id)

        if course is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Course not found",
            )

        if teacher.role != UserRole.TEACHER or course.teacher_id != teacher.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have access to this course",
            )

        return course

    def list_courses(
        self,
        teacher: User,
    ) -> list[Course]:
        if teacher.role == UserRole.TEACHER:
            return self.repo.get_by_teacher(teacher.id)
        if teacher.role == UserRole.STUDENT:
            return self.repo.get_by_student(teacher.id)
        return []

    def get_course_for_user(self, course_id: UUID, user: User) -> Course:
        course = self.repo.get_by_id(course_id)

        if course is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Course not found",
            )

        if user.role == UserRole.TEACHER and course.teacher_id == user.id:
            return course
        if (
            user.role == UserRole.STUDENT
            and self.repo.is_student_enrolled(course_id, user.id)
        ):
            return course

        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have access to this course",
        )

    def enroll_student(
        self,
        course_id: UUID,
        student_email: str,
        teacher: User,
    ) -> User:
        """Put a student straight into a course, without asking them.

        **No API route calls this any more.** Joining a course is an invitation
        the student accepts (`CourseInvitationService`), both because being added
        to a course is a relationship a person should enter rather than have done
        to them, and because answering by email address let a caller discover
        whether an address had an account and what its holder was called.

        It survives as a seeding and test helper, where the consent question does
        not arise because the data is invented. Do not reach for it from a route:
        the response it returns is the leak.
        """
        if teacher.role != UserRole.TEACHER:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only teachers can manage course enrollment",
            )

        course = self.get_course(course_id, teacher)
        student = self.user_repo.get_by_email(student_email)

        # A course that belongs to an institution only takes that institution's
        # active members. Before this, any teacher could enrol any account on the
        # platform by email, and learn its full name from the response. Someone from
        # elsewhere gets the same answer as an unknown email.
        if (
            student is None
            or student.role != UserRole.STUDENT
            or not self._may_join(course, student)
        ):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=STUDENT_NOT_FOUND,
            )

        if not any(enrolled.id == student.id for enrolled in course.students):
            course.students.append(student)
            self.db.commit()

        return student

    def _may_join(self, course: Course, student: User) -> bool:
        institution_id = getattr(course, "institution_id", None)
        if institution_id is None:
            # An independent teacher's course: unchanged, any student by email.
            return True
        return self.db.scalar(
            select(InstitutionMembership.id).where(
                InstitutionMembership.institution_id == institution_id,
                InstitutionMembership.user_id == student.id,
                InstitutionMembership.status == MEMBERSHIP_ACTIVE,
            )
        ) is not None

    def list_students(self, course_id: UUID, teacher: User) -> list[User]:
        if teacher.role != UserRole.TEACHER:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only teachers can view course enrollment",
            )

        course = self.get_course(course_id, teacher)
        return sorted(
            course.students,
            key=lambda student: student.full_name.lower(),
        )

    def unenroll_student(
        self,
        course_id: UUID,
        student_id: UUID,
        teacher: User,
    ) -> None:
        if teacher.role != UserRole.TEACHER:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only teachers can manage course enrollment",
            )

        course = self.get_course(course_id, teacher)
        student = next(
            (item for item in course.students if item.id == student_id),
            None,
        )

        if student is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Student is not enrolled in this course",
            )

        course.students.remove(student)
        self.db.commit()

    def update_course(
        self,
        course_id: UUID,
        data: CourseUpdate,
        teacher: User,
    ) -> Course:
        course = self.get_course(course_id, teacher)

        if data.code is not None and data.code != course.code:
            existing_course = self.repo.get_by_code_in_scope(
                data.code,
                institution_id=getattr(course, "institution_id", None),
                teacher_id=course.teacher_id)

            if existing_course and existing_course.id != course.id:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=("Another course in this institution already uses "
                            "this code"
                            if getattr(course, "institution_id", None)
                            else "You already have a course with this code"),
                )

        if data.name is not None:
            course.name = data.name

        if data.code is not None:
            course.code = data.code

        if data.description is not None:
            course.description = data.description

        if data.is_active is not None:
            course.is_active = data.is_active

        # Delivery settings use explicit-set semantics rather than "not None", so a
        # teacher can clear a term date or a cadence by sending it as null. The older
        # fields above keep their original behaviour, where null means "leave alone".
        for field in DELIVERY_FIELDS:
            if field in data.model_fields_set:
                setattr(course, field, getattr(data, field))

        self.validate_delivery(course)
        self.repo.update(course)
        self.db.commit()
        self.db.refresh(course)

        return course

    def delete_course(
        self,
        course_id: UUID,
        teacher: User,
    ) -> None:
        course = self.get_course(course_id, teacher)

        self.repo.delete(course)
        self.db.commit()
