# Coding agents

With **Coding agents** on in **New Session**, StudyGaze keeps what participants do with Claude Code and Codex. Choose the
folder the agents run in with **Folder…**: one made for the task, never a home folder. When the recording stops, every
conversation held there meanwhile is saved in the session's `agent/` folder, with the time of each prompt, reply, tool
call and interrupt. Participants must have agreed to this as well as to the screen video.

`agent_content` in StudyTrace's `config.toml` says how much is kept: `metadata-only` (times and sizes, no words),
`redacted` or `full`. What the model reasoned is never kept.

The logs don't say who allowed a tool call, nor what a request cost. StudyAgent does, and it also reads Gemini CLI and
GitHub Copilot CLI: run it beside the recording. StudyTrace's `docs/recorders.md` describes both.
