"""Replication-kit export."""

from __future__ import annotations

import functools
import gzip
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
from importlib import metadata, resources
from pathlib import Path

from protocol.conduct import protocol_files
from protocol.design_card import design_card, design_card_markdown
from protocol.errors import ProtocolError
from protocol.loader import load_protocol
from protocol.versioning import RECOMPUTE_HASH, content_hash, studyloop_version

KIT_FORMAT_VERSION = 2

README_TEMPLATE = (
    """\
# Replication kit: {title}

Rebuilds the study's analysis report, one section per research question, from
the protocol applied when this kit was made and the recorded data.

Participant IDs replace names, but file paths, code, conversation text and what people
wrote in a questionnaire may still identify someone. So may a few answers together,
such as age, job and place. Review the data before you share this kit.

## Reproduce the results

Install [uv](https://docs.astral.sh/uv/getting-started/installation/), then run this in
the kit's folder. It uses the versions that made this kit, in an environment of its own:

```bash
SOURCE_DATE_EPOCH=0 uvx --python {python} --from studyloop=={version} \\
  --with-requirements requirements.txt \\
  python -m analysis.cli run protocol.yaml --dataset dataset.json --out again
diff -r again report
```

`diff` prints nothing when every file is the same. Figures drawn on another kind of
computer can differ in detail, `report.md` and the tables can't. An exit code of 2 means
that some planned analyses could not run; the report lists them.

## Run the study again

In StudyLoop, choose **New study**, then **Start from a study file…** and open
`protocol.yaml`. The new study has the same design, tasks, measures, analysis plan and
questionnaires, in all their languages. Change what you need and apply it.

## Contents

- `protocol.yaml`: the protocol applied when this kit was made. It can differ
  from the one a session ran under.
- `protocols/`: each protocol version sessions ran under, named by its SHA-256,
  when links recorded one.
- `dataset.json`: every recorded row, and for each session its start, decisions
  and `protocolHash`.
- `report/`: the analysis report, its tables and figures.
- `design-card.md` and `design-card.json`: the design for a reader, and in full.
- `design-evidence.json`: the conversation and evidence behind the design, if any.
- `literature.json`: the papers behind the design and what each supports.
- `schema/`: the protocol schema.
- `versions.json`, `requirements.txt`: software versions.

Not included: the task materials. Add them if you share this kit.

## Check a protocol's SHA-256

"""
    + RECOMPUTE_HASH
)


def fetch_dataset(server: str, study_id: str) -> dict:
    """Pull the one-timeline dataset export from a running middleware."""
    url = f"{server.rstrip('/')}/studies/{study_id}/dataset?format=json"
    token = os.environ.get("MIDDLEWARE_TOKEN")
    request = urllib.request.Request(
        url, headers={"Authorization": f"Bearer {token}"} if token else {}
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as res:
            return json.loads(res.read())
    except OSError as exc:
        raise ProtocolError(
            f"could not fetch dataset for {study_id!r} from {server}: {exc}; "
            "is the middleware running, or pass --dataset <export.json>"
        ) from exc


def _canonical(doc: object) -> bytes:
    text = json.dumps(doc, indent=2, sort_keys=True, ensure_ascii=False)
    return (text + "\n").encode()


@functools.cache
def _recipe_registry() -> list[dict]:
    """
    The recipe registry, from the analysis CLI (subprocess, see module docstring for why
    not an import). It is fixed for the life of the process, so it is read once.
    """
    proc = subprocess.run(
        [sys.executable, "-m", "analysis.cli", "list", "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise ProtocolError(
            "could not enumerate recipes via `analysis list --json` "
            f"(exit {proc.returncode}): {proc.stderr.strip()}"
        )
    return json.loads(proc.stdout)


def run_analysis(protocol_path: Path, dataset_path: Path, out_dir: Path) -> None:
    """Run the plan on a dataset file; the kit ships this output."""
    env = {**os.environ, "SOURCE_DATE_EPOCH": "0"}
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "analysis.cli",
            "run",
            str(protocol_path),
            "--dataset",
            str(dataset_path),
            "--out",
            str(out_dir),
        ],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )
    if proc.returncode not in (0, 2):
        raise ProtocolError(
            f"analysis run failed (exit {proc.returncode}): "
            f"{proc.stderr.strip() or proc.stdout.strip()}"
        )


_CALCULATES = ("pandas", "scipy", "matplotlib")


