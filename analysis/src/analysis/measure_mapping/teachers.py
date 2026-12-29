"""Silver labels from three large models of three vendors, cached and resumable.

Every teacher gets the same frozen prompt (:func:`prompt`), batches of
``BATCH_SIZE`` passages and no examples. Answers are validated against the label
scheme; a malformed batch is retried once and its passages are then recorded as
missing, never guessed. Raw answers are kept for audit. Teachers are clients of
external services: they send only paper titles, section headings and paragraph
text from public arXiv papers.
"""

from __future__ import annotations

import json
import os
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from analysis.measure_mapping.families import (
    FAMILIES,
    FAMILY_IDS,
    ROLES,
    SCHEME_VERSION,
)

BATCH_SIZE = 20
PROMPT_VERSION = "measure-map-prompt-1"
OUTPUT_FORMAT = (
    '{"labels": [{"id": "<id>", "role": "used|discussed|none", '
    '"families": ["<family>"]}]}'
)


# The rules every labeller gets: the teachers in their prompt, human coders in
# their guidelines (``human.guidelines``), so the two label sets are comparable.
RULES = """\
- Judge what the paragraph itself says; title and section are only context.
- A paragraph that reports results or the analysis of a measure this study \
collected counts as used, with that measure's family.
- Demographic questions alone (age, gender, job title) are not a measure; years \
of experience or skill are prior_experience.
- Describing the task, the tool or the procedure without saying what was \
measured is none."""


def prompt(batch: list[dict]) -> str:
    roles = "\n".join(f"- {k}: {v}" for k, v in ROLES.items())
    fams = "\n".join(f"- {f.id}: {f.description}" for f in FAMILIES)
    items = "\n\n".join(
        f"[id={p['passageId']}]\nPaper: {p['title']}\nSection: {p['section']}\n"
        f"Paragraph: {p['text']}"
        for p in batch
    )
    return f"""You label paragraphs from research papers about people doing software \
work with or about AI tools. For each paragraph decide two things.

1. role, exactly one of:
{roles}

2. families: only when role is "used", every measure family below that the \
paragraph says this study collected (at least one). Use [] when role is \
"discussed" or "none".
{fams}

Rules:
{RULES}

Answer with one JSON object and nothing else:
{OUTPUT_FORMAT}
with exactly one entry per paragraph, in the order given.

Paragraphs:

{items}
"""


SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["labels"],
    "properties": {
        "labels": {
            "type": "array",
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["id", "role", "families"],
                "properties": {
                    "id": {"type": "string"},
                    "role": {"type": "string", "enum": list(ROLES)},
                    "families": {
                        "type": "array",
                        "items": {"type": "string", "enum": list(FAMILY_IDS)},
                    },
                },
            },
        }
    },
}


