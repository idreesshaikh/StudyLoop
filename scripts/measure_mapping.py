"""Build, label and evaluate the MeasureMap dataset (docs/develop/measure-mapping.md).

Every step caches under .research-artifacts/measure-mapping/ and is safe to
rerun. Steps, in order:

  collect           candidates + arXiv metadata + single-model abstract screen
  passages          fetch arXiv HTML for included papers and sample passages
  label TEACHER     silver labels from mistral | gemini | codex | claude
  consensus         majority labels, agreement and paper-level splits
  baselines         majority, alias matcher, lexicon rules, bag-of-words LR
  kev-export        Kev JSONL files for train / calibration / test
  evaluate          score every prediction file against the test labels
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / ".research-artifacts" / "measure-mapping"
ENV = ROOT / ".env.local"
GEMINI_MODELS = (
    "gemini-3.8-flash",
    "gemini-3.5-flash",
    "gemini-flash-latest",
    "gemini-3.1-flash-lite",
)
# Extra paragraphs: the two teachers closest to the others' consensus in round 1
# label every one; the third answers only where they disagree.
EXTRA_PAIR = ("claude", "codex")
EXTRA_TIEBREAK = "mistral"


def _jsonl(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))


def _mistral_ask():
    from analysis.measure_mapping import teachers

    key = teachers.env_key("LLM_API_KEY", ENV)
    return lambda text: teachers.mistral(text, key=key)


def _gemini_ask():
    from analysis.measure_mapping import teachers

    key = teachers.env_key("GEMINI_API_KEY", ENV)
    state = {"model": None}

    def ask(text: str):
        errors = []
        order = [state["model"]] if state["model"] else list(GEMINI_MODELS)
        for model in order:
            try:
                answer = teachers.gemini(text, key=key, model=model)
                state["model"] = model
                return answer
            except RuntimeError as error:
                errors.append(f"{model}: {error}")
        raise RuntimeError("; ".join(errors))

    return ask


def collect(_: argparse.Namespace) -> None:
    from analysis.measure_mapping import screen, sources

    papers = sources.candidates(
        ROOT / "docs/papers/corpus-index.json", ROOT / "docs/papers/README.md"
    )
    print(f"candidates: {len(papers)}")
    meta = sources.fetch_metadata([p["arxivId"] for p in papers], WORK / "arxiv-meta")
    rows = [{**p, **meta[p["arxivId"]]} for p in papers if p["arxivId"] in meta]
    _write_jsonl(WORK / "candidates.jsonl", rows)
    print(f"with metadata: {len(rows)}")
    decided = screen.screen(rows, _mistral_ask(), WORK / "screen.jsonl")
    print(f"included: {sum(decided.values())} of {len(decided)}")


def build_passages(args: argparse.Namespace) -> None:
    from analysis.measure_mapping import passages, sources

    rows = _jsonl(WORK / "candidates.jsonl")
    include = {r["arxivId"] for r in _jsonl(WORK / "screen.jsonl") if r["include"]}
    papers = [r for r in rows if r["arxivId"] in include][: args.limit or None]
    out, missing = [], 0
    for i, paper in enumerate(papers, 1):
        cached = (WORK / "arxiv-html" / f"{paper['arxivId']}.html.gz").exists()
        if args.cache_only and not cached:
            continue
        html = sources.fetch_html(paper["arxivId"], WORK / "arxiv-html")
        if html is None:
            missing += 1
            continue
        out.extend(passages.sample(paper, passages.paragraphs(html)))
        if i % 25 == 0:
            print(
                f"{i}/{len(papers)} papers, {len(out)} passages, {missing} no HTML",
                flush=True,
            )
    _write_jsonl(WORK / "passages.jsonl", out)
    print(f"papers {len(papers)}, without HTML {missing}, passages {len(out)}")


def extra_passages(args: argparse.Namespace) -> None:
    """More train-paper paragraphs for distillation, kept apart from the sample."""
    from analysis.measure_mapping import passages, sources

    out = WORK / "passages-extra.jsonl"
    if out.exists():
        raise SystemExit(f"{out} exists; its labels may too. Move it to start over")
    train = {g["arxivId"] for g in _splits()["train"]}
    papers = []
    for paper in _jsonl(WORK / "candidates.jsonl"):
        if paper["arxivId"] in train:
            html = sources.fetch_html(paper["arxivId"], WORK / "arxiv-html")
            if html is not None:
                papers.append((paper, passages.paragraphs(html)))
    taken = {
        (p["arxivId"], p["paragraphIndex"]) for p in _jsonl(WORK / "passages.jsonl")
    }
    rows = passages.extra_sample(papers, taken, lexicon=args.lexicon, other=args.other)
    _write_jsonl(out, rows)
    print(f"{len(rows)} extra paragraphs from {len(papers)} train papers -> {out}")


def label(args: argparse.Namespace) -> None:
    from analysis.measure_mapping import teachers

    asks = {
        "mistral": (_mistral_ask, 1.5),
        "gemini": (_gemini_ask, 4.0),
        "codex": (lambda: lambda t: teachers.codex(t, effort=args.effort), 0.0),
        "claude": (
            lambda: (
                lambda t: teachers.claude(
                    t, model=args.claude_model, effort=args.claude_effort
                )
            ),
            0.0,
        ),
    }
    make, pause = asks[args.teacher]
    settings = (
        {"effort": args.claude_effort}
        if args.teacher == "claude" and args.claude_effort
        else None
    )
    # Extra paragraphs are labelled into their own folder, outside the consensus.
    name = "passages-extra.jsonl" if args.extra else "passages.jsonl"
    rows = _jsonl(WORK / name)
    if args.disputed:
        from analysis.measure_mapping import consensus

        if not args.extra or args.teacher != EXTRA_TIEBREAK:
            raise SystemExit(f"--disputed is for label {EXTRA_TIEBREAK} --extra")
        votes = _votes(list(EXTRA_PAIR), "labels-extra")
        rows = [
            p
            for p in rows
            if all(p["passageId"] in votes.get(t, {}) for t in EXTRA_PAIR)
            and consensus.disputed(*(votes[t][p["passageId"]] for t in EXTRA_PAIR))
        ]
        print(f"{len(rows)} paragraphs where {' and '.join(EXTRA_PAIR)} disagree")
    counts = teachers.label(
        rows,
        args.teacher,
        make(),
        WORK / ("labels-extra" if args.extra else "labels"),
        pause=pause,
        workers=args.workers,
        settings=settings,
        log=lambda m: print(m, flush=True),
    )
    print(counts)
    if counts.get("stopped"):
        raise SystemExit(f"{args.teacher} stopped answering; rerun this command later")


def _votes(teachers: list[str], folder: str = "labels") -> dict[str, dict[str, dict]]:
    votes: dict[str, dict[str, dict]] = {}
    for teacher in teachers:
        path = WORK / folder / f"{teacher}.jsonl"
        if folder != "labels" and not path.exists():
            continue  # extra labels arrive teacher by teacher
        for row in _jsonl(path):
            votes.setdefault(teacher, {})[row["passageId"]] = row
    return votes


def build_consensus(args: argparse.Namespace) -> None:
    from collections import Counter

    from analysis.measure_mapping import consensus

    passages = _jsonl(WORK / "passages.jsonl")
    votes = _votes(args.teachers)
    rows, excluded = consensus.majority(passages, votes, args.teachers)
    report = consensus.agreement(passages, votes, args.teachers)
    report["teachers"] = {
        t: sorted({v.get("model") or "?" for v in votes.get(t, {}).values()})
        for t in args.teachers
    }
    report["excluded"] = dict(excluded)
    report["kept"] = len(rows)
    report["bySplit"] = {
        split: dict(Counter(r["role"] for r in rows if r["split"] == split))
        for split in ("train", "calibration", "test")
    }
    _write_jsonl(WORK / "consensus.jsonl", rows)
    (WORK / "agreement.json").write_text(json.dumps(report, indent=2))
    print(json.dumps({k: report[k] for k in ("kept", "excluded", "bySplit")}, indent=1))
    print("role kappa", report["role"]["fleissKappa"])


def _splits() -> dict[str, list[dict]]:
    text = {p["passageId"]: p for p in _jsonl(WORK / "passages.jsonl")}
    out: dict[str, list[dict]] = {"train": [], "calibration": [], "test": []}
    for row in _jsonl(WORK / "consensus.jsonl"):
        out[row["split"]].append({**text[row["passageId"]], **row})
    return out


def run_baselines(_: argparse.Namespace) -> None:
    from analysis.measure_mapping import baselines

    split = _splits()
    scored = split["calibration"] + split["test"]
    preds = {
        "majority": baselines.majority(split["train"], scored),
        "alias": baselines.alias(scored),
        "lexicon": baselines.lexicon(scored),
    }
    preds["bow"], info = baselines.bow(split["train"], split["calibration"], scored)
    print("bow", info)
    for name, rows in preds.items():
        _write_jsonl(WORK / "predictions" / f"{name}.jsonl", rows)
        print(f"wrote {name}: {len(rows)}")


def teacher_predictions(args: argparse.Namespace) -> None:
    """Each teacher's own labels as predictions, scored later against the others."""
    from analysis.measure_mapping.families import FAMILY_IDS, ROLES

    votes = _votes(args.teachers)
    split = _splits()
    for teacher in args.teachers:
        rows = []
        for g in split["calibration"] + split["test"]:
            v = votes[teacher].get(g["passageId"])
            if v:
                rows.append(
                    {
                        "passageId": g["passageId"],
                        "roleProbs": {r: float(r == v["role"]) for r in ROLES},
                        "familyProbs": {
                            f: float(f in v["families"]) for f in FAMILY_IDS
                        },
                    }
                )
        _write_jsonl(WORK / "predictions" / f"teacher-{teacher}.jsonl", rows)