def _package_versions() -> dict[str, str]:
    used = {name: metadata.version(name) for name in _CALCULATES}
    return {"studyloop": studyloop_version(), **used}


def _requirements() -> str:
    """The packages behind the report's numbers and figures, and all they rest on, in
    the versions at work here."""
    from packaging.requirements import Requirement

    found: dict[str, str] = {}
    waiting = list(_CALCULATES)
    while waiting:
        package = metadata.distribution(waiting.pop())
        name = package.metadata["Name"].lower()
        if name in found:
            continue
        found[name] = package.version
        needs = [Requirement(line) for line in package.requires or []]
        waiting += [
            need.name
            for need in needs
            if need.marker is None or need.marker.evaluate({"extra": ""})
        ]
    return "".join(f"{name}=={found[name]}\n" for name in sorted(found))


def build_kit(
    protocol_path: Path,
    dataset: dict,
    out_path: Path,
    *,
    evidence_record: dict | None = None,
    design_card_record: dict | None = None,
) -> Path:
    """Assemble the deterministic kit archive; returns ``out_path``."""
    protocol = load_protocol(protocol_path)
    study_id = protocol["study"]["id"]
    root = f"{study_id}-replication-kit"
    python = f"{sys.version_info.major}.{sys.version_info.minor}"

    with tempfile.TemporaryDirectory() as td:
        staging = Path(td)
        (staging / "protocol.yaml").write_bytes(Path(protocol_path).read_bytes())
        (staging / "dataset.json").write_bytes(_canonical(dataset))
        conduct = dataset.get("conduct")
        for name, text in protocol_files(conduct).items():
            (staging / name).parent.mkdir(exist_ok=True)
            (staging / name).write_bytes(text)
        card = design_card_record
        if card is None:
            # Imported here: only a kit needs the analysis package, which depends on
            # this one.
            from analysis.planned import planned_analyses

            card = design_card(
                protocol,
                analysis=planned_analyses(protocol),
                rows=dataset.get("rows", []),
                conduct=conduct,
            )
        (staging / "design-card.json").write_bytes(_canonical(card))
        (staging / "design-card.md").write_text(design_card_markdown(card))
        if evidence_record is not None:
            (staging / "design-evidence.json").write_bytes(_canonical(evidence_record))
        (staging / "README.md").write_text(
            README_TEMPLATE.replace("{title}", protocol["study"]["title"])
            .replace("{python}", python)
            .replace("{version}", studyloop_version())
        )
        (staging / "literature.json").write_bytes(_canonical(card["literature"]))

        schema_dir = staging / "schema"
        schema_dir.mkdir()
        schema_text = (
            resources.files("protocol")
            .joinpath("schema/study-protocol.schema.json")
            .read_text("utf-8")
        )
        (schema_dir / "study-protocol.schema.json").write_text(schema_text)

        (staging / "requirements.txt").write_text(_requirements())

        run_analysis(
            staging / "protocol.yaml", staging / "dataset.json", staging / "report"
        )

        rows = dataset.get("rows", [])
        (staging / "versions.json").write_bytes(
            _canonical(
                {
                    "kitFormatVersion": KIT_FORMAT_VERSION,
                    "studyId": study_id,
                    "protocolVersion": protocol["protocolVersion"],
                    "protocolHash": content_hash(protocol),
                    "pythonVersion": python,
                    "packages": _package_versions(),
                    "recipes": _recipe_registry(),
                    "eventSchemaVersions": sorted(
                        {r["v"] for r in rows if isinstance(r.get("v"), int)}
                    ),
                    "datasetRows": len(rows),
                }
            )
        )

        out_path.parent.mkdir(parents=True, exist_ok=True)
        buf = io.BytesIO()
        with tarfile.open(mode="w", fileobj=buf) as tar:
            for path in sorted(staging.rglob("*")):
                info = tar.gettarinfo(
                    path, arcname=f"{root}/{path.relative_to(staging).as_posix()}"
                )
                info.mtime = 0
                info.uid = info.gid = 0
                info.uname = info.gname = ""
                info.mode = 0o755 if path.is_dir() else 0o644
                if path.is_file():
                    with path.open("rb") as f:
                        tar.addfile(info, f)
                else:
                    tar.addfile(info)
        out_path.write_bytes(gzip.compress(buf.getvalue(), mtime=0))
    return out_path
