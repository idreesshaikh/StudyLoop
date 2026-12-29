# Measure mapping (MeasureMap)

MeasureMap labels paragraphs from published studies of developers working with
AI with the measures each paragraph reports and whether the study itself
collected them. It answers two questions: which measures this literature uses
and how many StudyLoop can capture, and whether a small open decision model can
map a paper's method text to StudyLoop's measure catalog better than the shipped
alias matcher (`protocol.measure_catalog.suggest_measures`).

Fixed before any model was tested: splits by paper (SHA-256 of the arXiv id;
60 % train, 15 % calibration, 25 % test), abstention thresholds fitted on the
calibration split only, and the criterion for offering a model in StudyLoop:
on test, a family micro-F1 at least 0.15 above the alias matcher's and at least
half of role decisions automated at a 10 % error budget.

## What the labels are, and are not

Labels are a **silver standard**: a majority vote of three large models from
three vendors (Mistral, Anthropic, OpenAI), with no human annotation. Every
score here is agreement with that consensus, not correctness, and is reported
with the inter-model agreement (Fleiss' kappa) beside it. Model labels cannot
promote a model to make decisions for researchers
([evidence evaluation](research-evaluation.md)); a model may only add unreviewed suggestions
that a researcher accepts or rejects. [Checking against people](#checking-against-people)
measures how often the consensus itself is right.

## Label scheme

Unit: one paragraph with its paper title and section heading.

- **role**: `used` (a measure this study collected), `discussed` (measures named
  only as background, related work, recommendations or future work), `none`.
- **families** (only for `used`, multi-label): 22 families (21 named and
  `other_measure`) in
  `analysis/src/analysis/measure_mapping/families.py`. How StudyLoop can capture
  each (`automatic`, `shipped_survey`, `declarable_survey`, `external`) follows
  from the measure catalog's `instrument` field, never from a model.

## Build the dataset

Every step caches under `.research-artifacts/measure-mapping/` (ignored) and is
safe to rerun. `--work DIR`, given before the step, keeps a whole run in another
folder.

```bash
uv run --no-sync python scripts/measure_mapping.py collect      # arXiv metadata + screen
uv run --no-sync python scripts/measure_mapping.py passages     # arXiv HTML -> passages
uv run --no-sync python scripts/measure_mapping.py label mistral
uv run --no-sync python scripts/measure_mapping.py label claude
uv run --no-sync python scripts/measure_mapping.py label codex
uv run --no-sync python scripts/measure_mapping.py consensus
uv run --no-sync python scripts/measure_mapping.py baselines
uv run --no-sync python scripts/measure_mapping.py coverage
```

`collect` and `label` send paper titles, abstracts and paragraphs of public arXiv
papers to the configured providers (`LLM_API_KEY` for Mistral, the logged-in
`claude` and `codex` CLIs). Nothing from studies run with StudyLoop is sent.
When a teacher returns no answer for 5 batches in a row, as happens at a usage
limit, labelling stops and says why; rerun the same command later and it labels
only what is still missing. `--workers` sends that many batches at once.

More training data comes from paragraphs of train papers that were never
sampled. `extra-passages` draws them (4,400 matching the measure lexicon and
1,600 others, round-robin across papers with a fixed seed). Claude and Codex
label every extra paragraph; Mistral labels only those where the two disagree on
role, or both say `used` with different families. Only there can a third answer
change the majority, so the labels equal those of the three-teacher majority:

```bash
uv run --no-sync python scripts/measure_mapping.py extra-passages
uv run --no-sync python scripts/measure_mapping.py label claude --extra
uv run --no-sync python scripts/measure_mapping.py label codex --extra
uv run --no-sync python scripts/measure_mapping.py label mistral --extra --disputed
uv run --no-sync python scripts/measure_mapping.py kev-export --soft --extra consensus
```

`kev-export` writes the train, calibration and test files Kev reads. `--soft`
gives the training rows the teachers' vote shares as targets (role shares over
all teachers; family shares among the teachers that said `used`); the extra
paragraphs keep hard targets, because most have only two answers. Calibration
and test are never extended.

The extra paragraphs also measure how much the sample undercounts: `coverage`
counts a paper's measures from at most eleven sampled paragraphs, so its counts
are lower bounds, and `coverage --extra` compares them with the counts once the
extra paragraphs are added.

## The Kev model

StudyLoop uses one model, `kev-measuremap`: the released
[Kev](https://github.com/jaredpalmer/kev)-0.6B checkpoint fine-tuned on the
soft, extended training file above. Kev runs in its own environment (a checkout
at commit `0a7b8d1`, `uv sync --frozen`), outside this repository, and weights
stay out of version control. `scripts/measure_mapping_kev.py` trains and scores
it with Kev's interpreter:

```bash
KEV=<kev-checkout>/.venv/bin/python
D=.research-artifacts/measure-mapping
export PYTORCH_MPS_HIGH_WATERMARK_RATIO=0.6 PYTORCH_MPS_LOW_WATERMARK_RATIO=0.5
$KEV scripts/measure_mapping_kev.py train --data $D/kev/train-soft-extra-consensus.jsonl \
  --base Qwen/Qwen3-0.6B-Base --init_from jaredpalmer/kev-0.6b \
  --lr 1e-4 --epochs 1 --batch 1 --accum 8 --max_state 1536 \
  --p_none 0 --p_none_distract 0 --p_distract 0 \
  --checkpointing 1 --seed 0 --device mps --out $D/models/kev-measuremap
$KEV scripts/measure_mapping_kev.py score --run $D/models/kev-measuremap \
  --data $D/kev/test.jsonl $D/kev/calibration.jsonl \
  --out $D/predictions/kev-measuremap.jsonl
uv run --no-sync python scripts/measure_mapping.py evaluate
```

Paragraphs run to 400 words, longer than Kev's 384-token training state, so
training and scoring admit states of up to 1,536 tokens. `evaluate` scores every
prediction file against the test labels and fits the abstention and family
thresholds on calibration; `recalibrate NAME` refits a temperature from the
logits a prediction file keeps.

What a run needs:

- **Memory.** Without `--checkpointing 1` the first batch needs more than 9 GB
  of GPU memory. The two watermark ratios stop PyTorch from letting GPU
  allocations exceed physical memory, whose swap can fill a nearly full disk.
- **Time.** On an M4 laptop one epoch over the 8,120 training rows takes about
  12 h awake; scoring takes about 1.8 s a paragraph. Keep the machine on mains
  power and awake (`caffeinate -s -w <pid>`): a LoRA run cannot resume.
- **Files.** Kev's trainer downloads its two models on first use; on a slow
  connection fetch them first and train with `HF_HUB_OFFLINE=1`. It refuses an
  output folder that already exists. Keep the checkout out of `/tmp`, whose
  clean-up can remove files the trainer reads only when it saves.
- **Reproducibility.** Training on Apple GPUs is not bit-reproducible: two runs
  with the same seed can score differently.

The trained model meets the criterion: on test, family micro-F1 0.717 against
the alias matcher's 0.024, with 98 % of role decisions automated at the 10 %
error budget. The baselines it is compared with are the majority class, the
alias matcher, lexicon rules, bag-of-words logistic regression
(`baselines`) and a fine-tuned ModernBERT-base encoder
(`scripts/measure_mapping_encoder.py`).

## Drafting an evidence map for a paper

The model is offered as an optional source of unreviewed suggestions. Serve it
exactly as it was evaluated, in fp32 with eager attention (`kev.serve`
otherwise uses bf16 on Apple GPUs), from a Kev checkout synced with
`--extra serve`:

```bash
cd <kev-checkout> && KEV_DTYPE=fp32 KEV_ATTN=eager \
  .venv/bin/python -m kev.serve --run <repo>/$D/models/kev-measuremap --port 8009
```

On an M4 laptop it answers in about 0.9 s a paragraph, and the server's memory
peaks at about 8 GB. `draft-map` then reads a paper's arXiv HTML and writes an
evidence map (the [evidence contract](evidence-mapping.md)) of the measures the
model finds:

```bash
uv run --no-sync python scripts/measure_mapping.py draft-map 2506.12347
```

Before drafting, it compares the server's `/v1/models` card with what `score`
recorded (`predictions/kev-measuremap.meta.json`; `--model NAME` picks another
evaluated model): the same run, unchanged weights (sha256), temperature, backend
and precision, and no truncated input. A mismatch or an unreachable server
drafts nothing. Restart the server after retraining, and pin a Hub model to a
revision (`owner/name@revision`). Only paragraphs MeasureMap could have sampled
are sent (25 to 400 words, outside references and acknowledgements).

A family is drafted when its probability reaches the threshold `evaluate`
fitted for it (0.5 for every family when `--role-threshold` is set by hand).
Paragraphs below the role threshold for a 10 % error budget, or whose request
fails or times out (`--timeout`, 60 s), produce nothing, and the summary counts
them. Every relation is `unreviewed`, carries the model's probability as
`extractionConfidence`, and leaves applicability `unknown`. The map names the
model, its weights digest, the Kev revision, temperature and thresholds;
`drafts/<id>.provenance.json` keeps them with the summary. Import the draft on
**Protocol**, with **Compare methods…** below **Similar studies**: unreviewed relations stay
insufficient evidence until a person reviews them, and a corrected map is
imported as a new `mapVersion` ([evidence workflow](evidence-workflow.md)).

## Checking against people

Agreement with the consensus says nothing about how often the consensus itself
is right. `human-kit` draws 200 test paragraphs (stratified by consensus role
and by whether the teachers were unanimous; at most four per paper) and writes
blind sheets for two coders, in a different order each, with guidelines that
carry the teachers' scheme and rules word for word:

```bash
uv run --no-sync python scripts/measure_mapping.py human-kit
# two people fill human/coder-A.csv and human/coder-B.csv independently
uv run --no-sync python scripts/measure_mapping.py human-score
# adjudicate human/disagreements.csv together, save it as adjudicated.csv,
# and run human-score again
```

`human-score` reports the coders' agreement (Cohen's kappa on role, F1 between
their family sets), then scores the consensus, each teacher and the model
against the human labels. Until adjudication, the human gold is the items both
coders agree on, marked provisional. If the model does worse there than the
consensus suggests, it stops being offered.

## Sharing the dataset

Paragraph text stays local. `release` writes a shareable bundle with arXiv ids,
paragraph indices, SHA-256 hashes of the paragraph text, each teacher's labels,
the consensus, the label scheme and the prompt template. `rehydrate` rebuilds the
text from arXiv and checks every hash:

```bash
uv run --no-sync python scripts/measure_mapping.py release
uv run --no-sync python scripts/measure_mapping.py rehydrate \
  .research-artifacts/measure-mapping/release/measuremap-v1/labels.jsonl --out texts.jsonl
```
