"""Guest sessions: a forged or edited cookie names nobody, and a write needs its CSRF token."""

import pytest
from fastapi.testclient import TestClient

from driftline.core.sessions import COOKIE, cookie_value, read_cookie, visitor_for
from driftline.core.settings import Settings
from driftline.main import create_app

SECRET = b"k" * 32
VISITOR = "0123456789abcdef0123456789abcdef"


def test_a_signed_cookie_names_its_visitor() -> None:
    found = read_cookie(SECRET, cookie_value(SECRET, VISITOR))
    assert found == visitor_for(SECRET, VISITOR)
    assert found is not None
    assert found.csrf_token != cookie_value(SECRET, VISITOR).split(".")[1]  # separate labels


@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        "no-dot",
        "a.b.c",
        f"{VISITOR}.forged",
        cookie_value(b"another secret", VISITOR),
        cookie_value(SECRET, VISITOR).replace("0123", "9123", 1),  # the id edited
        cookie_value(SECRET, "short"),
    ],
)
def test_a_forged_edited_or_malformed_cookie_names_nobody(value: str | None) -> None:
    assert read_cookie(SECRET, value) is None


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app(Settings(_env_file=None, env="test")))


def test_the_first_visit_sets_an_http_only_lax_cookie_and_returns_a_csrf_token(
    client: TestClient,
) -> None:
    response = client.get("/api/v1/session")

    body = response.json()
    cookie = response.headers["set-cookie"]
    assert COOKIE in cookie
    assert "httponly" in cookie.lower()
    assert "samesite=lax" in cookie.lower()
    assert "secure" not in cookie.lower()  # local development is plain HTTP
    assert len(body["csrf_token"]) == 43
    assert body["visitor"] == client.cookies[COOKIE][:8]
    assert (body["live_runs_left"], body["live_runs_per_day"]) == (5, 5)
    # The same visitor on the next request: no new cookie, the same token.
    again = client.get("/api/v1/session")
    assert "set-cookie" not in again.headers
    assert again.json()["csrf_token"] == body["csrf_token"]


def test_a_deployed_service_sends_the_cookie_only_over_https() -> None:
    settings = Settings(_env_file=None, env="production", session_secret="s" * 32)
    with TestClient(create_app(settings)) as client:
        assert "secure" in client.get("/api/v1/session").headers["set-cookie"].lower()


def test_a_deployed_service_will_not_start_without_a_session_secret() -> None:
    with pytest.raises(ValueError, match="DRIFTLINE_SESSION_SECRET"):
        Settings(_env_file=None, env="preview")


@pytest.mark.parametrize("header", [None, "wrong", "x" * 43])
def test_a_write_without_the_right_csrf_token_is_refused_before_anything_else(
    client: TestClient, header: str | None
) -> None:
    client.get("/api/v1/session")
    headers = {} if header is None else {"X-CSRF-Token": header}

    response = client.post("/api/v1/cases/any/run", headers=headers)

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "csrf"


def test_a_csrf_token_is_no_use_without_its_cookie(client: TestClient) -> None:
    token = client.get("/api/v1/session").json()["csrf_token"]
    client.cookies.clear()

    response = client.post("/api/v1/cases/any/decision", headers={"X-CSRF-Token": token}, json={})

    assert response.status_code == 403