def kev_export(args: argparse.Namespace) -> None:
    from analysis.measure_mapping import kev_export as kx

    if args.unlabelled:
        # Kev's loader requires a label on every question; scoring never reads it.
        placeholder = {"role": "none", "families": [], "familiesAgreed": True}
        rows = []
        for p in _jsonl(WORK / "passages.jsonl"):
            req = kx.request(p, placeholder)
            req["_meta"]["placeholderLabels"] = True
            rows.append(req)
        _write_jsonl(WORK / "kev" / "all-unlabelled.jsonl", rows)
        print("all-unlabelled", len(rows))
        return
    if args.soft or args.extra:
        # Training rows only: calibration and test requests are the same either way.
        votes = _votes(args.teachers)
        rows = []
        for g in _splits()["train"]:
            given = [votes.get(t, {}).get(g["passageId"]) for t in args.teachers]
            cast = [v for v in given if v]
            shares = kx.vote_shares(cast) if args.soft and cast else None
            rows.append(kx.request(g, g, shares))
        if args.extra:
            extra = {p["passageId"]: p for p in _jsonl(WORK / "passages-extra.jsonl")}
            if args.extra == "consensus":
                golds, excluded = _extra_consensus()
                asked = sum(g["teachersAsked"] == 3 for g in golds)
                print(f"excluded {excluded}; {asked} labels needed a tie-break")
            else:
                # One teacher's label per paragraph, so its families are agreed.
                golds = [
                    {**v, "familiesAgreed": True}
                    for v in _jsonl(WORK / "labels-extra" / f"{args.extra}.jsonl")
                ]
            for gold in golds:  # hard targets: most rows have only two answers
                rows.append(kx.request(extra[gold["passageId"]], gold))
            print(f"{len(golds)} of {len(extra)} extra paragraphs labelled")
        name = (
            "train"
            + ("-soft" if args.soft else "")
            + (f"-extra-{args.extra}" if args.extra else "")
        )
        _write_jsonl(WORK / "kev" / f"{name}.jsonl", rows)
        print(name, len(rows))
        return
    for name, rows in _splits().items():
        _write_jsonl(WORK / "kev" / f"{name}.jsonl", [kx.request(r, r) for r in rows])
        print(name, len(rows))


