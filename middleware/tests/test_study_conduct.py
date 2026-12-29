"""Exports of a study whose protocol changed after its first sessions."""

import csv
import io
import json
import tarfile
import zipfile
from datetime import UTC, datetime, timedelta

import pytest
import yaml
from fastapi.testclient import TestClient
from middleware.app import create_app
from middleware.routes.participants import MAX_GROUP_GAP
from middleware.settings import Settings
from protocol.design_card import GROUP_GAP
from protocol.versioning import content_hash

STUDY = "reporting"
BASE = f"/studies/{STUDY}"


class Study:
    """A between-subjects study with one invented session per participant."""

    def __init__(self, tmp_path):
        self.now = datetime(2026, 12, 24, 9, 0, tzinfo=UTC)
        settings = Settings(
            db_path=tmp_path / "s.sqlite3",
            data_dir=tmp_path / "data",
            port=8000,
            spa_dist=tmp_path / "no-dist",
        )
        self.api = TestClient(create_app(settings, clock=lambda: self.now))
        self.ok("post", "/studies", json={"name": "Reporting"})
        self.compilation = None

    def ok(self, method, path, **kwargs):
        response = getattr(self.api, method)(path, **kwargs)
        assert response.status_code == 200, response.text
        return response

    def wait(self):
        self.now += timedelta(minutes=5)

    def apply(self, question, planned=20):
        self.wait()
        body = {
            "title": "Reporting",
            "researchQuestions": [question],
            "design": "between-subjects",
            "conditions": ["without AI", "with AI"],
            "controlConditions": ["without AI"],
            "participantDescription": "developers",
            "plannedParticipants": planned,
            "taskDescription": "Fix the bug.",
            "sessionMinutes": 45,
            "measures": ["Time to first passing test"],
            "typedMeasures": True,
            "measureIds": ["E1"],
        }
        if self.compilation:
            body["baseCompilationId"] = self.compilation
        self.compilation = self.ok("post", f"{BASE}/quick-protocol", json=body).json()[
            "compilationId"
        ]
        self.ok(
            "post",
            f"{BASE}/conversation/approve",
            json={"compilationId": self.compilation, "approvedBy": "Owner"},
        )

    def links(self, count):
        self.wait()
        return self.ok(
            "post", f"{BASE}/enrollment/tokens", json={"count": count}
        ).json()

    def run(self, link, minutes):
        """Connect a link and record a session; None never passes."""
        self.wait()
        token = link["connectionString"].rsplit("#", 1)[-1]
        paired = self.ok("post", "/pair/redeem", json={"token": token}).json()
        headers = {"Authorization": f"Bearer {paired['sessionCredential']}"}
        session = f"S-{link['participantId']}"
        self.ok(
            "get",
            f"{BASE}/capture-config",
            params={"sessionId": session},
            headers=headers,
        )
        payload = {"trigger": "session-end", "passed": minutes is not None}
        if minutes:
            payload["firstGreenMs"] = minutes * 60_000
        event = {
            "sessionId": session,
            "seq": 0,
            "v": 3,
            "ts": self.now.isoformat(timespec="milliseconds"),
            "participantId": link["participantId"],
            "condition": link["condition"],
            "taskId": "primary-task",
            "type": "task_outcome",
            "payload": payload,
        }
        self.ok(
            "post",
            "/ingest/events",
            json={"source": "task-harness", "events": [event]},
            headers=headers,
        )
        return session

    def kit(self) -> dict[str, bytes]:
        archive = self.ok("get", f"{BASE}/replication-kit").content
        with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
            return {
                m.name.split("/", 1)[1]: tar.extractfile(m).read()
                for m in tar.getmembers()
                if m.isfile()
            }

    def bundle(self) -> zipfile.ZipFile:
        return zipfile.ZipFile(
            io.BytesIO(self.ok("get", f"{BASE}/data-bundle").content)
        )


@pytest.fixture()
def study(tmp_path) -> Study:
    return Study(tmp_path)


