import pytest
from pydantic import ValidationError

from driftline.agents.runner import psycopg_url
from driftline.core.settings import Settings, asyncpg_url, get_settings


def test_defaults_are_safe_for_local_development() -> None:
    settings = Settings(_env_file=None)

    assert settings.env == "local"
    assert settings.log_level == "INFO"
    assert settings.gemini_api_key is None


def test_values_come_from_prefixed_environment_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DRIFTLINE_ENV", "production")
    monkeypatch.setenv("DRIFTLINE_LOG_LEVEL", "WARNING")
    monkeypatch.setenv("DRIFTLINE_SESSION_SECRET", "a-long-random-secret")

    settings = Settings(_env_file=None)

    assert settings.env == "production"
    assert settings.log_level == "WARNING"


def test_a_malformed_value_stops_start_up(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DRIFTLINE_ENV", "staging-ish")

    with pytest.raises(ValidationError, match="env"):
        Settings(_env_file=None)


def test_the_model_key_never_appears_in_the_settings_repr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DRIFTLINE_GEMINI_API_KEY", "not-a-real-key-123")

    settings = Settings(_env_file=None)

    assert "not-a-real-key-123" not in repr(settings)
    assert settings.gemini_api_key is not None
    assert settings.gemini_api_key.get_secret_value() == "not-a-real-key-123"


def test_settings_cannot_be_changed_after_start_up() -> None:
    settings = Settings(_env_file=None)

    with pytest.raises(ValidationError, match="frozen"):
        settings.env = "production"  # type: ignore[misc]


def test_get_settings_reads_the_environment_once(monkeypatch: pytest.MonkeyPatch) -> None:
    get_settings.cache_clear()
    monkeypatch.setenv("DRIFTLINE_LOG_LEVEL", "ERROR")
    try:
        first = get_settings()
        monkeypatch.setenv("DRIFTLINE_LOG_LEVEL", "DEBUG")

        assert get_settings() is first
        assert first.log_level == "ERROR"
    finally:
        get_settings.cache_clear()


@pytest.mark.parametrize(
    ("printed", "expected"),
    [
        (
            "postgresql://u:p@ep-x.neon.tech/db?sslmode=require&channel_binding=require",
            "postgresql+asyncpg://u:p@ep-x.neon.tech/db?ssl=require",
        ),
        ("postgres://u@h:5432/db", "postgresql+asyncpg://u@h:5432/db"),
        ("postgresql+asyncpg://u@h:54331/db", "postgresql+asyncpg://u@h:54331/db"),
    ],
)
def test_a_providers_database_url_is_accepted_as_printed(printed: str, expected: str) -> None:
    assert asyncpg_url(printed) == expected


def test_the_checkpointer_reaches_the_same_database_with_the_same_tls_requirement(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("DRIFTLINE_DATABASE_URL", "postgresql://u:p@h/db?sslmode=require")
    url = Settings(_env_file=None).database_url

    assert url is not None
    assert url.get_secret_value() == "postgresql+asyncpg://u:p@h/db?ssl=require"
    assert psycopg_url(url.get_secret_value()) == "postgresql://u:p@h/db?sslmode=require"
