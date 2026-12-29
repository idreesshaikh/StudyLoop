"""MeasureMap pipeline on synthetic fixtures; no network, no real papers."""

from __future__ import annotations

import contextlib
import csv
import io
import json
import socketserver
import threading
from collections import Counter

import pytest
from analysis.measure_mapping import (
    baselines,
    consensus,
    coverage,
    families,
    kev_export,
    metrics,
    passages,
    screen,
    sources,
    tables,
    teachers,
    temperature,
)
from protocol.measure_catalog import measure_catalog

HTML = """<html><body><nav class="ltx_page_navbar"><p>Contents</p></nav>
<article class="ltx_document ltx_authors_1line">
<h1 class="ltx_title ltx_title_document">A Synthetic Study</h1>
<div class="ltx_abstract"><p class="ltx_p">Abstract text.</p></div>
<section class="ltx_section">
<h2 class="ltx_title ltx_title_section">3 Method</h2>
<section class="ltx_subsection">
<h3 class="ltx_title ltx_title_subsection">3.2 Measures</h3>
<div class="ltx_para"><p class="ltx_p">We measured workload with the NASA TLX
<math alttext="n=5"><mi>n</mi></math> after each task.</p>
<ul class="ltx_itemize"><li class="ltx_item">
<div class="ltx_para"><p class="ltx_p">nested item</p></div></li></ul></div>
<figure class="ltx_table">
<div class="ltx_para"><p class="ltx_p">table cell</p></div></figure>
</section></section>
<section class="ltx_section"><h2 class="ltx_title ltx_title_section">4 Results</h2>
<div class="ltx_para"><p class="ltx_p">Results paragraph.</p></div></section>
<section class="ltx_bibliography"><div class="ltx_para"><p>Ref.</p></div></section>
</article></body></html>"""


def test_every_catalog_entry_maps_to_at_most_one_family():
    index = families.catalog_family_index()
    ids = [cid for fam in families.FAMILIES for cid in fam.catalog_ids]
    assert len(ids) == len(set(ids))
    catalog = {row["id"] for row in measure_catalog()}
    assert set(index) <= catalog
    assert catalog - set(index) == set()  # every shipped measure has a family


def test_capture_status_follows_the_catalog_instrument():
    assert families.capture_status("completion_time") == "automatic"
    assert families.capture_status("suggestion_acceptance") == "automatic"
    assert families.capture_status("workload") == "shipped_survey"
    assert families.capture_status("perceived_usefulness") == "declarable_survey"
    assert families.capture_status("physiological") == "external"
    assert {families.capture_status(f) for f in families.FAMILY_IDS} == set(
        families.CAPTURE_STATUSES
    )


def test_paragraphs_skip_tables_bibliography_and_navigation():
    paras = passages.paragraphs(HTML)
    texts = [p["text"] for p in paras]
    assert texts[0].startswith("We measured workload with the NASA TLX n=5")
    assert "nested item" in texts[0]  # nested paragraphs stay with their parent
    assert not any("table cell" in t or "Ref." in t or "Contents" in t for t in texts)
    assert paras[0]["section"] == "3 Method > 3.2 Measures"
    assert paras[1]["section"] == "4 Results"


def test_sample_is_deterministic_and_records_strata():
    paras = [
        {
            "index": i,
            "section": "3 Method" if i % 2 else "2 Related Work",
            "text": ("we measured completion time " if i % 3 == 0 else "plain words ")
            * 10,
        }
        for i in range(40)
    ]
    paper = {"arxivId": "2501.00001", "title": "T", "version": "v1"}
    first, second = passages.sample(paper, paras), passages.sample(paper, paras)
    assert first == second
    strata = [r["stratum"] for r in first]
    assert strata.count("lexicon") == passages.LEXICON_PER_PAPER
    assert strata.count("random") == passages.RANDOM_PER_PAPER
    assert len({r["passageId"] for r in first}) == len(first)


def test_parse_atom_refuses_entity_declarations():
    with pytest.raises(ValueError):
        sources.parse_atom(b'<!DOCTYPE x [<!ENTITY a "b">]><feed/>')
    feed = (
        b'<feed xmlns="http://www.w3.org/2005/Atom"><entry>'
        b"<id>http://arxiv.org/abs/2501.00001v2</id><title> A  title </title>"
        b"<summary>An abstract.</summary><published>2025</published></entry></feed>"
    )
    assert sources.parse_atom(feed) == [
        {
            "arxivId": "2501.00001",
            "version": "2501.00001v2",
            "title": "A title",
            "abstract": "An abstract.",
            "published": "2025",
        }
    ]


def test_candidates_combine_tier_a_and_filtered_tier_b(tmp_path):
    readme = tmp_path / "README.md"
    readme.write_text(
        "| x | [Developers and AI](https://arxiv.org/abs/2501.00001), A |"
    )
    index = tmp_path / "index.json"
    index.write_text(
        json.dumps(
            {
                "tierB": [
                    {"ref": "arxiv:2501.00002", "title": "A user study of Copilot"},
                    {
                        "ref": "arxiv:2501.00003",
                        "title": "Scaling laws for transformers",
                    },
                    {"ref": "doi:10.1/x", "title": "Developers"},
                ]
            }
        )
    )
    rows = sources.candidates(index, readme)
    assert [(r["arxivId"], r["tier"]) for r in rows] == [
        ("2501.00001", "A"),
        ("2501.00002", "B"),
    ]


def _batch():
    return [
        {"passageId": "a", "title": "T", "section": "S", "text": "x"},
        {"passageId": "b", "title": "T", "section": "S", "text": "y"},
    ]


def test_teacher_answers_are_validated_not_guessed():
    text = json.dumps(
        {
            "labels": [
                {"id": "a", "role": "used", "families": ["workload", "workload"]},
                {"id": "b", "role": "discussed", "families": ["trust_reliance"]},
                {"id": "zzz", "role": "used", "families": ["workload"]},
            ]
        }
    )
    assert teachers.parse("```json\n" + text + "\n```", _batch()) == {
        "a": {"role": "used", "families": ["workload"]},
        "b": {"role": "discussed", "families": []},
    }
    bad = json.dumps(
        {
            "labels": [
                {"id": "a", "role": "maybe", "families": []},
                {"id": "b", "role": "used", "families": ["unknown"]},
            ]
        }
    )
    assert teachers.parse(bad, _batch()) == {}
    assert teachers.parse("not json", _batch()) == {}
    prompt = teachers.prompt(_batch())
    assert "[id=a]" in prompt and "self_reported_ai_use" in prompt


def test_label_is_resumable_and_records_missing(tmp_path):
    calls = []

    def ask(text):
        calls.append(text)
        return teachers.Answer(
            json.dumps({"labels": [{"id": "a", "role": "none", "families": []}]}),
            "m-1",
            1.0,
            {},
        )

    counts = teachers.label(_batch(), "t", ask, tmp_path, pause=0, log=lambda m: None)
    assert counts == {"labelled": 1, "missing": 1, "batches": 1}
    assert len(calls) == 2  # an incomplete batch is retried once
    rows = [json.loads(x) for x in (tmp_path / "t.jsonl").read_text().splitlines()]
    assert [r["passageId"] for r in rows] == ["a"]
    teachers.label(_batch()[:1], "t", ask, tmp_path, pause=0, log=lambda m: None)
    assert len(calls) == 2  # already labelled passages are not asked again


