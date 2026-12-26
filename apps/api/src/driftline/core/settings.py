"""Application settings.

This is the only module allowed to read the process environment. The rule is
enforced by ``scripts/check_architecture.py`` (``env-only-in-settings``).

Values are validated when the application starts. A missing or malformed value
stops start-up instead of surfacing later as a confusing runtime error.
"""

from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_SSLMODES = {"disable", "allow", "prefer", "require", "verify-ca", "verify-full"}


def asyncpg_url(url: str) -> str:
    """Accept a PostgreSQL URL as hosting providers print it and return one asyncpg takes.

    Providers such as Neon hand out ``postgres://`` or ``postgresql://`` URLs with
    libpq options like ``sslmode=require&channel_binding=require``. The async driver
    needs its own scheme, spells the TLS option ``ssl``, and does not know
    ``channel_binding``.
    """
    parts = urlsplit(url)
    scheme = "postgresql+asyncpg" if parts.scheme in {"postgres", "postgresql"} else parts.scheme
    query = []
    for name, value in parse_qsl(parts.query, keep_blank_values=True):
        if name == "channel_binding":
            continue
        if name == "sslmode" and value in _SSLMODES:
            name = "ssl"
        query.append((name, value))
    return urlunsplit(parts._replace(scheme=scheme, query=urlencode(query)))


Environment = Literal["local", "test", "preview", "production"]
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR"]


class Settings(BaseSettings):
    """Typed configuration, read from ``DRIFTLINE_*`` variables and a local ``.env``."""

    model_config = SettingsConfigDict(
        env_prefix="DRIFTLINE_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
    )

    env: Environment = "local"
    log_level: LogLevel = "INFO"

    # Model access. The key is optional so the service and tests run without one;
    # anything that calls a model fails with a clear error when it is missing.
    gemini_api_key: SecretStr | None = None

    # Browser origins allowed to call the API (the operations console in development).
    cors_origins: tuple[str, ...] = ("http://localhost:5173", "http://127.0.0.1:5173")

    # Released model artefacts and their manifest. Unset means ``ml/models`` in this
    # checkout; a container image sets it to where the artefacts were copied.
    models_dir: Path | None = None
    # The committed evaluation reports the Model page draws (``ml/reports``), read once.
    reports_dir: Path | None = None
    # The scenario suite's recorded replays (``apps/api/evals/agent/replays``), read once.
    replays_dir: Path | None = None

    # PostgreSQL. Unset, the endpoints that need it answer 503. Tests that need a
    # database read ``test_database_url`` and are skipped without it.
    # A provider's URL is accepted as printed (``asyncpg_url``).
    database_url: SecretStr | None = None
    test_database_url: SecretStr | None = None

    # The replay. The world is an eight-week window of real orders that loops; the
    # clock moves ``sim_speed`` dataset seconds per wall second (60: a day in 24 minutes).
    sim_window_start: date = date(2018, 5, 1)
    sim_window_days: int = Field(default=56, ge=1, le=366)
    sim_speed: float = Field(default=60.0, gt=0)
    # At most this many events are applied by one tick; the rest wait for the next.
    sim_max_events_per_tick: int = Field(default=2000, ge=1)
    # Visitors advance the world too, but no more often than this.
    sim_visit_tick_seconds: float = Field(default=5.0, ge=0)

    # The live stream: how often it reads the outbox, and how long one connection
    # lasts before the browser reconnects with ``Last-Event-ID``.
    stream_poll_seconds: float = Field(default=1.0, gt=0)
    stream_max_seconds: float = Field(default=300.0, gt=0)
    stream_heartbeat_seconds: float = Field(default=15.0, gt=0)

    # Shared secret for ``POST /internal/tick`` (the scheduler). Unset, the endpoint is off.
    tick_secret: SecretStr | None = None

    # Cases. Each dataset midnight opens the day's review list: this many of the
    # highest-risk open shipments without a case (the budget the model was tested on).
    review_cases_per_day: int = Field(default=50, ge=0)

    # The agent. ``replay`` answers model calls from recordings and needs no key;
    # ``record`` calls Gemini and saves each reply; ``live`` calls Gemini only.
    model_mode: Literal["replay", "record", "live"] = "replay"
    # Unset means ``config`` and ``evals/cassettes`` in this checkout.
    config_dir: Path | None = None
    cassettes_dir: Path | None = None
    # The free tier allows a few hundred calls a day and a case makes two, so the
    # agent starts at most this many cases in any 24 wall-clock hours.
    agent_cases_per_day: int = Field(default=10, ge=0)
    # Cases one scheduler tick may start, so a tick request stays short.
    agent_cases_per_drain: int = Field(default=3, ge=0)
    agent_lease_seconds: float = Field(default=300.0, gt=0)
    tool_timeout_seconds: float = Field(default=2.0, gt=0)
    # The simulated carrier times out, errors and contradicts itself on purpose.
    carrier_faults: bool = True
    # Model calls that are not replays, in any 24 wall-clock hours, across the
    # service. The free tier allows about 200 a day for the lite model; this
    # leaves room for evaluation runs. Counted from the cost ledger.
    model_calls_per_day: int = Field(default=150, ge=0)

    # Traces. Spans are always made (each case step records its trace id); they
    # are exported over OTLP/HTTP only when an endpoint is set, for example
    # Langfuse's. Headers are ``key=value`` pairs separated by commas.
    otel_endpoint: str | None = None
    otel_headers: SecretStr | None = None

    # Guest sessions. Visitors get a signed cookie and a CSRF token for writes.
    # Unset locally and in tests, a random secret is made per process (sessions
    # end on restart); a preview or production deployment must set one.
    session_secret: SecretStr | None = None
    # Cases a visitor may ask the agent to start now, in any 24 hours.
    live_runs_per_visitor: int = Field(default=5, ge=0)

    @field_validator("database_url", "test_database_url", mode="after")
    @classmethod
    def _for_asyncpg(cls, url: SecretStr | None) -> SecretStr | None:
        return None if url is None else SecretStr(asyncpg_url(url.get_secret_value()))

    @model_validator(mode="after")
    def _deployed_needs_a_session_secret(self) -> "Settings":
        if self.env in ("preview", "production") and self.session_secret is None:
            raise ValueError("DRIFTLINE_SESSION_SECRET must be set outside local and test")
        return self

    @property
    def secure_cookies(self) -> bool:
        """Cookies only over HTTPS once deployed; local development is plain HTTP."""
        return self.env in ("preview", "production")


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide settings, read once."""
    return Settings()
