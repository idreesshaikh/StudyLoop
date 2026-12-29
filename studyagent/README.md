<p align="center">
  <img src="https://raw.githubusercontent.com/idreesshaikh/StudyLoop/main/studyagent/assets/icon.svg" alt="" width="96" height="96">
</p>

<h1 align="center">StudyAgent</h1>

StudyAgent records what a study participant and their terminal coding agent did, while it happens. It needs no
agent plugin and no wrapper. It reads the telemetry the agents already export: Claude Code, Codex and Gemini CLI
send OpenTelemetry logs over HTTP/JSON, and GitHub Copilot CLI writes OpenTelemetry spans to a file. It keeps what a
study needs, drops what identifies the participant, and writes Study Event v6 rows into the session folder.

It runs on its own, or next to a StudyGaze or StudyTrace session, which then shows its events on the timeline
and exports them to StudyLoop. It uses only Python's standard library (3.10 or later).

## What it records

| Event type | From | Fields |
|---|---|---|
| `agent_session_meta` | the first record of each agent session | agent, version, terminal; Codex adds model, approval and sandbox settings |
| `agent_turn` | prompt, response, interrupt | role (participant or assistant), chars, queued (typed mid-turn), command, model; Copilot adds mode, and an interrupt's reason |
| `tool_decision` | each permission decision | tool, decision, decidedBy (Claude Code: config, hook, user_temporary, user_permanent, user_reject, user_abort; Codex: Config, User, AutomatedReviewer), permissionMode; Copilot: decision (approved, denied-interactively-by-user, denied-by-permission-request-hook, denied-no-approval-rule-and-could-not-request-from-user) and permissionKind (shell, write, read, url, mcp) |
| `tool_call` | each finished tool run | tool, success, durationMs, input and output bytes, errorType |
| `agent_api_request` | each model request | model, purpose, input/output/cache/reasoning tokens, costUsd (Claude Code) or aiCredits (Copilot), durationMs, firstTokenMs, status (failed, refused, cancelled) |
| `agent_mode_change` | Claude Code permission mode | before, after, trigger |
| `agent_compaction` | Claude Code, Gemini CLI, Copilot | tokens before and after; Copilot marks a truncation |
| `agent_helper_done` | Claude Code | a subagent finishing |
| `agent_turn_end` | Codex, Copilot | the turn's cost (USD or AI credits), interrupted |

A request or tool run made for a helper rather than for the participant's conversation is marked `helper: true`.
Examples are Claude Code's session title, quota check and subagents, Codex's automatic reviewer, Gemini CLI's
`utility_*` calls, and Copilot's subagents (the `task` tool's call is the participant's; the subagent's work is a
helper's). In Codex's code mode the model runs a script (the `exec` tool) that calls other tools; both are
reported, and the script's calls are marked `nested: true`. Values such as `decision` are the agent's own words.
Every row carries `agentSession`, a per-recording number for the agent session. The agent's own
session ID is not kept.

## What it never keeps

Claude Code and Codex attach the user's e-mail, account and organisation IDs to every record. Codex adds the
computer's name, and Gemini CLI the e-mail of its Google sign-in and an installation ID. Copilot CLI attaches a
pseudonymous user ID, its skills list and, inside a repository, the repository's address, branch, commit and
organisation. StudyAgent reads only the fields listed above, so these never reach the file. `studyagent check` fails
a recording that holds any of them.

Text is kept according to `--policy`:

- `metadata-only` (default): no text. The agents are also told not to send prompt text. Codex still sends tool
  arguments and output; StudyAgent drops them.
- `redacted`: prompts, replies, tool arguments and output, at most 20,000 characters each, masked before they are
  cut: private keys (also ones cut off before their end), GitHub, GitLab, npm, Hugging Face, OpenAI, Anthropic,
  Stripe, Slack, Google and AWS keys, JWTs, bearer and basic credentials, passwords in URLs, and e-mail addresses.
  StudyTrace masks the same shapes, except e-mail addresses.
- `full`: the same text, unmasked.

A recording keeps the policy it started with. Restarting with another policy into the same folder is refused.

## Install