def test_every_export_ties_sessions_to_the_protocol_they_ran_under(study):
    study.apply("Does AI access change the time to a first passing test?")
    first = study.links(4)
    old = [
        study.run(link, m) for link, m in zip(first, (31, None, 24, 28), strict=True)
    ]
    study.apply("Does AI make developers faster?", planned=8)
    new = study.run(study.links(1)[0], 20)

    kit, bundle = study.kit(), study.bundle()
    dataset = json.loads(kit["dataset.json"])
    hashes = {s["sessionId"]: s["protocolHash"] for s in dataset["conduct"]["sessions"]}
    current = content_hash(yaml.safe_load(kit["protocol.yaml"]))
    assert hashes[new] == current
    (earlier,) = {hashes[s] for s in old}
    assert earlier != current

    # Each version ships, and its text gives the hash it is named by.
    for files in (kit, {n: bundle.read(n) for n in bundle.namelist()}):
        shipped = {n for n in files if n.startswith("protocols/")}
        assert shipped == {f"protocols/{h}.yaml" for h in (earlier, current)}
        for name in shipped:
            assert content_hash(yaml.safe_load(files[name])) == name[10:-5]
        question = yaml.safe_load(files[f"protocols/{earlier}.yaml"])
        assert question["researchQuestions"][0]["text"].startswith("Does AI access")

    # One hash for one protocol, whichever file names it.
    manifest = json.loads(bundle.read("manifest.json"))
    card = json.loads(bundle.read("design-card.json"))
    assert manifest["protocol"]["sha256"] == current
    assert card["provenance"]["protocolHash"] == current
    assert json.loads(kit["versions.json"])["protocolHash"] == current
    rows = csv.DictReader(io.StringIO(bundle.read("sessions.csv").decode()))
    assert {r["sessionId"]: r["protocolHash"] for r in rows} == hashes

    line = f"4 under `{earlier[:8]}`, 1 under `{current[:8]}` (the applied protocol)"
    for name in (f"report/{STUDY}/report.md", "design-card.md"):
        text = kit[name].decode()
        assert line in text
        assert "The protocol changed after data collection started." in text
        assert "frozen" not in text and "fixed in advance" not in text
    report = kit[f"report/{STUDY}/report.md"].decode()
    failed = first[1]["condition"]
    ran = sum(link["condition"] == failed for link in first)
    ran += dataset["conduct"]["sessions"][-1]["condition"] == failed
    assert f"{failed} 1 of {ran}" in report


def test_an_imported_recording_counts_from_when_the_session_ran(study):
    study.apply("Does AI access change the time to a first passing test?")
    link = study.links(1)[0]
    token = link["connectionString"].rsplit("#", 1)[-1]
    study.ok("post", "/pair/redeem", json={"token": token})
    event = {
        "sessionId": "S-offline",
        "seq": 0,
        "v": 3,
        "ts": study.now.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "participantId": link["participantId"],
        "type": "session_start",
    }
    study.now += timedelta(days=2)
    study.apply("Does AI make developers faster?")
    study.now += timedelta(days=2)
    file = ("recording.jsonl", json.dumps(event).encode())
    study.ok("post", f"{BASE}/recordings", files={"file": file})

    conduct = study.ok("get", f"{BASE}/dataset").json()["conduct"]
    assert conduct["firstSessionAt"] == event["ts"]
    assert conduct["protocolChange"] == "changed"


def test_the_flow_counts_links_pilots_and_exclusions(study):
    study.apply("Does AI access change the time to a first passing test?")
    links = study.links(5)
    sessions = [study.run(link, 20 + i) for i, link in enumerate(links[:3])]
    study.ok("delete", f"{BASE}/enrollment/tokens/{links[4]['id']}")
    for session, body in (
        (sessions[0], {"pilot": True}),
        (sessions[1], {"decision": "exclude"}),
    ):
        study.ok(
            "post",
            f"{BASE}/sessions/{session}/annotation",
            json={"reason": "Wrong | task", **body},
        )
    card = study.ok("get", f"{BASE}/design-card").json()
    flow = card["conduct"]["flow"]

    def total(key):
        return sum(row[key] for row in flow)

    assert (total("linksCreated"), total("linksConnected")) == (5, 3)
    assert (total("sessionsStarted"), total("sessionsFinished")) == (3, 3)
    assert total("sessionsAnalysed") == 1
    reasons = [r for row in flow for r in row["sessionsLeftOut"]]
    assert sorted(reasons) == ["excluded by the researcher", "pilot"]
    unused = [row["linksNotConnected"] for row in flow]
    assert sum(u["revoked"] for u in unused) == sum(u["not used"] for u in unused) == 1
    table = study.bundle().read("sessions.csv").decode()
    rows = {r["sessionId"]: r for r in csv.DictReader(io.StringIO(table))}
    told = ("order", "task", "inclusionDecision", "decisionReason", "firstGreenMs")
    assert [[rows[s][column] for column in told] for s in sessions] == [
        ["", "Fix the bug", "undecided", "Wrong | task", "1200000"],
        ["1", "Fix the bug", "exclude", "Wrong | task", "1260000"],
        ["1", "Fix the bug", "undecided", "", "1320000"],
    ]
    text = study.ok("get", f"{BASE}/design-card?format=markdown").text
    assert "Wrong \\| task" in text
    assert "The applied protocol dates from" in text


def test_the_preregistration_draft_downloads_once_a_protocol_is_applied(study):
    refused = study.api.get(f"{BASE}/preregistration")
    assert refused.status_code == 409
    assert "no protocol applied yet" in refused.json()["detail"]
    study.apply("Does AI access change the time to a first passing test?")
    response = study.ok("get", f"{BASE}/preregistration")
    assert (
        f'filename="{STUDY}-preregistration-draft.md"'
        in response.headers["content-disposition"]
    )
    assert "need something from you" in response.text
    assert "Does AI access change the time to a first passing test?" in response.text


def test_the_described_group_gap_is_the_one_the_draw_uses():
    assert GROUP_GAP == MAX_GROUP_GAP


def test_invalid_link_expiry_is_not_counted_as_available():
    from middleware.study_conduct import _expired

    now = datetime(2026, 12, 24, tzinfo=UTC)
    assert _expired("not-a-date", now)
    assert _expired("2000-01-01T00:00:00", now)
    assert not _expired("2099-01-01T00:00:00+00:00", now)
