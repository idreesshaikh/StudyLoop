"""Fine-tune a plain encoder classifier on MeasureMap; the "any small model" baseline.

    <env-with-torch>/bin/python scripts/measure_mapping_encoder.py \
        --work .research-artifacts/measure-mapping --model answerdotai/ModernBERT-base

One shared encoder with a 3-way role head and one binary head per family
(family loss only on rows whose family labels reached a majority). Trains on the
train split, picks the epoch by calibration-split loss, and writes predictions
(probabilities and logits) for the calibration and test splits in the MeasureMap
format to predictions/encoder-<name>.jsonl. Predictions run one paragraph per
request by default, so ``latencyMs`` is the latency of one request, as it is for
Kev. Needs torch and transformers only (safetensors for ``--encoder-weights``).

The defaults reproduce the round-1 baseline. The revised recipe trains on soft
targets (the share of teachers voting for each answer), fits families only on
paragraphs the consensus marks ``used``, mean-pools the encoder, and gives the
heads their own learning rate:

    --targets soft --family-rows used --pooling mean --head-lr 1e-3 --epochs 8

``--encoder-weights FILE --encoder-prefix encoder.`` starts the encoder from
another checkpoint with the same architecture (for example Laya's encoder).
"""

from __future__ import annotations

import argparse
import json
import random
import sys
import time
from pathlib import Path

ROLES = ("used", "discussed", "none")


