"""Two requests on a first visit must not fail over who creates the profile."""
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

from sqlalchemy.exc import IntegrityError

from app.services.student_profile_service import get_profile


def test_the_request_that_loses_the_race_returns_the_winners_profile():
    winner = object()
    db = Mock()
    db.get.side_effect = [None, winner]
    db.commit.side_effect = IntegrityError("insert", {}, Exception("duplicate key"))
    assert get_profile(db, SimpleNamespace(id=uuid4())) is winner
    db.rollback.assert_called_once()
