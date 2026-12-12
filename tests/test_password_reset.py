"""Password recovery: reset links by email, and from an institution administrator."""
import re
import socket
import socketserver
import threading
import uuid
from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.v1.auth import router as auth_router
from app.api.v1.institutions.router import router as institutions_router
from app.core.config import settings
from app.core.constants import UserRole
from app.core.login_throttle import login_throttle
from app.core.security import create_access_token, hash_password, verify_password
from app.database.base import Base
from app.database.dependencies.database import get_db
from app.models.institution import (
    MEMBERSHIP_ACTIVE, ROLE_ADMINISTRATOR, ROLE_MEMBER, ROLE_OWNER, Institution,
    InstitutionMembership, InstitutionSettings,
)
from app.models.user import User
from app.services import password_reset

OLD = "old-password-1"
NEW = "brand-new-password-2"


# ------------------------------------------------------------ a mail sink

class _Sink(socketserver.StreamRequestHandler):
    """Just enough SMTP to accept a message; keeps what it received."""

    def handle(self):
        say = lambda line: self.wfile.write(line.encode() + b"\r\n")
        say("220 sink")
        data, body = False, []
        while line := self.rfile.readline():
            text = line.decode().rstrip("\r\n")
            if data:
                if text == ".":
                    data = False
                    self.server.messages.append("\n".join(body))
                    body = []
                    say("250 queued")
                else:
                    body.append(text)
                continue
            verb = text.split(" ")[0].upper()
            if verb in ("EHLO", "HELO"):
                say("250 sink")
            elif verb == "DATA":
                data = True
                say("354 go on")
            elif verb == "QUIT":
                say("221 bye")
                return
            else:
                say("250 ok")


@pytest.fixture
def mailbox(monkeypatch):
    server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _Sink)
    server.daemon_threads = True
    server.messages = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(settings, "SMTP_HOST", "127.0.0.1")
    monkeypatch.setattr(settings, "SMTP_PORT", server.server_address[1])
    monkeypatch.setattr(settings, "SMTP_SECURITY", "none")
    monkeypatch.setattr(settings, "SMTP_FROM", "Audaxity <no-reply@example.test>")
    yield server.messages
    server.shutdown()
    server.server_close()


# ------------------------------------------------------------ app and data

@pytest.fixture
def db_factory():
    engine = create_engine("sqlite:///:memory:",
                           connect_args={"check_same_thread": False},
                           poolclass=StaticPool)
    tables = [User.__table__, Institution.__table__, InstitutionSettings.__table__,
              InstitutionMembership.__table__]
    Base.metadata.create_all(engine, tables=tables)
    yield sessionmaker(autocommit=False, autoflush=False, bind=engine)
    Base.metadata.drop_all(engine, tables=tables)


@pytest.fixture
def client(db_factory, monkeypatch):
    app = FastAPI()
    app.include_router(auth_router.router)
    app.include_router(institutions_router)

    def db():
        session = db_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_db] = db
    monkeypatch.setattr(auth_router, "SessionLocal", db_factory)
    password_reset.email_window.clear()
    password_reset.address_window.clear()
    login_throttle.clear()
    return TestClient(app)


def _user(db_factory, email, role=UserRole.STUDENT, active=True):
    with db_factory() as db:
        user = User(email=email, password_hash=hash_password(OLD), full_name=email.split("@")[0],
                    role=role, is_active=active)
        db.add(user)
        db.commit()
        return user.id


def _institution(db_factory, owner_id, members=(), admins=()):
    with db_factory() as db:
        place = Institution(name="School", slug=f"s-{uuid.uuid4().hex[:8]}",
                            institution_type="school")
        db.add(place)
        db.flush()
        db.add(InstitutionSettings(institution_id=place.id))
        for user_id, role in ([(owner_id, ROLE_OWNER)] + [(m, ROLE_MEMBER) for m in members]
                              + [(a, ROLE_ADMINISTRATOR) for a in admins]):
            db.add(InstitutionMembership(institution_id=place.id, user_id=user_id,
                                         role=role, status=MEMBERSHIP_ACTIVE))
        db.commit()
        return place.id


