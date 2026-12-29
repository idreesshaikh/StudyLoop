"""Sign-in for the platform-facing endpoints: open, or one shared token."""

from collections.abc import Callable
from secrets import compare_digest

from fastapi import HTTPException

from middleware.settings import Settings

# Who the audit trail names: there is one researcher account.
RESEARCHER = "local"

# Takes the raw ``Authorization`` header and raises when the request must not pass.
Verifier = Callable[[str], None]


def resolve_mode(settings: Settings) -> str:
    """The active auth mode: explicit ``MIDDLEWARE_AUTH``, else inferred."""
    mode = (settings.auth or "").strip().lower()
    if not mode:
        return "token" if settings.token else "none"
    if mode not in {"none", "token"}:
        raise ValueError(f"MIDDLEWARE_AUTH={mode!r}: expected none or token")
    return mode


def verifier_from_settings(settings: Settings) -> Verifier:
    if resolve_mode(settings) == "none":
        return lambda _authorization: None
    if not settings.token:
        raise ValueError("MIDDLEWARE_AUTH=token requires MIDDLEWARE_TOKEN")
    expected = f"Bearer {settings.token}".encode()

    def verify(authorization: str) -> None:
        if not compare_digest(authorization.encode(), expected):
            raise HTTPException(401, "missing or invalid bearer token")

    return verify


def public_config(settings: Settings) -> dict:
    """What the platform needs to render the right sign-in surface."""
    return {"mode": resolve_mode(settings)}
