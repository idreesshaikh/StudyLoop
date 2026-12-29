"""The skeletons a plan is compiled onto, and the check for mined candidates.

The designs researchers start from are in :mod:`middleware.designs`.
"""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any

import jsonschema
import yaml

from middleware.settings import ROOT

REGISTRY_DIR = ROOT / "templates" / "registry"
SCHEMA_FILE = ROOT / "templates" / "schemas" / "template.schema.json"

_EXACT_PLACEHOLDER = re.compile(r"^\{\{\s*(\w+)\s*\}\}$")
_EMBEDDED_PLACEHOLDER = re.compile(r"\{\{\s*(\w+)\s*\}\}")


class TemplateError(Exception):
    """
    A template problem with a human-readable message (mirrors
    ``protocol.errors.ProtocolError``'s posture).
    """


def _load_schema() -> dict:
    return json.loads(SCHEMA_FILE.read_text("utf-8"))


# Each parsed file with the change time and size it was read at. Parsing the whole
# registry takes a few hundred milliseconds and one compile needs it several times.
_parsed: dict[Path, tuple[tuple[int, int], Any]] = {}


def read_document(path: Path) -> Any:
    """One parsed registry file, parsed again only when the file has changed."""
    stat = path.stat()
    stamp = (stat.st_mtime_ns, stat.st_size)
    held = _parsed.get(path)
    if held is None or held[0] != stamp:
        try:
            held = (stamp, yaml.safe_load(path.read_text("utf-8")))
        except yaml.YAMLError as exc:
            raise TemplateError(f"invalid YAML in {path.name}: {exc}") from exc
        _parsed[path] = held
    return held[1]


def _read_all() -> list[tuple[Path, dict]]:
    """
    Every registry document, unvalidated, sorted by filename for deterministic listings.

    The documents are shared between calls: copy one before handing it to a caller.
    """
    docs = []
    for path in sorted(REGISTRY_DIR.glob("*.yaml")):
        doc = read_document(path)
        if isinstance(doc, dict):
            docs.append((path, doc))
    return docs


def load_template(template_id: str, version: int | None = None) -> dict:
    """Load one template by id; highest ``templateVersion`` unless pinned."""
    candidates = [
        doc
        for _, doc in _read_all()
        if doc.get("templateId") == template_id
        and (version is None or doc.get("templateVersion") == version)
    ]
    if not candidates:
        pin = f" version {version}" if version is not None else ""
        raise TemplateError(
            f"template {template_id!r}{pin} not found in {REGISTRY_DIR}"
        )
    return copy.deepcopy(max(candidates, key=lambda d: d.get("templateVersion", 1)))


def validate_template(doc: dict) -> list[str]:
    """Schema + citation + recipe-existence problems for one document."""
    validator = jsonschema.Draft202012Validator(_load_schema())
    problems = [
        f"{doc.get('templateId', '?')}: "
        + ".".join(str(p) for p in err.absolute_path)
        + f": {err.message}"
        for err in sorted(
            validator.iter_errors(doc), key=lambda e: list(e.absolute_path)
        )
    ]
    if problems:
        return problems
    tid = doc["templateId"]
    known = _recipe_catalogue()
    for entry in doc["protocolSkeleton"].get("analysisPlan", []):
        for recipe_id in entry.get("recipes", []):
            if recipe_id not in known:
                problems.append(
                    f"{tid}: analysisPlan names recipe {recipe_id!r} which "
                    f"does not exist in the analysis catalogue (F2.3: a "
                    f"template cannot promise an analysis the platform "
                    f"can't run)"
                )
    # Every {{ placeholder }} in the skeleton must be a declared parameter, else the
    # template passes validation but cannot instantiate (F1.1: a template *instantiates*
    # into a valid protocol  -  validation must guarantee that, not just schema-shape).
    declared = set(doc.get("parameters", {}))
    used = _skeleton_placeholders(doc.get("protocolSkeleton", {}))
    for name in sorted(used - declared):
        problems.append(
            f"{tid}: protocolSkeleton uses {{{{ {name} }}}} but no parameter "
            f"{name!r} is declared  -  the template could not instantiate"
        )
    return problems


def _skeleton_placeholders(node: Any) -> set[str]:
    """Every ``{{ name }}`` referenced anywhere in the skeleton."""
    found: set[str] = set()
    if isinstance(node, str):
        found.update(_EMBEDDED_PLACEHOLDER.findall(node))
    elif isinstance(node, list):
        for item in node:
            found |= _skeleton_placeholders(item)
    elif isinstance(node, dict):
        for value in node.values():
            found |= _skeleton_placeholders(value)
    return found


def _recipe_catalogue() -> frozenset[str]:
    """Recipe ids the platform can actually run."""
    try:
        import analysis.recipes  # noqa: F401 - registers recipes on import
        from analysis.core import REGISTRY
    except ImportError as exc:  # pragma: no cover - broken install only
        raise TemplateError(
            f"analysis recipe catalogue unavailable ({exc}); cannot verify "
            "template statistical plans"
        ) from exc
    return frozenset(REGISTRY.keys())


