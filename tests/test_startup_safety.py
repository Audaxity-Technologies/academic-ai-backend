import pytest

from app.core.config import Settings, unsafe_settings


def _settings(**values):
    return Settings(_env_file=None, **values)


GOOD = "x" * 48


def test_a_placeholder_or_short_secret_is_unsafe():
    assert unsafe_settings(_settings(JWT_SECRET_KEY="change_me"))
    assert unsafe_settings(_settings(JWT_SECRET_KEY="short-but-not-placeholder"))
    assert unsafe_settings(_settings(JWT_SECRET_KEY=GOOD)) == []


def test_a_wildcard_origin_is_unsafe():
    problems = unsafe_settings(_settings(JWT_SECRET_KEY=GOOD, CORS_ORIGINS=["*"]))
    assert any("CORS_ORIGINS" in problem for problem in problems)


def test_origins_are_read_from_a_comma_list_or_json(monkeypatch):
    monkeypatch.setenv("CORS_ORIGINS", "https://app.example.org/, https://admin.example.org")
    assert _settings().CORS_ORIGINS == ["https://app.example.org", "https://admin.example.org"]
    monkeypatch.setenv("CORS_ORIGINS", '["https://app.example.org"]')
    assert _settings().CORS_ORIGINS == ["https://app.example.org"]


def test_the_default_origins_do_not_include_a_wildcard(monkeypatch):
    monkeypatch.delenv("CORS_ORIGINS", raising=False)
    assert "*" not in _settings().CORS_ORIGINS


def test_the_server_refuses_to_start_with_an_unsafe_secret(monkeypatch):
    from app import main
    from app.core import config

    monkeypatch.setattr(config, "settings", _settings(JWT_SECRET_KEY="change_me"))
    with pytest.raises(RuntimeError, match="JWT_SECRET_KEY"):
        main.refuse_unsafe_start()
    monkeypatch.setattr(config, "settings", _settings(JWT_SECRET_KEY=GOOD))
    main.refuse_unsafe_start()
