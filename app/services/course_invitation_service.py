"""Inviting someone to a course, and their answer.

The rules that used to live in `CourseService.enroll_student` are all still here.
What changed is *where* each one is applied.

Inviting asks nothing about the address. It does not look the email up, so it
cannot answer differently for an address that has an account, and it returns
nothing about whoever holds it. That is what closes the enumeration hole: before,
a teacher could learn from the response whether an address was a user of the
platform, and read back that user's full name.

Every check that used to gate enrolment now gates *acceptance*, where the person
doing the asking has already proved they hold the address by signing in with it.
Telling them "this course is not open to you" at that point tells them nothing
about anyone else.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.constants import UserRole
from app.models.course import Course
from app.models.course_invitation import (
    INVITATION_ACCEPTED,
    INVITATION_DECLINED,
    INVITATION_PENDING,
    INVITATION_REVOKED,
    INVITATION_VALID_DAYS,
    CourseInvitation,
)
from app.models.institution import InstitutionMembership
from app.models.user import User

MEMBERSHIP_ACTIVE = "active"

NOT_FOUND = "That invitation is no longer available."
NOT_YOURS = "Only teachers can invite students to a course."
NOT_OPEN = (
    "This course belongs to an institution you are not a member of, so it "
    "cannot be joined. Ask the teacher to check which account they invited."
)
NOT_A_STUDENT = "Only a student account can join a course as a student."


def _normalise(email: str) -> str:
    return email.strip().lower()


class CourseInvitationService:
    def __init__(self, db: Session):
        self.db = db

    # -- the teacher's side ------------------------------------------------

    def invite(self, course: Course, email: str, teacher: User) -> CourseInvitation:
        """Record an invitation for an address. Says nothing about who holds it."""
        if teacher.role != UserRole.TEACHER:
            raise HTTPException(status.HTTP_403_FORBIDDEN, NOT_YOURS)
        address = _normalise(email)

        existing = self.db.scalar(
            select(CourseInvitation).where(
                CourseInvitation.course_id == course.id,
                CourseInvitation.email == address,
                CourseInvitation.status == INVITATION_PENDING,
            )
        )
        if existing is not None:
            # Inviting again is how a teacher renews one that is about to lapse,
            # and how they recover from "I don't see it". It must not create a
            # second invitation for the student to answer twice.
            existing.expires_at = self._expiry()
            existing.invited_by_id = teacher.id
            self.db.commit()
            return existing

        invitation = CourseInvitation(
            course_id=course.id,
            email=address,
            invited_by_id=teacher.id,
            status=INVITATION_PENDING,
            expires_at=self._expiry(),
        )
        self.db.add(invitation)
        self.db.commit()
        self.db.refresh(invitation)
        return invitation

    def for_course(self, course: Course) -> list[CourseInvitation]:
        """Every invitation for this course, newest first."""
        return list(self.db.scalars(
            select(CourseInvitation)
            .where(CourseInvitation.course_id == course.id)
            .order_by(CourseInvitation.created_at.desc())
        ))

    def revoke(self, invitation_id: UUID, course: Course) -> CourseInvitation:
        invitation = self.db.scalar(
            select(CourseInvitation).where(
                CourseInvitation.id == invitation_id,
                CourseInvitation.course_id == course.id,
                CourseInvitation.status == INVITATION_PENDING,
            )
        )
        if invitation is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, NOT_FOUND)
        invitation.status = INVITATION_REVOKED
        invitation.responded_at = datetime.now(UTC)
        self.db.commit()
        return invitation

    # -- the invited person's side -----------------------------------------

    def waiting_for(self, user: User) -> list[CourseInvitation]:
        """Live invitations addressed to this person, newest first."""
        return list(self.db.scalars(
            select(CourseInvitation)
            .where(
                CourseInvitation.email == _normalise(user.email),
                CourseInvitation.status == INVITATION_PENDING,
                CourseInvitation.expires_at > datetime.now(UTC),
            )
            .order_by(CourseInvitation.created_at.desc())
        ))

    def accept(self, invitation_id: UUID, user: User) -> Course:
        invitation = self._claimable(invitation_id, user)
        course = self.db.get(Course, invitation.course_id)
        if course is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, NOT_FOUND)
        if user.role != UserRole.STUDENT:
            raise HTTPException(status.HTTP_403_FORBIDDEN, NOT_A_STUDENT)
        if not self._may_join(course, user):
            raise HTTPException(status.HTTP_403_FORBIDDEN, NOT_OPEN)

        if not any(enrolled.id == user.id for enrolled in course.students):
            course.students.append(user)
        invitation.status = INVITATION_ACCEPTED
        invitation.responded_at = datetime.now(UTC)
        invitation.responded_by_id = user.id
        self.db.commit()
        return course

    def decline(self, invitation_id: UUID, user: User) -> CourseInvitation:
        invitation = self._claimable(invitation_id, user)
        invitation.status = INVITATION_DECLINED
        invitation.responded_at = datetime.now(UTC)
        invitation.responded_by_id = user.id
        self.db.commit()
        return invitation

    # -- shared ------------------------------------------------------------

    def _claimable(self, invitation_id: UUID, user: User) -> CourseInvitation:
        """The invitation, if it is this person's to answer.

        An invitation belonging to someone else is reported as missing rather
        than as forbidden: "that is not yours" would confirm it exists.
        """
        invitation = self.db.scalar(
            select(CourseInvitation).where(
                CourseInvitation.id == invitation_id,
                CourseInvitation.email == _normalise(user.email),
                CourseInvitation.status == INVITATION_PENDING,
            )
        )
        if invitation is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, NOT_FOUND)
        expires = invitation.expires_at
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=UTC)
        if expires <= datetime.now(UTC):
            raise HTTPException(status.HTTP_404_NOT_FOUND, NOT_FOUND)
        return invitation

    def _may_join(self, course: Course, student: User) -> bool:
        """The institution rule, unchanged — only applied later than it was."""
        institution_id = getattr(course, "institution_id", None)
        if institution_id is None:
            return True
        return self.db.scalar(
            select(InstitutionMembership.id).where(
                InstitutionMembership.institution_id == institution_id,
                InstitutionMembership.user_id == student.id,
                InstitutionMembership.status == MEMBERSHIP_ACTIVE,
            )
        ) is not None

    @staticmethod
    def _expiry() -> datetime:
        return datetime.now(UTC) + timedelta(days=INVITATION_VALID_DAYS)
