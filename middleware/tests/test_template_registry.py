"""Template registry tests."""

import pytest
from protocol.loader import validate_protocol

from middleware import template_registry as tr

SKELETONS = ("two-group-rct-v1", "within-subjects-crossover-v1")


def test_registry_is_valid():
    """
    F2.3 (and the registry invariant): the shipped registry has no problems  -  schema,
    mandatory citations, every recipe exists, every skeleton placeholder is a declared
    parameter.
    """
    assert tr.validate_registry() == []


def test_every_template_instantiates_to_a_valid_protocol():
    """
    F1.1: each registry template instantiates (with defaults) into a protocol that
    passes protocol validation with zero hand edits.
    """
    for ident in SKELETONS:
        result = tr.instantiate_template(ident, {})
        assert validate_protocol(result["protocol"]) == [], ident


def test_every_template_accepts_a_full_day_session():
    for ident in SKELETONS:
        result = tr.instantiate_template(ident, {"sessionMinutes": 1440})
        assert result["protocol"]["session"]["durationMinutes"] == 1440, ident
        assert validate_protocol(result["protocol"]) == [], ident
        with pytest.raises(tr.TemplateError):
            tr.instantiate_template(ident, {"sessionMinutes": 1441})


def test_nonexistent_recipe_fails_validation():
    """
    F2.3: a template promising a recipe the platform can't run is caught at registry
    validation, before anyone instantiates it.
    """
    doc = tr.load_template("two-group-rct-v1")
    doc = {
        **doc,
        "protocolSkeleton": {
            **doc["protocolSkeleton"],
            "analysisPlan": [{"rq": "RQ-1", "recipes": ["no-such-recipe"]}],
        },
    }
    problems = tr.validate_template(doc)
    assert any("no-such-recipe" in p for p in problems)


def test_templates_are_parsed_once_and_again_only_after_a_change(tmp_path, monkeypatch):
    path = tmp_path / "one.yaml"
    path.write_text("templateId: one\ntitle: First\n", "utf-8")
    monkeypatch.setattr(tr, "REGISTRY_DIR", tmp_path)
    parsed = []
    safe_load = tr.yaml.safe_load
    monkeypatch.setattr(
        tr.yaml, "safe_load", lambda text: parsed.append(text) or safe_load(text)
    )

    assert tr.load_template("one")["title"] == "First"
    assert tr.load_template("one")["title"] == "First"
    assert len(parsed) == 1

    path.write_text("templateId: one\ntitle: Renamed\n", "utf-8")
    assert tr.load_template("one")["title"] == "Renamed"
    assert len(parsed) == 2

    path.unlink()
    with pytest.raises(tr.TemplateError):
        tr.load_template("one")


def test_a_caller_cannot_change_a_shared_template():
    tr.load_template("two-group-rct-v1")["protocolSkeleton"].clear()
    assert tr.load_template("two-group-rct-v1")["protocolSkeleton"]


def test_parameter_bounds_are_enforced():
    """
    A supplied parameter below its declared minimum is refused with a named error, not
    silently clamped.
    """
    with pytest.raises(tr.TemplateError):
        tr.instantiate_template("two-group-rct-v1", {"participantPlan": 0})


def test_unknown_parameter_is_refused():
    with pytest.raises(tr.TemplateError):
        tr.instantiate_template("two-group-rct-v1", {"notAParam": 3})


def test_versioning_records_which_version_produced_the_draft():
    """F1.3 (templates): instantiation records the template id + version."""
    result = tr.instantiate_template("two-group-rct-v1", {})
    assert result["templateId"] == "two-group-rct-v1"
    assert result["templateVersion"] >= 1


def test_a_filled_protocol_that_still_fails_validation_reports_plain_field_names(
    monkeypatch,
):
    """
    Rare path: an LLM-supplied parameter passes its own type/bounds check yet the filled
    protocol still fails schema validation (every registry template's own DEFAULTS are
    covered by test_registry_is_valid, so this can only happen with a supplied value).
    """
    raw_errors = [
        "analysisPlan: [] should be non-empty",
        "instruments: {} is not valid under any of the given schemas",
        "study.ethicsRef: '' should be non-empty",
    ]
    monkeypatch.setattr(
        "protocol.loader.validate_protocol", lambda protocol: raw_errors
    )
    with pytest.raises(tr.TemplateError) as excinfo:
        tr.instantiate_template("two-group-rct-v1", {})
    message = str(excinfo.value)
    for jargon in (
        "should be non-empty",
        "is not valid under any of the given schemas",
        "given schemas",
    ):
        assert jargon not in message, message
    for field in ("analysisPlan", "instruments", "study.ethicsRef"):
        assert field in message, message
