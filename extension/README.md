<p align="center">
  <img src="media/icon.png" alt="" width="64" height="64">
</p>

<h1 align="center">StudyCode</h1>

StudyCode is the VS Code extension of the study framework. It runs the sessions
of a [StudyLoop](../README.md) study in VS Code, with consent, the protocol's
questions and content-free editor events, written to local JSONL and optionally
sent to the study server. It also records VS Code beside a StudyGaze or
StudyTrace recording.

## Install

Download `studycode-1.0.0.vsix` from the
[releases page](https://github.com/idreesshaikh/StudyLoop/releases/latest).
In VS Code, select **Extensions: Install from VSIX…**, then choose the file.
StudyCode is distributed through GitHub Releases rather than the Marketplace.

## Connect and run

1. Obtain a participant link from the researcher.
2. Open it or run **StudyCode: Connect to Study** and paste the connection
   string. Review the study, assignment, and capture configuration.
3. Run **StudyCode: Start Study Session**. Recording starts only after the
   participant confirms the preflight disclosure and consent.
4. Work normally. Use the status-bar timer to pause, resume, log fatigue, or
   finish the session.
5. Complete any configured debrief. Local recording and delivery status remain
   visible in the sidebar.

Linked sessions use the server-issued identity and assignment. Inspect the
preflight rather than relying on editable local defaults. See
[session instructions](../docs/extension/using.md) and
[study configuration](docs/configuring-a-study.md).

## Beside a StudyGaze or StudyTrace recording

Open the task folder in VS Code and switch on **VS Code** in StudyGaze. When the
recording starts, VS Code asks whether to record it: choose **Start**. (With
`studytrace start --vscode`, run **StudyCode: Follow a StudyGaze or StudyTrace
Recording** and choose the session folder, such as `recordings/P44/S01`.)
StudyCode writes the session's
`vscode/events.jsonl`: window focus, the caret and the visible lines, the sizes
of edits, pastes and saves, attention to regions of code, and AI suggestions
accepted or dismissed, for files in every language, each named by an anonymous
number (`doc-1`). It shows no questions or prompts, stops when the recording
stops, and follows one recording once. StudyTrace puts the events on the
session's timeline.

## Try it locally

Build the extension and open the sample workspace from the repository root:

```bash
npm --prefix extension ci
npm --prefix extension run compile
code --extensionDevelopmentPath=extension extension/examples/studycode-lab
```

The [sample workspace](examples/studycode-lab/README.md) uses generic demo values
and disables HTTP forwarding. Its `.study-data/` output stays local.

## Capture and limitations

- Session timing, editor activity, edit shapes, and configured surveys carry
  participant, condition, session, sequence, and schema information.
- StudyCode does not record source text, keystrokes, or clipboard contents. Optional
  external transcript and snapshot tools have separate privacy policies.
- Edit-origin, attention, and stuck signals are heuristics. They can miss or
  misclassify activity and do not establish gaze, comprehension, or AI use
  outside the capture boundary.
- Local JSONL and HTTP retries support delivery recovery. Inspect integrity
  and send status before treating a session as complete.
- The legacy debrief is adapted and is not standard NASA-TLX. Versioned
  instruments retain their declared wording and scoring.

See [captured data](../docs/extension/captured-data.md),
[privacy](../docs/extension/privacy.md), and
[measurement mechanisms](docs/adaptation-notes.md).

## Development

From `extension/`:

```bash
npm ci
npm run check
npm run package
```

Checks include types, lint, formatting, and tests. Packaging produces an
installable `.vsix`. See [development](docs/development.md),
[validation](docs/validation.md), and [troubleshooting](docs/troubleshooting.md).

Settings, commands and events keep the identifier `tern` (`tern.*`, event
source `tern`), the name StudyLoop's protocols and stored data use for this
extension. Code is available under the [MIT License](LICENSE).
