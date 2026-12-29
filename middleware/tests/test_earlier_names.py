"""Studies made before StudyCode had its name."""

import json
import re

import pytest
from middleware.db import (
    Compilation,
    EnrollmentToken,
    Event,
    Study,
    StudyPlan,
    make_session_factory,
)
from protocol.versioning import content_hash
from sqlalchemy import select, text

from protocol import names

EARLIER = names.EARLIER[0]


def _back(held):
    """A stored value as it was before the name."""
    if isinstance(held, str):
        return re.sub(r"^( +)studycode:", rf"\1{EARLIER}:", held, flags=re.M)
    return json.loads(json.dumps(held).replace('"studycode"', f'"{EARLIER}"'))


def test_a_database_from_before_opens_as_the_same_study(client_designed):
    client, study = client_designed, "pilot"
    client.post(f"/studies/{study}/enrollment/tokens", json={"count": 1})
    before = client.get(f"/studies/{study}/protocol").json()
    held_in = (
        (Study, "seed_protocol"),
        (Compilation, "draft_yaml"),
        (EnrollmentToken, "protocol_snapshot"),
    )
    engine = make_session_factory(f"sqlite:///{client.db_path}")
    expected = {}
    with engine() as s:
        protocol = s.scalars(select(EnrollmentToken.protocol_snapshot)).first()
        assert "studycode" in protocol["instruments"]
        old = _back(protocol)
        s.add(
            StudyPlan(
                id=1,
                study_id=study,
                created_at="2026-07-21T00:00:00Z",
                protocol_version=protocol["protocolVersion"],
                protocol_hash=content_hash(old),
                protocol=old,
                inputs={},
                result={},
            )
        )
        s.add(
            Event(
                session_id="S1",
                source=EARLIER,
                seq=0,
                participant_id="P01",
                condition="",
                v=6,
                ts="2026-07-21T00:00:00Z",
                mono=0,
                type="session_start",
                payload={"said": f'a {EARLIER}, and "{EARLIER}"'},
                received_at="2026-07-21T00:00:00Z",
            )
        )
        for table, column in held_in:
            for row in s.scalars(select(table)):
                held = getattr(row, column)
                if held:
                    expected[table, row.id] = held
                    setattr(row, column, _back(held))
        s.commit()
        assert s.execute(
            text("SELECT count(*) FROM compilations WHERE draft_yaml LIKE :old"),
            {"old": f"%  {EARLIER}:%"},
        ).scalar_one()

    with make_session_factory(f"sqlite:///{client.db_path}")() as s:
        for table, column in held_in:
            for row in s.scalars(select(table)):
                if (table, row.id) in expected:
                    assert getattr(row, column) == expected[table, row.id]
        event = s.scalars(select(Event)).one()
        assert event.source == "studycode"
        # What was recorded stays as it was.
        assert event.payload == {"said": f'a {EARLIER}, and "{EARLIER}"'}
        plan = s.get(StudyPlan, 1)
        assert plan.protocol == protocol
        assert plan.protocol_hash == content_hash(protocol)
    assert client.get(f"/studies/{study}/protocol").json() == before


@pytest.mark.parametrize("earlier", names.EARLIER)
def test_an_event_sent_under_an_earlier_name_is_studycodes(earlier):
    assert names.source(earlier) == "studycode"
    assert names.source("metrics") == "metrics"
