"""The presentation copy must never reach the real database, or serve its files."""
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.engine import make_url

from scripts import prototype, seed_presentation


def test_it_uses_a_second_database_beside_the_real_one():
    target = prototype.demo_url("postgresql://u:p@localhost:5432/academic_ai")
    assert target.database == "academic_ai_demo"
    assert prototype.demo_url(target) == target
    with pytest.raises(SystemExit):
        prototype.demo_url("sqlite:///./test.db")


def test_reset_refuses_a_database_that_is_not_a_demo(monkeypatch):
    monkeypatch.setattr(prototype, "server", lambda _: pytest.fail("connected"))
    with pytest.raises(SystemExit, match="not a demo database"):
        prototype.drop(make_url("postgresql://u:p@localhost/academic_ai"))


def test_the_presentation_seed_refuses_a_real_database():
    bind = SimpleNamespace(url=SimpleNamespace(database="academic_ai"))
    with pytest.raises(SystemExit, match="Nothing was changed"):
        seed_presentation.seed(SimpleNamespace(get_bind=lambda: bind))


def test_every_repeated_paper_question_is_on_the_syllabus():
    from scripts.demo_daa_content import SYLLABUS

    topics = {name for _, rows in SYLLABUS for name, _, _ in rows}
    for questions in seed_presentation.PAPERS.values():
        assert {topic for _, _, topic in questions} <= topics


def test_pages_and_files_are_served_but_nothing_outside_the_site(tmp_path, monkeypatch):
    from app.main import app

    before = list(app.router.routes)
    try:
        from scripts import prototype_app

        site = tmp_path / "client"
        site.mkdir()
        (site / "index.html").write_text("the site")
        (site / "logo.svg").write_text("<svg/>")
        (tmp_path / "secret.txt").write_text("secret")
        monkeypatch.setattr(prototype_app, "SITE", site)
        client = TestClient(app)
        assert client.get("/").text == "the site"
        assert client.get("/workspace/courses/1").text == "the site"
        assert client.get("/logo.svg").text == "<svg/>"
        assert client.get("/%2e%2e/secret.txt").text == "the site"
        assert client.get("/api/v1/nothing-here").status_code == 404
    finally:
        app.router.routes[:] = before
