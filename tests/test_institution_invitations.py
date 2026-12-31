"""Putting a person into an institution, which until now was impossible.

Creating an institution made one membership — the creator's — and nothing in
the API ever made another, so a head of department could not add their
teachers. These tests pin the way in, and the two refusals that keep it from
leaking: inviting must not reveal whether an address has an account, and an
invitation addressed to somebody else must read as missing.
"""
import os
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

if os.getenv("AUDAXITY_DATABASE_INTEGRATION") != "1":
    os.environ.setdefault("DATABASE_URL",
                          "postgresql+psycopg://test:test@localhost/audaxity_test_unused")
os.environ["JWT_SECRET_KEY"] = "audaxity-test-only-not-a-real-secret"

import pytest
from fastapi import HTTPException

from app.models.institution import (
    MEMBERSHIP_ACTIVE, ROLE_ADMINISTRATOR, ROLE_MEMBER,
    ROLE_OWNER,
)
from app.models.institution_invitation import (
    INVITE_ACCEPTED, INVITE_DECLINED, INVITE_PENDING, INVITE_REVOKED,
)
from app.services.institution_invitation_service import (
    InstitutionInvitationService,
)


def _user(email="vikram@example.invalid"):
    return SimpleNamespace(id=uuid4(), email=email, full_name="Vikram Menon")


def _membership(role=ROLE_OWNER, status=MEMBERSHIP_ACTIVE):
    return SimpleNamespace(id=uuid4(), role=role, status=status)


def _db(*scalars):
    db = Mock()
    db.added = []
    answers = list(scalars)
    db.scalar.side_effect = lambda *a, **k: answers.pop(0) if answers else None
    db.add.side_effect = db.added.append
    return db


# -- who may invite ---------------------------------------------------------


def test_an_owner_may_invite():
    db = _db(_membership(ROLE_OWNER), None)
    invitation = InstitutionInvitationService(db).invite(
        uuid4(), _user(), "New.Teacher@Example.invalid")
    assert invitation.email == "new.teacher@example.invalid"   # normalised
    assert invitation.status == INVITE_PENDING
    assert invitation.role == ROLE_MEMBER


def test_an_administrator_may_invite():
    db = _db(_membership(ROLE_ADMINISTRATOR), None)
    InstitutionInvitationService(db).invite(uuid4(), _user(), "a@example.invalid")


def test_an_ordinary_member_may_not():
    db = _db(_membership(ROLE_MEMBER))
    with pytest.raises(HTTPException) as refused:
        InstitutionInvitationService(db).invite(uuid4(), _user(), "a@example.invalid")
    assert refused.value.status_code == 403


def test_a_suspended_owner_may_not():
    db = _db(None)   # the active-membership query finds nothing
    with pytest.raises(HTTPException) as refused:
        InstitutionInvitationService(db).invite(uuid4(), _user(), "a@example.invalid")
    assert refused.value.status_code == 403


def test_owner_cannot_be_handed_over_in_an_invitation():
    db = _db(_membership(ROLE_OWNER))
    with pytest.raises(HTTPException) as refused:
        InstitutionInvitationService(db).invite(
            uuid4(), _user(), "a@example.invalid", role=ROLE_OWNER)
    assert refused.value.status_code == 422


# -- inviting is incurious --------------------------------------------------


def test_inviting_never_looks_the_address_up():
    """The answer must not depend on who holds the address.

    Two queries are allowed: the inviter's membership, and any invitation
    already pending for this address. Neither asks the users table anything.
    """
    db = _db(_membership(ROLE_OWNER), None)
    InstitutionInvitationService(db).invite(uuid4(), _user(), "someone@example.invalid")
    assert db.scalar.call_count == 2


def test_inviting_the_same_address_twice_renews_one_invitation():
    existing = SimpleNamespace(id=uuid4(), status=INVITE_PENDING, role=ROLE_MEMBER,
                               expires_at=datetime.now(UTC) + timedelta(days=1),
                               invited_by_id=uuid4())
    inviter = _user()
    db = _db(_membership(ROLE_OWNER), existing)

    again = InstitutionInvitationService(db).invite(
        uuid4(), inviter, "a@example.invalid", role=ROLE_ADMINISTRATOR)

    assert again is existing
    assert again.role == ROLE_ADMINISTRATOR     # the renewal may change it
    assert again.invited_by_id == inviter.id
    assert db.added == []


# -- answering it -----------------------------------------------------------


def _pending(email="vikram@example.invalid", role=ROLE_MEMBER, days=10):
    return SimpleNamespace(
        id=uuid4(), institution_id=uuid4(), email=email, role=role,
        status=INVITE_PENDING, expires_at=datetime.now(UTC) + timedelta(days=days),
        responded_at=None, responded_by_id=None)


def test_accepting_creates_the_membership():
    """The only place in the product where a person joins an institution."""
    user = _user()
    invitation = _pending(user.email)
    db = _db(invitation, None)

    membership = InstitutionInvitationService(db).accept(invitation.id, user)

    assert membership.user_id == user.id
    assert membership.institution_id == invitation.institution_id
    assert membership.role == ROLE_MEMBER
    assert membership.status == MEMBERSHIP_ACTIVE
    assert invitation.status == INVITE_ACCEPTED
    assert invitation.responded_by_id == user.id


def test_accepting_when_already_a_member_answers_rather_than_refusing():
    """The outcome they asked for is already true, so say yes and move on.

    A *suspended* member is a different case since the 2026-12 audit: only an
    invitation sent after the suspension brings them back
    (tests/test_audit_2026_12.py).
    """
    user = _user()
    invitation = _pending(user.email)
    already = SimpleNamespace(id=uuid4(), institution_id=invitation.institution_id,
                              user_id=user.id, role=ROLE_MEMBER,
                              status=MEMBERSHIP_ACTIVE)
    db = _db(invitation, already)

    membership = InstitutionInvitationService(db).accept(invitation.id, user)

    assert membership is already
    assert membership.status == MEMBERSHIP_ACTIVE
    assert invitation.status == INVITE_ACCEPTED
    assert db.added == []


def test_an_invitation_for_someone_else_reads_as_missing():
    """404 rather than 403: "not yours" would confirm it exists."""
    db = _db(None)
    with pytest.raises(HTTPException) as refused:
        InstitutionInvitationService(db).accept(uuid4(), _user("other@example.invalid"))
    assert refused.value.status_code == 404


def test_an_expired_invitation_cannot_be_claimed():
    user = _user()
    invitation = _pending(user.email, days=-1)
    db = _db(invitation)
    with pytest.raises(HTTPException) as refused:
        InstitutionInvitationService(db).accept(invitation.id, user)
    assert refused.value.status_code == 404


def test_declining_is_recorded_rather_than_forgotten():
    user = _user()
    invitation = _pending(user.email)
    db = _db(invitation)

    answered = InstitutionInvitationService(db).decline(invitation.id, user)

    assert answered.status == INVITE_DECLINED
    assert answered.responded_by_id == user.id


def test_revoking_ends_an_unanswered_invitation():
    invitation = _pending()
    db = _db(_membership(ROLE_OWNER), invitation)

    ended = InstitutionInvitationService(db).revoke(
        invitation.institution_id, _user(), invitation.id)

    assert ended.status == INVITE_REVOKED
    assert ended.responded_at is not None
    # Nobody answered it, so nobody is recorded as having done so.
    assert ended.responded_by_id is None
