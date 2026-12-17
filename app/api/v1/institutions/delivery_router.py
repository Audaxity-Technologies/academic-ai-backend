"""Delivery oversight for whoever is accountable for teaching.

Read access is `institution.read`, so it follows the same scope rules as every other
institutional read: a department head sees their department, an owner sees everything,
and the filtering happens in the query rather than after it.

Raising a concern takes the same permission, and is authorised by **visibility** rather
than by a second permission. That is deliberate, and worth stating because it looks lax
at first glance. Permissions here come from the membership role, while a scoped
assignment decides what data a person can see — so a department head is a `member` whose
scope is their department. Requiring an owner-level permission to raise a concern would
lock out precisely the people this screen is for. Instead the endpoint re-resolves the
caller's visible courses and refuses anything outside them: you may only raise a concern
about a course you oversee, and a member with no oversight assignment can see no courses
and therefore raise nothing.
"""
from datetime import UTC, date, datetime
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database.dependencies.auth import get_current_user
from app.database.dependencies.database import get_db
from app.database.dependencies.institution import (
    TenantContext, require_institution_permission,
)
from app.models.course import Course
from app.models.delivery_nudge import NUDGE_REASONS, DeliveryNudge
from app.models.user import User
from app.services.course_oversight_service import course_teaching, published_notes
from app.services.delivery_health_service import build_dashboard
from app.services.student_oversight_service import student_oversight
from app.services.teaching_staff_service import teaching_staff
from app.services.delivery_repository import collect
from app.services.institution_scope import resolve_scope

router = APIRouter(tags=["Delivery oversight"])

# How much history to show beside each course. Enough to see "I have raised this
# twice already" without turning the dashboard into a log.
RECENT_NUDGES = 50


class RaiseConcern(BaseModel):
    """A concern about one course, raised with the person who teaches it."""

    course_id: UUID
    reason: str = Field(description="One of the delivery flag codes, or 'other'.")
    # The dashboard's own words at the time. Sent by the client rather than recomputed
    # so the record says what the sender actually saw.
    finding: str | None = Field(default=None, max_length=2000)
    message: str | None = Field(default=None, max_length=2000)


@router.get("/{institution_id}/delivery")
def delivery(institution_id: UUID,
             timezone: str = Query("UTC", min_length=1, max_length=80),
             context: TenantContext = Depends(
                 require_institution_permission("institution.read")),
             db: Session = Depends(get_db)):
    """Course-by-course delivery, ranked by what needs attention.

    Counted from lectures recorded and notes approved. A course with no syllabus is
    reported as unmeasurable against a plan rather than as behind, and nothing in the
    response describes an individual student.
    """
    try:
        zone = ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise HTTPException(422, "Choose a supported IANA time zone") from exc

    courses = collect(db, context)
    dashboard = build_dashboard(courses, datetime.now(zone).date())

    # What has already been raised, so the dashboard can show it beside the button
    # rather than letting someone chase the same thing a third time unknowingly.
    # Only for courses this viewer can see: the history used to cover the whole
    # institution, so any member (a student included) received every concern,
    # its message and who raised it, while seeing no courses at all.
    visible = [course["id"] for course in courses]
    history = db.execute(
        select(DeliveryNudge, User.full_name, User.email)
        .outerjoin(User, User.id == DeliveryNudge.raised_by)
        .where(DeliveryNudge.institution_id == institution_id,
               DeliveryNudge.course_id.in_(visible))
        .order_by(DeliveryNudge.created_at.desc())
        .limit(RECENT_NUDGES)
    ).all() if visible else []

    raised: dict[str, list[dict]] = {}
    for nudge, raiser_name, raiser_email in history:
        raised.setdefault(str(nudge.course_id), []).append({
            "id": str(nudge.id),
            "reason": nudge.reason,
            "finding": nudge.finding,
            "message": nudge.message,
            "raised_on": nudge.raised_on.isoformat() if nudge.raised_on else None,
            "raised_by": raiser_name or raiser_email,
            "acknowledged": nudge.acknowledged_at is not None,
        })
    dashboard["raised"] = raised
    dashboard["scope_restricted"] = not resolve_scope(db, context).institution_wide
    return dashboard


@router.get("/{institution_id}/delivery/teaching-staff")
def teaching_staff_view(institution_id: UUID,
                        context: TenantContext = Depends(
                            require_institution_permission("institution.read")),
                        db: Session = Depends(get_db)):
    """Every teacher in view, named, with the courses they carry.

    The dashboard beside this is organised by course, so a teacher whose courses
    are all fine never appears on it, and a teacher carrying no course cannot.
    Both are things the person accountable for a department needs to see.

    Deliberately not a ranking: the list is ordered by name, nobody is given a
    score, and the figures are the same plain counts the course rows carry.
    """
    return teaching_staff(db, context)


@router.get("/{institution_id}/delivery/student-progress")
def student_progress_view(institution_id: UUID,
                          context: TenantContext = Depends(
                              require_institution_permission("institution.read")),
                          db: Session = Depends(get_db)):
    """How each course's students are getting on, as a group.

    Scoped like every other read here, so a member with no oversight gets no courses.
    No student is named, and a group below the institution's minimum is withheld.
    """
    return student_oversight(db, context)


@router.get("/{institution_id}/delivery/courses/{course_id}")
def course_teaching_view(institution_id: UUID, course_id: UUID,
                         context: TenantContext = Depends(
                             require_institution_permission("institution.read")),
                         db: Session = Depends(get_db)):
    """What has been taught in one course this viewer oversees."""
    return course_teaching(db, context, course_id)


