# Contributing

Keep changes focused and preserve protocol, capture, approval, access, and export
contracts. Read the [architecture](docs/develop/architecture.md),
[design decisions](docs/develop/decisions.md) and [scope and limits](docs/reference/scope.md)
before proposing a feature.

| Folder | What it holds |
| --- | --- |
| `platform/`, `middleware/` | StudyLoop Web and its server |
| `protocol/`, `analysis/`, `metrics/` | the study protocol, the planning and analysis, and code metrics |
| `templates/` | the study designs researchers start from |
| `extension/` | StudyCode, for VS Code |
| `agent-capture/` | importer of coding-agent transcripts for StudyCode studies |
| `studygaze/` | StudyGaze, with StudyBrowser in `browser-extension/` |
| `studytrace/`, `studyagent/` | StudyTrace and StudyAgent |
| `docs/`, `brand/`, `scripts/` | the guide, the icons, and [development tools](scripts/README.md) |

## Reporting a problem

[Open an issue](https://github.com/idreesshaikh/StudyLoop/issues/new/choose) with what you did,
what you saw and the version. **Never attach a recording, a participant's screen or a coding
agent's transcript or telemetry**: they can show source code, personal data and account IDs.
Reproduce the problem with the example study or a simulated session
(`STUDYTRACE_SIMULATE=synthetic`) instead.

## The web app, server and StudyCode

Use Python 3.12, Node.js 22.13+ or a newer LTS release, and uv.

```bash
uv sync --all-packages --group docs --frozen
npm --prefix platform ci
npm --prefix extension ci
npm --prefix platform exec -- playwright install chromium
```

To run StudyLoop from its source as researchers run it, build the web app once and use the
same command, here with a folder of its own:

```bash
npm --prefix platform run build
uv run --no-sync studyloop --folder /tmp/studyloop-dev
```

To change the web app, run the API and Vite in separate terminals, then open
<http://localhost:5173>. Copy `.env.example` to `.env.local` first if you have none.

```bash
MIDDLEWARE_API_ONLY=1 uv run --no-sync --env-file .env.local python -m middleware
npm --prefix platform run dev   # in a second terminal
```

The web app reloads when its code changes; restart the server after Python
changes. [Scripts](scripts/README.md) lists the tools for testing the design conversation.

Run checks for the code you change. CI checks the whole workspace:

```bash
uv run --no-sync ruff check .
uv run --no-sync python scripts/check_workspace_config.py
uv run --no-sync pytest -n auto --dist loadfile --cov --cov-report=term-missing --cov-fail-under=79
uv run --no-sync coverage report --include='metrics/src/*' --fail-under=95
npm --prefix platform run check
npm --prefix extension run check
uv run --no-sync mkdocs build --strict
```

`uv run --no-sync python scripts/verify.py` runs these gates and records
versions and logs. See [verification](docs/develop/verification.md),
[frontend development](platform/docs/development.md), and
[extension development](extension/docs/development.md).

## StudyGaze, StudyTrace and StudyAgent

StudyGaze and StudyTrace need a Mac with Apple silicon or Linux with an Intel or AMD processor, and
Python 3.10 because Tobii's software does. No tracker is needed: the tests use made-up sessions.

```bash
studytrace/setup.sh                                            # once
cd studytrace
.venv/bin/python -m pytest -q tests

cd ../studygaze
npm ci && npm --prefix browser-extension ci
export PYTHONPATH="$PWD/../studytrace/src:$PWD" STUDYTRACE_PYTHON="$PWD/../studytrace/.venv/bin/python"
npm run typecheck && npm --prefix browser-extension run typecheck && npm test
"$STUDYTRACE_PYTHON" -B -m pytest -q tests/*.py

cd ../studyagent
../studytrace/.venv/bin/python -m pytest -q tests
```

- **A change keeps recordings comparable.** Say what it changes for the participant or in a
  session's folder, and add a test that fails without it.
- **Copies stay equal.** StudyGaze and StudyTrace carry the recorder schemas of `protocol/`,
  and StudyGaze the questionnaires of `platform/src/questionnaire/`. Change the original and
  copy it; the tests compare them.
- **A new recorder needs no code here.** It writes its own folder in the
  [recorder format](docs/reference/recorders.md).
- **A new coding agent** for StudyAgent needs its settings in `connect.py` and an adapter in
  `agents.py`. Try it against the real agent and note the version in its README.

## Implementation contracts

- `protocol/` owns schemas and deterministic derivations; `analysis/` consumes
  protocol data without accessing middleware storage.
- `middleware/` owns API, persistence, and provider orchestration. Keep route
  handlers thin and reusable rules in service modules.
- `platform/` renders server state. Its protocol preview is advisory; server
  validation and researcher approval remain authoritative.
- Preserve study attribution, participant and session identity, producer,
  sequence, timestamps, and schema versions throughout capture and export.
- Test contract and statistical changes with meaningful synthetic cases,
  including missing data. Keep simulated observations separate from findings.
- Researchers approve consequential choices: a model may propose a change but
  never bypass protocol validation, and a cited source must resolve to a
  retrieved record.
- A StudyCode signal of AI use has no measured error rate. Never describe it as proof that
  somebody did or didn't use AI.
- The calibration of these signals runs on a fixed build: change `extension/` and
  `agent-capture/` only for a reason given in the pull request.
- When retiring a feature, keep existing protocol fields and database records
  readable; don't delete them only to shrink the code.

Changes that fix, secure, document or make StudyLoop accessible or reproducible are
welcome. Before you add something new, open an issue that says which problem of
researchers it solves. A new [recorder](docs/reference/recorders.md),
[study design](docs/reference/designs.md) or
[venue of the literature library](docs/reference/literature-library.md) needs no change to
StudyLoop's code.

## Releases

Researchers install a single wheel, `studyloop`, which holds the server, the built web app,
the guide and the templates.

```bash
uv run --no-sync python scripts/build_release.py
```

builds it, installs it in a fresh environment and starts it there. To publish a version,
set it in `pyproject.toml` and push the tag `v` followed by it. The release workflow runs
every check, builds StudyLoop, StudyTrace, StudyAgent and StudyCode and attaches them to a
GitHub release. To put the wheels on PyPI, start the **PyPI** workflow with that tag.

## Public repository boundary

Commit source, tests, small synthetic fixtures, and maintained documentation.
Keep participant records, consent materials, interview sources, personal paths,
credentials, research administration, paper drafts, generated reports, and
builds outside the public tree. Private working material belongs in approved
storage; `.research-artifacts/` is ignored by Git.

Check screenshots for account details, local paths, recent files, and hostnames.
Use generic identities in examples. Preserve license notices, source attribution,
and identifiers required by published integrations.

## Pull requests

Describe the problem, resulting behavior, and checks run. Explain compatibility
or dependency changes and update relevant documentation. Update StudyCode's changelog
for extension changes. Do not lower coverage floors to pass a change.

Use [private reporting](SECURITY.md) for vulnerabilities. Contributions are
offered under the [MIT License](LICENSE); preserve existing attribution notices.