def test_label_with_workers_writes_each_label_once_with_its_settings(tmp_path):
    import time

    rows = [{**_batch()[0], "passageId": f"p{i}"} for i in range(9)]
    asked = Counter()

    def ask(text):
        ids = [
            line.split("=", 1)[1].rstrip("]")
            for line in text.splitlines()
            if line.startswith("[id=")
        ]
        asked.update(ids)
        time.sleep(0.01 * (len(asked) % 3))  # batches finish out of order
        return teachers.Answer(
            json.dumps(
                {"labels": [{"id": i, "role": "none", "families": []} for i in ids]}
            ),
            "m-1",
            1.0,
            {},
        )

    counts = teachers.label(
        rows,
        "t",
        ask,
        tmp_path,
        batch_size=2,
        workers=3,
        settings={"effort": "high"},
        log=lambda m: None,
    )
    assert counts == {"labelled": 9, "missing": 0, "batches": 5}
    written = [json.loads(x) for x in (tmp_path / "t.jsonl").read_text().splitlines()]
    assert sorted(r["passageId"] for r in written) == [f"p{i}" for i in range(9)]
    assert all(r["effort"] == "high" and r["model"] == "m-1" for r in written)
    assert set(asked.values()) == {1}
    teachers.label(rows, "t", ask, tmp_path, workers=3, log=lambda m: None)
    assert set(asked.values()) == {1}  # resumable with workers too


def test_claude_teacher_asks_for_the_effort_and_records_the_model_that_answered(
    monkeypatch,
):
    import subprocess

    seen = {}

    def run(cmd, **kwargs):
        seen["cmd"] = cmd
        usage = {
            # The CLI lists a helper model first, which may write more tokens
            # than the answering model on a short reply.
            "claude-haiku-5-5": {"inputTokens": 1219, "outputTokens": 18},
            "claude-opus-5-6": {
                "inputTokens": 2,
                "outputTokens": 9,
                "cacheReadInputTokens": 12820,
            },
        }
        body = {"result": '{"labels": []}', "modelUsage": usage, "usage": {}}
        return subprocess.CompletedProcess(cmd, 0, json.dumps(body), "")

    monkeypatch.setattr(teachers.subprocess, "run", run)
    answer = teachers.claude("prompt", model="claude-opus-5-6", effort="high")
    assert answer.model == "claude-opus-5-6"
    assert seen["cmd"][seen["cmd"].index("--effort") + 1] == "high"
    teachers.claude("prompt", model="opus")
    assert "--effort" not in seen["cmd"]  # the CLI's own default, as in round 1
    assert (
        teachers.answering_model(
            {
                "claude-haiku-5-5": {"outputTokens": 18},
                "claude-opus-5-6": {"outputTokens": 9, "cacheReadInputTokens": 12820},
            },
            "best",
        )
        == "claude-opus-5-6"
    )
    assert teachers.answering_model({}, "sonnet") == "sonnet"


def test_labelling_stops_when_the_teacher_stops_answering(tmp_path, monkeypatch):
    import subprocess

    monkeypatch.setattr(teachers.time, "sleep", lambda s: None)
    rows = [{**_batch()[0], "passageId": f"p{i}"} for i in range(20)]
    calls = Counter()

    def ask(text):
        calls["asked"] += 1
        raise RuntimeError("claude exit 1: usage limit reached")

    logged = []
    for workers in (1, 2):
        calls.clear()
        counts = teachers.label(
            rows, "t", ask, tmp_path, batch_size=2, workers=workers,
            stop_after=3, log=logged.append,
        )  # fmt: skip
        assert counts["stopped"] and counts["batches"] == 3 and counts["labelled"] == 0
        if workers == 1:
            assert calls["asked"] == 3 * 2  # three batches, two tries each, then stop
    assert "usage limit" in logged[0]
    assert "rerun later" in logged[-1]

    # The CLI puts its reason in the JSON reply and leaves stderr empty.
    def run(cmd, **kwargs):
        body = {"is_error": True, "result": "Claude usage limit reached"}
        return subprocess.CompletedProcess(cmd, 1, json.dumps(body), "")

    monkeypatch.setattr(teachers.subprocess, "run", run)
    with pytest.raises(RuntimeError, match="usage limit reached"):
        teachers.claude("prompt", model="claude-opus-5-6")


def test_screen_parses_decisions_and_caches(tmp_path):
    papers = [
        {"arxivId": "1", "title": "t", "abstract": "a"},
        {"arxivId": "2", "title": "t", "abstract": "a"},
    ]

    def ask(text):
        return teachers.Answer(
            '{"decisions": [{"id": "1", "include": true},'
            '{"id": "2", "include": "yes"}]}',
            "m",
            1.0,
            {},
        )

    path = tmp_path / "screen.jsonl"
    assert screen.screen(papers, ask, path, pause=0, log=lambda m: None) == {"1": True}
    assert screen.screen(papers[:1], ask, path, pause=0, log=lambda m: None) == {
        "1": True
    }


def _votes(rows):
    votes = {}
    for teacher, pid, role, fams in rows:
        votes.setdefault(teacher, {})[pid] = {"role": role, "families": fams}
    return votes


def test_majority_labels_and_exclusions():
    ps = [
        {"passageId": p, "arxivId": "2501.0000" + p, "stratum": "lexicon"}
        for p in "123"
    ]
    votes = _votes(
        [
            ("x", "1", "used", ["workload", "trust_reliance"]),
            ("y", "1", "used", ["workload"]),
            ("z", "1", "discussed", []),
            ("x", "2", "used", ["workload"]),
            ("y", "2", "discussed", []),
            ("z", "2", "none", []),
            ("x", "3", "none", []),
            ("y", "3", "none", []),
        ]
    )
    rows, excluded = consensus.majority(ps, votes, ["x", "y", "z"])
    assert excluded == {"no_role_majority": 1, "missing_teacher_answer": 1}
    assert rows[0]["role"] == "used" and rows[0]["families"] == ["workload"]
    assert rows[0]["familiesAgreed"] and not rows[0]["roleUnanimous"]


def test_used_passage_without_family_majority_is_not_filled_in():
    ps = [{"passageId": "1", "arxivId": "2501.00001"}]
    votes = _votes(
        [
            ("x", "1", "used", ["workload"]),
            ("y", "1", "used", ["fatigue"]),
            ("z", "1", "used", ["usability"]),
        ]
    )
    rows, _ = consensus.majority(ps, votes, ["x", "y", "z"])
    assert rows[0]["families"] == [] and not rows[0]["familiesAgreed"]


