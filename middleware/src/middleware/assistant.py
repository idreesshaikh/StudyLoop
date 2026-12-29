"""
Chat-completions client layer. Provider, endpoint, model, key, timeouts and retries
come from the environment only (see ``.env.example``). The OpenAI-compatible API
shape lets the same settings work with hosted and local providers.

Design turns use ``LLM_DESIGN_MODEL`` when set. The design conversation
(``design_dialogue``) is the only caller of chat completions. Literature matching makes
no model call. This module holds no conversational surface of its own.
"""

from __future__ import annotations

import json
import logging
import math
import os
import re
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse

log = logging.getLogger(__name__)

#: What a request to a provider can raise.
FAILURES = (urllib.error.URLError, TimeoutError, ConnectionError, ValueError)

DEFAULT_BASE_URL = "https://api.mistral.ai/v1/chat/completions"
DEFAULT_MODEL = "mistral-5-nano"

_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
_RETRYABLE = {429, 500, 502, 503, 504}
_MAX_RETRY_AFTER_S = 30.0
_sleep = time.sleep  # tests replace this so retries do not wait


def _env(name: str) -> str:
    """Read one non-blank setting ('' when it is unset)."""
    return os.environ.get(name, "").strip()


def _number_env(name: str, default: float, low: float, high: float) -> float:
    raw = os.environ.get(name, "").strip()
    try:
        value = float(raw) if raw else default
        if not math.isfinite(value):
            raise ValueError
    except ValueError:
        log.warning("%s is not a finite number; using %s", name, default)
        return default
    return min(max(value, low), high)


def model_name(*, design: bool = False) -> str:
    """Design override > shared override > default; blank settings are unset."""
    shared = _env("LLM_MODEL") or DEFAULT_MODEL
    if design:
        return _env("LLM_DESIGN_MODEL") or shared
    return shared


#: Model families that think before they answer and can be told how long.
_REASONS = re.compile(r"(?:^|/)(?:mistral-5|gpt-[5-9]|o\d|gemini-(?:2\.5|[3-9]))")


def reasons(model: str) -> bool:
    """Whether the model takes ``reasoning_effort``; others may refuse the request."""
    return _REASONS.search(model) is not None


def normalise_chat_url(url: str) -> str:
    """Accept either a full chat-completions URL or an API base such as ``.../v1``."""
    url = url.strip().rstrip("/")
    return url if url.endswith("/chat/completions") else url + "/chat/completions"


def is_local(url: str) -> bool:
    return (urlparse(url).hostname or "") in _LOCAL_HOSTS


def chat_url() -> str:
    """Where chat completions are asked for."""
    return normalise_chat_url(_env("LLM_BASE_URL") or DEFAULT_BASE_URL)


def base_url(url: str) -> str:
    """The address of the API itself, as its provider writes it."""
    return url.removesuffix("/chat/completions")


def host(url: str) -> str:
    return urlparse(url).netloc


def unusable(url: str) -> str:
    """What is wrong with an address, or an empty string."""
    try:
        parsed = urlparse(url)
        valid = (
            parsed.scheme in {"http", "https"}
            and parsed.hostname
            and not any(
                (parsed.username, parsed.password, parsed.query, parsed.fragment)
            )
        )
        _ = parsed.port  # Validate the port as well as the host.
    except ValueError:
        valid = False
    if not valid:
        return "The address isn’t a web address, such as https://api.mistral.ai/v1."
    if parsed.scheme == "http" and not is_local(url) and _env("LLM_ALLOW_HTTP") != "1":
        return "The address has to begin with https, so that nobody can read the key."
    return ""


def _resolve() -> tuple[str, str] | None:
    """(api_key, chat URL), or None when the model route is not usable."""
    url = chat_url()
    if problem := unusable(url):
        log.error("LLM_BASE_URL can’t be used, so there is no assistant: %s", problem)
        return None
    key = _env("LLM_API_KEY")
    if not key and not is_local(url):
        return None
    return key, url


