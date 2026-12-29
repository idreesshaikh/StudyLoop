# Changelog

All notable changes to StudyCode are documented here.
The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/).

## [1.0.0] - 2026-12-29

The first release of StudyCode, the study framework's VS Code extension. It
grew out of TERN, StudyLoop's participant extension, whose history is in this
repository's git log.

### Added

- Running StudyLoop study sessions in VS Code: pairing with a connection
  string, consent before capture, settings fixed by the protocol, the
  protocol's questions, content-free editor events, crash recovery, and local
  JSONL with optional delivery to the study server.
- **StudyCode: Follow a StudyGaze or StudyTrace Recording** records VS Code
  into a running session's `vscode/events.jsonl`, in every language, with
  each file named by an anonymous number, and stops when the recording stops.
  StudyGaze asks for it when it starts a session that records VS Code.
  It replaces the separate StudyGaze IDE capture extension.
- **StudyCode: Disconnect from Study** (command and Session view row). It asks
  for confirmation, is refused during a session, and clears the credential,
  paired identity, frozen configuration and study-written settings.
- Pause, Resume and End actions in the Session view while a session runs, and
  the real upload state in the Data view.

### Changed

- The extension is `idreesrazak.studycode`, shown as StudyCode. Settings,
  commands and events keep the identifier `tern`, which StudyLoop's protocols
  and stored data use.
- `stuck_detected`, `stuck_response` and `hint_requested` record the file
  relative to the workspace, or as `external`, as the consent statement
  promises. They stored the full path on disk, which includes the
  participant's user name.
- The AI-reliance debrief item is asked in AI-assisted sessions, from their
  locked assignment.