def test_tiebreak_majority_equals_the_three_teacher_majority():
    from itertools import product

    fams = ["workload", "fatigue"]
    answers = [("none", [])] + [
        ("used", [f for f, on in zip(fams, bits, strict=True) if on])
        for bits in product([0, 1], repeat=2)
        if any(bits)
    ]
    ps = [{"passageId": "1", "arxivId": "2501.00001"}]
    keys = ("role", "families", "familiesAgreed")
    for a, b, c in product(answers, repeat=3):
        votes = _votes([("x", "1", *a), ("y", "1", *b), ("z", "1", *c)])
        full, _ = consensus.majority(ps, votes, ["x", "y", "z"])
        if consensus.disputed(votes["x"]["1"], votes["y"]["1"]):
            continue
        del votes["z"]  # the tie-break is never asked about an undisputed pair
        got, excluded = consensus.majority_with_tiebreak(ps, votes, ("x", "y"), "z")
        assert [{k: r[k] for k in keys} for r in got] == [
            {k: r[k] for k in keys} for r in full
        ]
        assert got[0]["teachersAsked"] == 2 and not excluded


def test_tiebreak_majority_waits_for_the_third_answer_on_disputes():
    ps = [{"passageId": p, "arxivId": "2501.0000" + p} for p in "12"]
    votes = _votes(
        [
            ("x", "1", "used", ["workload"]),
            ("y", "1", "used", ["workload", "fatigue"]),
            ("x", "2", "used", ["workload"]),
            ("y", "2", "none", []),
        ]
    )
    rows, excluded = consensus.majority_with_tiebreak(ps, votes, ("x", "y"), "z")
    assert rows == [] and excluded == {"awaiting_tiebreak": 2}
    votes.update(_votes([("z", "1", "used", ["fatigue"]), ("z", "2", "none", [])]))
    rows, excluded = consensus.majority_with_tiebreak(ps, votes, ("x", "y"), "z")
    assert [(r["role"], r["families"], r["teachersAsked"]) for r in rows] == [
        ("used", ["fatigue", "workload"], 3),
        ("none", [], 3),
    ]


def test_fleiss_kappa_known_values():
    assert consensus.fleiss_kappa([["a", "a"], ["b", "b"]], ["a", "b"]) == 1.0
    kappa = consensus.fleiss_kappa([["a", "b"], ["b", "a"]], ["a", "b"])
    assert kappa == pytest.approx(-1.0)
    with pytest.raises(ValueError):
        consensus.fleiss_kappa([["a", "b"], ["a"]], ["a", "b"])


def test_splits_are_stable_and_roughly_proportional():
    names = [consensus.split_of(f"2501.{i:05d}") for i in range(4000)]
    assert names == [consensus.split_of(f"2501.{i:05d}") for i in range(4000)]
    share = {n: names.count(n) / len(names) for n in ("train", "calibration", "test")}
    assert share["train"] == pytest.approx(0.60, abs=0.03)
    assert share["test"] == pytest.approx(0.25, abs=0.03)


def _passage(pid, text, section="3 Method"):
    return {
        "passageId": pid,
        "arxivId": "2501." + pid.zfill(5),
        "title": "T",
        "section": section,
        "text": text,
    }


def test_lexicon_and_alias_baselines():
    ps = [
        _passage("1", "We measured workload with the NASA TLX after each task."),
        _passage(
            "2", "Prior work used NASA TLX to measure workload [3].", "2 Related Work"
        ),
        _passage("3", "The tool runs in the browser."),
    ]
    lex = {r["passageId"]: r for r in baselines.lexicon(ps)}
    assert (
        lex["1"]["roleProbs"]["used"] == 1 and lex["1"]["familyProbs"]["workload"] == 1
    )
    assert lex["2"]["roleProbs"]["discussed"] == 1
    assert lex["2"]["familyProbs"]["workload"] == 0
    assert lex["3"]["roleProbs"]["none"] == 1
    ali = {
        r["passageId"]: r
        for r in baselines.alias(
            [*ps, _passage("4", "Participants rated mental demand and frustration.")]
        )
    }
    assert ali["1"]["roleProbs"]["none"] == 1  # "NASA TLX" is not a catalog alias
    assert ali["4"]["roleProbs"]["used"] == 1
    assert ali["4"]["familyProbs"]["workload"] == 1
    assert ali["3"]["roleProbs"]["none"] == 1


def test_bag_of_words_learns_a_separable_task():
    def row(i, role, fams, text):
        return {
            **_passage(str(i), text),
            "role": role,
            "families": fams,
            "familiesAgreed": True,
        }

    train = [
        row(i, "used", ["completion_time"], f"we measured completion time {i}")
        for i in range(20)
    ]
    train += [
        row(100 + i, "none", [], f"the tool interface layout {i}") for i in range(20)
    ]
    train += [
        row(200 + i, "used", ["trust_reliance"], f"participants rated trust {i}")
        for i in range(20)
    ]
    calib = train[::4]
    preds, info = baselines.bow(
        train,
        calib,
        [
            _passage("9001", "we measured completion time"),
            _passage("9002", "the tool interface layout"),
        ],
    )
    assert preds[0]["roleProbs"]["used"] > 0.5
    assert preds[0]["familyProbs"]["completion_time"] > 0.5
    assert preds[1]["roleProbs"]["none"] > 0.5
    assert info["vocabulary"] > 0


def test_metrics_and_threshold_fitting():
    gold = [
        {
            "passageId": str(i),
            "arxivId": f"p{i % 4}",
            "role": r,
            "families": f,
            "familiesAgreed": True,
            "stratum": "lexicon",
        }
        for i, (r, f) in enumerate(
            [
                ("used", ["workload"]),
                ("none", []),
                ("discussed", []),
                ("used", ["fatigue"]),
            ]
        )
    ]
    perfect = {
        g["passageId"]: {
            "roleProbs": {r: float(r == g["role"]) for r in families.ROLES},
            "familyProbs": {f: float(f in g["families"]) for f in families.FAMILY_IDS},
        }
        for g in gold
    }
    report = metrics.evaluate(gold, gold, perfect, reps=20)
    assert report["role"]["accuracy"] == 1 and report["role"]["ece"] == 0
    assert (
        report["families"]["microF1"] == 1 and report["families"]["exactSetMatch"] == 1
    )
    assert report["automation"]["0.05"]["coverage"] == 1
    assert report["ci95"]["roleMacroF1"] == [1.0, 1.0]
    wrong = {
        pid: {**p, "roleProbs": {"used": 0.4, "discussed": 0.3, "none": 0.3}}
        for pid, p in perfect.items()
    }
    assert metrics.fit_threshold(gold, wrong, 0.05) > 1


def test_family_thresholds_are_fitted_on_calibration_and_reported():
    # workload: 10 positives at 0.3, negatives at 0.1 -> its own threshold.
    # fatigue: 2 positives (too few), negatives at 0.2 -> the shared threshold.
    gold = [
        {
            "passageId": str(i),
            "arxivId": f"p{i % 3}",
            "role": "used",
            "families": ["workload"] if i < 10 else ["fatigue"],
            "familiesAgreed": True,
        }
        for i in range(12)
    ]
    preds = {
        g["passageId"]: {
            "roleProbs": {"used": 0.9, "discussed": 0.05, "none": 0.05},
            "familyProbs": {
                "workload": 0.3 if "workload" in g["families"] else 0.1,
                "fatigue": 0.3 if "fatigue" in g["families"] else 0.2,
            },
        }
        for g in gold
    }
    tuned = metrics.fit_family_thresholds(gold, preds)
    assert tuned["workload"] == 0.11  # lowest threshold separating 0.1 from 0.3
    assert tuned["fatigue"] == tuned["usability"] == 0.21  # shared, above 0.2
    assert metrics.family_scores(gold, preds)["microF1"] == 0  # nothing reaches 0.5
    assert metrics.family_scores(gold, preds, threshold=tuned)["microF1"] == 1
    report = metrics.evaluate(gold, gold, preds, reps=5)
    assert report["familiesTuned"]["thresholds"] == tuned
    assert (
        report["familiesTuned"]["microF1"] == 1 and report["families"]["microF1"] == 0
    )
    assert report["ci95"]["familyMicroF1Tuned"] == [1.0, 1.0]
    assert "familiesTuned" not in metrics.evaluate(gold, [], preds, reps=0)
    assert set(metrics.fit_family_thresholds([], preds).values()) == {0.5}