def _loo_gold(rows: list[dict], teacher: str, teachers: list[str]) -> list[dict]:
    """Gold from the other teachers where they all agree on the role (with three
    teachers, the two others); families are those every one of them gave."""
    votes = _votes(teachers)
    others = [t for t in teachers if t != teacher]
    out = []
    for g in rows:
        given = [votes[t].get(g["passageId"]) for t in others]
        if not all(given) or len({v["role"] for v in given}) != 1:
            continue
        fams = sorted(set.intersection(*(set(v["families"]) for v in given)))
        role = given[0]["role"]
        out.append(
            {
                **g,
                "role": role,
                "families": fams,
                "familiesAgreed": role != "used" or bool(fams),
            }
        )
    return out


def evaluate(args: argparse.Namespace) -> None:
    from analysis.measure_mapping import metrics, tables

    split = _splits()
    out_dir = WORK / "reports"
    out_dir.mkdir(parents=True, exist_ok=True)
    summary = []
    for path in sorted((WORK / "predictions").glob("*.jsonl")):
        preds = {r["passageId"]: r for r in _jsonl(path)}
        test = [g for g in split["test"] if g["passageId"] in preds]
        calib = [g for g in split["calibration"] if g["passageId"] in preds]
        if path.stem.startswith("teacher-"):
            teacher = path.stem.removeprefix("teacher-")
            if teacher not in args.teachers:
                print(f"{path.name}: {teacher} is not in --teachers; skipped")
                continue
            test = _loo_gold(test, teacher, args.teachers)
            calib = _loo_gold(calib, teacher, args.teachers)
        report = metrics.evaluate(test, calib, preds, reps=args.reps)
        report["coverageOfTest"] = len(test) / max(len(split["test"]), 1)
        (out_dir / f"{path.stem}.json").write_text(json.dumps(report, indent=2))
        summary.append((path.stem, report))
    agreement_path = WORK / "agreement.json"
    agreement = (
        json.loads(agreement_path.read_text()) if agreement_path.exists() else None
    )
    text = tables.summary_markdown(summary, agreement)
    (out_dir / "summary.md").write_text(text)
    print(text, end="")


