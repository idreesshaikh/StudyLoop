"""The glossary names real protocol fields, and its avoided words stay out of
the user-facing documentation and the web app's interface source (#62)."""

from __future__ import annotations

import json
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
GLOSSARY = REPO / "docs/reference/glossary.md"
# The pages written for researchers and participants; docs/develop/ is for developers.
USER_DOCS = ("get-started", "platform", "extension", "reference")
SCHEMA = REPO / "protocol/src/protocol/schema/study-protocol.schema.json"
# Design names ("within-subjects", also built in code as `${x}-subjects`) and the
# idiom "change the subject" are not about people.
ALLOWED = re.compile(
    r"(?:\b(?:within|between|mixed)[- ]|[)}]-)subjects?\b|change the subject",
    re.IGNORECASE,
)


def _rows() -> list[list[str]]:
    rows = []
    for line in GLOSSARY.read_text("utf-8").splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if (
            len(cells) == 4
            and cells[0] not in {"Term", "---"}
            and set(cells[0]) != {"-"}
        ):
            rows.append(cells)
    return rows


def test_glossary_fields_exist_in_the_protocol_schema():
    schema = json.loads(SCHEMA.read_text("utf-8"))
    fields = [r[1].strip("`") for r in _rows() if r[1] not in {"–", "-", ""}]
    assert fields, "the glossary lists protocol fields"
    for field in fields:
        node = schema
        for part in field.split("."):
            props = node.get("properties") or node.get("items", {}).get(
                "properties", {}
            )
            assert part in props, f"glossary names unknown protocol field {field}"
            node = props[part]


def _avoided() -> list[str]:
    return [w.strip() for r in _rows() for w in r[3].split(",") if w.strip()]


def _user_facing() -> list[Path]:
    docs = [REPO / "docs/index.md"] + [
        p
        for part in USER_DOCS
        for p in (REPO / "docs" / part).rglob("*.md")
        if p != GLOSSARY
    ]
    ui = [
        p
        for p in (REPO / "platform/src").rglob("*")
        if p.suffix in {".ts", ".tsx"} and not re.search(r"\.(test|spec)\.", p.name)
    ]
    return docs + ui


def test_avoided_terms_stay_out_of_user_facing_text():
    words = _avoided()
    assert "subjects" in words and "control group" in words
    pattern = re.compile(r"\b(?:" + "|".join(map(re.escape, words)) + r")\b", re.I)
    hits = []
    for path in _user_facing():
        for n, line in enumerate(path.read_text("utf-8").splitlines(), 1):
            for match in pattern.finditer(ALLOWED.sub("", line)):
                hits.append(f"{path.relative_to(REPO)}:{n}: {match.group(0)}")
    assert not hits, "use the glossary's term instead:\n" + "\n".join(hits)