def test_kev_requests_and_predictions_round_trip():
    passage = _passage("1", "We measured workload.")
    gold = {"role": "used", "families": ["workload"], "familiesAgreed": True}
    req = kev_export.request(passage, gold)
    assert req["questions"]["role"]["label"] == "used"
    assert req["questions"]["f_workload"]["label"] is True
    assert req["questions"]["f_fatigue"]["label"] is False
    unagreed = kev_export.request(
        passage, {**gold, "families": [], "familiesAgreed": False}
    )
    assert set(unagreed["questions"]) == {"role"}
    answers = {
        "role": {"probabilities": {"used": 0.7, "discussed": 0.2, "none": 0.1}},
        **{
            f"f_{f}": {"noul": 0.9 if f == "workload" else 0.1}
            for f in families.FAMILY_IDS
        },
    }
    row = kev_export.prediction("1", answers)
    assert row["roleProbs"]["used"] == 0.7 and row["familyProbs"]["workload"] == 0.9


def test_temperature_refit_softens_overconfident_logits_without_reordering():
    gold, preds = [], {}
    for i in range(40):
        right = i % 4 != 0  # 75 % correct, but logits claim near certainty
        role = "used" if right else "none"
        gold.append(
            {"passageId": str(i), "role": role, "families": [], "familiesAgreed": True}
        )
        preds[str(i)] = {
            "logits": {"role": {"used": 8.0, "discussed": 0.0, "none": 0.0}}
        }
    t = temperature.fit(gold, preds)
    assert t > 1
    rows = {r["passageId"]: r for r in temperature.apply(preds, t)}
    p = rows["1"]["roleProbs"]
    assert max(p, key=p.get) == "used" and 0.6 < p["used"] < 0.9


def test_undercount_compares_a_papers_sample_with_its_extra_paragraphs():
    def row(paper, role, fams):
        return {"arxivId": paper, "role": role, "families": fams,
                "familiesAgreed": True}  # fmt: skip

    rows = [
        row("a", "used", ["workload"]),
        row("a", "none", []),
        row("b", "none", []),
        row("c", "used", ["fatigue"]),  # no extra paragraphs: not compared
    ]
    extra = [row("a", "used", ["workload", "completion_time"]),
             row("b", "used", ["qualitative_feedback"])]  # fmt: skip
    report = coverage.undercount(rows, extra)
    assert report["papers"] == 2
    before, after = report["sample"], report["withExtra"]
    assert (before["paragraphsPerPaper"], after["paragraphsPerPaper"]) == (1.5, 2.5)
    assert (before["papersWithMeasures"], after["papersWithMeasures"]) == (1, 2)
    assert (before["familiesPerPaper"], after["familiesPerPaper"]) == (0.5, 1.5)
    assert before["families"]["completion_time"] == 0
    assert after["families"]["completion_time"] == 1
    assert after["families"]["fatigue"] == 0
    assert after["meanCapturableShare"] == 0.5  # a: both capturable; b: external
    assert "lower bound" in coverage.undercount_markdown(report)


def test_coverage_counts_papers_and_their_hardest_measure():
    def row(paper, fams, unanimous=True):
        return {
            "arxivId": paper,
            "role": "used",
            "families": fams,
            "familiesAgreed": True,
            "familiesUnanimous": unanimous,
        }

    rows = [
        row("p1", ["completion_time"]),
        row("p1", ["workload"]),
        row("p2", ["perceived_usefulness"], unanimous=False),
        row("p3", ["physiological"]),
        {
            "arxivId": "p4",
            "role": "none",
            "families": [],
            "familiesAgreed": True,
            "familiesUnanimous": False,
        },
    ]
    report = coverage.coverage(rows)
    assert report["papersWithMeasures"] == 3
    assert report["families"]["completion_time"]["papers"] == 1
    hardest = report["papersByHardestMeasure"]
    assert hardest["shipped_survey"]["papers"] == 1  # p1: TLX is harder than timing
    assert hardest["declarable_survey"]["papers"] == 1
    assert hardest["external"]["papers"] == 1
    assert coverage.coverage(rows, unanimous_only=True)["papersWithMeasures"] == 2
    assert report["meanCapturableShare"] == 2 / 3  # p1 and p2 fully, p3 not at all


def test_coverage_sets_aside_qualitative_and_unclassified_measures():
    rows = [
        {
            "arxivId": paper,
            "role": "used",
            "families": fams,
            "familiesAgreed": True,
            "familiesUnanimous": True,
        }
        for paper, fams in (
            ("p1", ["qualitative_feedback", "completion_time"]),
            ("p2", ["other_measure"]),
            ("p3", ["knowledge_test", "qualitative_feedback"]),
        )
    ]
    report = coverage.coverage(rows)
    assert report["papersByHardestMeasure"]["external"]["papers"] == 3
    assert report["papersWithStructuredMeasures"] == 2  # p2 has none left
    structured = report["papersByHardestStructuredMeasure"]
    assert structured["automatic"]["papers"] == 1
    assert structured["external"]["papers"] == 1
    assert report["meanCapturableShare"] == (0.5 + 0 + 0) / 3
    assert "Without qualitative_feedback and other_measure" in coverage.markdown(report)
    assert "| completion_time | automatic | 1 |" in coverage.markdown(report)