def _retry_delay(exc: urllib.error.HTTPError | None, attempt: int) -> float:
    retry_after = None
    if exc is not None and exc.headers is not None:
        retry_after = exc.headers.get("Retry-After")
    if retry_after:
        try:
            value = float(retry_after)
            if math.isfinite(value):
                return min(max(value, 0.0), _MAX_RETRY_AFTER_S)
        except ValueError:
            pass
    # A rate limit without Retry-After clears in seconds, not fractions of one:
    # retrying sooner only spends the retries inside the same window.
    base = 2.0 if exc is not None and exc.code == 429 else 0.5
    return min(base * 2**attempt, 8.0)


def _can_retry(exc: Exception, attempt: int, retries: int) -> bool:
    return attempt < retries and (
        not isinstance(exc, urllib.error.HTTPError) or exc.code in _RETRYABLE
    )


#: When a provider last said that it gets too many requests.
_limited_at = -math.inf


def limited() -> bool:
    """Whether the provider asked for fewer requests in the last minute."""
    return time.monotonic() - _limited_at < 60


def _wait_to_retry(exc: Exception, attempt: int) -> None:
    global _limited_at
    if isinstance(exc, urllib.error.HTTPError) and exc.code == 429:
        _limited_at = time.monotonic()
    delay = _retry_delay(
        exc if isinstance(exc, urllib.error.HTTPError) else None, attempt
    )
    log.warning("model request failed; retrying in %.1fs", delay)
    _sleep(delay)


#: Settings that some models take under another name, or not at all. What a provider
#: refused once is left out from then on.
_OTHER_NAME = {"max_tokens": "max_completion_tokens"}
_OPTIONAL = ("max_tokens", "response_format", "reasoning_effort")
_refused: set[tuple[str, str, str]] = set()


def _fitted(url: str, body: dict) -> dict:
    """The request as this model takes it."""
    fitted = dict(body)
    for name in _OPTIONAL:
        if name in fitted and (url, str(body.get("model")), name) in _refused:
            value = fitted.pop(name)
            if name in _OTHER_NAME:
                fitted[_OTHER_NAME[name]] = value
    return fitted


def _learn(url: str, body: dict, exc: Exception) -> bool:
    """Whether the provider refused one of the optional settings, so that asking again
    without it can work."""
    if not isinstance(exc, urllib.error.HTTPError) or exc.code not in (400, 422):
        return False
    said = exc.read(4000).decode("utf-8", "replace")
    for name in _OPTIONAL:
        known = (url, str(body.get("model")), name)
        if name in body and name in said and known not in _refused:
            _refused.add(known)
            return True
    return False


def _open(req: urllib.request.Request, timeout: float, *, retries: int | None = None):
    """urlopen with bounded retries on 429/5xx and connection errors."""
    if retries is None:
        retries = int(_number_env("LLM_MAX_RETRIES", 2, 0, 5))
    for attempt in range(retries + 1):
        try:
            return urllib.request.urlopen(req, timeout=timeout)
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            if not _can_retry(exc, attempt, retries):
                raise
            _wait_to_retry(exc, attempt)
    raise AssertionError("unreachable")  # pragma: no cover


def answer_text(content: object) -> str:
    """The answer in a message's or a delta's ``content``. A model that reasons
    first sends a list of parts; its thinking is not part of the answer."""
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    return "".join(
        part["text"]
        for part in content
        if isinstance(part, dict)
        and part.get("type") == "text"
        and isinstance(part.get("text"), str)
    )


def _post_json(
    url: str,
    body: dict,
    headers: dict[str, str],
    *,
    timeout: float | None = None,
    retries: int | None = None,
) -> dict:
    """
    POST JSON, return parsed JSON. The one network seam - tests inject a scripted
    ``post`` into the providers instead.
    """
    if timeout is None:
        timeout = _number_env("LLM_TIMEOUT_S", 60, 1, 600)
    while True:
        req = urllib.request.Request(
            url,
            data=json.dumps(_fitted(url, body)).encode(),
            headers={"Content-Type": "application/json", **headers},
            method="POST",
        )
        try:
            with _open(req, timeout, retries=retries) as res:
                return json.loads(res.read())
        except urllib.error.HTTPError as exc:
            if not _learn(url, body, exc):
                raise


