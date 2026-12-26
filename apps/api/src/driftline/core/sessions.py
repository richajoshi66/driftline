"""Guest sessions: a signed cookie that names a visitor, and a CSRF token for writes.

Nobody signs in. A visitor's first request gets a random id in a cookie, signed
with HMAC-SHA256 so it cannot be forged or edited, ``HttpOnly`` so page scripts
cannot read it, and ``SameSite=Lax`` so other sites cannot send it with a POST.
Writes also need ``X-CSRF-Token``: an HMAC of the visitor id under a separate
label, which the console fetches from ``GET /api/v1/session`` and keeps in
memory. A page on another origin can neither read that token nor set the header
without passing CORS.

There is no session table. The id is all the server needs: it keys the
visitor's daily live-run count and is recorded on each decision they make.
Clearing the cookie makes a new visitor, so the per-visitor limit is a courtesy;
the service-wide model-call budget is the limit that holds.
"""

import base64
import hashlib
import hmac
import secrets
from dataclasses import dataclass

from fastapi import Request, Response

from driftline.core.errors import AppError

COOKIE = "driftline_session"
CSRF_HEADER = "x-csrf-token"
MAX_AGE_SECONDS = 30 * 24 * 3600


class CsrfError(AppError):
    status_code = 403
    code = "csrf"


@dataclass(frozen=True)
class Visitor:
    id: str
    csrf_token: str


def _mac(secret: bytes, label: str, value: str) -> str:
    digest = hmac.new(secret, f"{label}:{value}".encode(), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def visitor_for(secret: bytes, visitor_id: str) -> Visitor:
    return Visitor(visitor_id, _mac(secret, "csrf", visitor_id))


def cookie_value(secret: bytes, visitor_id: str) -> str:
    return f"{visitor_id}.{_mac(secret, 'session', visitor_id)}"


def read_cookie(secret: bytes, value: str | None) -> Visitor | None:
    """The visitor a cookie names, or ``None`` if it is missing, malformed or forged."""
    if not value or value.count(".") != 1:
        return None
    visitor_id, signature = value.split(".")
    if len(visitor_id) != 32 or not hmac.compare_digest(
        signature, _mac(secret, "session", visitor_id)
    ):
        return None
    return visitor_for(secret, visitor_id)


def _secret(request: Request) -> bytes:
    secret: bytes = request.app.state.session_secret
    return secret


def current_visitor(request: Request, response: Response) -> Visitor:
    """The visitor making the request; a new one, with its cookie set, if there is none."""
    secret = _secret(request)
    found = read_cookie(secret, request.cookies.get(COOKIE))
    if found is not None:
        return found
    visitor_id = secrets.token_hex(16)
    response.set_cookie(
        COOKIE,
        cookie_value(secret, visitor_id),
        max_age=MAX_AGE_SECONDS,
        httponly=True,
        samesite="lax",
        secure=bool(request.app.state.settings.secure_cookies),
        path="/",
    )
    return visitor_for(secret, visitor_id)


def writing_visitor(request: Request) -> Visitor:
    """The visitor behind a write: the cookie must be valid and the CSRF header must match."""
    found = read_cookie(_secret(request), request.cookies.get(COOKIE))
    supplied = request.headers.get(CSRF_HEADER, "")
    if found is None or not hmac.compare_digest(supplied, found.csrf_token):
        raise CsrfError(
            "This request needs a session and its CSRF token. Reload the page and try again."
        )
    return found