def human_kit(args: argparse.Namespace) -> None:
    """Blind coding sheets for two people, from a stratified test sample."""
    from analysis.measure_mapping import human

    out = WORK / "human"
    sheets = {c: out / f"coder-{c}.csv" for c in "AB"}
    if any(p.exists() for p in sheets.values()):
        raise SystemExit(f"{out} already holds coding sheets; move them to start over")
    passages = {p["passageId"]: p for p in _jsonl(WORK / "passages.jsonl")}
    items = human.sample(_splits()["test"], n=args.n, per_paper=args.per_paper)
    out.mkdir(parents=True, exist_ok=True)
    for coder, path in sheets.items():
        path.write_text(human.sheet(items, passages, coder))
    (out / "key.json").write_text(json.dumps(human.key(items), indent=2))
    (out / "guidelines.md").write_text(human.guidelines(len(items)))
    print(f"{len(items)} items: {out}/guidelines.md, coder-A.csv, coder-B.csv")


def human_score(args: argparse.Namespace) -> None:
    """Coder agreement, then the consensus, teachers and models against people."""
    from analysis.measure_mapping import human

    out = WORK / "human"
    key_map = json.loads((out / "key.json").read_text())
    coded, problems = {}, []
    for coder in "AB":
        coded[coder], bad = human.read_sheet((out / f"coder-{coder}.csv").read_text())
        problems += [f"coder {coder}, {p}" for p in bad]
    adjudicated = None
    if (out / "adjudicated.csv").exists():
        adjudicated, bad = human.read_sheet((out / "adjudicated.csv").read_text())
        problems += [f"adjudicated, {p}" for p in bad]
    if problems:
        raise SystemExit("fix these rows first:\n" + "\n".join(problems))
    consensus = {g["passageId"]: g for g in _jsonl(WORK / "consensus.jsonl")}
    models = {}
    for path in sorted((WORK / "predictions").glob("*.jsonl")):
        report = WORK / "reports" / f"{path.stem}.json"
        tuned = (
            json.loads(report.read_text()).get("familiesTuned", {}).get("thresholds")
            if report.exists()
            else None
        )
        models[path.stem] = ({r["passageId"]: r for r in _jsonl(path)}, tuned)
    result = human.score(
        coded["A"],
        coded["B"],
        key_map,
        consensus,
        models,
        adjudicated=adjudicated,
        reps=args.reps,
    )
    (WORK / "reports" / "human.json").write_text(json.dumps(result, indent=2))
    text = human.markdown(result)
    (WORK / "reports" / "human.md").write_text(text)
    todo = out / "disagreements.csv"
    if not todo.exists() and adjudicated is None:
        passages = {p["passageId"]: p for p in _jsonl(WORK / "passages.jsonl")}
        todo.write_text(human.disagreements(coded["A"], coded["B"], key_map, passages))
        print(f"adjudicate {todo} together, then save it as adjudicated.csv")
    print(text, end="")