def parse(text: str, batch: list[dict]) -> dict[str, dict]:
    """Valid labels by passage id; anything malformed is left out."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        return {}
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return {}
    wanted = {p["passageId"] for p in batch}
    out: dict[str, dict] = {}
    for row in data.get("labels", []) if isinstance(data, dict) else []:
        if not isinstance(row, dict) or row.get("id") not in wanted:
            continue
        role, fams = row.get("role"), row.get("families")
        if role not in ROLES or not isinstance(fams, list):
            continue
        if any(f not in FAMILY_IDS for f in fams):
            continue
        fams = sorted(set(fams)) if role == "used" else []
        if role == "used" and not fams:
            fams = ["other_measure"]
        out[row["id"]] = {"role": role, "families": fams}
    return out


@dataclass
class Answer:
    text: str
    model: str
    latency_ms: float
    usage: dict


def _post(
    url: str, body: dict, headers: dict, timeout: float = 300
) -> tuple[int, dict]:
    request = urllib.request.Request(  # noqa: S310 - fixed https URLs
        url,
        data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", **headers},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as error:
        return error.code, {"error": error.read()[:500].decode("utf-8", "replace")}


def mistral(text: str, *, key: str, model: str = "mistral-medium-latest") -> Answer:
    started = time.monotonic()
    status, body = _post(
        "https://api.mistral.ai/v1/chat/completions",
        {
            "model": model,
            "temperature": 0,
            "response_format": {"type": "json_object"},
            "messages": [{"role": "user", "content": text}],
        },
        {"Authorization": f"Bearer {key}"},
    )
    if status != 200:
        raise RuntimeError(f"mistral HTTP {status}: {body.get('error', '')[:200]}")
    return Answer(
        body["choices"][0]["message"]["content"],
        body.get("model", model),
        (time.monotonic() - started) * 1000,
        body.get("usage", {}),
    )


def gemini(text: str, *, key: str, model: str) -> Answer:
    started = time.monotonic()
    status, body = _post(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        {
            "contents": [{"parts": [{"text": text}]}],
            "generationConfig": {
                "temperature": 0,
                "responseMimeType": "application/json",
            },
        },
        {"x-goog-api-key": key},
    )
    if status != 200:
        raise RuntimeError(f"gemini HTTP {status}: {body.get('error', '')[:200]}")
    parts = body["candidates"][0]["content"].get("parts", [])
    return Answer(
        "".join(p.get("text", "") for p in parts),
        body.get("modelVersion", model),
        (time.monotonic() - started) * 1000,
        body.get("usageMetadata", {}),
    )


def codex(text: str, *, model: str | None = None, effort: str = "medium") -> Answer:
    """An OpenAI model through the Codex CLI, in an empty read-only directory."""
    started = time.monotonic()
    with tempfile.TemporaryDirectory() as work:
        schema, out = Path(work, "schema.json"), Path(work, "answer.json")
        schema.write_text(json.dumps(SCHEMA))
        cmd = [
            "codex",
            "exec",
            "--skip-git-repo-check",
            "--ephemeral",
            "-s",
            "read-only",
            "-c",
            f"model_reasoning_effort={effort}",
            "--output-schema",
            str(schema),
            "-o",
            str(out),
        ]
        if model:
            cmd += ["-m", model]
        result = subprocess.run(  # noqa: S603 - fixed argv, no shell
            [*cmd, text],
            cwd=work,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            timeout=900,
            check=False,
        )
        if result.returncode != 0 or not out.exists():
            raise RuntimeError(
                f"codex exit {result.returncode}: {result.stderr[-300:]}"
            )
        used = next(
            (
                line.split(":", 1)[1].strip()
                for line in result.stderr.splitlines()
                if line.lower().startswith("model:")
            ),
            model or "codex-default",
        )
        return Answer(out.read_text(), used, (time.monotonic() - started) * 1000, {})


def claude(text: str, *, model: str = "sonnet", effort: str | None = None) -> Answer:
    """Claude through the CLI with no tools, no MCP servers and no saved session.

    ``effort`` sets the CLI's effort level; None keeps the CLI's default, as
    round 1 did.
    """
    started = time.monotonic()
    cmd = [
        "claude",
        "-p",
        "--model",
        model,
        *(["--effort", effort] if effort else []),
        "--output-format",
        "json",
        "--tools",
        "",
        "--strict-mcp-config",
        "--no-session-persistence",
    ]
    result = subprocess.run(  # noqa: S603 - fixed argv, no shell
        [*cmd, text],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=900,
        check=False,
        cwd=tempfile.gettempdir(),
    )
    if result.returncode != 0:
        raise RuntimeError(f"claude exit {result.returncode}: {cli_error(result)}")
    body = json.loads(result.stdout)
    return Answer(
        body.get("result", ""),
        answering_model(body.get("modelUsage") or {}, model),
        (time.monotonic() - started) * 1000,
        body.get("usage", {}),
    )


def cli_error(result: subprocess.CompletedProcess) -> str:
    """Why the Claude CLI failed: its JSON reply carries the reason (a usage
    limit, an overload), and stderr is often empty."""
    try:
        body = json.loads(result.stdout)
    except (json.JSONDecodeError, TypeError):
        return (result.stderr or result.stdout or "")[-300:]
    if not isinstance(body, dict):
        return str(body)[-300:]
    reason = body.get("result") or body.get("subtype") or ""
    return f"{reason} {result.stderr or ''}".strip()[-300:]


def answering_model(usage: dict, asked: str) -> str:
    """The model that wrote the answer, from the CLI's per-model usage.

    The CLI also lists helper models it calls on its own (Claude Code 2.1 lists
    a Haiku before the model asked for), so take the model whose name contains
    the one asked for, else the one that read and wrote the most tokens.
    """
    if not usage:
        return asked
    named = [m for m in usage if asked in m]
    if named:
        return named[0]

    def tokens(m: str) -> int:
        u = usage[m] or {}
        return sum(
            int(u.get(k) or 0)
            for k in (
                "inputTokens",
                "outputTokens",
                "cacheReadInputTokens",
                "cacheCreationInputTokens",
            )
        )

    return max(usage, key=tokens)


Ask = Callable[[str], Answer]


def _ask_batch(
    batch: list[dict],
    teacher: str,
    ask: Ask,
    raw_dir: Path,
    pause: float,
    log: Callable[[str], None],
) -> tuple[dict[str, dict], Answer | None]:
    """One batch's valid labels, asked at most twice; the raw answer is kept."""
    batch_id = f"{batch[0]['passageId']}-{len(batch)}"
    labels, answer = {}, None
    for attempt in range(2):
        try:
            answer = ask(prompt(batch))
        except (
            RuntimeError,
            OSError,
            subprocess.TimeoutExpired,
            KeyError,
            json.JSONDecodeError,
        ) as error:
            log(f"{teacher} batch {batch_id} attempt {attempt + 1}: {error}")
            time.sleep(20 * (attempt + 1))
            continue
        labels = parse(answer.text, batch)
        (raw_dir / f"{batch_id}.json").write_text(
            json.dumps(
                {
                    "prompt_version": PROMPT_VERSION,
                    "model": answer.model,
                    "latency_ms": answer.latency_ms,
                    "usage": answer.usage,
                    "text": answer.text,
                }
            )
        )
        if len(labels) == len(batch):
            break
    if pause:
        time.sleep(pause)
    return labels, answer


