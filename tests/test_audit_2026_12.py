"""Fixes from the 2026-12 audit, each held to what it was for."""
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import pytest
from fastapi import HTTPException
from starlette.requests import Request

from app.core import client_address as client_address_module
from app.rag import reranker


def _request(forwarded: str | None, peer: str = "10.0.0.1") -> Request:
    headers = [(b"x-forwarded-for", forwarded.encode())] if forwarded else []
    return Request({"type": "http", "headers": headers, "client": (peer, 1234)})


def test_without_a_trusted_proxy_the_socket_address_is_used(monkeypatch):
    monkeypatch.setattr(client_address_module.settings, "TRUSTED_PROXY_HOPS", 0)
    assert client_address_module.client_address(_request("1.1.1.1")) == "10.0.0.1"


def test_behind_one_proxy_the_entry_it_appended_is_used_not_the_callers(monkeypatch):
    monkeypatch.setattr(client_address_module.settings, "TRUSTED_PROXY_HOPS", 1)
    # The caller wrote "6.6.6.6"; Render appended the address it saw.
    assert client_address_module.client_address(
        _request("6.6.6.6, 203.0.113.9")) == "203.0.113.9"


def test_a_made_up_header_cannot_change_the_address_per_attempt(monkeypatch):
    monkeypatch.setattr(client_address_module.settings, "TRUSTED_PROXY_HOPS", 1)
    seen = {client_address_module.client_address(_request(f"{n}.{n}.{n}.{n}, 203.0.113.9"))
            for n in range(1, 20)}
    assert seen == {"203.0.113.9"}


def test_a_missing_header_falls_back_to_the_socket(monkeypatch):
    monkeypatch.setattr(client_address_module.settings, "TRUSTED_PROXY_HOPS", 1)
    assert client_address_module.client_address(_request(None)) == "10.0.0.1"


def test_reranker_is_off_when_the_library_is_not_installed(monkeypatch):
    monkeypatch.setattr(reranker, "ENABLE_RERANKER", True)
    monkeypatch.setattr(reranker, "_installed", lambda: False)
    assert reranker.reranker_enabled() is False
    monkeypatch.setattr(reranker, "_installed", lambda: True)
    assert reranker.reranker_enabled() is True


def test_an_independent_course_cannot_be_adopted_by_an_institution_its_teacher_never_joined():
    from app.services import institution_academic_service as service

    course = SimpleNamespace(id=uuid4(), institution_id=None, teacher_id=uuid4())
    db = Mock()
    db.get.return_value = course
    db.scalar.return_value = None  # no membership for the teacher
    context = SimpleNamespace(institution_id=uuid4())
    with pytest.raises(HTTPException) as refused:
        service.attach_course(db, context, course.id, None)
    assert refused.value.status_code == 404
    assert course.institution_id is None


def test_sign_in_finds_an_account_whatever_the_letter_case():
    from sqlalchemy.dialects import postgresql

    from app.repositories.user_repository import UserRepository

    db = Mock()
    UserRepository(db).get_by_email("  Teacher@Example.ORG ")
    statement = db.scalar.call_args.args[0] if db.scalar.called else db.execute.call_args.args[0]
    sql = str(statement.compile(dialect=postgresql.dialect(),
                                compile_kwargs={"literal_binds": True}))
    assert "lower(users.email) = 'teacher@example.org'" in sql


def test_the_users_model_declares_the_case_insensitive_unique_index():
    from app.models.user import User

    index = next(i for i in User.__table__.indexes if i.name == "uq_users_email_lower")
    assert index.unique


def test_an_old_invitation_does_not_bring_back_a_suspended_member():
    from datetime import UTC, datetime, timedelta

    from app.models.institution import MEMBERSHIP_SUSPENDED
    from app.services.institution_invitation_service import InstitutionInvitationService

    now = datetime.now(UTC)
    invitation = SimpleNamespace(institution_id=uuid4(), created_at=now - timedelta(days=2),
                                 status="pending")
    member = SimpleNamespace(status=MEMBERSHIP_SUSPENDED, updated_at=now - timedelta(days=1))
    db = Mock()
    db.scalar.return_value = member
    service = InstitutionInvitationService(db)
    service._claimable = lambda *_: invitation
    with pytest.raises(HTTPException) as refused:
        service.accept(uuid4(), SimpleNamespace(id=uuid4()))
    assert refused.value.status_code == 403
    assert member.status == MEMBERSHIP_SUSPENDED
    db.commit.assert_not_called()


def test_an_invitation_sent_after_the_suspension_lets_them_back():
    from datetime import UTC, datetime, timedelta

    from app.models.institution import MEMBERSHIP_ACTIVE, MEMBERSHIP_SUSPENDED
    from app.services.institution_invitation_service import InstitutionInvitationService

    now = datetime.now(UTC)
    invitation = SimpleNamespace(institution_id=uuid4(), created_at=now, status="pending")
    member = SimpleNamespace(status=MEMBERSHIP_SUSPENDED, updated_at=now - timedelta(days=1))
    db = Mock()
    db.scalar.return_value = member
    service = InstitutionInvitationService(db)
    service._claimable = lambda *_: invitation
    service.accept(uuid4(), SimpleNamespace(id=uuid4()))
    assert member.status == MEMBERSHIP_ACTIVE


def test_teacher_ai_routes_spend_the_ai_allowance():
    from app.api.v1.lectures.router import router
    from app.core.ai_allowance import spend_ai_allowance

    wanted = {"/lectures/upload", "/lectures/transcript", "/lectures/{lecture_id}/retry",
              "/lectures/{lecture_id}/notes/regenerate"}
    found = set()
    for route in router.routes:
        if getattr(route, "path", None) in wanted and "POST" in getattr(route, "methods", ()):
            deps = [d.call for d in route.dependant.dependencies]
            assert spend_ai_allowance in deps, route.path
            found.add(route.path)
    assert found == wanted


def test_the_hosted_llm_chain_leaves_out_the_local_model(monkeypatch):
    from app.ai.llm import llm_client as module

    monkeypatch.setenv("LLM_LOCAL_FALLBACK", "0")
    client = module.LLMClient.__new__(module.LLMClient)
    client.primary_provider, client.fallback_providers = "gemini", ["groq", "ollama"]
    seen = {}

    def once(chain, failures, *args):
        seen["chain"], seen["timeout"] = chain, args[4]
        return {"ok": True}

    client._generate_once = once
    client.generate_content("hi")
    assert seen["chain"] == ["gemini", "groq"]
    assert seen["timeout"] == 180.0
