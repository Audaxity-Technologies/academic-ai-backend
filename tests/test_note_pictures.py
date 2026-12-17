"""Pictures in notes: free, about the topic, and chosen by the teacher."""
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.api.v1 import note_pictures as api
from app.database.dependencies.auth import get_current_user
from app.database.dependencies.database import get_db
from app.schemas.note import NotePicture
from app.services import note_pictures
from app.services.note_service import NoteService

CONTENT = {"title": "Torque", "sections": [{
    "heading": "Torque as a turning effect",
    "explanation": "Torque is the rotational analogue of force: the product of the force and "
                   "the perpendicular distance from the axis of rotation.",
    "definitions": [{"term": "Torque", "definition": "The turning effect of a force about an axis."}],
}]}
INTRO = "In physics, torque is the rotational analogue of linear force, about an axis of rotation."


def _file(title, licence="CC BY-SA 4.0", description="Torque on a lever", mime="image/png", **extra):
    return {"title": title, "imageinfo": [{
        "url": "https://upload.wikimedia.org/x.png", "thumburl": "https://upload.wikimedia.org/t.png",
        "descriptionurl": "https://commons.wikimedia.org/wiki/x", "mime": mime,
        "width": 800, "height": 600, "thumbwidth": 800, "thumbheight": 600,
        "extmetadata": {"LicenseShortName": {"value": licence}, "Artist": {"value": "<b>A. Author</b>"},
                        "ImageDescription": {"value": description}}, **extra}]}


def _client(files, extract=INTRO, pageprops=None, seen=None):
    def answer(request):
        if seen is not None:
            seen.append(str(request.url))
        if request.url.host == "en.wikipedia.org":
            page = {"title": "Torque", "extract": extract,
                    "images": [{"title": f["title"]} for f in files]}
            if pageprops:
                page["pageprops"] = pageprops
            return httpx.Response(200, json={"query": {"pages": [page]}})
        return httpx.Response(200, json={"query": {"pages": files}})
    return httpx.Client(transport=httpx.MockTransport(answer))


def test_a_free_picture_from_the_terms_own_article_is_offered_with_its_credit():
    found = note_pictures.suggest(CONTENT, _client([_file("File:Torque animation.png")]))
    picture = found[0]["pictures"][0]
    assert found[0]["section"] == 0 and picture["article"] == "Torque"
    assert picture["author"] == "A. Author" and picture["licence"] == "CC BY-SA 4.0"


@pytest.mark.parametrize("file", [
    _file("File:Torque.png", licence="CC BY-NC 4.0"),          # not free to reuse
    _file("File:Torque.png", licence=""),                       # licence unknown
    {"title": "File:Torque.png", "missing": True},              # not on Commons
    _file("File:Commons-logo.png"),                             # site furniture
    _file("File:Archimedes.png", description="A bust in Rome"),  # does not show the term
    _file("File:Torque.pdf", mime="application/pdf"),
])
def test_a_picture_that_is_not_free_or_not_about_the_term_is_not_offered(file):
    assert note_pictures.suggest(CONTENT, _client([file])) == []


def test_another_meaning_of_the_word_is_refused():
    other = "Torque is a magazine about motorcycles published weekly in Johannesburg."
    files = [_file("File:Torque.png")]
    assert note_pictures.suggest(CONTENT, _client(files, extract=other)) == []
    assert note_pictures.suggest(CONTENT, _client(files, pageprops={"disambiguation": ""})) == []


def test_only_topic_words_leave_the_building():
    seen = []
    note_pictures.suggest(CONTENT, _client([_file("File:Torque.png")], seen=seen))
    assert seen and not any("perpendicular" in url or "analogue" in url for url in seen)


def test_notes_cannot_carry_pictures_from_elsewhere():
    picture = {"file": "File:x.png", "title": "x", "licence": "CC0",
               "source": "https://commons.wikimedia.org/wiki/x"}
    NotePicture(url="https://upload.wikimedia.org/x.png", **picture)
    with pytest.raises(ValidationError):
        NotePicture(url="https://example.com/x.png", **picture)


@pytest.fixture
def server(monkeypatch):
    note = SimpleNamespace(id=uuid4(), content=CONTENT, updated_at=None)
    monkeypatch.setattr(NoteService, "get_note", lambda self, _: note)
    db = Mock()
    app = FastAPI()
    app.include_router(api.router)
    app.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=uuid4())
    app.dependency_overrides[get_db] = lambda: db
    return TestClient(app), db, note, monkeypatch


def test_only_the_teacher_can_suggest_or_choose(server):
    client, db, note, monkeypatch = server

    def refuse(db, user, note, write=False):
        assert write
        raise HTTPException(403, "Only the course teacher can review notes")

    monkeypatch.setattr(api, "authorize_note", refuse)
    assert client.get(f"/notes/{note.id}/pictures/suggestions").status_code == 403
    assert client.put(f"/notes/{note.id}/pictures", json={"pictures": []}).status_code == 403
    db.commit.assert_not_called()


def test_choosing_saves_commons_own_credit_and_does_not_mark_the_notes_as_edited(server):
    client, db, note, monkeypatch = server
    monkeypatch.setattr(api, "authorize_note", lambda db, user, note, write: note)
    real = note_pictures.confirmed
    monkeypatch.setattr(note_pictures, "confirmed",
                        lambda files: real(files, _client([_file("File:Torque.png")])))
    body = {"pictures": [{"section": 0, "file": "File:Torque.png", "article": "Torque"}]}
    response = client.put(f"/notes/{note.id}/pictures", json=body)
    assert response.status_code == 200
    statement = db.execute.call_args.args[0]
    saved = statement.compile().params["content"]
    assert saved["sections"][0]["pictures"][0]["author"] == "A. Author"
    assert "updated_at=notes.updated_at" in str(statement).replace(" ", "")
    assert "pictures" not in CONTENT["sections"][0]

    body["pictures"][0]["section"] = 9
    assert client.put(f"/notes/{note.id}/pictures", json=body).status_code == 422
    body["pictures"][0] = {"section": 0, "file": "File:Other.png"}
    assert client.put(f"/notes/{note.id}/pictures", json=body).status_code == 422