```sh
uv tool install "git+https://github.com/idreesshaikh/StudyLoop#subdirectory=studyagent"
```

## Use

```sh
# Next to a StudyGaze or StudyTrace session: starts when it starts recording, stops when it stops.
studyagent record --follow recordings/P01/S01

# On its own.
studyagent record --out recordings --participant P01 --session S01 --condition ai --task T1
```

`record` prints the settings for each agent, with a random token that the agent must send. The agent is started
with these settings in the participant's terminal. To print them again:

```sh
studyagent connect claude --token <token>                # shell exports
claude --settings "$(studyagent connect claude --token <token> --format json)"   # leaves their settings alone
studyagent connect codex --token <token>                 # a codex command line with -c options
studyagent connect copilot                               # shell exports: the file Copilot writes
studyagent connect gemini --token <token>
```

GitHub Copilot CLI does not send telemetry to an `http://` address, and it exports spans rather than log records, so
it is not sent to the receiver. It writes its spans to `~/.studyagent/copilot-otel.jsonl` (or `--copilot-file`, which
`connect` and `record` make absolute, as Copilot needs). `record` reads the whole file every half second, also what
was written before it started: the session's time window keeps only what happened in the session, so a recorder
restarted into the same folder misses nothing. When it stops, it reads the file to the end and empties it, so the raw
spans do not stay on the computer. It empties only a regular file that holds Copilot's spans, never a link, and
leaves the file when some of it could not be saved. Two recordings cannot read one file (`<file>.lock`); give each
its own `--copilot-file`.

A Copilot turn reaches the folder when the turn ends (Copilot writes a turn's own span last, within about five
seconds), with each row dated when it happened; after a stop `record` waits six seconds for it. A turn still running
at the stop is recorded without its prompt, which Copilot writes only with the turn's own span, and a subagent's
work in it is not marked `helper`. Copilot keeps a model request's span open while the tools it asked for run,
approvals included, so StudyAgent ends the request where the first of those tools starts: `durationMs` is the
model's time, not the participant's. Copilot reports a permission decision only when someone was asked: a tool
allowed by `--allow-tool` or `--allow-all-tools` has no `tool_decision`. A shell command that exits with an error is
a tool call that worked (`success: true`); its output, when text is kept, holds the exit code.

Claude Code takes the exporter only from its environment or from `--settings`, not from a project's
`.claude/settings.json`. Stop the recording with Ctrl-C. A follow-mode recording stops when its session marks its end. A
`session.json` that is missing or unreadable ends it only on the third reading in a row, half a second apart.
Nothing timed after the host's end is written, however late the recorder notices.
Records sent in the six seconds after the stop are still read. Rows timed outside the session are dropped and
counted, as are rows dated more than a minute after they arrived (a wrong clock). Afterwards:

```sh
studyagent check recordings/P01/S01     # counts by type, and any gap, unreadable row, identity, attribute or text leak
```

### On a lab computer

A participant who opens a new terminal starts the agent without the exports above, and that agent is not recorded.
To prevent this, set the agents once for the study account, and give `record` the same `--token` every time:

- Claude Code: merge the `env` of `studyagent connect claude --token <token> --format json` into
  `~/.claude/settings.json`. Claude Code reads the exporter from user settings (checked), not from a project's
  `.claude/settings.json`.
- Codex: add the `[otel]` table from `studyagent connect codex --token <token> --format toml` to
  `~/.codex/config.toml`.
- Copilot CLI: add the lines of `studyagent connect copilot` to the account's shell profile (`~/.zshrc`). Between
  recordings Copilot keeps writing the file, with text if the policy sends it. The next recording keeps only what
  falls inside its session, and empties the file when it stops.

While a recording runs, every agent this account starts is recorded, in any folder. Between recordings nothing
listens on the port, so nothing is recorded.

