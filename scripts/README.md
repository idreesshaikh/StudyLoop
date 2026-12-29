# Scripts

Run each from the repository root with `uv run --no-sync python scripts/NAME`;
`--help` lists its options.

## Development

| Script | What it does |
|---|---|
| `verify.py` | Runs every offline check and records what was checked ([verification](../docs/develop/verification.md)) |
| `build_release.py` | Builds the wheel that researchers install, installs it in a fresh environment and starts it there |
| `check_workspace_config.py` | Checks that every package is covered by the workspace and every setting is documented; run by CI |
| `mirror_studygaze.py` | Writes the repository that holds only StudyGaze, StudyTrace and StudyAgent, from the last commit here |
| `docs_screenshots.mjs` | Takes the pictures in the documentation from the example study; run with `node` |

## The design conversation

These use the model in the environment, for example with
`uv run --no-sync --env-file .env.local python scripts/NAME`. All people and messages in
them are made up: the results are regression checks, never evidence about researchers.

| Script | What it does |
|---|---|
| `check_understanding.py` | Compares what a model notes from 36 messages with what a careful person would; about 36 requests a model |
| `rehearse_chat.py` | Lets 16 simulated researchers talk to a running server and checks the plan each ends up with |
| `rehearse_chat.py --people scripts/rehearsals/chat/published.json` | The same with the questions of ten published human-AI studies; the plan is compared with what the authors did |
| `check_design_models.py` | Checks that a model's replies can be compiled into a protocol |

## Literature and designs

| Script | What it does |
|---|---|
| `corpus_harvest.py` | Refreshes the paper index in `docs/papers/`, which seeds MeasureMap, by following citations from its list |
| `mine_templates.py` | Finds designs that recur in the literature library (`templates/drafts/`) |
| `evaluate_retrieval.py` | Scores the library's search against an independently judged set |

## Research kits

These reproduce the studies that evaluate StudyLoop itself. Each writes only to
git-ignored folders.

| Script | What it does |
|---|---|
| `measure_mapping.py` | Builds, labels and evaluates the MeasureMap dataset and drafts evidence maps ([measure mapping](../docs/develop/measure-mapping.md)) |
| `measure_mapping_kev.py` | Trains and scores the MeasureMap Kev model; runs with Kev's own interpreter |
| `measure_mapping_encoder.py` | Fine-tunes the encoder baseline MeasureMap is compared with |
| `evaluate_research.py` | Freezes and checks evidence-mapping evaluations, keeping synthetic labels out of findings |

The AI-use calibration measures how often StudyCode's AI-use signals are right.
Its materials stay private; only their hashes are committed
(`docs/calibration-freeze.json`), so these scripts stay where the frozen
procedure names them. They were frozen before the rename and still call the
extension by its former name, TERN:

| Script | What it does |
|---|---|
| `calibration_session.py` | Runs each calibration session the same way |
| `calibration_order.py` | Prints the frozen, shuffled session order |
| `calibration_drive.cjs`, `rehearsals/` | Drive a real VS Code window through scripted rehearsals and compare the runs |
| `instrument_version.py` | Prints the StudyCode build a session ran on |
| `freeze_calibration.py` | Freezes the private materials by committing their hashes |
| `run_calibration.py` | Turns the labelled sessions into the verification-limit matrix |
