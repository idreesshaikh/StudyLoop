"""A study's design as one file, to run the same study again or adapt it."""

from __future__ import annotations

import yaml
from fastapi import HTTPException
from protocol.loader import validate_protocol
from protocol.names import current

from middleware.compiler import RESEARCHER_PLACEHOLDER
from middleware.export_bundle import protocol_yaml

MAX_CHARS = 1_000_000
# A small YAML file can describe an endless one by repeating parts of itself.
MAX_VALUES = 100_000

NOT_A_STUDY = "This isn’t a StudyLoop study file. Export saves one as .yaml."


def study_file(protocol: dict, drawn: dict[str, str]) -> bytes:
    """The protocol, then the condition drawn for each participant, which only this
    study knows. StudyGaze reads both; a new study starts from the protocol alone."""
    file = protocol_yaml(protocol)
    if drawn:
        file += (
            b"---\n"
            + yaml.safe_dump(
                {"drawnConditions": drawn}, sort_keys=False, allow_unicode=True
            ).encode()
        )
    return file


def _too_large(document: object) -> bool:
    waiting, seen = [document], 0
    while waiting:
        seen += 1
        if seen > MAX_VALUES:
            return True
        value = waiting.pop()
        if isinstance(value, dict):
            waiting.extend(value.values())
        elif isinstance(value, list):
            waiting.extend(value)
    return False


def read_study_file(text: object) -> dict:
    """The protocol in a study file, ready to start a new study from.

    The researchers, the ethics approval and the places belong to the study it came
    from, so they stay behind."""
    if not isinstance(text, str) or len(text) > MAX_CHARS:
        raise HTTPException(422, NOT_A_STUDY)
    try:
        protocol = next(yaml.safe_load_all(text), None)
    except (yaml.YAMLError, RecursionError, ValueError) as exc:
        raise HTTPException(422, NOT_A_STUDY) from exc
    if (
        not isinstance(protocol, dict)
        or not isinstance(protocol.get("study"), dict)
        or "protocolVersion" not in protocol
        or _too_large(protocol)
    ):
        raise HTTPException(422, NOT_A_STUDY)
    protocol = current(protocol)
    if problems := validate_protocol(protocol):
        raise HTTPException(
            422,
            "This study file was changed or comes from a newer StudyLoop, and can’t "
            f"be used. First problem: {problems[0]}",
        )
    protocol["study"] = {
        "id": protocol["study"]["id"],
        "title": protocol["study"]["title"],
        "researchers": [RESEARCHER_PLACEHOLDER],
    }
    protocol["participants"].pop("places", None)
    return protocol
