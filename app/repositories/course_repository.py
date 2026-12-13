from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.course import Course


class CourseRepository:
    def __init__(self, db: Session):
        self.db = db

    def create(self, course: Course) -> Course:
        self.db.add(course)
        self.db.flush()
        self.db.refresh(course)
        return course

    def get_by_id(self, course_id: UUID) -> Course | None:
        stmt = select(Course).where(Course.id == course_id)
        return self.db.scalar(stmt)

    def get_by_code(self, code: str) -> Course | None:
        """Any course with this code, anywhere. Kept for callers that mean that."""
        stmt = select(Course).where(Course.code == code)
        return self.db.scalar(stmt)

    def get_by_code_in_scope(self, code: str, institution_id: UUID | None,
                             teacher_id: UUID) -> Course | None:
        """The course this code would collide with, in the scope that owns it.

        Inside an institution, a code is that institution's. Outside one, it is
        the teacher's own — two independent teachers may each run a course they
        both call CS101, and until now the second of them was refused.
        """
        stmt = select(Course).where(Course.code == code)
        if institution_id is not None:
            stmt = stmt.where(Course.institution_id == institution_id)
        else:
            stmt = stmt.where(Course.institution_id.is_(None),
                              Course.teacher_id == teacher_id)
        return self.db.scalar(stmt)

    def get_by_teacher(self, teacher_id: UUID) -> list[Course]:
        stmt = (
            select(Course)
            .where(Course.teacher_id == teacher_id)
            .order_by(Course.created_at.desc())
        )
        return list(self.db.scalars(stmt).all())

    def get_by_student(self, student_id: UUID) -> list[Course]:
        stmt = (
            select(Course)
            .where(Course.students.any(id=student_id))
            .order_by(Course.created_at.desc())
        )
        return list(self.db.scalars(stmt).all())

    def is_student_enrolled(self, course_id: UUID, student_id: UUID) -> bool:
        stmt = select(Course.id).where(
            Course.id == course_id,
            Course.students.any(id=student_id),
        )
        return self.db.scalar(stmt) is not None

    def get_all(self) -> list[Course]:
        stmt = select(Course).order_by(Course.created_at.desc())
        return list(self.db.scalars(stmt).all())

    def update(self, course: Course) -> Course:
        self.db.flush()
        self.db.refresh(course)
        return course

    def delete(self, course: Course) -> None:
        self.db.delete(course)
        self.db.flush()
