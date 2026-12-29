"""Which candidate papers are empirical studies with human participants.

Screening decides inclusion only, from title and abstract, with one model. It is
reported as a single-model screen; its decisions are cached and never relabelled.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from pathlib import Path

from analysis.measure_mapping.teachers import Ask

SCREEN_VERSION = "measure-map-screen-1"
CRITERIA = """Include a paper only if it reports an empirical study in which human \
participants (developers, programmers, students or other people) do software \
development or programming work with or about AI tools, and it describes what \
was measured or observed: controlled experiments, user studies, field or \
observational studies, think-aloud studies, surveys or interview studies.
Exclude: benchmarks or evaluations of models without human participants, tool or \
system papers without a study with people, literature or grey-literature \
reviews, position or vision papers, and mining studies of repositories, pull \
requests or logs without participants."""


def screen_prompt(batch: list[dict]) -> str:
    items = "\n\n".join(
        f"[id={p['arxivId']}]\nTitle: {p['title']}\nAbstract: {p.get('abstract', '')}"
        for p in batch
    )
    return (
        f"{CRITERIA}\n\nAnswer with one JSON object and nothing else:\n"
        '{"decisions": [{"id": "<id>", "include": true|false}]}\n'
        f"with one entry per paper.\n\nPapers:\n\n{items}\n"
    )


def parse_screen(text: str, batch: list[dict]) -> dict[str, bool]:
    start, end = text.find("{"), text.rfind("}")
    try:
        data = json.loads(text[start : end + 1]) if start >= 0 else {}
    except json.JSONDecodeError:
        return {}
    wanted = {p["arxivId"] for p in batch}
    return {
        row["id"]: row["include"]
        for row in (data.get("decisions", []) if isinstance(data, dict) else [])
        if isinstance(row, dict)
        and row.get("id") in wanted
        and isinstance(row.get("include"), bool)
    }


def screen(
    papers: list[dict],
    ask: Ask,
    path: Path,
    *,
    batch_size: int = 25,
    pause: float = 1.5,
    log: Callable[[str], None] = print,
) -> dict[str, bool]:
    decided: dict[str, bool] = {}
    if path.exists():
        for line in path.read_text().splitlines():
            row = json.loads(line)
            decided[row["arxivId"]] = row["include"]
    todo = [p for p in papers if p["arxivId"] not in decided]
    for start in range(0, len(todo), batch_size):
        batch = todo[start : start + batch_size]
        try:
            answer = ask(screen_prompt(batch))
        except (RuntimeError, OSError, KeyError) as error:
            log(f"screen batch at {start}: {error}")
            time.sleep(30)
            continue
        found = parse_screen(answer.text, batch)
        with path.open("a") as handle:
            for arxiv_id, include in found.items():
                handle.write(
                    json.dumps(
                        {
                            "arxivId": arxiv_id,
                            "include": include,
                            "model": answer.model,
                            "screen": SCREEN_VERSION,
                        }
                    )
                    + "\n"
                )
        decided.update(found)
        log(f"screened {len(decided)}/{len(papers)}")
        time.sleep(pause)
    return decided