@router.get("/{institution_id}/delivery/courses/{course_id}/lectures/{lecture_id}/notes")
def course_notes_view(institution_id: UUID, course_id: UUID, lecture_id: UUID,
                      context: TenantContext = Depends(
                          require_institution_permission("institution.read")),
                      db: Session = Depends(get_db)):
    """A lecture's published notes. A draft is never returned."""
    return published_notes(db, context, course_id, lecture_id)


@router.post("/{institution_id}/delivery/concerns",
             status_code=status.HTTP_201_CREATED)
def raise_concern(institution_id: UUID, body: RaiseConcern,
                  timezone: str = Query("UTC", min_length=1, max_length=80),
                  context: TenantContext = Depends(
                      require_institution_permission("institution.read")),
                  db: Session = Depends(get_db),
                  user: User = Depends(get_current_user)):
    """Raise a delivery concern with the teacher of a course, and record it.

    The record is the point as much as the message. It names who raised what and
    when, it keeps the dashboard's wording from the moment it was sent so the entry
    still reads sensibly after the problem is fixed, and it is visible to the teacher
    it concerns — nothing is said about someone behind their back.
    """
    if body.reason not in NUDGE_REASONS:
        raise HTTPException(422, f"Reason must be one of {', '.join(NUDGE_REASONS)}")
    try:
        zone = ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise HTTPException(422, "Choose a supported IANA time zone") from exc

    course = db.scalar(select(Course).where(
        Course.id == body.course_id,
        Course.institution_id == institution_id,
    ))
    if course is None:
        # Not found rather than forbidden: a course in another institution should not
        # be distinguishable from one that does not exist.
        raise HTTPException(404, "Course not found in this institution")

    # A concern may only be raised about a course the raiser can actually see. Without
    # this, a department head could name a colleague in another department whose work
    # they are not permitted to view.
    visible = {str(item["id"]) for item in collect(db, context)}
    if str(course.id) not in visible:
        raise HTTPException(404, "Course not found in this institution")

    today = datetime.now(zone).date()
    existing = db.scalar(select(DeliveryNudge).where(
        DeliveryNudge.course_id == course.id,
        DeliveryNudge.reason == body.reason,
        DeliveryNudge.raised_by == user.id,
        DeliveryNudge.raised_on == today,
    ))
    if existing is not None:
        # Already sent today. Returning the existing record rather than an error means
        # a double-clicked button is harmless and the caller still learns what happened.
        return _describe(existing, course, already=True)

    nudge = DeliveryNudge(
        institution_id=institution_id,
        course_id=course.id,
        teacher_id=course.teacher_id,
        raised_by=user.id,
        reason=body.reason,
        finding=(body.finding or "").strip() or None,
        message=(body.message or "").strip() or None,
        raised_on=today,
    )
    db.add(nudge)
    db.commit()
    db.refresh(nudge)
    return _describe(nudge, course, already=False)


@router.get("/{institution_id}/delivery/concerns")
def my_concerns(institution_id: UUID,
                context: TenantContext = Depends(
                    require_institution_permission("institution.read")),
                db: Session = Depends(get_db),
                user: User = Depends(get_current_user)):
    """Concerns raised about courses this person teaches.

    Here so a teacher can read exactly what was said about their course and by whom.
    A system that lets one person flag another's work and hides it from them is a
    surveillance tool; this is the half that makes it a conversation.
    """
    rows = db.execute(
        select(DeliveryNudge, Course, User.full_name, User.email)
        .join(Course, Course.id == DeliveryNudge.course_id)
        .outerjoin(User, User.id == DeliveryNudge.raised_by)
        .where(DeliveryNudge.institution_id == institution_id,
               DeliveryNudge.teacher_id == user.id)
        .order_by(DeliveryNudge.created_at.desc())
        .limit(RECENT_NUDGES)
    ).all()
    return [
        {
            "id": str(nudge.id),
            "course": {"id": str(course.id), "code": course.code,
                       "name": course.name},
            "reason": nudge.reason,
            "finding": nudge.finding,
            "message": nudge.message,
            "raised_on": nudge.raised_on.isoformat() if nudge.raised_on else None,
            "raised_by": name or email,
            "acknowledged": nudge.acknowledged_at is not None,
        }
        for nudge, course, name, email in rows
    ]


@router.post("/{institution_id}/delivery/concerns/{nudge_id}/acknowledge")
def acknowledge(institution_id: UUID, nudge_id: UUID,
                context: TenantContext = Depends(
                    require_institution_permission("institution.read")),
                db: Session = Depends(get_db),
                user: User = Depends(get_current_user)):
    """The teacher marking a concern as seen."""
    nudge = db.scalar(select(DeliveryNudge).where(
        DeliveryNudge.id == nudge_id,
        DeliveryNudge.institution_id == institution_id,
    ))
    if nudge is None:
        raise HTTPException(404, "Concern not found")
    # Only the person it is about may acknowledge it. An HOD marking their own nudge
    # as seen would make the field meaningless.
    if nudge.teacher_id != user.id:
        raise HTTPException(403, "Only the teacher concerned can acknowledge this")
    if nudge.acknowledged_at is None:
        nudge.acknowledged_at = datetime.now(UTC)
        db.commit()
    return {"id": str(nudge.id), "acknowledged": True}


def _describe(nudge: DeliveryNudge, course: Course, *, already: bool) -> dict:
    return {
        "id": str(nudge.id),
        "course": {"id": str(course.id), "code": course.code, "name": course.name},
        "reason": nudge.reason,
        "finding": nudge.finding,
        "message": nudge.message,
        "raised_on": nudge.raised_on.isoformat() if nudge.raised_on else None,
        "already_raised_today": already,
    }
