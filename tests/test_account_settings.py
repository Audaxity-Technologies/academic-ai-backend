"""A person can change their own name and password, and only with the current one."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.api.v1.users import router as users
from app.core.security import hash_password, verify_password
from app.schemas.user import PasswordChange, ProfileUpdate, UserCreate


def _person(password="correct horse battery"):
    return SimpleNamespace(full_name="Old Name", password_hash=hash_password(password))


def test_a_name_is_tidied_and_saved():
    person, db = _person(), Mock()
    users.update_current_user(ProfileUpdate(full_name="  Ada   Lovelace "), db, person)
    assert person.full_name == "Ada Lovelace"
    db.commit.assert_called_once()


def test_a_blank_name_is_refused():
    person, db = _person(), Mock()
    with pytest.raises(HTTPException) as refused:
        users.update_current_user(ProfileUpdate(full_name="   "), db, person)
    assert refused.value.status_code == 422
    assert person.full_name == "Old Name"
    db.commit.assert_not_called()


def test_the_password_changes_only_with_the_current_one():
    person, db = _person(), Mock()
    users.change_password(PasswordChange(current_password="correct horse battery",
                                         new_password="a brand new secret"), db, person)
    assert verify_password("a brand new secret", person.password_hash)
    db.commit.assert_called_once()


def test_a_wrong_current_password_is_not_a_sign_out():
    # 401 would make the interface treat the person as signed out.
    person, db = _person(), Mock()
    before = person.password_hash
    with pytest.raises(HTTPException) as refused:
        users.change_password(PasswordChange(current_password="guess",
                                             new_password="a brand new secret"), db, person)
    assert refused.value.status_code == 400
    assert person.password_hash == before
    db.commit.assert_not_called()


def test_the_same_password_again_is_refused():
    person, db = _person(), Mock()
    with pytest.raises(HTTPException) as refused:
        users.change_password(PasswordChange(current_password="correct horse battery",
                                             new_password="correct horse battery"), db, person)
    assert refused.value.status_code == 422
    db.commit.assert_not_called()


@pytest.mark.parametrize("password", ["short", "x" * 129])
def test_passwords_outside_the_length_rule_are_refused_everywhere(password):
    with pytest.raises(ValidationError):
        PasswordChange(current_password="anything", new_password=password)
    # Registration used to accept any password when called directly.
    with pytest.raises(ValidationError):
        UserCreate(email="someone@example.com", full_name="Someone", password=password)
