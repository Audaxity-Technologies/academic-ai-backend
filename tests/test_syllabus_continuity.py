"""Student work keeps its own topic UUIDs; links resolve them against a newer version."""
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

from app.services import syllabus_continuity_service as continuity
from app.services.syllabus_continuity_service import (
    CURRENT, MANUAL, RETIRED, SUPERSEDED, TopicContinuity, link_versions,
)


def topic(title, embedding=None, position=0):
    return SimpleNamespace(id=uuid4(), title=title, position=position, embedding=embedding)


def test_identical_titles_link_and_near_matches_use_embeddings():
    previous = [topic("Normalization"), topic("Locking", [0.1] * 384),
                topic("Sharding", [0.9] * 384), topic("No embedding")]
    current = [topic("Normalization"), topic("Two-phase locking"), topic("Partitioning")]
    db = Mock()
    db.scalars.side_effect = [previous, current]
    nearest = Mock()
    nearest.first.side_effect = [(current[1], 0.1), (current[2], 0.4)]
    db.execute.return_value = nearest
    assert link_versions(db, uuid4(), uuid4(), uuid4()) == 2
    statement = next(call.args[0] for call in db.execute.call_args_list
                     if str(call.args[0]).startswith("INSERT INTO syllabus_topic_links"))
    rows = statement.compile().params
    assert rows["method_m0"] == "title"
    assert rows["previous_topic_id_m0"] == previous[0].id
    assert rows["current_topic_id_m0"] == current[0].id
    assert rows["similarity_m0"] == 1.0
    # 1 - 0.1 clears the continuity threshold; 1 - 0.4 does not, so Sharding retires.
    assert rows["method_m1"] == "embedding"
    assert rows["previous_topic_id_m1"] == previous[1].id
    assert rows["current_topic_id_m1"] == current[1].id
    assert rows["similarity_m1"] == 0.9
    assert "ON CONFLICT ON CONSTRAINT uq_syllabus_topic_links_pair DO NOTHING" in str(statement)


def test_ambiguous_titles_fall_back_to_embeddings():
    previous = [topic("Keys", [0.1] * 384)]
    current = [topic("Keys"), topic("Keys")]
    db = Mock()
    db.scalars.side_effect = [previous, current]
    db.execute.return_value.first.return_value = (current[1], 0.05)
    assert link_versions(db, uuid4(), uuid4(), uuid4()) == 1
    rows = next(call.args[0] for call in db.execute.call_args_list
                if str(call.args[0]).startswith("INSERT")).compile().params
    assert rows["method_m0"] == "embedding"
    assert rows["current_topic_id_m0"] == current[1].id


def test_no_links_without_a_previous_version():
    db = Mock()
    document = uuid4()
    assert link_versions(db, uuid4(), None, document) == 0
    assert link_versions(db, uuid4(), document, document) == 0
    assert link_versions(db, uuid4(), uuid4(), None) == 0
    db.execute.assert_not_called()


def stub_continuity(monkeypatch, documents, links, target):
    monkeypatch.setattr(continuity, "topic_documents", lambda *_: documents)
    forward, backward = {}, {}
    for previous, current in links:
        forward.setdefault(previous, []).append(current)
        backward.setdefault(current, []).append(previous)
    monkeypatch.setattr(continuity, "forward_links", lambda *_: forward)
    monkeypatch.setattr(continuity, "backward_links", lambda *_: backward)
    return TopicContinuity(Mock(), uuid4(), target)


def test_resolution_walks_a_chain_of_versions(monkeypatch):
    v1, v2, v3 = uuid4(), uuid4(), uuid4()
    first, second, third = uuid4(), uuid4(), uuid4()
    dropped, manual = uuid4(), uuid4()
    resolver = stub_continuity(monkeypatch, {
        first: v1, second: v2, third: v3, dropped: v1, manual: None,
    }, [(first, second), (second, third)], v3)
    assert resolver.resolve(third) == (CURRENT, third)
    assert resolver.resolve(second) == (SUPERSEDED, third)
    assert resolver.resolve(first) == (SUPERSEDED, third)
    assert resolver.resolve(dropped) == (RETIRED, None)
    assert resolver.resolve(manual) == (MANUAL, None)
    assert resolver.resolve(None) == (MANUAL, None)
    assert resolver.resolve(uuid4()) == (RETIRED, None)
    assert resolver.ancestors(third) == [second, first]
    assert resolver.equivalents(third) == [third, second, first]
    assert resolver.equivalents(first) == [first]


def test_cycles_and_missing_versions_do_not_hang(monkeypatch):
    first, second = uuid4(), uuid4()
    v1, v2 = uuid4(), uuid4()
    resolver = stub_continuity(monkeypatch, {first: v1, second: v2},
                               [(first, second), (second, first)], uuid4())
    assert resolver.resolve(first) == (RETIRED, None)
    assert resolver.ancestors(first) == [second]
    legacy = stub_continuity(monkeypatch, {first: v1, second: None}, [], None)
    assert legacy.resolve(second) == (CURRENT, second)
    assert legacy.resolve(first) == (RETIRED, None)


def test_report_lists_only_work_outside_the_active_version(monkeypatch):
    old, current, retired = uuid4(), uuid4(), uuid4()
    titles = {old: "Normalisation", current: "Normalization", retired: "Punch cards"}
    monkeypatch.setattr(continuity, "student_topic_usage", lambda *_: {
        old: {"flashcards": 3, "practice_questions": 2, "paper_questions": 0, "plan_targets": 1},
        current: {"flashcards": 1, "practice_questions": 0, "paper_questions": 0, "plan_targets": 0},
        retired: {"flashcards": 0, "practice_questions": 1, "paper_questions": 0, "plan_targets": 0},
    })

    class Stub:
        def __init__(self, *_):
            pass

        def resolve(self, topic_id):
            return {old: (SUPERSEDED, current), current: (CURRENT, current),
                    retired: (RETIRED, None)}[topic_id]

    monkeypatch.setattr(continuity, "TopicContinuity", Stub)
    db = Mock()
    db.execute.return_value.all.return_value = list(titles.items())
    report = continuity.student_continuity_report(db, uuid4(), uuid4(), uuid4())
    assert (report["topics_with_work"], report["current"], report["superseded"],
            report["retired"]) == (3, 1, 1, 1)
    assert [item["title"] for item in report["items"]] == ["Normalisation", "Punch cards"]
    first = report["items"][0]
    assert (first["status"], first["current_topic_id"], first["current_title"]) == (
        SUPERSEDED, current, "Normalization")
    assert first["flashcards"] == 3 and first["plan_targets"] == 1