def _bearer(db_factory, user_id):
    with db_factory() as db:
        user = db.get(User, user_id)
        return {"Authorization": "Bearer " + create_access_token(str(user.id), user.password_hash)}


def _token_from(link):
    assert "#token=" in link, link
    return link.split("#token=", 1)[1]


def _password_ok(db_factory, user_id, password):
    with db_factory() as db:
        return verify_password(password, db.get(User, user_id).password_hash)


# ------------------------------------------------------------ by email

def test_a_reset_link_is_emailed_and_sets_a_new_password(client, db_factory, mailbox):
    person = _user(db_factory, "ana@example.com")
    old_session = _bearer(db_factory, person)

    answer = client.post("/auth/password-reset", json={"email": "ana@example.com"})
    assert answer.status_code == 202
    assert len(mailbox) == 1
    # The body is quoted-printable when long; undo soft line breaks.
    body = mailbox[0].replace("=\n", "").replace("=3D", "=")
    link = re.search(r"http\S+#token=\S+", body).group(0)
    assert link.startswith(settings.PUBLIC_APP_URL + "/reset-password#token=")

    token = _token_from(link)
    assert client.post("/auth/password-reset/check",
                       json={"token": token}).json() == {"email": "ana@example.com"}
    signed_in = client.post("/auth/password-reset/confirm",
                            json={"token": token, "new_password": NEW})
    assert signed_in.status_code == 200 and signed_in.json()["access_token"]
    assert _password_ok(db_factory, person, NEW)

    # The link works once, and sessions under the old password end.
    again = client.post("/auth/password-reset/confirm",
                        json={"token": token, "new_password": "another-password-3"})
    assert again.status_code == 400
    assert client.post("/auth/refresh", headers=old_session).status_code == 401


def test_the_answer_is_the_same_for_an_unknown_email_and_nothing_is_sent(client, mailbox):
    answer = client.post("/auth/password-reset", json={"email": "nobody@example.com"})
    assert answer.status_code == 202
    assert answer.json()["detail"].startswith("If an account uses that email")
    assert mailbox == []


def test_an_inactive_account_gets_no_email(client, db_factory, mailbox):
    _user(db_factory, "gone@example.com", active=False)
    assert client.post("/auth/password-reset",
                       json={"email": "gone@example.com"}).status_code == 202
    assert mailbox == []


def test_repeated_requests_for_one_email_are_dropped_quietly(client, db_factory, mailbox):
    _user(db_factory, "ana@example.com")
    for _ in range(password_reset.REQUESTS_PER_EMAIL + 2):
        assert client.post("/auth/password-reset",
                           json={"email": "ana@example.com"}).status_code == 202
    assert len(mailbox) == password_reset.REQUESTS_PER_EMAIL


def test_without_email_set_up_people_are_sent_to_their_administrator(client, db_factory,
                                                                     monkeypatch):
    monkeypatch.setattr(settings, "SMTP_HOST", "")
    _user(db_factory, "ana@example.com")
    answer = client.post("/auth/password-reset", json={"email": "ana@example.com"})
    assert answer.status_code == 503
    assert "administrator" in answer.json()["detail"]
    # The same for an address with no account: nothing is revealed.
    assert client.post("/auth/password-reset",
                       json={"email": "nobody@example.com"}).status_code == 503


def test_a_failing_mail_server_is_logged_not_raised(client, db_factory, monkeypatch, caplog):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        closed_port = probe.getsockname()[1]
    monkeypatch.setattr(settings, "SMTP_HOST", "127.0.0.1")
    monkeypatch.setattr(settings, "SMTP_PORT", closed_port)
    monkeypatch.setattr(settings, "SMTP_SECURITY", "none")
    monkeypatch.setattr(settings, "SMTP_FROM", "no-reply@example.test")
    _user(db_factory, "ana@example.com")
    assert client.post("/auth/password-reset",
                       json={"email": "ana@example.com"}).status_code == 202
    assert "Could not send the password reset email" in caplog.text
    assert "token=" not in caplog.text


# ------------------------------------------------------------ the token itself