def recalibrate(args: argparse.Namespace) -> None:
    from analysis.measure_mapping import temperature

    preds = {
        r["passageId"]: r for r in _jsonl(WORK / "predictions" / f"{args.name}.jsonl")
    }
    t = temperature.fit(_splits()["calibration"], preds)
    rows = temperature.apply(preds, t)
    _write_jsonl(WORK / "predictions" / f"{args.name}-refit.jsonl", rows)
    print(f"{args.name}: refit temperature {t:.3f} on the calibration split")


def _extra_consensus() -> tuple[list[dict], dict]:
    """Extra paragraphs' labels: round 1's majority, the tie-break on disputes."""
    from analysis.measure_mapping import consensus

    rows, excluded = consensus.majority_with_tiebreak(
        _jsonl(WORK / "passages-extra.jsonl"),
        _votes([*EXTRA_PAIR, EXTRA_TIEBREAK], "labels-extra"),
        EXTRA_PAIR,
        EXTRA_TIEBREAK,
    )
    return rows, dict(excluded)


def run_coverage(args: argparse.Namespace) -> None:
    from analysis.measure_mapping import coverage

    rows = _jsonl(WORK / "consensus.jsonl")
    out = WORK / "reports"
    out.mkdir(parents=True, exist_ok=True)
    for name, unanimous in (("coverage", False), ("coverage-unanimous", True)):
        report = coverage.coverage(rows, unanimous_only=unanimous)
        (out / f"{name}.json").write_text(json.dumps(report, indent=2))
        (out / f"{name}.md").write_text(coverage.markdown(report))
        print(name, report["papersWithMeasures"], report["papersByHardestMeasure"])
    if args.extra:
        extra, excluded = _extra_consensus()
        report = {**coverage.undercount(rows, extra), "extraExcluded": excluded}
        (out / "coverage-undercount.json").write_text(json.dumps(report, indent=2))
        (out / "coverage-undercount.md").write_text(
            coverage.undercount_markdown(report)
        )
        print(f"undercount: {len(extra)} extra paragraphs (excluded {excluded})")
        print(coverage.undercount_markdown(report), end="")


def draft_map(args: argparse.Namespace) -> None:
    from analysis.measure_mapping import draft, passages, sources
    from protocol.evidence import validate_evidence_map

    if args.report.endswith("-refit"):
        raise SystemExit(
            "kev.serve scores at the checkpoint's temperature, not a refit one; "
            f"pass --model {args.report.removesuffix('-refit')}"
        )
    meta_path = WORK / "predictions" / f"{args.report}.meta.json"
    if not meta_path.exists():
        raise SystemExit(
            f"no {meta_path}; score the model with measure_mapping_kev.py score"
        )
    evaluated = json.loads(meta_path.read_text())
    threshold, budget = args.role_threshold, None
    # Family thresholds fitted on calibration by evaluate; 0.5 when set by hand
    # or when the report predates them.
    family_thresholds: float | dict[str, float] = 0.5
    if threshold is None:
        report = WORK / "reports" / f"{args.report}.json"
        if not report.exists():
            raise SystemExit(f"no {report}; run evaluate or pass --role-threshold")
        budget = 0.1
        evaluation = json.loads(report.read_text())
        threshold = evaluation["automation"][str(budget)]["threshold"]
        family_thresholds = evaluation.get("familiesTuned", {}).get("thresholds", 0.5)
    if not 0.0 < threshold <= 1.0:
        # evaluate writes 1.01 when no threshold meets the budget on calibration.
        raise SystemExit(
            f"role threshold {threshold:.3f} would skip every paragraph (no "
            "threshold meets the error budget on the calibration split); "
            "nothing drafted"
        )
    problems = draft.check_served(draft.served_model(args.kev_url), evaluated)
    if problems:
        raise SystemExit(
            f"{args.kev_url} is not the evaluated model: {'; '.join(problems)}. "
            "Nothing drafted."
        )
    note = draft.provenance(
        evaluated,
        report=args.report,
        threshold=threshold,
        budget=budget,
        families_fitted=isinstance(family_thresholds, dict),
    )
    score = draft.systemone(args.kev_url, timeout=args.timeout)
    meta = sources.fetch_metadata(args.arxiv_ids, WORK / "arxiv-meta")
    for arxiv_id in args.arxiv_ids:
        html = sources.fetch_html(arxiv_id, WORK / "arxiv-html")
        if html is None or arxiv_id not in meta:
            print(f"{arxiv_id}: no arXiv HTML or metadata; nothing drafted")
            continue
        found = passages.paragraphs(html)
        # The evaluated input contract: only paragraphs MeasureMap could sample.
        paras = passages.eligible(found)
        doc, summary = draft.draft(
            meta[arxiv_id],
            paras,
            score,
            role_threshold=threshold,
            family_threshold=family_thresholds,
            model_name=draft.model_label(evaluated),
            provenance_note=note,
        )
        summary["ineligible"] = len(found) - len(paras)
        if paras and summary["failed"] == len(paras):
            print(f"{arxiv_id}: every request failed; nothing drafted ({summary})")
            continue
        errors = validate_evidence_map(doc)
        if errors:
            raise SystemExit(f"{arxiv_id}: draft violates the contract: {errors[:3]}")
        out = WORK / "drafts" / f"{arxiv_id}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(doc, indent=2))
        side = {
            "evaluated": evaluated,
            "report": args.report,
            "roleThreshold": threshold,
            "errorBudget": budget,
            "familyThreshold": family_thresholds,
            "summary": summary,
        }
        out.with_suffix(".provenance.json").write_text(json.dumps(side, indent=2))
        print(f"{arxiv_id}: {summary} -> {out}")


