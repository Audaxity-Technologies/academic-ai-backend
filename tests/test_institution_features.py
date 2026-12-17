"""Institution feature switches: what they mean, and that they are enforced.

The flags existed for a long time and gated nothing. These tests are mostly about
the second half: that turning a switch off actually refuses the feature, and keeps
refusing it as endpoints are added.
"""
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from app.core import features
from app.core.features import (
    FEATURE_KEYS, UnknownFeature, normalise, require_feature, validated,
)
from app.database.dependencies.auth import get_current_user
from app.main import app


# ------------------------------------------------------------------ the rules

def test_missing_means_on():
    # Flags were never enforced, so everyone has been running with everything on.
    # Reading absent as off would switch features off under people who never chose it.
    assert normalise(None) == {key: True for key in FEATURE_KEYS}
    assert normalise({}) == {key: True for key in FEATURE_KEYS}


def test_legacy_names_keep_the_meaning_an_institution_chose():
    stored = {"allow_ai_tutor": False, "enable_pyq": False}
    result = normalise(stored)
    assert result["ai_tutor"] is False
    assert result["previous_papers"] is False
    assert result["flashcards"] is True


def test_the_current_name_wins_over_its_legacy_name():
    assert normalise({"allow_ai_tutor": False, "ai_tutor": True})["ai_tutor"] is True


def test_updates_are_checked_and_stored_under_current_names():
    assert validated({"enable_pyq": False, "flashcards": True}) == {
        "previous_papers": False, "flashcards": True}
    with pytest.raises(UnknownFeature):
        validated({"recording_consent": False})
    with pytest.raises(UnknownFeature):
        validated({"flashcards": "off"})


def test_things_that_must_not_be_switchable_are_not():
    # Consent is an obligation, and these are the product itself.
    for key in ("recording_consent", "consent", "notes", "lectures", "courses",
                "syllabus", "institution_oversight"):
        assert key not in FEATURE_KEYS


def test_a_typo_in_a_gate_fails_at_import_not_silently():
    with pytest.raises(UnknownFeature):
        require_feature("flashcard")


def test_off_in_any_institution_means_off(monkeypatch):
    rows = [{"flashcards": True, "mastery": False}, {"flashcards": False}]

    class DB:
        def scalars(self, _):
            return SimpleNamespace(all=lambda: rows)

    result = features.features_for_user(DB(), SimpleNamespace(id=uuid4()))
    assert result["flashcards"] is False   # one said off
    assert result["mastery"] is False
    assert result["catch_up"] is True      # nobody said anything


def test_no_institution_means_everything_on():
    class DB:
        def scalars(self, _):
            return SimpleNamespace(all=lambda: [])

    assert all(features.features_for_user(DB(), SimpleNamespace(id=uuid4())).values())


# ---------------------------------------------------------------- enforcement

@pytest.fixture
def client_with(monkeypatch):
    """A client whose user has exactly the given features off."""
    def make(*off):
        enabled = {key: key not in off for key in FEATURE_KEYS}
        monkeypatch.setattr(features, "features_for_user", lambda db, user: enabled)
        person = SimpleNamespace(id=uuid4(), role="student", is_active=True)
        app.dependency_overrides[get_current_user] = lambda: person
        return TestClient(app)
    yield make
    app.dependency_overrides.pop(get_current_user, None)


@pytest.mark.parametrize("path, feature", [
    ("/api/v1/flashcards/decks", "flashcards"),
    ("/api/v1/practice-exams", "practice_exams"),
    ("/api/v1/question-papers", "previous_papers"),
    ("/api/v1/study-planner/goals", "study_planner"),
    ("/api/v1/tutor/voices", "ai_tutor"),
    ("/api/v1/conversations", "ai_tutor"),
    ("/api/v1/notes/lecture-voices", "lecture_voice"),
    (f"/api/v1/courses/{uuid4()}/mastery", "mastery"),
    (f"/api/v1/teaching/classes/{uuid4()}/materials", "class_materials"),
])
def test_a_switched_off_feature_is_refused_with_a_reason(client_with, path, feature):
    response = client_with(feature).get(path)
    assert response.status_code == 403, response.text
    assert "turned off" in response.json()["detail"]


def test_a_switched_on_feature_is_not_refused_by_the_gate(client_with):
    # Whatever the endpoint then answers, it is not the gate's 403.
    response = client_with().get("/api/v1/flashcards/decks")
    assert "turned off" not in response.text


def test_switching_one_feature_off_leaves_the_others_alone(client_with):
    response = client_with("flashcards").get("/api/v1/tutor/voices")
    assert "turned off" not in response.text


def _gated_features(route):
    found = set()
    for dependency in route.dependant.dependencies:
        call = dependency.call
        key = getattr(call, "__feature__", None)
        if key:
            found.add(key)
    return found


GATED_PREFIXES = {
    "/api/v1/flashcards": "flashcards",
    "/api/v1/practice-exams": "practice_exams",
    "/api/v1/question-papers": "previous_papers",
    "/api/v1/study-planner": "study_planner",
    "/api/v1/conversations": "ai_tutor",
}


def test_every_endpoint_under_a_gated_prefix_is_gated():
    # The point of gating at the mount: an endpoint added later is covered. This
    # fails if someone moves a router off the gated mount or adds a second router
    # under the same prefix without the gate.
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        for prefix, key in GATED_PREFIXES.items():
            if route.path.startswith(prefix):
                assert key in _gated_features(route), f"{route.path} is not gated by {key}"


def test_the_catalogue_endpoint_lists_every_switch(client_with):
    body = client_with("mastery").get("/api/v1/features").json()
    assert {entry["key"] for entry in body["catalogue"]} == FEATURE_KEYS
    assert body["enabled"]["mastery"] is False
    assert all("legacy_keys" not in entry for entry in body["catalogue"])