def validate_registry() -> list[str]:
    """All problems across the registry ([] = every template valid)."""
    problems = []
    seen: set[tuple[str, int]] = set()
    for path, doc in _read_all():
        problems.extend(validate_template(doc))
        key = (doc.get("templateId", path.stem), doc.get("templateVersion", 1))
        if key in seen:
            problems.append(f"{path.name}: duplicate templateId@templateVersion {key}")
        seen.add(key)
    return problems


def _coerce(name: str, definition: dict, value: Any) -> Any:
    """Type-check and coerce one supplied parameter value."""
    kind = definition.get("type", "string")
    try:
        if kind in ("int", "participants"):
            value = int(value)
        elif kind == "float":
            value = float(value)
        elif kind == "bool":
            if isinstance(value, str):
                value = value.lower() in ("true", "1", "yes")
            value = bool(value)
        elif kind == "conditions":
            if not (
                isinstance(value, list)
                and value
                and all(isinstance(c, str) and c for c in value)
            ):
                raise ValueError("must be a non-empty list of names")
            return value
        else:
            value = str(value)
    except (TypeError, ValueError) as exc:
        raise TemplateError(f"parameter {name!r}: {exc}") from exc
    minimum, maximum = definition.get("min"), definition.get("max")
    if minimum is not None and isinstance(value, (int, float)) and value < minimum:
        raise TemplateError(f"parameter {name!r}: {value} is below min {minimum}")
    if maximum is not None and isinstance(value, (int, float)) and value > maximum:
        raise TemplateError(f"parameter {name!r}: {value} is above max {maximum}")
    allowed = definition.get("enum")
    if allowed and value not in allowed:
        raise TemplateError(f"parameter {name!r}: {value!r} not one of {allowed}")
    if kind == "string" and len(str(value)) < definition.get("minLength", 0):
        raise TemplateError(f"parameter {name!r}: shorter than minLength")
    return value


def resolve_parameters(template: dict, supplied: dict) -> dict:
    """Defaults + supplied values, typed and bounds-checked."""
    definitions = template.get("parameters", {})
    unknown = sorted(set(supplied) - set(definitions))
    if unknown:
        raise TemplateError(
            f"unknown parameter(s) {', '.join(unknown)} for {template['templateId']}"
        )
    resolved = {}
    missing = []
    for name, definition in definitions.items():
        if name in supplied:
            resolved[name] = _coerce(name, definition, supplied[name])
        elif "default" in definition:
            resolved[name] = definition["default"]
        else:
            missing.append(name)
    if missing:
        raise TemplateError(f"missing required parameter(s): {', '.join(missing)}")
    return resolved


def _fill(node: Any, values: dict) -> Any:
    """Recursively fill placeholders; exact placeholders keep the value's type."""
    if isinstance(node, str):
        exact = _EXACT_PLACEHOLDER.match(node)
        if exact:
            name = exact.group(1)
            if name not in values:
                raise TemplateError(f"unfilled placeholder {{{{ {name} }}}}")
            return values[name]

        def _sub(match: re.Match) -> str:
            name = match.group(1)
            if name not in values:
                raise TemplateError(f"unfilled placeholder {{{{ {name} }}}}")
            return str(values[name])

        return _EMBEDDED_PLACEHOLDER.sub(_sub, node)
    if isinstance(node, list):
        return [_fill(item, values) for item in node]
    if isinstance(node, dict):
        return {key: _fill(value, values) for key, value in node.items()}
    return node


def _plain_fields(errors: list[str]) -> str:
    """A schema error list, as the field names a researcher would recognise."""
    fields: list[str] = []
    for error in errors:
        head, _, _ = error.partition(": ")
        field = head if head and head != "(document root)" else "the protocol"
        if field not in fields:
            fields.append(field)
    return ", ".join(fields)


def instantiate_template(
    template_id: str, parameters: dict, *, version: int | None = None
) -> dict:
    """Template + parameters → validated protocol dict."""
    return instantiate_doc(load_template(template_id, version), parameters)


def instantiate_doc(template: dict, parameters: dict) -> dict:
    """The same fill, for a template *document* rather than a registry id."""
    from protocol.loader import validate_protocol

    template_id = template.get("templateId", "template")
    problems = validate_template(template)
    if problems:
        raise TemplateError("; ".join(problems))
    values = resolve_parameters(template, parameters)
    protocol = _fill(template["protocolSkeleton"], values)
    errors = validate_protocol(protocol)
    if errors:
        # This only fires when an LLM-supplied parameter value passes its own
        # type/bounds check yet still leaves the filled protocol schema- invalid (every
        # registered template's own defaults are checked clean by validate_registry(),
        # so a bad DEFAULT can't reach here).
        raise TemplateError(
            f"{template_id} could not fill: {_plain_fields(errors)}. "
            "Try a different template, or answer with a value in range."
        )
    return {
        "protocol": protocol,
        "templateId": template["templateId"],
        "templateVersion": template.get("templateVersion", 1),
        "parameters": values,
    }