def test_encoder_script_mirrors_the_family_list():
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / "scripts/measure_mapping_encoder.py"
    spec = importlib.util.spec_from_file_location("measure_mapping_encoder", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert tuple(module._family_ids()) == families.FAMILY_IDS
    # A batch below 1 would only fail after training; it is refused up front.
    with pytest.raises(SystemExit) as refused:
        module.main(["--work", "unused", "--predict-batch", "0"])
    assert refused.value.code == 2


def test_paper_tables_render_reports():

    gold = [
        {
            "passageId": "1",
            "arxivId": "p",
            "role": "used",
            "families": ["workload"],
            "familiesAgreed": True,
            "familiesUnanimous": True,
            "stratum": "lexicon",
        }
    ]
    preds = {
        "1": {
            "roleProbs": {"used": 1.0, "discussed": 0.0, "none": 0.0},
            "familyProbs": {"workload": 1.0},
        }
    }
    report = metrics.evaluate(gold, gold, preds, reps=5)
    tex = tables.models_table([("Rules", report, {"latency": "3"})])
    assert "Rules & 1.00 & 1.00" in tex and tex.count(r"\begin{table}") == 1
    cov = tables.coverage_table(coverage.coverage(gold))
    assert r"workload & shipped survey & 1 (100\,\%)" in cov
    agreement = {
        "passages": 3,
        "role": {"fleissKappa": 0.61},
        "families": {"workload": {"teacherPositives": 3, "fleissKappa": 0.8}},
    }
    assert "Role (used / discussed / none) & 0.61" in tables.agreement_table(agreement)


def _answers(role_probs, fam_probs):
    return {
        "role": {"probabilities": role_probs},
        **{f"f_{f}": {"noul": fam_probs.get(f, 0.01)} for f in families.FAMILY_IDS},
    }


def test_draft_evidence_map_validates_and_abstains():
    from analysis.measure_mapping import draft
    from protocol.evidence import validate_evidence_map

    paper = {"arxivId": "2501.00001", "title": "A study", "version": "2501.00001v1"}
    paras = [
        {"index": i, "section": "3 Method", "text": t}
        for i, t in enumerate(
            [
                "We logged completion time and ran NASA-TLX.",
                "An unclear paragraph.",
                "Prior work used eye tracking.",
                "A paragraph the server failed on.",
            ]
        )
    ]
    replies = iter(
        [
            _answers(
                {"used": 0.95, "discussed": 0.03, "none": 0.02},
                {"completion_time": 0.9, "workload": 0.8},
            ),
            _answers(
                {"used": 0.40, "discussed": 0.30, "none": 0.30}, {"trust_reliance": 0.9}
            ),
            _answers(
                {"used": 0.05, "discussed": 0.9, "none": 0.05}, {"physiological": 0.9}
            ),
            None,
        ]
    )
    doc, summary = draft.draft(
        paper,
        paras,
        lambda request: next(replies),
        role_threshold=0.8,
        model_name="kev-test",
    )
    assert validate_evidence_map(doc) == []
    assert summary == {
        "paragraphs": 4,
        "failed": 1,
        "abstained": 1,
        "used": 1,
        "measures": {"completion_time": "automatic", "workload": "shipped_survey"},
    }
    assert {r["target"] for r in doc["relations"]} == {"completion_time", "workload"}
    assert all(r["review"]["status"] == "unreviewed" for r in doc["relations"])
    req = {m["measureId"]: m for m in doc["studies"][0]["captureRequirements"]}
    assert req["completion_time"]["availability"] == "available"
    assert req["completion_time"]["producer"] == "taskHarness"
    measure = {m["id"]: m for m in doc["studies"][0]["measures"]}
    assert measure["completion_time"]["datasetFields"] == ["task_outcome.firstGreenMs"]
    assert measure["workload"]["instrument"] is None  # two TLX instruments: ambiguous


def test_draft_applies_each_familys_threshold():
    from analysis.measure_mapping import draft

    paper = {"arxivId": "2501.00003", "title": "C", "version": None}
    para = [{"index": 0, "section": "Method", "text": "We timed tasks and ran TLX."}]
    reply = _answers(
        {"used": 0.95, "discussed": 0.03, "none": 0.02},
        {"completion_time": 0.9, "workload": 0.3, "fatigue": 0.3},
    )
    doc, _ = draft.draft(
        paper,
        para,
        lambda request: reply,
        role_threshold=0.8,
        # completion_time needs 0.95; workload 0.25; fatigue has no entry: 0.5.
        family_threshold={"completion_time": 0.95, "workload": 0.25},
    )
    assert {r["target"] for r in doc["relations"]} == {"workload"}


def test_systemone_scorer_returns_none_when_unreachable():
    from analysis.measure_mapping import draft

    score = draft.systemone("http://127.0.0.1:9", timeout=0.5)
    request = kev_export.request(_passage("1", "text"))
    assert score(request) is None


def _report(micro: float, auto10: float, coverage_of_test: float = 1.0) -> dict:
    return {
        "role": {"accuracy": 0.8, "macroF1": 0.7, "ece": 0.05},
        "families": {"microF1": micro, "macroF1": micro},
        "automation": {"0.05": {"coverage": 0.0}, "0.1": {"coverage": auto10}},
        "coverageOfTest": coverage_of_test,
    }


def test_criterion_needs_both_the_family_margin_and_automation():
    # 73/340 - 11/170 is 0.15 exactly, but not in floating point.
    assert tables.meets_criterion(_report(73 / 340, 0.5), _report(11 / 170, 0.0))
    alias = _report(0.10, 0.0)
    assert tables.meets_criterion(_report(0.25, 0.5), alias)  # both at the bar
    assert not tables.meets_criterion(_report(0.24, 0.9), alias)  # margin short
    assert not tables.meets_criterion(_report(0.60, 0.49), alias)  # too few automated
    assert tables.meets_criterion(_report(0.60, 0.9), None) is None


def test_summary_reports_agreement_test_share_and_criterion():
    agreement = {"passages": 1200, "role": {"fleissKappa": 0.4712, "allAgree": 0.51}}
    text = tables.summary_markdown(
        [
            ("alias", _report(0.10, 0.0)),
            ("kev", _report(0.30, 0.6)),
            ("teacher-x", _report(0.80, 1.0, coverage_of_test=0.7)),
        ],
        agreement,
    )
    assert "not correctness" in text
    assert "Fleiss' κ 0.47 over 1200 passages; all three agree on 51%" in text
    rows = {line.split(" | ")[0]: line for line in text.splitlines() if "| " in line}
    assert rows["| kev"].endswith("| meets |")
    assert rows["| alias"].endswith("| no |")
    assert "| teacher-x | 70% |" in text
    assert "Inter-model" not in tables.summary_markdown([], None)
    tuned = {**_report(0.30, 0.6), "familiesTuned": {"microF1": 0.41, "macroF1": 0.33}}
    assert "| 0.410 | 0.330 |" in tables.summary_markdown([("kev", tuned)], None)


def _evaluated(tmp_path) -> dict:
    from analysis.measure_mapping import draft

    run = tmp_path / "run"
    run.mkdir()
    (run / "adapter_model.safetensors").write_bytes(b"adapter v1")
    return {
        "run": str(run),
        "runResolved": str(run.resolve()),
        "weightsSha256": draft.weights_sha256(run),
        "temperature": 1.25,
        "maxState": 1536,
        "backend": "torch",
        "dtype": "float32",
        "kevRevision": "0a7b8d1",
    }


def _card(evaluated: dict, **changes) -> dict:
    card = {
        "run": evaluated["run"],
        "temperature": evaluated["temperature"],
        "max_state_tokens": 65536,
        "truncate_states": False,
        "backend": "torch",
        "dtype": "float32",
    }
    return {**card, **changes}


def test_served_model_must_be_the_evaluated_one(tmp_path):
    from analysis.measure_mapping import draft

    ev = _evaluated(tmp_path)
    assert draft.check_served(_card(ev), ev) == []
    assert draft.check_served(_card(ev, run="jaredpalmer/kev-0.6b"), ev)
    assert draft.check_served(_card(ev, temperature=1.0), ev)
    assert draft.check_served(
        _card(ev, dtype="bfloat16"), ev
    )  # kev.serve's MPS default
    assert draft.check_served(_card(ev, backend="mlx"), ev)
    assert draft.check_served(_card(ev, truncate_states=True), ev)
    assert draft.check_served(_card(ev, max_state_tokens=384), ev)
    assert draft.check_served(None, ev) == ["no model server answered"]
    (tmp_path / "run" / "adapter_model.safetensors").write_bytes(b"retrained")
    assert draft.check_served(_card(ev), ev) == [
        "its weights changed after the evaluation"
    ]


def test_served_run_is_matched_by_directory_not_by_name(tmp_path):
    from analysis.measure_mapping import draft

    ev = _evaluated(tmp_path)
    (tmp_path / "link").symlink_to(tmp_path / "run")
    assert draft.check_served(_card(ev, run=str(tmp_path / "link")), ev) == []
    # A relative path names whatever directory the server started in.
    relative = {**ev, "run": "runs/ft", "hub": False}
    assert "relative path" in draft.check_served(_card(relative), relative)[0]
    (tmp_path / "run" / "adapter_model.safetensors").unlink()
    assert draft.check_served(_card(ev), ev) == [
        "the evaluated run directory no longer holds its weights"
    ]
    older = {k: v for k, v in ev.items() if k != "dtype"}
    assert "did not record its dtype" in draft.check_served(_card(ev), older)[0]
    hub = {**ev, "run": "jaredpalmer/kev-0.6b", "hub": True, "runResolved": "/x"}
    assert draft.check_served(_card(hub), hub) == []
    assert draft.check_served(_card(hub, run="jaredpalmer/kev-0.8b"), hub)


def test_model_label_never_shows_a_local_path():
    from analysis.measure_mapping import draft

    assert draft.model_label({"run": "../kev/runs/measuremap-ft"}) == "measuremap-ft"
    assert draft.model_label({"run": "~/old-runs/ft"}) == "ft"
    assert draft.model_label({"run": ".", "runResolved": "/a/kev-run"}) == "kev-run"
    assert draft.model_label({"run": "."}) == "a local Kev run"
    assert draft.model_label({"run": "owner/kev@abc123"}) == "owner/kev@abc123"
    assert draft.model_label({"run": "runs/ft", "hub": False}) == "ft"


def test_weights_digest_matches_kev_for_adapters_and_shards(tmp_path):
    import hashlib

    from analysis.measure_mapping import draft

    (tmp_path / "adapter_model.safetensors").write_bytes(b"a")
    assert draft.weights_sha256(tmp_path) == hashlib.sha256(b"a").hexdigest()
    full = tmp_path / "full"
    full.mkdir()
    for name, data in (
        ("model-00002.safetensors", b"y"),
        ("model-00001.safetensors", b"x"),
    ):
        (full / name).write_bytes(data)
    lines = "".join(
        f"model-0000{i}.safetensors:{hashlib.sha256(d).hexdigest()}\n"
        for i, d in ((1, b"x"), (2, b"y"))
    )
    assert draft.weights_sha256(full) == hashlib.sha256(lines.encode()).hexdigest()
    assert draft.weights_sha256(tmp_path / "missing") is None


def test_draft_records_the_model_and_calibration_it_used(tmp_path):
    from analysis.measure_mapping import draft
    from protocol.evidence import validate_evidence_map

    ev = _evaluated(tmp_path)
    note = draft.provenance(
        ev, report="kev-0.6b-finetuned", threshold=0.7065, budget=0.1
    )
    assert f"weights sha256 {ev['weightsSha256'][:12]}" in note
    assert "Model: run (" in note and str(tmp_path) not in note  # no local path
    assert draft.model_label({"run": "jaredpalmer/kev-0.6b"}) == "jaredpalmer/kev-0.6b"
    assert "Kev 0a7b8d1, temperature 1.250" in note
    assert "below 0.707" in note and "10% error budget" in note
    assert "set by hand" in draft.provenance(ev, report="r", threshold=0.5, budget=None)
    assert "family's decision threshold" not in note
    fitted = draft.provenance(
        ev, report="r", threshold=0.7, budget=0.1, families_fitted=True
    )
    assert fitted.endswith(
        "Each family's decision threshold was fitted on the same split."
    )
    paper = {"arxivId": "2501.00002", "title": "B", "version": None}
    para = [{"index": 0, "section": "Method", "text": "We timed every task."}]
    reply = _answers(
        {"used": 0.9, "discussed": 0.05, "none": 0.05}, {"completion_time": 0.9}
    )
    doc, _ = draft.draft(
        paper,
        para,
        lambda request: reply,
        role_threshold=0.7,
        model_name=draft.model_label(ev),
        provenance_note=note,
    )
    assert validate_evidence_map(doc) == []
    assert doc["description"].endswith(note)
    assert doc["relations"][0]["review"]["status"] == "unreviewed"


def test_served_model_is_none_when_unreachable():
    from analysis.measure_mapping import draft

    assert draft.served_model("http://127.0.0.1:9", timeout=0.5) is None


@contextlib.contextmanager
def _server(reply: bytes):
    """A local TCP server that reads a request and answers with ``reply`` bytes."""

    class Handler(socketserver.BaseRequestHandler):
        def handle(self):
            self.request.recv(65536)
            self.request.sendall(reply)

    with socketserver.TCPServer(("127.0.0.1", 0), Handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            yield f"http://127.0.0.1:{server.server_address[1]}"
        finally:
            server.shutdown()


def _http(body) -> bytes:
    data = json.dumps(body).encode()
    head = f"HTTP/1.1 200 OK\r\nContent-Length: {len(data)}\r\n"
    return (head + "Connection: close\r\n\r\n").encode() + data


BROKEN_REPLIES = [
    b"",  # the server accepted and then dropped the connection
    b"not http\r\n\r\n",
    _http({"models": None, "answers": None}),
    _http({"models": ["x"], "answers": ["x"]}),
    _http([1]),
]


@pytest.mark.parametrize("reply", BROKEN_REPLIES)
def test_broken_server_replies_are_failures_not_crashes(reply):
    from analysis.measure_mapping import draft

    with _server(reply) as url:
        assert draft.served_model(url, timeout=2) is None
        assert (
            draft.systemone(url, timeout=2)(kev_export.request(_passage("1", "t")))
            is None
        )


def test_served_model_reads_the_first_card():
    from analysis.measure_mapping import draft

    with _server(_http({"models": [{"run": "r"}]})) as url:
        assert draft.served_model(url, timeout=2) == {"run": "r"}


def test_malformed_answers_count_as_failed_paragraphs():
    from analysis.measure_mapping import draft

    good = _answers({"used": 0.9, "discussed": 0.05, "none": 0.05}, {})
    replies = iter(
        [
            {"role": good["role"]},  # no family answers
            {**good, "role": {}},  # no role probabilities
            {**good, "role": {"probabilities": {"used": float("nan")}}},
            {**good, "role": {"probabilities": {"used": 1.5}}},
        ]
    )
    paras = [{"index": i, "section": "Method", "text": "t"} for i in range(4)]
    paper = {"arxivId": "2501.00003", "title": "C", "version": None}
    _, summary = draft.draft(
        paper, paras, lambda request: next(replies), role_threshold=0.5
    )
    assert summary["failed"] == 4


def test_eligible_paragraphs_match_what_measuremap_samples():
    words = " ".join(["word"] * 30)
    paras = [
        {"section": "3 Method", "text": words},
        {"section": "Acknowledgements", "text": words},
        {"section": "References", "text": words},
        {"section": "3 Method", "text": "too short"},
    ]
    assert passages.eligible(paras) == paras[:1]


def _cli(tmp_path, monkeypatch):
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / "scripts/measure_mapping.py"
    spec = importlib.util.spec_from_file_location("measure_mapping_cli", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "WORK", tmp_path)
    return module


def test_work_option_points_every_step_at_another_round(tmp_path, monkeypatch):
    cli = _cli(tmp_path / "round1", monkeypatch)
    later = tmp_path / "round3"
    (later / "labels").mkdir(parents=True)
    (later / "passages.jsonl").write_text(
        json.dumps({"passageId": "a", "arxivId": "1"}) + "\n"
    )
    for t in ("mistral", "claude", "codex"):
        (later / "labels" / f"{t}.jsonl").write_text(
            json.dumps({"passageId": "a", "role": "none", "families": []}) + "\n"
        )
    cli.main(["--work", str(later), "consensus"])
    assert (later / "consensus.jsonl").exists()
    assert not (tmp_path / "round1").exists()


def test_draft_map_refuses_a_threshold_that_skips_everything(tmp_path, monkeypatch):
    import argparse

    cli = _cli(tmp_path, monkeypatch)
    (tmp_path / "predictions").mkdir()
    (tmp_path / "reports").mkdir()
    (tmp_path / "predictions" / "m.meta.json").write_text(json.dumps({"run": "r"}))
    report = {"automation": {"0.1": {"threshold": 1.01}}}
    (tmp_path / "reports" / "m.json").write_text(json.dumps(report))
    args = argparse.Namespace(
        report="m", role_threshold=None, kev_url="http://127.0.0.1:9"
    )
    with pytest.raises(SystemExit, match="would skip every paragraph"):
        cli.draft_map(args)


def test_leave_one_out_gold_and_teachers_outside_the_list(tmp_path, monkeypatch):
    cli = _cli(tmp_path, monkeypatch)
    labels = {
        "a": {"role": "used", "families": ["workload", "fatigue"]},
        "b": {"role": "used", "families": ["workload"]},
        "c": {"role": "none", "families": []},
    }
    for teacher, vote in labels.items():
        cli._write_jsonl(
            tmp_path / "labels" / f"{teacher}.jsonl", [{"passageId": "1", **vote}]
        )
    row = {"passageId": "1", "role": "none", "families": []}
    gold = cli._loo_gold([row], "c", ["a", "b", "c"])
    assert gold[0]["role"] == "used" and gold[0]["families"] == ["workload"]
    assert cli._loo_gold([row], "a", ["a", "b", "c"]) == []  # b and c disagree
    # A teacher outside the list: gold from all listed ones (no unpacking error).
    assert cli._loo_gold([row], "d", ["a", "b"])[0]["families"] == ["workload"]


def _human_fixture():
    gold = [
        {
            "passageId": f"q{i:02d}",
            "arxivId": f"a{i % 6}",
            "role": ["used", "none", "discussed"][i % 3],
            "roleUnanimous": i % 2 == 0,
            "families": ["workload"] if i % 3 == 0 else [],
            "familiesAgreed": True,
        }
        for i in range(30)
    ]
    passages = {
        g["passageId"]: {"title": "T", "section": "Method", "text": f"text {i}"}
        for i, g in enumerate(gold)
    }
    return gold, passages


def test_human_sample_is_stratified_capped_and_deterministic():
    from analysis.measure_mapping import human

    gold, _ = _human_fixture()
    items = human.sample(gold, n=12, per_paper=2)
    assert items == human.sample(gold, n=12, per_paper=2)
    assert len(items) == 12
    assert max(Counter(g["arxivId"] for g in items).values()) <= 2
    assert {g["role"] for g in items} == {"used", "none", "discussed"}
    assert len(human.sample(gold, n=100)) <= 30


def test_human_kit_is_blind_and_uses_the_teachers_rules():
    from analysis.measure_mapping import human, teachers

    gold, passages = _human_fixture()
    items = human.sample(gold, n=9, per_paper=3)
    text = human.guidelines(len(items))
    assert teachers.RULES in text and teachers.RULES in teachers.prompt([])
    assert all(f"`{f}`" in text for f in families.FAMILY_IDS)
    a, b = human.sheet(items, passages, "A"), human.sheet(items, passages, "B")
    rows_a = list(csv.DictReader(io.StringIO(a)))
    assert set(rows_a[0]) == set(human.COLUMNS)
    assert all(r["role"] == r["families"] == "" for r in rows_a)  # nothing to copy
    assert "workload" not in a and "used" not in a  # no consensus leaks in
    assert sorted(a.splitlines()) == sorted(b.splitlines())  # same rows ...
    assert a != b  # ... in a different order
    assert set(human.key(items)) == {r["item"] for r in rows_a}


def test_human_sheets_are_validated_not_guessed():
    from analysis.measure_mapping import human

    text = (
        "item,paper,section,paragraph,role,families,note\n"
        "H001,T,S,P,used,workload; completion_time,\n"
        "H002,T,S,P,,,\n"
        "H003,T,S,P,maybe,,\n"
        "H004,T,S,P,used,,\n"
        "H005,T,S,P,none,workload,\n"
        "H006,T,S,P,used,mood,\n"
    )
    labels, problems = human.read_sheet(text)
    assert labels == {
        "H001": {"role": "used", "families": ["completion_time", "workload"]}
    }
    assert [p.split(":")[0] for p in problems] == ["H003", "H004", "H005", "H006"]


def test_human_score_measures_coders_consensus_and_models():
    from analysis.measure_mapping import human

    gold, passages = _human_fixture()
    consensus = {g["passageId"]: g for g in gold}
    items = gold[:6]
    key_map = {f"H{i + 1:03d}": g["passageId"] for i, g in enumerate(items)}
    truth = {k: {"role": consensus[p]["role"], "families": consensus[p]["families"]}
             for k, p in key_map.items()}  # fmt: skip
    b = {**truth, "H002": {"role": "used", "families": ["fatigue"]}}  # one dispute
    always_none = {
        p: {"roleProbs": {"used": 0, "discussed": 0, "none": 1}, "familyProbs": {}}
        for p in consensus
    }
    result = human.score(
        truth, b, key_map, consensus, {"none-model": (always_none, None)}, reps=0
    )
    assert result["itemsCodedByBoth"] == 6
    assert result["coders"]["roleAgreement"] == 5 / 6
    assert 0 < result["coders"]["roleCohensKappa"] < 1
    assert result["gold"] == {"items": 5, "familyItems": 2, "provisional": True}
    assert result["models"]["consensus"]["role"]["accuracy"] == 1
    assert result["models"]["none-model"]["role"]["accuracy"] == 1 / 5  # one none
    adjudicated = {"H002": {"role": "used", "families": ["fatigue"]}}
    settled = human.score(
        truth, b, key_map, consensus, {}, adjudicated=adjudicated, reps=0
    )
    assert settled["gold"]["items"] == 6 and not settled["gold"]["provisional"]
    assert settled["models"]["consensus"]["role"]["accuracy"] == 5 / 6
    todo = human.disagreements(truth, b, key_map, passages)
    assert [r["item"] for r in csv.DictReader(io.StringIO(todo))] == ["H002"]
    assert "| none-model | 5 |" in human.markdown(result)


def test_human_kit_never_overwrites_coding_sheets(tmp_path, monkeypatch):
    import argparse

    cli = _cli(tmp_path, monkeypatch)
    (tmp_path / "human").mkdir()
    (tmp_path / "human" / "coder-A.csv").write_text("item\n")
    with pytest.raises(SystemExit, match="already holds coding sheets"):
        cli.human_kit(argparse.Namespace(n=10, per_paper=2))


def test_kev_soft_rows_carry_the_teachers_vote_shares():
    votes = [
        {"role": "used", "families": ["workload", "fatigue"]},
        {"role": "used", "families": ["workload"]},
        {"role": "none", "families": []},
    ]
    shares = kev_export.vote_shares(votes)
    assert shares["role"] == {"used": 2 / 3, "discussed": 0.0, "none": 1 / 3}
    assert shares["families"]["workload"] == 1 and shares["families"]["fatigue"] == 0.5
    passage = _passage("1", "We ran NASA-TLX.")
    # families without a majority are left out of hard rows but kept as soft targets
    gold = {"role": "used", "families": ["workload"], "familiesAgreed": False}
    assert set(kev_export.request(passage, gold)["questions"]) == {"role"}
    soft = kev_export.request(passage, gold, shares)["questions"]
    assert soft["role"]["label"] == "used" and soft["role"]["target"] == shares["role"]
    assert soft["f_fatigue"]["target"] == {"false": 0.5, "true": 0.5}
    # a row the consensus calls none keeps hard "no family" labels
    none = kev_export.request(
        passage, {"role": "none", "families": [], "familiesAgreed": True}, shares
    )["questions"]
    assert "target" not in none["f_workload"] and none["f_workload"]["label"] is False


def test_extra_sample_takes_new_paragraphs_round_robin():
    measured = (
        "We measured completion time and workload with NASA-TLX in this study. " * 3
    )
    plain = "The tool shows a sidebar with suggestions next to the editor window. " * 3

    def paras():
        return [
            {"index": i, "section": "Method", "text": measured if i % 2 else plain}
            for i in range(10)
        ]

    papers = [({"arxivId": a, "title": a, "version": None}, paras()) for a in "abc"]
    taken = {("a", 1), ("b", 1)}
    rows = passages.extra_sample(papers, taken, lexicon=6, other=4)
    assert rows == passages.extra_sample(papers, taken, lexicon=6, other=4)
    strata = Counter(r["stratum"] for r in rows)
    assert strata == {"extra-lexicon": 6, "extra-random": 4}
    assert not {(r["arxivId"], r["paragraphIndex"]) for r in rows} & taken
    lexicon = [r for r in rows if r["stratum"] == "extra-lexicon"]
    assert Counter(r["arxivId"] for r in lexicon) == {"a": 2, "b": 2, "c": 2}
    assert all(r["paragraphIndex"] % 2 for r in lexicon)
    # asking for more than exists returns what exists
    assert len(passages.extra_sample(papers, set(), lexicon=99, other=0)) == 15


def test_kev_export_adds_extra_rows_with_one_teachers_labels(tmp_path, monkeypatch):
    import argparse

    cli = _cli(tmp_path, monkeypatch)
    train = _passage("t1", "We ran NASA-TLX.")
    extra = _passage("x1", "We logged completion time.")
    (tmp_path / "passages.jsonl").write_text(
        json.dumps({**train, "arxivId": "a"}) + "\n"
    )
    (tmp_path / "consensus.jsonl").write_text(
        json.dumps({"passageId": "t1", "arxivId": "a", "split": "train",
                    "role": "used", "families": ["workload"], "familiesAgreed": True})
        + "\n"
    )  # fmt: skip
    (tmp_path / "passages-extra.jsonl").write_text(json.dumps(extra) + "\n")
    (tmp_path / "labels").mkdir()
    for t in ("mistral", "claude", "codex"):
        (tmp_path / "labels" / f"{t}.jsonl").write_text("")
    (tmp_path / "labels-extra").mkdir()
    (tmp_path / "labels-extra" / "claude.jsonl").write_text(
        json.dumps({"passageId": "x1", "role": "used", "families": ["completion_time"]})
        + "\n"
    )
    args = argparse.Namespace(
        unlabelled=False, soft=False, extra="claude",
        teachers=["mistral", "claude", "codex"],
    )  # fmt: skip
    cli.kev_export(args)
    out = tmp_path / "kev" / "train-extra-claude.jsonl"
    rows = [json.loads(x) for x in out.open()]
    assert [r["_meta"]["passageId"] for r in rows] == ["t1", "x1"]
    assert rows[1]["questions"]["f_completion_time"]["label"] is True
    assert rows[1]["questions"]["role"]["label"] == "used"


def test_kev_export_extra_consensus_and_disputed_labelling(tmp_path, monkeypatch):
    import argparse

    from analysis.measure_mapping import teachers as teachers_module

    cli = _cli(tmp_path, monkeypatch)
    (tmp_path / "passages.jsonl").write_text("")
    (tmp_path / "consensus.jsonl").write_text("")
    extra = [_passage(f"x{i}", "We logged completion time.") for i in range(3)]
    (tmp_path / "passages-extra.jsonl").write_text(
        "".join(json.dumps(p) + "\n" for p in extra)
    )
    (tmp_path / "labels").mkdir()
    for t in ("mistral", "claude", "codex"):
        (tmp_path / "labels" / f"{t}.jsonl").write_text("")
    (tmp_path / "labels-extra").mkdir()

    def write(teacher, rows):
        (tmp_path / "labels-extra" / f"{teacher}.jsonl").write_text(
            "".join(
                json.dumps({"passageId": p, "role": r, "families": f}) + "\n"
                for p, r, f in rows
            )
        )

    used = ("used", ["completion_time"])
    write("claude", [("x0", *used), ("x1", *used), ("x2", *used)])
    write("codex", [("x0", *used), ("x1", "none", [])])  # x2 not yet labelled
    asked = []
    monkeypatch.setattr(
        teachers_module, "label", lambda rows, *a, **k: asked.extend(rows) or {}
    )
    monkeypatch.setattr(cli, "_mistral_ask", lambda: None)
    label = argparse.Namespace(teacher="mistral", extra=True, disputed=True, workers=1)
    cli.label(label)
    assert [p["passageId"] for p in asked] == ["x1"]
    with pytest.raises(SystemExit):
        cli.label(argparse.Namespace(teacher="codex", extra=True, disputed=True))

    write("mistral", [("x1", "none", [])])
    args = argparse.Namespace(
        unlabelled=False, soft=False, extra="consensus",
        teachers=["mistral", "claude", "codex"],
    )  # fmt: skip
    cli.kev_export(args)
    out = tmp_path / "kev" / "train-extra-consensus.jsonl"
    rows = [json.loads(x) for x in out.open()]
    assert [r["_meta"]["passageId"] for r in rows] == ["x0", "x1"]
    assert rows[0]["questions"]["f_completion_time"]["label"] is True
    assert rows[1]["questions"]["role"]["label"] == "none"