def label(
    passages: list[dict],
    teacher: str,
    ask: Ask,
    out_dir: Path,
    *,
    batch_size: int = BATCH_SIZE,
    pause: float = 0.0,
    workers: int = 1,
    settings: dict | None = None,
    stop_after: int = 5,
    log: Callable[[str], None] = print,
) -> dict[str, int]:
    """Label every passage not yet labelled by ``teacher``; safe to rerun.

    ``workers`` batches are asked at once (``pause`` is per worker); only this
    thread writes, so an interrupted run loses at most the batches in flight.
    ``settings`` (such as the effort asked for) is kept with every label.
    After ``stop_after`` batches in a row get no answer at all (a usage limit,
    an outage) the run stops, so a rerun later finds the rest still to do.
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    raw_dir = out_dir / "raw" / teacher
    raw_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{teacher}.jsonl"
    done = set()
    if path.exists():
        done = {json.loads(line)["passageId"] for line in path.read_text().splitlines()}
    todo = [p for p in passages if p["passageId"] not in done]
    batches = [todo[i : i + batch_size] for i in range(0, len(todo), batch_size)]
    counts = {"labelled": 0, "missing": 0, "batches": 0}
    unanswered = 0

    def record(batch: list[dict], labels: dict, answer: Answer | None) -> bool:
        """Write a batch's labels; False once the teacher has stopped answering."""
        nonlocal unanswered
        now = datetime.now(UTC).isoformat()
        with path.open("a") as handle:
            for p in batch:
                if p["passageId"] in labels:
                    handle.write(
                        json.dumps(
                            {
                                "passageId": p["passageId"],
                                "teacher": teacher,
                                "model": answer.model if answer else None,
                                **(settings or {}),
                                "scheme": SCHEME_VERSION,
                                "prompt": PROMPT_VERSION,
                                **labels[p["passageId"]],
                                "at": now,
                            }
                        )
                        + "\n"
                    )
                    counts["labelled"] += 1
                else:
                    counts["missing"] += 1
        counts["batches"] += 1
        log(f"{teacher}: {counts}")
        unanswered = 0 if answer else unanswered + 1
        if unanswered < stop_after:
            return True
        counts["stopped"] = True
        log(f"{teacher}: stopped after {unanswered} unanswered batches; rerun later")
        return False

    if workers <= 1:
        for batch in batches:
            if not record(batch, *_ask_batch(batch, teacher, ask, raw_dir, pause, log)):
                break
        return counts
    pool = ThreadPoolExecutor(max_workers=workers)
    try:
        asked = {
            pool.submit(_ask_batch, batch, teacher, ask, raw_dir, pause, log): batch
            for batch in batches
        }
        for future in as_completed(asked):
            if not record(asked[future], *future.result()):
                break
    finally:
        # On an interrupt, batches not yet started are dropped, not waited for.
        pool.shutdown(wait=False, cancel_futures=True)
    return counts


def env_key(name: str, env_file: Path) -> str:
    if os.environ.get(name):
        return os.environ[name]
    for line in env_file.read_text().splitlines():
        if line.startswith(f"{name}="):
            return line.split("=", 1)[1].strip().strip('"')
    raise KeyError(name)