def release(args: argparse.Namespace) -> None:
    """A shareable bundle without paragraph text: ids, locators, hashes, labels."""
    from analysis.measure_mapping import families, teachers

    out = WORK / "release" / args.version
    passages = {p["passageId"]: p for p in _jsonl(WORK / "passages.jsonl")}
    votes = _votes(args.teachers)
    rows = []
    for g in _jsonl(WORK / "consensus.jsonl"):
        p = passages[g["passageId"]]
        rows.append(
            {
                "passageId": g["passageId"],
                "arxivId": p["arxivId"],
                "arxivVersion": p.get("version"),
                "paragraphIndex": p["paragraphIndex"],
                "section": p["section"],
                "textSha256": p["textSha256"],
                "split": g["split"],
                "stratum": g["stratum"],
                "role": g["role"],
                "families": g["families"],
                "familiesAgreed": g["familiesAgreed"],
                "roleUnanimous": g["roleUnanimous"],
                "familiesUnanimous": g["familiesUnanimous"],
                "teachers": {
                    t: {k: votes[t][g["passageId"]][k] for k in ("role", "families")}
                    for t in args.teachers
                },
            }
        )
    _write_jsonl(out / "labels.jsonl", rows)
    papers = {r["arxivId"]: r for r in _jsonl(WORK / "candidates.jsonl")}
    _write_jsonl(
        out / "papers.jsonl",
        [
            {k: papers[a].get(k) for k in ("arxivId", "version", "title", "tier")}
            for a in sorted({r["arxivId"] for r in rows})
        ],
    )
    scheme = {
        "version": families.SCHEME_VERSION,
        "roles": families.ROLES,
        "families": [
            {
                "id": f.id,
                "description": f.description,
                "catalogIds": list(f.catalog_ids),
                "capture": families.capture_status(f.id),
            }
            for f in families.FAMILIES
        ],
        "promptVersion": teachers.PROMPT_VERSION,
        "teacherModels": json.loads((WORK / "agreement.json").read_text())["teachers"],
    }
    (out / "scheme.json").write_text(json.dumps(scheme, indent=2))
    (out / "prompt-template.txt").write_text(
        teachers.prompt(
            [
                {
                    "passageId": "<id>",
                    "title": "<title>",
                    "section": "<section>",
                    "text": "<paragraph>",
                }
            ]
        )
    )
    (out / "agreement.json").write_text((WORK / "agreement.json").read_text())
    print(f"release {args.version}: {len(rows)} labelled passages -> {out}")


