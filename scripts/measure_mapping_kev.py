"""Train or score the MeasureMap Kev model; run with Kev's own interpreter.

    KEV=<kev-checkout>/.venv/bin/python
    $KEV scripts/measure_mapping_kev.py train --data KEV_DIR/train.jsonl ...
    $KEV scripts/measure_mapping_kev.py score --run MODEL_DIR \
        --data KEV_DIR/test.jsonl KEV_DIR/calibration.jsonl --out PREDICTIONS.jsonl

``train`` runs Kev's trainer with every argument unchanged, after one fix for
Apple silicon: PyTorch compiles and caches a GPU graph for every new tensor
shape and never frees it, and Kev's trainer pads each micro-batch to its exact
length, so at batch size 1 almost every paragraph is a new shape (host memory
grew about 10 MB per paragraph). Kev already pads to a multiple of
``SHAPE_BUCKET`` (64) on MPS when it evaluates; ``train`` applies the same
padding in training. Pads sit after every real token and are masked, so they
change neither real tokens' hidden states nor the loss. LoRA dropout draws its
masks over the padded tensors, so a seeded run is not bit-identical to an
unpadded one.

``score`` writes one prediction row per request in the MeasureMap format (role
and family probabilities at the checkpoint's temperature, raw logits for
refitting a temperature on the calibration split, and model latency). Rows
already in the output file are skipped, so an interrupted run resumes. Beside
the output it writes ``<name>.meta.json``: the run, its weights digest, the
temperature, the state bound, backend, precision and Kev revision, which
``draft-map`` checks the served model against.

Imports only Kev and the standard library, so it does not need this
repository's environment.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

GIT = shutil.which("git") or "git"


def _kev_revision() -> str | None:
    import kev

    checkout = str(Path(kev.__file__).resolve().parent)
    try:
        out = subprocess.run(
            [GIT, "-C", checkout, "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None


def score(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="measure_mapping_kev.py score")
    parser.add_argument("--run", required=True, help="checkpoint dir or Hub id")
    parser.add_argument("--data", nargs="+", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--device", default="mps")
    parser.add_argument(
        "--backend",
        default=None,
        help="kev LoadOptions backend: None (torch) or mlx (hybrid Qwen3.5 bases)",
    )
    parser.add_argument(
        "--max-state",
        type=int,
        default=1536,
        help="state tokens a request may hold (Kev's training default is 384; "
        "paragraphs run to 400 words, and kev.serve admits up to 64k)",
    )
    args = parser.parse_args(argv)

    from kev.checkpoint import LoadOptions, is_hub_id
    from kev.data import load_records
    from kev.model import training_context
    from kev.predictors import LocalPredictor

    done = set()
    if args.out.exists():
        done = {json.loads(x)["passageId"] for x in args.out.read_text().splitlines()}
    predictor = LocalPredictor(
        args.run,
        args.device,
        LoadOptions(backend=args.backend),
        context=training_context(args.max_state),
    )
    meta = {
        "run": args.run,
        "hub": is_hub_id(args.run),
        "runResolved": str(Path(predictor.checkpoint.path).resolve()),
        "weightsSha256": predictor.checkpoint.weights_sha256(),
        "temperature": predictor.temperature,
        "maxState": args.max_state,
        "backend": predictor.model.backend,
        "dtype": predictor.model.dtype,
        "kevRevision": _kev_revision(),
    }
    meta_path = args.out.with_suffix(".meta.json")
    if done and not meta_path.exists():
        raise SystemExit(
            f"{args.out} holds predictions without a {meta_path.name}, so their "
            "model is unknown; use a new --out"
        )
    if done:
        before = json.loads(meta_path.read_text())
        for key in ("weightsSha256", "temperature", "maxState", "backend", "dtype"):
            if before.get(key) != meta[key]:
                raise SystemExit(
                    f"{args.out} holds predictions from another model ({key} "
                    f"{before.get(key)!r} != {meta[key]!r}); use a new --out"
                )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    meta_path.write_text(json.dumps(meta, indent=2) + "\n")
    with args.out.open("a") as handle:
        for path in args.data:
            for record in load_records(path, source="measuremap"):
                pid = record["_meta"]["passageId"]
                if pid in done:
                    continue
                answer = predictor(record)
                probs, logits = answer["probabilities"], answer["logits"]
                families = [q for q in record["questions"] if q.startswith("f_")]
                row = {
                    "passageId": pid,
                    "roleProbs": probs["role"],
                    "familyProbs": {q[2:]: probs[q]["true"] for q in families},
                    "logits": logits,
                    "temperature": answer["inference_temperature"],
                    "latencyMs": answer["latency_ms"],
                    "inputTokens": answer["input_tokens"],
                }
                handle.write(json.dumps(row) + "\n")
                handle.flush()
                done.add(pid)
    print(f"scored {len(done)} requests with {args.run}")
    return 0


def _bucket_training_rows() -> None:
    import torch.nn.functional as F
    from kev.model import DecisionModel

    pad_rows = DecisionModel._pad_rows

    def _pad_rows(self, rows):
        ids, pos, att = pad_rows(self, rows)
        if str(self.device) == "mps" and self.training:
            extra = -ids.shape[1] % self.SHAPE_BUCKET
            if extra:
                ids = F.pad(ids, (0, extra), value=self.pad_id)
                pos = F.pad(pos, (0, extra))
                att = F.pad(att, (0, extra))
        return ids, pos, att

    DecisionModel._pad_rows = _pad_rows


def train(argv: list[str]) -> int:
    _bucket_training_rows()
    from kev import train as kev_train

    sys.argv = ["kev.train", *argv]
    kev_train.main()
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    commands = {"score": score, "train": train}
    if not argv or argv[0] not in commands:
        raise SystemExit(__doc__)
    return commands[argv[0]](argv[1:])


if __name__ == "__main__":
    sys.exit(main())
