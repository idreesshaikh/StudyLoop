# Recorders beyond gaze and screen

Coding agents, IDEs, browsers and other tools that add evidence to a session, and how to add a recorder.

## Coding agents

Name the folder participants run coding agents in (`--agent-project DIR`, or `agent_project` in `[capture]` of `config.toml`; in StudyGaze, **Folder…** beside **Coding agents**). `stop` and `recover` then import the Claude Code and Codex conversations held there during the recording into `agent/transcripts.jsonl` and `agent/transcript.md`. `agent_content` follows StudyLoop's policies: `metadata-only`, `redacted` or `full`. Reasoning text is never imported, and known secret patterns are masked. Review any kept text before sharing. `studytrace agent-transcripts` imports a session again.

Logs are read from `~/.claude`, `~/.codex`, `$CLAUDE_CONFIG_DIR`, `$CODEX_HOME` and any folder listed in `agent_logs`. With the participant's consent, `agent_keep_raw = true` also copies the raw logs into `agent/raw/`, unfiltered: Claude Code's include the account's and organisation's IDs; Claude Code deletes its own after 30 days by default. When no conversation is found, `stop` says so: that does not show that no agent was used.

For Claude Code, prompts count only what the participant sent, including a prompt sent while a command ran, at the time it was sent. A lead agent's instructions to its helpers are counted apart. Each tool call records whether it succeeded, failed, or was stopped or refused by the participant, and interrupts are recorded as such. Four scripted sessions gave exactly what was sent: 5 prompts, 7 tool calls, 1 failure, 1 interrupt. For Codex, prompts, replies, tool calls and interrupts are imported; whether a Codex command failed is not read yet, so its `success` is null.

To record while the session runs, StudyAgent (a separate tool) reads the telemetry that Claude Code, Codex and Gemini CLI export. Run `studyagent record --follow recordings/P01/S01` and start the agent with the settings it prints. It adds what the logs lack: who allowed each tool call, and tokens, cost and latency per request. It writes `studyagent-live/` under the recorder contract, so its rows reach the timeline and the StudyLoop export with no step here. StudyTrace's own tables count a prompt that both saw once; the StudyLoop export holds both, each under its source.

When the StudyLoop protocol sets reasoning `on` or `off` for the session's condition, `stop` and `audit` compare it with the transcripts, and say when replies show reasoning although it was off, or none although it was on. A log without reasoning doesn't prove that it was off.

## Other recorders

Any folder in a session with a `recorder.json` is read without code changes: a browser extension, an editor plugin or a hook of your own. The folder is named after the recorder and holds Study Event files; the two formats are StudyLoop's JSON Schemas, copied in `src/studytrace/contract/` (StudyLoop's documentation, **Reference → Add a recorder**, explains them). StudyTrace never runs a recorder's code.

At `stop`, each event goes on the timeline under the recorder's name, with its type and the numbers, true/false values and, from a `metadata-only` recorder, single words of its payload. Every problem is listed: an invalid manifest, a row that breaks the format or belongs to another session, a sequence gap, a folder of events without a `recorder.json`. `studytrace timeline P01 S01` reads a folder added after the session stopped. StudyTrace writes `recorder.json` for its own `agent/` folder; StudyCode writes one in `vscode/` when it follows a recording.

### ActivityWatch

[ActivityWatch](https://activitywatch.net) records the front window, idle time, browser tabs and, through plugins, what is edited in VS Code, JetBrains IDEs, Vim, Neovim, Emacs, Zed and other editors ([list of watchers](https://docs.activitywatch.net/en/latest/watchers.html)). With it running on the participant's computer, StudyTrace imports its record of the session through ActivityWatch's local API:

```sh
studytrace activitywatch P01 S01 --content metadata-only   # after stop; or set capture.activitywatch to import at stop
```

Every watcher's events in the session window go to `activitywatch/events.jsonl`; an event that began before the session or ran past it is cut to the session. `metadata-only` keeps app names, idle status, the editor's language and the site of each tab, and no window titles, addresses or file paths. `redacted` adds them with words and known secrets masked; `full` keeps them, with the home folder shortened to `~` and file paths relative to the project. ActivityWatch keeps its own copy of everything: the participant's consent should cover it, and its data should be deleted from the computer as the study's rules say. Its [API](https://docs.activitywatch.net/en/latest/api/rest.html) is documented as still changing, so check an import after updating ActivityWatch.

## Extending

The folders that predate the recorder contract (`browser/`, `agent/`, `vscode/`) have their own adapters in `src/studytrace/plugins.py`. A new recorder needs only its folder.