def rehydrate(args: argparse.Namespace) -> None:
    """Rebuild paragraph text for a release from arXiv and check every hash."""
    from analysis.measure_mapping import passages, sources

    rows = _jsonl(Path(args.labels))
    ok, mismatched, unavailable = 0, 0, 0
    out = []
    for arxiv_id in sorted({r["arxivId"] for r in rows}):
        html = sources.fetch_html(arxiv_id, WORK / "arxiv-html")
        paras = {p["index"]: p for p in passages.paragraphs(html)} if html else {}
        for r in (r for r in rows if r["arxivId"] == arxiv_id):
            p = paras.get(r["paragraphIndex"])
            if p is None:
                unavailable += 1
            elif passages.text_hash(p["text"]) != r["textSha256"]:
                mismatched += 1
            else:
                ok += 1
                out.append({**r, "text": p["text"]})
    _write_jsonl(Path(args.out), out)
    print(f"rehydrated {ok}, hash mismatch {mismatched}, unavailable {unavailable}")


DISPLAY = {
    "majority": "Majority class",
    "alias": "Shipped alias matcher",
    "lexicon": "Lexicon rules",
    "bow": "Bag-of-words LR",
    "encoder-modernbert-base": "ModernBERT-base (149M), fine-tuned",
    "kev-0.8b-zeroshot": "Kev-0.8B, as released",
    "kev-0.8b-zeroshot-refit": "Kev-0.8B, as released, refit $T$",
    "kev-0.6b-zeroshot": "Kev-0.6B, as released",
    "kev-0.6b-zeroshot-refit": "Kev-0.6B, as released, refit $T$",
    "kev-0.6b-finetuned": "Kev-0.6B, fine-tuned",
    "kev-0.6b-finetuned-refit": "Kev-0.6B, fine-tuned, refit $T$",
    "encoder-modernbert-base-r2": "ModernBERT-base (149M), revised recipe",
    "kev-0.6b-soft": "Kev-0.6B, fine-tuned on vote shares",
    "kev-0.6b-distilled": "Kev-0.6B, distilled (+ extra paragraphs)",
    "stack-kev-0.6b-distilled-encoder-modernbert-base-r2": (
        "Stack: Kev-0.6B distilled + ModernBERT-base"
    ),
    "teacher-mistral": "Mistral Medium (vs.\\ other two)",
    "teacher-claude": "Claude Sonnet (vs.\\ other two)",
    "teacher-gemini": "Gemini Flash (vs.\\ other two)",
    "teacher-codex": "GPT via Codex (vs.\\ other two)",
}


def paper_tables(_: argparse.Namespace) -> None:
    import statistics

    from analysis.measure_mapping import tables

    reports = WORK / "reports"
    rows = []
    for name, label in DISPLAY.items():
        path = reports / f"{name}.json"
        if not path.exists():
            continue
        preds = _jsonl(WORK / "predictions" / f"{name}.jsonl")
        ms = [r["latencyMs"] for r in preds if r.get("latencyMs") is not None]
        extra = {"latency": f"{statistics.median(ms):.0f}" if ms else "--"}
        rows.append((label, json.loads(path.read_text()), extra))
    parts = [tables.models_table(rows)]
    parts.append(
        tables.agreement_table(json.loads((WORK / "agreement.json").read_text()))
    )
    cov = reports / "coverage.json"
    if cov.exists():
        parts.append(tables.coverage_table(json.loads(cov.read_text())))
    (reports / "tables.tex").write_text("\n".join(parts))
    print(f"wrote {reports / 'tables.tex'} with {len(rows)} models")


