"""Content-addressed protocol, task, instrument and re-run provenance."""

import hashlib
import json
import tomllib
from importlib import metadata
from pathlib import Path


def studyloop_version() -> str:
    """The release this is, or that the repository will become."""
    try:
        return metadata.version("studyloop")
    except metadata.PackageNotFoundError:
        root = Path(__file__).resolve().parents[3] / "pyproject.toml"
        return tomllib.loads(root.read_text("utf-8"))["project"]["version"]


def content_hash(value: object) -> str:
    """The one hash for a protocol: SHA-256 of its JSON, keys sorted, no spaces."""
    return hashlib.sha256(
        json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            default=str,
        ).encode()
    ).hexdigest()


RECOMPUTE_HASH = """\
```python
import hashlib, json, yaml

document = yaml.safe_load(open("protocol.yaml", encoding="utf-8"))
text = json.dumps(
    document, sort_keys=True, separators=(",", ":"), ensure_ascii=False
)
print(hashlib.sha256(text.encode()).hexdigest())
```
"""


def version_record(value: dict) -> dict:
    return {
        "id": value.get("id"),
        "version": value.get("version", "unversioned"),
        # In another language a questionnaire asks the same, so its answers belong
        # together.
        "sha256": content_hash(
            {k: v for k, v in value.items() if k not in ("contentHash", "translations")}
        ),
    }


def provenance(protocol: dict) -> dict:
    return {
        "protocolId": (protocol.get("study") or {}).get("id"),
        "protocolVersion": protocol.get("protocolVersion"),
        "protocolHash": content_hash(protocol),
        "tasks": [version_record(t) for t in protocol.get("tasks", [])],
        "measureSet": {
            "version": protocol.get("measureSetVersion", "unversioned"),
            "sha256": content_hash(protocol.get("measures", [])),
        },
        "instruments": [
            version_record(i)
            for i in protocol.get("instruments", {}).get("surveys", [])
        ],
        "toolVersions": protocol.get("toolVersions", {}),
        "rerunOf": protocol.get("rerunOf"),
    }


def compare_designs(original: dict, rerun: dict) -> dict:
    fields = (
        "participants",
        "conditions",
        "tasks",
        "measures",
        "measureSetVersion",
        "instruments",
        "analysisPlan",
        "toolVersions",
        "covariate",
    )
    return {
        "original": provenance(original),
        "rerun": provenance(rerun),
        "fields": [
            {
                "field": k,
                "original": original.get(k),
                "rerun": rerun.get(k),
                "changed": original.get(k) != rerun.get(k),
            }
            for k in fields
        ],
        "pooled": False,
    }