def test_an_expired_or_tampered_link_is_refused(client, db_factory):
    person = _user(db_factory, "ana@example.com")
    with db_factory() as db:
        user = db.get(User, person)
        expired, _ = password_reset.issue_token(user, timedelta(seconds=-1))
        good, _ = password_reset.issue_token(user, timedelta(minutes=5))
    for token in (expired, good[:-3] + "abc", "not-a-token"):
        answer = client.post("/auth/password-reset/confirm",
                             json={"token": token, "new_password": NEW})
        assert answer.status_code == 400
    assert _password_ok(db_factory, person, OLD)


def test_a_sign_in_token_is_not_a_reset_link_and_a_reset_link_is_not_a_sign_in(
        client, db_factory):
    person = _user(db_factory, "ana@example.com")
    session = _bearer(db_factory, person)["Authorization"].split(" ", 1)[1]
    assert client.post("/auth/password-reset/confirm",
                       json={"token": session, "new_password": NEW}).status_code == 400
    with db_factory() as db:
        reset, _ = password_reset.issue_token(db.get(User, person), timedelta(minutes=5))
    assert client.post("/auth/refresh",
                       headers={"Authorization": f"Bearer {reset}"}).status_code == 401


def test_the_new_password_must_meet_the_length_rule(client, db_factory):
    person = _user(db_factory, "ana@example.com")
    with db_factory() as db:
        token, _ = password_reset.issue_token(db.get(User, person), timedelta(minutes=5))
    assert client.post("/auth/password-reset/confirm",
                       json={"token": token, "new_password": "short"}).status_code == 422


# ------------------------------------------------------------ by administrator

def test_an_owner_issues_a_link_for_a_member(client, db_factory):
    owner = _user(db_factory, "owner@example.com", UserRole.TEACHER)
    member = _user(db_factory, "kid@example.com")
    place = _institution(db_factory, owner, members=[member])

    answer = client.post(f"/institutions/{place}/password-reset-links",
                         json={"email": "kid@example.com"},
                         headers=_bearer(db_factory, owner))
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["email"] == "kid@example.com" and body["full_name"] == "kid"
    confirmed = client.post("/auth/password-reset/confirm",
                            json={"token": _token_from(body["link"]), "new_password": NEW})
    assert confirmed.status_code == 200
    assert _password_ok(db_factory, member, NEW)


def test_an_administrator_may_issue_links_but_a_member_may_not(client, db_factory):
    owner = _user(db_factory, "owner@example.com", UserRole.TEACHER)
    admin = _user(db_factory, "admin@example.com", UserRole.TEACHER)
    member = _user(db_factory, "kid@example.com")
    other = _user(db_factory, "other@example.com")
    place = _institution(db_factory, owner, members=[member, other], admins=[admin])

    url = f"/institutions/{place}/password-reset-links"
    assert client.post(url, json={"email": "kid@example.com"},
                       headers=_bearer(db_factory, admin)).status_code == 200
    assert client.post(url, json={"email": "kid@example.com"},
                       headers=_bearer(db_factory, other)).status_code == 403


def test_no_link_for_someone_outside_the_institution(client, db_factory):
    owner = _user(db_factory, "owner@example.com", UserRole.TEACHER)
    _user(db_factory, "stranger@example.com")
    place = _institution(db_factory, owner)
    answer = client.post(f"/institutions/{place}/password-reset-links",
                         json={"email": "stranger@example.com"},
                         headers=_bearer(db_factory, owner))
    assert answer.status_code == 404


def test_no_link_for_anyone_who_runs_an_institution(client, db_factory):
    """Else an administrator here could take over the owner of another institution."""
    owner = _user(db_factory, "owner@example.com", UserRole.TEACHER)
    admin = _user(db_factory, "admin@example.com", UserRole.TEACHER)
    elsewhere_owner = _user(db_factory, "boss@example.com", UserRole.TEACHER)
    place = _institution(db_factory, owner, members=[elsewhere_owner], admins=[admin])
    _institution(db_factory, elsewhere_owner)

    url = f"/institutions/{place}/password-reset-links"
    for email in ("owner@example.com", "boss@example.com"):
        assert client.post(url, json={"email": email},
                           headers=_bearer(db_factory, admin)).status_code == 403
    # Nor for oneself: that is the profile page's job.
    assert client.post(url, json={"email": "admin@example.com"},
                       headers=_bearer(db_factory, admin)).status_code == 400