def main(argv: list[str] | None = None) -> int:
    global WORK  # every step reads the work folder through this name
    # Gemini was the planned third teacher; its free tier returned 503s and
    # timeouts on 2026-12-02, so Claude replaced it as the design allows.
    teachers_default = ["mistral", "claude", "codex"]
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--work",
        type=Path,
        default=WORK,
        help="work folder (default .research-artifacts/measure-mapping); a later "
        "labelling round keeps its own (docs/develop/measure-mapping.md)",
    )
    sub = parser.add_subparsers(dest="step", required=True)
    sub.add_parser("collect").set_defaults(run=collect)
    p = sub.add_parser("passages")
    p.add_argument("--limit", type=int, default=0)
    p.add_argument(
        "--cache-only",
        action="store_true",
        help="use only papers whose HTML is cached; no requests",
    )
    p.set_defaults(run=build_passages)
    p = sub.add_parser("label")
    p.add_argument("teacher", choices=["mistral", "gemini", "codex", "claude"])
    p.add_argument("--effort", default="medium", help="Codex reasoning effort")
    p.add_argument("--claude-model", default="sonnet")
    p.add_argument(
        "--claude-effort",
        choices=["low", "medium", "high", "xhigh", "max"],
        help="Claude CLI effort (default: the CLI's own); kept with every label",
    )
    p.add_argument(
        "--workers", type=int, default=1, help="batches asked at once (default 1)"
    )
    p.add_argument(
        "--extra",
        action="store_true",
        help="label passages-extra.jsonl into labels-extra/ (not the consensus)",
    )
    p.add_argument(
        "--disputed",
        action="store_true",
        help=f"with --extra: only paragraphs where {' and '.join(EXTRA_PAIR)} disagree",
    )
    p.set_defaults(run=label)
    p = sub.add_parser("extra-passages", help="more train-paper paragraphs to label")
    p.add_argument("--lexicon", type=int, default=4400)
    p.add_argument("--other", type=int, default=1600)
    p.set_defaults(run=extra_passages)
    for name, run in (
        ("consensus", build_consensus),
        ("teacher-predictions", teacher_predictions),
        ("evaluate", evaluate),
    ):
        p = sub.add_parser(name)
        p.add_argument("--teachers", nargs=3, default=teachers_default)
        p.add_argument("--reps", type=int, default=1000)
        p.set_defaults(run=run)
    sub.add_parser("baselines").set_defaults(run=run_baselines)
    p = sub.add_parser("kev-export")
    p.add_argument(
        "--unlabelled",
        action="store_true",
        help="every passage, with placeholder labels, for label-free scoring",
    )
    p.add_argument(
        "--soft",
        action="store_true",
        help="training rows with the teachers' vote shares as soft targets",
    )
    p.add_argument(
        "--extra",
        metavar="TEACHER",
        help="add the extra paragraphs with this teacher's labels (labels-extra/),"
        " or with their majority ('consensus')",
    )
    p.add_argument("--teachers", nargs=3, default=teachers_default)
    p.set_defaults(run=kev_export)
    p = sub.add_parser("coverage")
    p.add_argument(
        "--extra",
        action="store_true",
        help="also estimate the sample's undercount from the extra paragraphs",
    )
    p.set_defaults(run=run_coverage)
    sub.add_parser("paper-tables").set_defaults(run=paper_tables)
    p = sub.add_parser("release")
    p.add_argument("--version", default="measuremap-v1")
    p.add_argument("--teachers", nargs=3, default=teachers_default)
    p.set_defaults(run=release)
    p = sub.add_parser("rehydrate")
    p.add_argument("labels")
    p.add_argument("--out", required=True)
    p.set_defaults(run=rehydrate)
    p = sub.add_parser(
        "draft-map", help="draft an unreviewed evidence map from a Kev server"
    )
    p.add_argument("arxiv_ids", nargs="+")
    p.add_argument("--kev-url", default="http://127.0.0.1:8009")
    # The evaluated model's name: predictions/<model>.meta.json and
    # reports/<model>.json. kev-measuremap links to the trained model's files.
    p.add_argument("--model", dest="report", default="kev-measuremap")
    p.add_argument("--role-threshold", type=float, default=None)
    p.add_argument("--timeout", type=float, default=60, help="seconds per paragraph")
    p.set_defaults(run=draft_map)
    p = sub.add_parser("recalibrate")
    p.add_argument("name", help="a predictions/<name>.jsonl file that keeps logits")
    p.set_defaults(run=recalibrate)
    p = sub.add_parser("human-kit", help="blind coding sheets for two human coders")
    p.add_argument("--n", type=int, default=200)
    p.add_argument("--per-paper", type=int, default=4)
    p.set_defaults(run=human_kit)
    p = sub.add_parser(
        "human-score", help="score the coders, consensus and models against people"
    )
    p.add_argument("--reps", type=int, default=1000)
    p.set_defaults(run=human_score)
    args = parser.parse_args(argv)
    WORK = args.work.resolve()
    args.run(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