def _jsonl(path: Path) -> list[dict]:
    return [json.loads(x) for x in path.read_text().splitlines() if x.strip()]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--work", type=Path, required=True)
    parser.add_argument("--model", default="answerdotai/ModernBERT-base")
    parser.add_argument("--epochs", type=int, default=4)
    parser.add_argument("--lr", type=float, default=3e-5)
    parser.add_argument("--batch", type=int, default=16)
    parser.add_argument(
        "--predict-batch",
        type=int,
        default=1,
        help="paragraphs per prediction request (latencyMs is per paragraph)",
    )
    parser.add_argument("--max-len", type=int, default=512)
    parser.add_argument("--device", default="mps")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument(
        "--targets",
        choices=("majority", "soft"),
        default="majority",
        help="train on the consensus label or on the teachers' vote shares",
    )
    parser.add_argument("--teachers", nargs="+", default=["mistral", "claude", "codex"])
    parser.add_argument(
        "--family-rows",
        choices=("all", "used"),
        default="all",
        help="all: every row (non-used rows teach no family); used: consensus-used",
    )
    parser.add_argument("--pooling", choices=("cls", "mean"), default="cls")
    parser.add_argument("--head-lr", type=float, help="learning rate of the heads")
    parser.add_argument("--encoder-weights", type=Path, help="safetensors file")
    parser.add_argument("--encoder-prefix", default="", help="key prefix to strip")
    parser.add_argument("--name", help="predictions/encoder-NAME.jsonl")
    args = parser.parse_args(argv)
    if args.predict_batch < 1:
        # Checked before training: predict() runs only after every epoch.
        parser.error("--predict-batch must be at least 1")
    if args.encoder_weights and not args.encoder_weights.is_file():
        parser.error(f"--encoder-weights {args.encoder_weights} is not a file")

    import torch
    from transformers import AutoModel, AutoTokenizer

    torch.manual_seed(args.seed)
    random.seed(args.seed)
    text = {p["passageId"]: p for p in _jsonl(args.work / "passages.jsonl")}
    gold = _jsonl(args.work / "consensus.jsonl")
    families = _family_ids()
    split = {
        s: [g for g in gold if g["split"] == s]
        for s in ("train", "calibration", "test")
    }
    votes: dict[str, list[dict]] = {}
    if args.targets == "soft":
        for teacher in args.teachers:
            for row in _jsonl(args.work / "labels" / f"{teacher}.jsonl"):
                votes.setdefault(row["passageId"], []).append(row)

    tok = AutoTokenizer.from_pretrained(args.model)
    # On MPS, SDPA returns NaN for padded batches (ModernBERT's sliding-window
    # layers leave pad queries with no visible key) and the NaN reaches real
    # tokens; eager attention does not.
    attn = {"attn_implementation": "eager"} if args.device == "mps" else {}
    encoder = AutoModel.from_pretrained(args.model, **attn)
    if args.encoder_weights:
        from safetensors.torch import load_file

        prefix = args.encoder_prefix
        state = {
            k[len(prefix) :]: v.float()
            for k, v in load_file(str(args.encoder_weights)).items()
            if k.startswith(prefix)
        }
        missing, unexpected = encoder.load_state_dict(state, strict=False)
        if missing or unexpected:
            raise SystemExit(
                f"{args.encoder_weights} does not fit {args.model}: "
                f"{len(missing)} missing and {len(unexpected)} unexpected tensors"
            )
    # Recompute activations in the backward pass (same gradients): at batch 8
    # and 512 tokens, ModernBERT-base otherwise needs more than 8 GB on MPS.
    encoder.gradient_checkpointing_enable(
        gradient_checkpointing_kwargs={"use_reentrant": False}
    )
    hidden = encoder.config.hidden_size

    class Model(torch.nn.Module):
        def __init__(self):
            super().__init__()
            self.encoder = encoder
            self.role = torch.nn.Linear(hidden, len(ROLES))
            self.fams = torch.nn.Linear(hidden, len(families))

        def forward(self, batch):
            hidden = self.encoder(**batch).last_hidden_state
            if args.pooling == "mean":
                mask = batch["attention_mask"].unsqueeze(-1).to(hidden.dtype)
                out = (hidden * mask).sum(1) / mask.sum(1).clamp(min=1)
            else:
                out = hidden[:, 0]
            return self.role(out), self.fams(out)

    model = Model().to(args.device)

    def encode(rows):
        texts = [
            f"Paper: {text[g['passageId']]['title']}\n"
            f"Section: {text[g['passageId']]['section']}\n"
            f"{text[g['passageId']]['text']}"
            for g in rows
        ]
        enc = tok(
            texts,
            truncation=True,
            max_length=args.max_len,
            padding=True,
            # MPS compiles and keeps a graph per tensor shape; a few lengths
            # bound that cache (padding is masked, so outputs do not change).
            pad_to_multiple_of=64,
            return_tensors="pt",
        )
        return {k: v.to(args.device) for k, v in enc.items()}

    def soft_target(g):
        """Role and family vote shares; families among the teachers saying used."""
        cast = votes.get(g["passageId"]) or [g]
        role = [sum(v["role"] == r for v in cast) / len(cast) for r in ROLES]
        if g["role"] != "used":  # as with majority targets: no family
            return role, [0.0] * len(families)
        users = [v for v in cast if v["role"] == "used"]
        fam = [sum(f in v["families"] for v in users) / len(users) for f in families]
        return role, fam

    def targets(rows):
        if args.targets == "soft":
            role_rows, fam_rows = zip(*(soft_target(g) for g in rows), strict=True)
        else:
            role_rows = [[float(r == g["role"]) for r in ROLES] for g in rows]
            fam_rows = [[float(f in g["families"]) for f in families] for g in rows]
        if args.family_rows == "used":
            keep = [
                g["role"] == "used" and (args.targets == "soft" or g["familiesAgreed"])
                for g in rows
            ]
        else:
            keep = [g["role"] != "used" or g["familiesAgreed"] for g in rows]
        tensor = lambda x: torch.tensor(x, dtype=torch.float32, device=args.device)  # noqa: E731
        return tensor(role_rows), tensor(fam_rows), tensor([float(k) for k in keep])

    def loss_of(rows):
        role_logits, fam_logits = model(encode(rows))
        role, fam, mask = targets(rows)
        # Cross-entropy against a distribution; equals the usual loss for one-hot rows.
        ce = -(role * torch.log_softmax(role_logits, -1)).sum(-1).mean()
        bce = torch.nn.functional.binary_cross_entropy_with_logits(
            fam_logits, fam, reduction="none"
        ).mean(dim=1)
        return ce + (bce * mask).sum() / mask.sum().clamp(min=1)

    def predict(rows):
        model.eval()
        out = []
        with torch.no_grad():
            for i in range(0, len(rows), args.predict_batch):
                chunk = rows[i : i + args.predict_batch]
                start = time.perf_counter()
                role_logits, fam_logits = model(encode(chunk))
                # Copying to the CPU waits for the device; the GPU runs
                # asynchronously, so timing before the copy understates latency.
                role_logits, fam_logits = role_logits.cpu(), fam_logits.cpu()
                ms = 1000 * (time.perf_counter() - start) / len(chunk)
                for g, rl, fl in zip(chunk, role_logits, fam_logits, strict=True):
                    rp = torch.softmax(rl, -1).tolist()
                    out.append(
                        {
                            "passageId": g["passageId"],
                            "roleProbs": dict(zip(ROLES, rp, strict=True)),
                            "familyProbs": {
                                f: float(torch.sigmoid(z))
                                for f, z in zip(families, fl, strict=True)
                            },
                            "logits": {
                                "role": dict(zip(ROLES, rl.tolist(), strict=True)),
                                **{
                                    f"f_{f}": {"false": 0.0, "true": float(z)}
                                    for f, z in zip(families, fl, strict=True)
                                },
                            },
                            "latencyMs": ms,
                        }
                    )
        model.train()
        return out

    head_lr = args.head_lr or args.lr
    heads = [*model.role.parameters(), *model.fams.parameters()]
    optim = torch.optim.AdamW(
        [
            {"params": list(model.encoder.parameters()), "lr": args.lr},
            {"params": heads, "lr": head_lr},
        ],
        weight_decay=0.01,
    )
    steps = args.epochs * ((len(split["train"]) + args.batch - 1) // args.batch)
    sched = torch.optim.lr_scheduler.OneCycleLR(
        optim, max_lr=[args.lr, head_lr], total_steps=steps, pct_start=0.1
    )
    best, best_state = float("inf"), None
    model.train()
    for epoch in range(args.epochs):
        rows = split["train"][:]
        random.shuffle(rows)
        for i in range(0, len(rows), args.batch):
            loss = loss_of(rows[i : i + args.batch])
            loss.backward()
            torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
            optim.step()
            sched.step()
            optim.zero_grad()
        model.eval()
        with torch.no_grad():
            cal = sum(
                float(loss_of(split["calibration"][i : i + args.batch]))
                * len(split["calibration"][i : i + args.batch])
                for i in range(0, len(split["calibration"]), args.batch)
            )
        cal /= max(len(split["calibration"]), 1)
        model.train()
        print(f"epoch {epoch + 1}: calibration loss {cal:.4f}", flush=True)
        if cal < best:
            best = cal
            best_state = {k: v.detach().clone() for k, v in model.state_dict().items()}
    if best_state is None:
        raise SystemExit("calibration loss was never finite; no predictions written")
    model.load_state_dict(best_state)
    name = args.name or args.model.rsplit("/", 1)[-1].lower()
    out = args.work / "predictions" / f"encoder-{name}.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    rows = predict(split["calibration"] + split["test"])
    out.write_text("".join(json.dumps(r) + "\n" for r in rows))
    print(f"wrote {len(rows)} predictions to {out} (best calibration loss {best:.4f})")
    return 0


def _family_ids() -> list[str]:
    # Mirrors analysis.measure_mapping.families.FAMILY_IDS without importing it,
    # so this script runs in an environment that only has torch and transformers.
    return [
        "workload",
        "usability",
        "personality",
        "prior_experience",
        "self_reported_comprehension",
        "self_reported_ai_use",
        "completion_time",
        "task_success",
        "fatigue",
        "stuck_episodes",
        "paste_behaviour",
        "navigation",
        "suggestion_acceptance",
        "ai_interaction_logs",
        "code_quality",
        "trust_reliance",
        "perceived_usefulness",
        "self_assessment",
        "knowledge_test",
        "qualitative_feedback",
        "physiological",
        "other_measure",
    ]


if __name__ == "__main__":
    sys.exit(main())
