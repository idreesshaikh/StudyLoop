"""The settings that point a coding agent at StudyAgent, for the participant's terminal or the agent's config.

Each agent is set to send only what the content policy keeps, so under 'metadata-only' no prompt text leaves the
agent at all; StudyAgent drops text anyway if an agent sends it. Nothing here changes a file: the researcher pastes
the lines into the terminal the participant uses, or passes them when starting the agent.
"""

from __future__ import annotations

import json
import shlex

from .copilot import DEFAULT_FILE

AGENTS = ("claude", "codex", "gemini", "copilot")


def claude_env(port: int, token: str | None, policy: str) -> dict:
    """Claude Code's variables (code.claude.com/docs/en/monitoring-usage). Content flags follow the policy."""
    text = "0" if policy == "metadata-only" else "1"
    env = {
        "CLAUDE_CODE_ENABLE_TELEMETRY": "1",
        "OTEL_LOGS_EXPORTER": "otlp",
        "OTEL_METRICS_EXPORTER": "none",
        "OTEL_EXPORTER_OTLP_LOGS_PROTOCOL": "http/json",
        "OTEL_EXPORTER_OTLP_LOGS_ENDPOINT": f"http://127.0.0.1:{port}/v1/logs",
        "OTEL_LOGS_EXPORT_INTERVAL": "1000",
        "OTEL_LOG_USER_PROMPTS": text,
        "OTEL_LOG_ASSISTANT_RESPONSES": text,
        "OTEL_LOG_TOOL_DETAILS": text,
    }
    if token:
        env["OTEL_EXPORTER_OTLP_LOGS_HEADERS"] = f"x-studyagent-token={token}"
    return env


def codex_otel(port: int, token: str | None, policy: str) -> str:
    """The same settings as an [otel] table for ~/.codex/config.toml, for a lab computer set up once."""
    headers = f', headers = {{ "x-studyagent-token" = "{token}" }}' if token else ""
    return (
        "[otel]\n"
        f'exporter = {{ otlp-http = {{ endpoint = "http://127.0.0.1:{port}/v1/logs", protocol = "json"{headers} }} }}\n'
        'metrics_exporter = "none"\n'
        f"log_user_prompt = {'false' if policy == 'metadata-only' else 'true'}"
    )


def codex_options(port: int, token: str | None, policy: str) -> list[str]:
    """Codex's -c overrides ([otel] in its config reference). Codex sends tool arguments and output whatever
    log_user_prompt says; StudyAgent drops them under 'metadata-only'."""
    headers = f',headers={{"x-studyagent-token"="{token}"}}' if token else ""
    exporter = f'otel.exporter={{otlp-http={{endpoint="http://127.0.0.1:{port}/v1/logs",protocol="json"{headers}}}}}'
    prompts = "false" if policy == "metadata-only" else "true"
    return [
        "-c",
        exporter,
        "-c",
        'otel.metrics_exporter="none"',
        "-c",
        f"otel.log_user_prompt={prompts}",
    ]


def gemini_env(port: int, token: str | None, policy: str) -> dict:
    """Gemini CLI's variables (docs/cli/telemetry.md), all read by Gemini CLI 0.70.0, whose requests carried the
    token (12-24). Its prompt logging is on unless turned off, so it is always set here."""
    env = {
        "GEMINI_TELEMETRY_ENABLED": "true",
        "GEMINI_TELEMETRY_TARGET": "local",
        "GEMINI_TELEMETRY_OTLP_PROTOCOL": "http",
        "GEMINI_TELEMETRY_OTLP_ENDPOINT": f"http://127.0.0.1:{port}",
        "GEMINI_TELEMETRY_LOG_PROMPTS": "false" if policy == "metadata-only" else "true",
    }
    if token:
        env["GEMINI_TELEMETRY_OTLP_HEADERS"] = f"x-studyagent-token={token}"
    return env


def copilot_env(path, policy: str) -> dict:
    """Copilot CLI's variables (`copilot help monitoring`): every span into the file StudyAgent reads. Copilot does
    not send telemetry to an http:// address, so it writes a file instead; the port and token play no part."""
    return {
        "COPILOT_OTEL_EXPORTER_TYPE": "file",
        "COPILOT_OTEL_FILE_EXPORTER_PATH": str(path),
        "OTEL_INSTRUMENTATION_GENAI_CAPTURE_MESSAGE_CONTENT": "false" if policy == "metadata-only" else "true",
    }


def lines(agent: str, port: int, token: str | None, policy: str, form: str = "shell", copilot_file=None) -> str:
    """What to paste for one agent: shell exports, a settings JSON (Claude Code), or a command line or config.toml
    table (Codex)."""
    if agent == "claude":
        env = claude_env(port, token, policy)
        if form == "json":  # for `claude --settings '<this>'`, which leaves the participant's own settings alone
            return json.dumps({"env": env}, separators=(",", ":"))
        return "\n".join(f"export {k}={shlex.quote(v)}" for k, v in env.items())
    if agent == "codex":
        if form == "toml":
            return codex_otel(port, token, policy)
        return "codex " + " ".join(shlex.quote(part) for part in codex_options(port, token, policy))
    if agent == "gemini":
        return "\n".join(f"export {k}={shlex.quote(v)}" for k, v in gemini_env(port, token, policy).items())
    if agent == "copilot":
        env = copilot_env(copilot_file or DEFAULT_FILE, policy)
        return "\n".join(f"export {k}={shlex.quote(v)}" for k, v in env.items())
    raise ValueError(f"unknown agent {agent!r}; one of {', '.join(AGENTS)}")
