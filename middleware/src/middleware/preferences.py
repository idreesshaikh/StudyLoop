"""What a researcher sets on the Settings page: the assistant's model, and keys.

The server reads both from its environment. What is saved here is laid over it when the
server starts and whenever something changes. It is kept outside the studies' folder,
which people share and back up, in a file that only its owner can read.
"""

from __future__ import annotations

import json
import os
import tempfile
from ipaddress import ip_address
from pathlib import Path

from fastapi import HTTPException, Request

from middleware import assistant, auth, design_dialogue, semantic_scholar
from middleware.settings import Settings
from middleware.study_plan import Plan

URL, KEY, MODEL, PAPERS_KEY = (
    "LLM_BASE_URL",
    "LLM_API_KEY",
    "LLM_DESIGN_MODEL",
    "MIDDLEWARE_S2_API_KEY",
)
_KNOWN = (URL, KEY, MODEL, PAPERS_KEY)

#: A message as researchers write it, and what a usable model notes in it.
_TRIAL = (
    "Is our new menu easier to use than the old one? I can get 20 students for "
    "30 minutes each."
)


class Refused(ValueError):
    """The values can't be used; the message says why, for the page."""


# ----------------------------------------------------------------- the file


def _read(path: Path) -> dict[str, str]:
    try:
        saved = json.loads(path.read_text("utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(saved, dict):
        return {}
    return {name: saved[name] for name in _KNOWN if isinstance(saved.get(name), str)}


def load(path: Path | None) -> None:
    """Lay what was saved over the environment. An empty value turns a setting off."""
    if path is not None:
        os.environ.update(_read(path))


def save(path: Path, changes: dict[str, str]) -> None:
    values = _read(path) | changes
    path.parent.mkdir(parents=True, exist_ok=True)
    # mkstemp makes a file for its owner only; the replacement can't be cut short.
    handle, name = tempfile.mkstemp(dir=path.parent, prefix=path.name)
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            json.dump(values, file, indent=2)
        Path(name).replace(path)
    except BaseException:
        Path(name).unlink(missing_ok=True)
        raise
    os.environ.update(changes)


# ------------------------------------------------------------------- access


def _this_computer(host: str | None) -> bool:
    if host == "localhost":
        return True
    try:
        return ip_address((host or "").strip("[]")).is_loopback
    except ValueError:
        return False


def editable(settings: Settings, request: Request) -> bool:
    """Whether this request may see and change the settings. On a server for several
    people they belong to whoever runs it, in its environment. A key must never leave
    for an address that somebody else on the network, or a web page, put in."""
    return (
        settings.preferences is not None
        and auth.resolve_mode(settings) == "none"
        and _this_computer(request.client.host if request.client else None)
        and _this_computer(request.url.hostname)
        and "x-forwarded-for" not in request.headers
    )


def require(settings: Settings, request: Request) -> Path:
    if settings.preferences is None or not editable(settings, request):
        raise HTTPException(403, "The person who runs this server sets this.")
    return settings.preferences


# ----------------------------------------------------------------- the model


def _key_for(url: str, key: str | None) -> str:
    """The key typed for ``url``, or the saved one if it was saved for that address."""
    if key is not None:
        return key.strip()
    same = url == assistant.chat_url()
    return os.environ.get(KEY, "").strip() if same else ""


def _client(url: str, key: str | None, model: str = "") -> assistant.ChatProvider:
    address = assistant.normalise_chat_url(url)
    if problem := assistant.unusable(address):
        raise Refused(problem)
    local = assistant.is_local(address)
    secret = _key_for(address, key)
    if not secret and not local:
        raise Refused("Paste the key that this provider gave you.")

    def post(to: str, body: dict, headers: dict[str, str]) -> dict:
        # Shorter than in a conversation: somebody is waiting to hear if it works. A
        # model on this computer has to be loaded first.
        return assistant._post_json(
            to, body, headers, timeout=180 if local else 40, retries=0
        )

    client = assistant.ChatProvider(secret, post, base_url=address)
    client.model = model.strip()
    return client


def models(url: str, key: str | None) -> list[str]:
    """The chat models a provider offers for this key."""
    client = _client(url, key)
    try:
        return assistant.list_models(client)
    except assistant.FAILURES as exc:
        raise Refused(_why(design_dialogue.unreachable(exc), client)) from exc


def connect(path: Path, url: str, key: str | None, model: str) -> None:
    """Try the model on a real planning step, and save it if it can do it."""
    client = _client(url, key, model)
    if not client.model:
        raise Refused("Choose a model.")
    try:
        heard = design_dialogue.understand(client, _TRIAL, Plan(), [])
    except design_dialogue.Unreachable as down:
        raise Refused(_why(down, client)) from down
    except design_dialogue.Unreadable as odd:
        raise Refused(
            f"{client.model} answers, but not in a form a plan can be made from. "
            "Choose another model."
        ) from odd
    compared = heard.get("conditions")
    if heard.get("people") != 20 or not isinstance(compared, list) or len(compared) < 2:
        raise Refused(
            f"{client.model} misread a simple test message, so it would misread "
            "yours too. Choose a larger model."
        )
    save(path, {URL: client.base_url, KEY: client.api_key, MODEL: client.model})


def disconnect(path: Path) -> None:
    save(path, {URL: "", KEY: "", MODEL: ""})


def _why(down: design_dialogue.Unreachable, client: assistant.ChatProvider) -> str:
    where = assistant.host(client.base_url)
    local = assistant.is_local(client.base_url)
    return {
        "rejected": "The provider doesn’t accept this key. Check that all of it was "
        "copied.",
        "billing": "The key works, but its account has used up its budget.",
        "limited": "The provider gets too many requests from this key right now. Try "
        "again in a minute.",
        "spent": "The provider answers no more requests from this key today. Try again "
        "tomorrow, or choose another model.",
        "unknown": f"The provider doesn’t offer {client.model or 'this'} to this key. "
        "Choose another model.",
    }.get(
        down.reason,
        f"Nothing answers at {where}. "
        + ("Start the program first." if local else "Check the address."),
    )


# ---------------------------------------------------------------- the papers


def connect_papers(path: Path, key: str) -> None:
    """Save the Semantic Scholar key, or remove it when it is empty."""
    key = key.strip()
    try:
        known = not key or semantic_scholar.accepts(key)
    except assistant.FAILURES as exc:
        raise Refused("Semantic Scholar doesn’t answer. Try again later.") from exc
    if not known:
        raise Refused("Semantic Scholar doesn’t accept this key.")
    save(path, {PAPERS_KEY: key})


def state(settings: Settings, request: Request) -> dict:
    """What the Settings page shows. Keys never leave the server, only whether there
    is one."""
    can = editable(settings, request)
    url = assistant.chat_url()
    return {
        "editable": can,
        "assistant": {
            "connected": assistant.make_client() is not None,
            "model": assistant.model_name(design=True),
            "baseUrl": assistant.base_url(url) if can else "",
            "hasKey": bool(os.environ.get(KEY, "").strip()),
        },
        "papers": {"hasKey": bool(semantic_scholar.api_key())},
    }
