"""Taking your data with you, and taking it off the platform.

Two obligations that look similar and are not. An **export** answers "what do you
hold about me"; a **deletion** answers "stop holding it". The first must be
complete or it is misleading; the second must be honest about what it cannot
erase, or it is a lie told to someone exercising a right.

## What deletion removes

Everything that is *about the person*: their account, profile, preferences,
bookmarks, notifications, flashcards and their review history, practice exams,
question papers, study goals, topic mastery, academic contexts, and every tutor
conversation they ever had. The database does most of this itself — those tables
cascade from `users` — and the parts that do not cascade are listed below.

## What deletion does not remove, and why

**A teacher's teaching material.** Lectures, the notes made from them and the
courses they were taught in are the institution's record and the students' study
material. Erasing a teacher's account must not silently take a term of notes away
from thirty students who are revising from them.

So a teacher who still owns courses is **refused**, by name, and told what to do:
hand the course to a colleague, or delete it deliberately first. Refusing is the
honest answer — the alternative is either destroying other people's material
without telling them, or quietly keeping the teacher's data while reporting that
it is gone.

A teacher who owns no courses deletes like anyone else.
"""
from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.conversation import ConversationMessage, ConversationThread
from app.models.course import Course
from app.models.course_invitation import CourseInvitation
from app.models.flashcard import Flashcard, FlashcardReview
from app.models.student_bookmark import StudentBookmark
from app.models.student_notification import StudentNotification
from app.models.study_plan import StudyGoal
from app.models.topic_mastery import TopicMastery
from app.models.user import User

STILL_TEACHING = (
    "This account still owns {count} course{plural}: {names}. Deleting it would "
    "take those lectures and notes away from the students studying them. Hand "
    "each course to another teacher, or delete the course itself first, then "
    "delete this account."
)
WRONG_PASSWORD = "That password is not correct, so nothing was deleted."


def _at(row: object, *names: str) -> str | None:
    """The first timestamp among `names` that this row actually has.

    Models here do not all carry the same audit columns, and an export that
    raises because one of them lacks `created_at` fails the person asking what
    is held about them. A missing timestamp is reported as null; it is never a
    reason to refuse the whole export.
    """
    for name in names:
        value = getattr(row, name, None)
        if isinstance(value, datetime):
            return value.isoformat()
    return None


class AccountDataService:
    def __init__(self, db: Session):
        self.db = db

    # -- export ------------------------------------------------------------

    def export(self, user: User) -> dict:
        """Everything this platform holds about one person, as plain JSON.

        Written to be readable by the person rather than by a machine that will
        import it back: that is what makes it an answer to "what do you know
        about me" rather than a database dump.
        """
        return {
            "exported_at": datetime.now(UTC).isoformat(),
            "account": {
                "id": str(user.id),
                "email": user.email,
                "full_name": user.full_name,
                "role": getattr(user.role, "value", str(user.role)),
                "created_at": _at(user, "created_at"),
            },
            "courses_you_are_enrolled_in": self._courses(user),
            "course_invitations": self._invitations(user),
            "saved_items": self._bookmarks(user),
            "notifications": self._notifications(user),
            "flashcards": self._flashcards(user),
            "study_goals": self._goals(user),
            "what_the_system_concluded_about_your_understanding":
                self._mastery(user),
            "tutor_conversations": self._conversations(user),
        }

    def _courses(self, user: User) -> list[dict]:
        courses = self.db.scalars(
            select(Course).join(Course.students).where(User.id == user.id)
        ).all()
        return [{"id": str(c.id), "name": c.name, "code": getattr(c, "code", None)}
                for c in courses]

    def _invitations(self, user: User) -> list[dict]:
        rows = self.db.scalars(
            select(CourseInvitation).where(
                CourseInvitation.email == user.email.strip().lower())
        ).all()
        return [{"course_id": str(r.course_id), "status": r.status,
                 "invited_at": _at(r, "created_at"),
                 "answered_at": _at(r, "responded_at")} for r in rows]

    def _bookmarks(self, user: User) -> list[dict]:
        rows = self.db.scalars(
            select(StudentBookmark).where(StudentBookmark.user_id == user.id)).all()
        return [{"kind": r.kind, "note": getattr(r, "note", None),
                 "saved_at": _at(r, "created_at")} for r in rows]

    def _notifications(self, user: User) -> list[dict]:
        rows = self.db.scalars(
            select(StudentNotification).where(
                StudentNotification.user_id == user.id)).all()
        return [{"kind": r.kind, "created_at": _at(r, "created_at"),
                 "read_at": _at(r, "read_at")} for r in rows]

    def _flashcards(self, user: User) -> list[dict]:
        cards = self.db.scalars(
            select(Flashcard).where(Flashcard.user_id == user.id)).all()
        out = []
        for card in cards:
            reviews = self.db.scalars(
                select(FlashcardReview).where(
                    FlashcardReview.card_id == card.id)).all()
            out.append({
                "front": card.front, "back": card.back,
                "created_at": _at(card, "created_at"),
                # The review history is the part a person cannot reconstruct and
                # would most want back: it is their own study record.
                "reviews": [{"rating": getattr(r, "rating", None),
                             "reviewed_at": _at(r, "reviewed_at", "created_at")}
                            for r in reviews],
            })
        return out

    def _goals(self, user: User) -> list[dict]:
        rows = self.db.scalars(
            select(StudyGoal).where(StudyGoal.user_id == user.id)).all()
        return [{"title": getattr(r, "title", None),
                 "target_date": str(getattr(r, "target_date", "") or ""),
                 "created_at": _at(r, "created_at")} for r in rows]

    def _mastery(self, user: User) -> list[dict]:
        rows = self.db.scalars(
            select(TopicMastery).where(TopicMastery.user_id == user.id)).all()
        return [{"topic_id": str(r.topic_id), "category": getattr(r, "category", None),
                 "score": getattr(r, "score", None),
                 "updated_at": _at(r, "updated_at", "created_at")} for r in rows]

    def _conversations(self, user: User) -> list[dict]:
        threads = self.db.scalars(
            select(ConversationThread).where(
                ConversationThread.user_id == user.id)).all()
        out = []
        for thread in threads:
            messages = self.db.scalars(
                select(ConversationMessage)
                .where(ConversationMessage.thread_id == thread.id)
                .order_by(ConversationMessage.created_at)
            ).all()
            out.append({
                "title": thread.title,
                "started_at": _at(thread, "created_at"),
                "messages": [{"role": m.role, "content": m.content,
                              "at": _at(m, "created_at")} for m in messages],
            })
        return out

    # -- deletion ----------------------------------------------------------

    def courses_blocking_deletion(self, user: User) -> list[Course]:
        """Courses this account owns, which must be dealt with before it goes."""
        return list(self.db.scalars(
            select(Course).where(Course.teacher_id == user.id)))

    def delete(self, user: User) -> None:
        """Erase the account and everything personal to it.

        The caller has already proved it is them (see the route: deletion asks
        for the password again). Most of the work is the database's: the tables
        holding a person's own rows are declared `ON DELETE CASCADE` from
        `users`, and the few that are not are `SET NULL`, which is the
        de-identification this needs rather than a loss of someone else's record.
        """
        owned = self.courses_blocking_deletion(user)
        if owned:
            names = ", ".join(sorted(c.name for c in owned))
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                STILL_TEACHING.format(
                    count=len(owned), plural="" if len(owned) == 1 else "s",
                    names=names),
            )
        self.db.delete(user)
        self.db.commit()