#: No chat models, by what providers put in their names.
_NOT_CHAT = re.compile(
    r"embed|moderation|ocr|transcri|whisper|tts|audio|speech|realtime|image|imagen|"
    r"dall-e|sora|veo|rerank|guard|live|search|babbage|davinci|voxtral|fim|vibe",
    re.IGNORECASE,
)


def list_models(client: ChatProvider) -> list[str]:
    """The models a provider offers to this key for conversations, by name."""
    req = urllib.request.Request(
        base_url(client.base_url) + "/models", headers=client_headers(client)
    )
    with _open(req, 20, retries=1) as res:
        rows = json.loads(res.read()).get("data") or []
    found = set()
    for row in rows:
        name = str(row.get("id") or "").removeprefix("models/")
        can = row.get("capabilities")
        chats = can.get("completion_chat") if isinstance(can, dict) else None
        if name and chats is not False and not _NOT_CHAT.search(name):
            found.add(name)
    return sorted(found)


def _post_stream(url: str, body: dict, headers: dict[str, str]):
    """POST JSON, yield content deltas from an SSE chat-completions stream."""
    timeout = _number_env("LLM_STREAM_TIMEOUT_S", 120, 1, 1800)
    # One more try for each setting the model may turn out not to take.
    retries = int(_number_env("LLM_MAX_RETRIES", 2, 0, 5)) + len(_OPTIONAL)
    for attempt in range(retries + 1):
        started = False
        req = urllib.request.Request(
            url,
            data=json.dumps({**_fitted(url, body), "stream": True}).encode(),
            headers={
                "Content-Type": "application/json",
                "Accept": "text/event-stream",
                **headers,
            },
            method="POST",
        )
        try:
            with _open(req, timeout, retries=0) as res:
                for raw in res:
                    started = True
                    line = raw.decode("utf-8", "replace").strip()
                    if not line.startswith("data:"):
                        continue
                    payload = line[len("data:") :].strip()
                    if payload == "[DONE]":
                        return
                    try:
                        frame = json.loads(payload)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(frame, dict):
                        continue
                    choices = frame.get("choices")
                    if (
                        not isinstance(choices, list)
                        or not choices
                        or not isinstance(choices[0], dict)
                    ):
                        continue
                    delta = choices[0].get("delta")
                    piece = answer_text(
                        delta.get("content") if isinstance(delta, dict) else None
                    )
                    if piece:
                        yield piece
            return
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            if not started and _learn(url, body, exc):
                continue
            if started or not _can_retry(exc, attempt, retries):
                raise
            _wait_to_retry(exc, attempt)


class ChatProvider:
    """Transport and model settings shared by every model-backed route."""

    name = "chat-completions"

    def __init__(self, api_key: str, post=None, stream=None, *, base_url=None):
        self.base_url = base_url or normalise_chat_url(
            _env("LLM_BASE_URL") or DEFAULT_BASE_URL
        )
        self.api_key = api_key
        self.model = model_name()
        self.post = post if post is not None else _post_json
        self.stream = stream if stream is not None else _post_stream
        # Set when the provider answers 401/403: the key is wrong, not the network.
        self.rejected = False

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}


def client_headers(client) -> dict[str, str]:
    """Keep providers injected through the original api_key seam working."""
    headers = getattr(client, "headers", None)
    if headers is not None:
        return headers
    key = getattr(client, "api_key", "")
    return {"Authorization": f"Bearer {key}"} if key else {}


def configured() -> bool:
    """Whether a model route can be built from the current environment."""
    return _resolve() is not None


def make_client() -> ChatProvider | None:
    """The model’s client, or ``None`` when no usable route exists."""
    resolved = _resolve()
    if resolved is None:
        return None
    key, url = resolved
    return ChatProvider(key, base_url=url)


def make_design_client() -> ChatProvider | None:
    """The client for short protocol-shaping turns; only the model name differs.

    Delegates to ``make_client`` so tests and local providers keep the same injection
    seam.
    """
    client = make_client()
    if client is None:
        return None
    if hasattr(client, "model"):
        client.model = model_name(design=True)
    return client