The receiver listens on the loopback address only (default port 4319, next to OTLP's 4318). It accepts OTLP/HTTP
JSON, plain or gzip, with a length or chunked, up to 16 MiB unpacked, and answers metrics and traces with 200
without keeping them. Protobuf is refused with 415; every agent above can send JSON. The token is checked before a
body is read. At most 32 connections are served at once, and one that sends nothing for 30 seconds is closed. A
batch that is malformed in part keeps its readable records; one that cannot be saved is refused with 503 and
written whole when the agent sends it again.

## The folder

```text
recordings/P01/S01/studyagent-live/
  recorder.json      what it captures and the content policy (the recorder contract, version 1)
  events.jsonl       Study Event v6 rows: seq from 0 without gaps, ts inside the session, source studyagent-live
  .state.json        numbering, agent-session state and the start, so a restarted recorder continues where it stopped
  .lock              held while a recorder writes the folder
```

Files are created with mode 0600 and appended with fsync, a batch at a time: when the disk fails part-way, the file
is cut back and nothing is numbered, so seq has no gap and no row is written twice. A row cut off by a crash is
closed, takes no number, and is reported by `check`. One StudyAgent records a folder at a time (`.lock`), and the
port is taken before the folder is touched. Recording alone into the same folder again keeps the first start time,
so `mono` does not jump; the condition and task must be the same. In follow mode, the participant, session ID, start time, condition and task come from the
host's `metadata.json` and `studygaze-study.json`. A session that has already stopped, or that names another
session, is refused.

## How it relates to StudyTrace's `agent/` folder

StudyTrace's `agent/` folder imports the agent's transcript after the session, and its hooks log turns as they
happen. StudyAgent adds what only telemetry has:

- who decided each permission;
- tokens, cost and latency per request;
- requests made for helpers;
- Gemini CLI and GitHub Copilot CLI, which StudyTrace does not import.

Both write `agent_turn` and `tool_call` with the same meaning. If both run in one session, each turn is in both
sources (`studytrace-agent*` and `studyagent-live`). Pick one source per analysis.

## Checked against

- Claude Code 2.1.357, run end to end: in `-p` mode, through environment exports and through `--settings`, and
  interactively in a terminal, where the participant's conversation is `repl_main_thread`.
  The framework's scripted agent test was run twice against it. The test has 5 prompts, 7 tool calls, 1 failure and
  1 interrupt; StudyAgent recorded every prompt and every tool call. Claude Code sends nothing for an interrupt during
  a tool run, so that call is recorded as a failed one. Where interrupts matter, also import the transcript
  (StudyTrace's `agent/`), which marks them.
- Codex CLI 0.180.0, run end to end with `codex exec` (model gpt-6-luna). The fixtures in `tests/fixtures/` hold a
  successful run with a tool call and failed runs, with identities replaced. Codex's own reply event
  (`codex.agent_response`) is read when it comes. It did not come in these runs, so Codex replies show as requests.
- GitHub Copilot CLI 1.0.80, run end to end with `-p` and over its Agent Client Protocol. In a six-turn session every prompt, approval,
  refusal and tool call was recorded, and the interrupt during a running command came as an interrupt with its
  reason (`user_initiated`). A subagent's model call and tool call were marked helper. `tests/fixtures/` holds the
  spans, with identities replaced. Copilot's attribute names are from these records and its runtime
  (`prebuilds/darwin-arm64/runtime.node`).
- Gemini CLI: from its telemetry source (`packages/core/src/telemetry`, read 2026-12-24), tested against records
  built in that shape. Gemini CLI 0.70.0's own bundle reads every variable `connect gemini` sets and, with
  `http`, sends OTLP as JSON to `<endpoint>/v1/logs`. Run with those settings (12-24), it sent its metrics with the
  token, and StudyAgent accepted all 31 requests; it then stopped at its Google sign-in, which had expired, so no
  turn has been recorded from a real Gemini session yet. Gemini sends a reply's text only
  when prompts are logged. Under `metadata-only` its replies therefore show as requests, not as `agent_turn`
  responses.

```sh
PYTHONPATH=src python -m pytest -q tests
```

StudyAgent is MIT-licensed ([LICENSE](https://github.com/idreesshaikh/StudyLoop/blob/main/studyagent/LICENSE)); to cite it, see [CITATION.cff](https://github.com/idreesshaikh/StudyLoop/blob/main/CITATION.cff). How to report a problem or add an agent: [CONTRIBUTING.md](https://github.com/idreesshaikh/StudyLoop/blob/main/CONTRIBUTING.md).
