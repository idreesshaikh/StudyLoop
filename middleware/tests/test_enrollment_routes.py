import model_double
import pytest
from fastapi.testclient import TestClient


def test_mint_needs_a_protocol_not_an_approval(client_no_protocol: TestClient):
    """The only thing enrollment requires is something to enroll *into*."""
    r = client_no_protocol.post(
        "/studies/pilot/enrollment/tokens", json={"count": 2, "grain": "participant"}
    )
    assert r.status_code == 404
    assert "protocol" in r.json()["detail"].lower()


def test_a_designed_study_can_be_set_up_immediately(client_designed: TestClient):
    """Design then setup, with nothing in between."""
    r = client_designed.post(
        "/studies/pilot/enrollment/tokens", json={"count": 2, "grain": "participant"}
    )
    assert r.status_code == 200, r.text
    tokens = r.json()
    assert len(tokens) == 2

    raw = tokens[0]["connectionString"].rsplit("#", 1)[1]
    paired = client_designed.post("/pair/redeem", json={"token": raw})
    assert paired.status_code == 200, paired.text
    body = paired.json()
    assert body["captureConfig"]["settings"]
    assert body["consentStatement"].strip()


def test_mint_batch_assigns_counterbalanced_conditions(client_designed: TestClient):
    r = client_designed.post(
        "/studies/pilot/enrollment/tokens", json={"count": 4, "grain": "participant"}
    )
    assert r.status_code == 200
    toks = r.json()
    assert len(toks) == 4
    conds = [t["condition"] for t in toks]
    assert conds.count("ai-assisted") == 2 and conds.count("unassisted") == 2
    assert all(t["connectionString"].count("#") == 1 for t in toks)
    assert [t["participantId"] for t in toks] == ["P01", "P02", "P03", "P04"]


def _install_parallel_protocol(
    client: TestClient, *, tasks: list | None = None, groups: bool = False
) -> dict:
    """Use a valid between-subject protocol in the existing synthetic study."""
    from middleware import template_registry

    protocol = template_registry.instantiate_template("two-group-rct-v1", {})[
        "protocol"
    ]
    protocol["study"]["id"] = "pilot"
    if tasks is not None:
        protocol["tasks"] = tasks
    if groups:
        protocol["protocolVersion"] = 7
        protocol["participants"]["groups"] = True
    return _install(client, protocol)


def _install(client: TestClient, protocol: dict) -> dict:
    import yaml
    from middleware.db import ProtocolDraftRow, make_session_factory

    factory = make_session_factory(client.db_path)
    with factory() as session:
        draft = session.get(ProtocolDraftRow, "pilot")
        assert draft is not None
        draft.yaml = yaml.safe_dump(protocol, sort_keys=False)
        session.commit()
    return protocol


def test_parallel_links_persist_randomized_arms_through_redemption(
    client_designed: TestClient, monkeypatch
):
    from middleware.routes import participants

    _install_parallel_protocol(client_designed)

    # Reverse the deterministic preview order to prove these arms are drawn at
    # mint time, then retained by the token through redemption.
    draws = iter(["treatment", "control"])

    def draw(conditions):
        selected = next(draws)
        assert selected in conditions
        return selected

    monkeypatch.setattr(participants.secrets, "choice", draw)
    minted = client_designed.post(
        "/studies/pilot/enrollment/tokens",
        json={"count": 2, "grain": "participant"},
    )
    assert minted.status_code == 200, minted.text
    links = minted.json()
    assert [link["condition"] for link in links] == ["treatment", "control"]

    # A later random draw must have no effect on links that already exist.
    monkeypatch.setattr(participants.secrets, "choice", lambda conditions: "control")
    for link in links:
        raw = link["connectionString"].split("#", 1)[1]
        redeemed = client_designed.post("/pair/redeem", json={"token": raw})
        assert redeemed.status_code == 200, redeemed.text
        body = redeemed.json()
        expected = link["condition"]
        assert body["condition"] == expected
        assert body["captureConfig"]["block"]["condition"] == expected
        assert body["captureConfig"]["sessionManifest"]["condition"] == expected

    roster = client_designed.get("/studies/pilot/enrollment/tokens").json()
    assert {row["participantId"]: row["condition"] for row in roster} == {
        "P01": "treatment",
        "P02": "control",
    }


def test_legacy_parallel_link_keeps_its_stored_condition_on_redemption(
    client_designed: TestClient,
):
    from datetime import UTC, datetime, timedelta

    from middleware.db import EnrollmentToken, make_session_factory

    _install_parallel_protocol(client_designed)
    # Model a historical row minted by the previous round-robin implementation:
    # condition was stored on the link, but there is no protocol snapshot.
    token = "legacy-parallel-link-token"
    factory = make_session_factory(client_designed.db_path)
    with factory() as session:
        session.add(
            EnrollmentToken(
                id="legacy-link",
                study_id="pilot",
                participant_id="P01",
                participant_index=0,
                condition="treatment",
                grain="participant",
                token=token,
                expires_at=(datetime.now(UTC) + timedelta(days=1)).isoformat(),
                created_at=datetime.now(UTC).isoformat(),
            )
        )
        session.commit()

    redeemed = client_designed.post("/pair/redeem", json={"token": token})
    assert redeemed.status_code == 200, redeemed.text
    body = redeemed.json()
    assert body["condition"] == "treatment"
    assert body["captureConfig"]["block"]["condition"] == "treatment"
    assert body["captureConfig"]["sessionManifest"]["condition"] == "treatment"


def test_mint_refuses_a_parallel_protocol_with_an_unassignable_condition(
    client_designed: TestClient,
):
    _install_parallel_protocol(
        client_designed,
        tasks=[
            {
                "id": "control-task",
                "title": "Control task",
                "conditions": ["control"],
            }
        ],
    )
    response = client_designed.post(
        "/studies/pilot/enrollment/tokens",
        json={"count": 1, "grain": "participant"},
    )
    assert response.status_code == 409
    assert "every condition" in response.json()["detail"]
    assert client_designed.get("/studies/pilot/enrollment/tokens").json() == []


def test_list_then_revoke(client_designed: TestClient):
    client_designed.post(
        "/studies/pilot/enrollment/tokens", json={"count": 1, "grain": "participant"}
    )
    listed = client_designed.get("/studies/pilot/enrollment/tokens").json()
    assert listed[0]["status"] == "unredeemed"
    tid = listed[0]["id"]
    assert (
        client_designed.delete(f"/studies/pilot/enrollment/tokens/{tid}").status_code
        == 200
    )
    # The roster keeps the revoked link, without a usable connection string.
    (revoked,) = client_designed.get("/studies/pilot/enrollment/tokens").json()
    assert revoked["id"] == tid
    assert revoked["status"] == "revoked"
    assert revoked["connectionString"] is None
    # IDOR guard: a token that isn't in this study cannot be revoked via it.
    other = client_designed.post(
        "/studies/pilot/enrollment/tokens", json={"count": 1, "grain": "participant"}
    ).json()[0]
    # 404 (not 403): a study's members must not learn another study's token exists.
    assert (
        client_designed.delete(
            f"/studies/other-study/enrollment/tokens/{other['id']}"
        ).status_code
        == 404
    )


def test_redeem_returns_identity_config_and_consent(client_designed: TestClient):
    tok = client_designed.post(
        "/studies/pilot/enrollment/tokens", json={"count": 1, "grain": "participant"}
    ).json()[0]
    raw = tok["connectionString"].split("#", 1)[1]
    r = client_designed.post("/pair/redeem", json={"token": raw})
    assert r.status_code == 200
    body = r.json()
    assert body["studyId"] == "pilot"
    assert body["participantId"] == "P01"
    assert body["condition"] == "ai-assisted"
    assert body["sessionCredential"]
    assert body["ingestEndpoint"].endswith("/ingest/events")
    assert body["captureConfig"]["settings"]["studycode.participantId"] == "P01"
    assert body["contentPolicy"] == "metadata-only"
    assert model_double.HEARD["title"] in body["consentStatement"]


def test_a_single_session_link_needs_a_single_session_study(
    client_designed: TestClient,
):
    """Each link is a new participant, so in a study of several sessions a link
    per session stored one person's sessions under two ids."""
    body = {"count": 1, "grain": "session"}
    path = "/studies/pilot/enrollment/tokens"
    refused = client_designed.post(path, json=body)
    assert refused.status_code == 409
    assert "one link per participant" in refused.json()["detail"]
    tasks = [{"id": "a", "title": "A"}, {"id": "b", "title": "B"}]
    _install_parallel_protocol(client_designed, tasks=tasks)
    assert client_designed.post(path, json=body).status_code == 409
    _install_parallel_protocol(client_designed)
    assert client_designed.post(path, json=body).status_code == 200


def test_session_grain_token_is_single_use(client_designed: TestClient):
    _install_parallel_protocol(client_designed)
    tok = client_designed.post(
        "/studies/pilot/enrollment/tokens", json={"count": 1, "grain": "session"}
    ).json()[0]
    raw = tok["connectionString"].split("#", 1)[1]
    assert client_designed.post("/pair/redeem", json={"token": raw}).status_code == 200
    second = client_designed.post("/pair/redeem", json={"token": raw})
    assert second.status_code == 410


def test_revoked_token_cannot_redeem(client_designed: TestClient):
    tok = client_designed.post(
        "/studies/pilot/enrollment/tokens", json={"count": 1, "grain": "participant"}
    ).json()[0]
    client_designed.delete(f"/studies/pilot/enrollment/tokens/{tok['id']}")
    raw = tok["connectionString"].split("#", 1)[1]
    assert client_designed.post("/pair/redeem", json={"token": raw}).status_code == 410


def test_capture_config_matches_redeem_and_requires_credential(
    client_designed: TestClient,
):
    tok = client_designed.post(
        "/studies/pilot/enrollment/tokens", json={"count": 1, "grain": "participant"}
    ).json()[0]
    raw = tok["connectionString"].split("#", 1)[1]
    cred = client_designed.post("/pair/redeem", json={"token": raw}).json()[
        "sessionCredential"
    ]

    assert client_designed.get("/studies/pilot/capture-config").status_code == 401
    r = client_designed.get(
        "/studies/pilot/capture-config",
        headers={"authorization": f"Bearer {cred}"},
    )
    assert r.status_code == 200
    assert r.json()["settings"]["studycode.participantId"] == "P01"


def test_list_carries_capture_config_pre_flight_visibility(
    client_designed: TestClient,
):
    client_designed.post(
        "/studies/pilot/enrollment/tokens", json={"count": 1, "grain": "participant"}
    )
    row = client_designed.get("/studies/pilot/enrollment/tokens").json()[0]
    assert row["captureConfig"]["captureConfigVersion"]
    assert row["captureConfig"]["enabledInstruments"] == [
        {"name": "stuck", "enabled": True}
    ]
    assert row["connectionString"] and "#" in row["connectionString"]


def test_the_list_says_what_each_link_records(client_designed: TestClient):
    """A link keeps its settings when the study's change, and the list shows it."""
    url = "/studies/pilot/enrollment"

    def value_of(row, switch):
        return next(
            s["value"]
            for s in row["captureConfig"]["settings"]
            if s["instrument"] == switch["instrument"] and s["path"] == switch["path"]
        )

    client_designed.post(f"{url}/tokens", json={"count": 1, "grain": "participant"})
    entry = next(
        e
        for e in client_designed.get(f"{url}/toggles/catalog").json()
        if isinstance(e["currentValue"], bool)
    )
    before = entry["currentValue"]
    switch = {"instrument": entry["instrument"], "path": entry["path"]}
    changed = client_designed.post(
        f"{url}/toggles", json={**switch, "value": not before}
    )
    assert changed.status_code == 200
    client_designed.post(f"{url}/tokens", json={"count": 1, "grain": "participant"})
    rows = {
        row["participantId"]: row for row in client_designed.get(f"{url}/tokens").json()
    }
    assert value_of(rows["P01"], switch) is before
    assert value_of(rows["P02"], switch) is not before


def test_a_link_made_with_settings_of_its_own_keeps_them(client_designed: TestClient):
    """Links could once be created with settings of their own; those still apply."""
    from middleware.db import EnrollmentToken, make_session_factory

    overrides = {
        "toggles": [
            {
                "instrument": "studycode",
                "path": ["stuck", "enabled"],
                "value": False,
            },
            {
                "instrument": "studycode",
                "path": ["session", "durationMinutes"],
                "value": 30,
            },
            {"instrument": "studycode", "path": ["participantId"], "value": "forged"},
        ]
    }
    tok = client_designed.post(
        "/studies/pilot/enrollment/tokens",
        json={"count": 1, "grain": "participant"},
    ).json()[0]
    with make_session_factory(client_designed.db_path)() as session:
        session.get(EnrollmentToken, tok["id"]).capture_overrides = overrides
        session.commit()

    listed = client_designed.get("/studies/pilot/enrollment/tokens").json()
    assert listed[0]["captureOverrides"] == overrides
    assert listed[0]["captureConfig"]["enabledInstruments"] == [
        {"name": "stuck", "enabled": False}
    ]

    raw = tok["connectionString"].rsplit("#", 1)[1]
    body = client_designed.post("/pair/redeem", json={"token": raw}).json()
    assert body["captureConfig"]["settings"]["studycode.stuck.enabled"] is False
    config = body["captureConfig"]
    assert config["settings"]["studycode.participantId"] == tok["participantId"]
    assert config["settings"]["studycode.session.durationMinutes"] == 30
    assert config["sessionManifest"]["timing"]["durationMinutes"] == 30
    assert (
        config["sessionManifest"]["captureConfigVersion"]
        == config["captureConfigVersion"]
    )


def test_a_new_link_has_no_settings_of_its_own(client_designed: TestClient):
    client_designed.post(
        "/studies/pilot/enrollment/tokens", json={"count": 1, "grain": "participant"}
    )
    listed = client_designed.get("/studies/pilot/enrollment/tokens").json()
    assert listed[0]["captureOverrides"] is None
    assert listed[0]["captureConfig"]["enabledInstruments"] == [
        {"name": "stuck", "enabled": True}
    ]


def test_list_status_flips_to_streaming_once_events_arrive(
    client_designed: TestClient,
):
    tok = client_designed.post(
        "/studies/pilot/enrollment/tokens", json={"count": 1, "grain": "participant"}
    ).json()[0]
    raw = tok["connectionString"].split("#", 1)[1]
    cred = client_designed.post("/pair/redeem", json={"token": raw}).json()[
        "sessionCredential"
    ]
    listed = client_designed.get("/studies/pilot/enrollment/tokens").json()
    assert listed[0]["status"] == "paired"

    client_designed.post(
        "/ingest/events",
        json=_events("P01", "ai-assisted"),
        headers={"authorization": f"Bearer {cred}"},
    )
    listed = client_designed.get("/studies/pilot/enrollment/tokens").json()
    assert listed[0]["status"] == "streaming"
    stale = client_designed.get(
        "/studies/pilot/enrollment/tokens", params={"windowSeconds": 0}
    ).json()
    assert stale[0]["status"] == "paired"


def test_redeemed_credential_keeps_working_after_the_link_expires(
    client_designed: TestClient,
):
    """A session credential must not evaporate mid-session because the link that
    minted it reached its 30-day recruitment expiry."""
    from middleware.db import EnrollmentToken, make_session_factory
    from sqlalchemy import select

    tokens = client_designed.post(
        "/studies/pilot/enrollment/tokens", json={"count": 2, "grain": "participant"}
    ).json()
    raw = tokens[0]["connectionString"].rsplit("#", 1)[1]
    paired = client_designed.post("/pair/redeem", json={"token": raw})
    assert paired.status_code == 200, paired.text
    cred = paired.json()["sessionCredential"]
    auth = {"authorization": f"Bearer {cred}"}

    factory = make_session_factory(client_designed.db_path)
    with factory() as session:
        for row in session.scalars(select(EnrollmentToken)):
            row.expires_at = "2000-01-01T00:00:00.000+00:00"
        session.commit()

    # The redeemed participant can still pull the next session's config...
    cfg = client_designed.get(
        "/studies/pilot/capture-config",
        params={"sessionId": "late-session"},
        headers=auth,
    )
    assert cfg.status_code == 200, cfg.text
    # ...and their events are attributed to the study, not flagged unauthenticated.
    block = cfg.json()["block"]
    batch = _events("P01", block["condition"], session_id="late-session")
    batch["events"][0]["taskId"] = block["taskId"]
    r = client_designed.post("/ingest/events", json=batch, headers=auth)
    assert r.status_code == 200, r.text
    assert r.json()["flagged"] == 0
    rows = client_designed.get("/sessions/late-session/events").json()
    assert rows and "unauthenticated" not in rows[0]["flags"]
    assert rows[0]["condition"] == block["condition"]

    # An unredeemed link past expiry is still dead at pairing, and the roster
    # no longer offers it as a live link to hand out.
    unused = tokens[1]["connectionString"].rsplit("#", 1)[1]
    dead = client_designed.post("/pair/redeem", json={"token": unused})
    assert dead.status_code == 410
    assert "expired" in dead.json()["detail"].lower()
    roster = client_designed.get("/studies/pilot/enrollment/tokens").json()
    expired = next(row for row in roster if row["participantId"] == "P02")
    assert expired["status"] == "expired"
    assert expired["connectionString"] is None


@pytest.mark.parametrize("expires_at", ["2000-01-01T00:00:00", "not-a-date", ""])
def test_unusable_expiry_is_not_offered_or_redeemed(client_designed, expires_at):
    from middleware.db import EnrollmentToken, make_session_factory

    link = client_designed.post(
        "/studies/pilot/enrollment/tokens", json={"count": 1, "grain": "participant"}
    ).json()[0]
    raw = link["connectionString"].rsplit("#", 1)[-1]
    factory = make_session_factory(client_designed.db_path)
    with factory() as session:
        row = session.get(EnrollmentToken, link["id"])
        row.expires_at = expires_at
        session.commit()

    listed = client_designed.get("/studies/pilot/enrollment/tokens").json()[0]
    assert listed["status"] == "expired"
    assert listed["connectionString"] is None
    response = client_designed.post("/pair/redeem", json={"token": raw})
    assert response.status_code == 410


def test_concurrent_capture_config_for_a_new_session_is_idempotent(
    client_designed: TestClient,
):
    from concurrent.futures import ThreadPoolExecutor

    from middleware.db import SessionBlock, make_session_factory
    from sqlalchemy import func, select

    tokens = client_designed.post(
        "/studies/pilot/enrollment/tokens", json={"count": 1, "grain": "participant"}
    ).json()
    raw = tokens[0]["connectionString"].rsplit("#", 1)[1]
    cred = client_designed.post("/pair/redeem", json={"token": raw}).json()[
        "sessionCredential"
    ]
    auth = {"authorization": f"Bearer {cred}"}
    for trial in range(8):
        session_id = f"race-config-{trial}"

        def fetch(_, session_id=session_id):
            return client_designed.get(
                "/studies/pilot/capture-config",
                params={"sessionId": session_id},
                headers=auth,
            )

        with ThreadPoolExecutor(max_workers=4) as pool:
            responses = list(pool.map(fetch, range(4)))
        assert [r.status_code for r in responses] == [200] * 4, [
            r.text for r in responses
        ]
        blocks = {
            (
                r.json()["block"]["index"],
                r.json()["block"]["taskId"],
                r.json()["block"]["condition"],
            )
            for r in responses
        }
        assert len(blocks) == 1

    factory = make_session_factory(client_designed.db_path)
    with factory() as session:
        count = session.scalar(
            select(func.count())
            .select_from(SessionBlock)
            .where(SessionBlock.session_id.like("race-config-%"))
        )
        assert count == 8
        # The conflict path keeps the first assignment rather than failing or
        # replacing it with a different block.
        from middleware.ingest_core import ensure_session_block

        again = ensure_session_block(
            session,
            session_id="race-config-0",
            study_id="pilot",
            participant_id="P01",
            block_index=99,
            task_id="different",
            condition="different",
            assigned_at="2000-01-01T00:00:00.000+00:00",
        )
        session.commit()
        assert again.block_index != 99
        assert again.task_id != "different"


def test_capture_config_refuses_a_session_recorded_for_another_participant(
    client_designed: TestClient,
):
    tokens = client_designed.post(
        "/studies/pilot/enrollment/tokens", json={"count": 2, "grain": "participant"}
    ).json()
    creds = []
    for token in tokens:
        raw = token["connectionString"].rsplit("#", 1)[1]
        paired = client_designed.post("/pair/redeem", json={"token": raw}).json()
        creds.append(paired["sessionCredential"])
    first = client_designed.get(
        "/studies/pilot/capture-config",
        params={"sessionId": "shared-session-id"},
        headers={"authorization": f"Bearer {creds[0]}"},
    )
    assert first.status_code == 200, first.text
    second = client_designed.get(
        "/studies/pilot/capture-config",
        params={"sessionId": "shared-session-id"},
        headers={"authorization": f"Bearer {creds[1]}"},
    )
    assert second.status_code == 403
    assert "another participant" in second.json()["detail"]


def test_streaming_status_only_counts_this_study_sessions(client_designed: TestClient):
    tok = client_designed.post(
        "/studies/pilot/enrollment/tokens", json={"count": 1, "grain": "participant"}
    ).json()[0]
    raw = tok["connectionString"].split("#", 1)[1]
    client_designed.post("/pair/redeem", json={"token": raw})
    # Every study has a P01. An event for P01 in a session that belongs to no block
    # of this study must not mark this study's P01 as streaming.
    r = client_designed.post(
        "/ingest/events", json=_events("P01", "ai-assisted", session_id="outside")
    )
    assert r.status_code == 200, r.text
    listed = client_designed.get("/studies/pilot/enrollment/tokens").json()
    assert listed[0]["status"] == "paired"


def test_toggle_catalog_needs_a_protocol(client_no_protocol):
    r = client_no_protocol.get("/studies/pilot/enrollment/toggles/catalog")
    assert r.status_code == 404


def test_toggle_catalog_returns_filtered_entries(client_designed):
    """Only entries whose instrument is present in the protocol appear."""
    r = client_designed.get("/studies/pilot/enrollment/toggles/catalog")
    assert r.status_code == 200
    entries = r.json()
    names = [e["label"] for e in entries]
    assert "Questions when stuck" in names
    assert "Fatigue questions" in names
    assert "Agent conversation content policy" not in names
    assert all(e.get("grounding") for e in entries)


def test_toggle_catalog_current_value_matches_protocol(client_designed):
    """The currentValue field mirrors the protocol's instrument config."""
    r = client_designed.get("/studies/pilot/enrollment/toggles/catalog")
    stuck = [e for e in r.json() if e["path"] == ["stuck", "enabled"]]
    assert stuck
    assert stuck[0]["currentValue"] is True


def test_toggle_needs_a_protocol(client_no_protocol):
    body = {
        "instrument": "studycode",
        "path": ["stuck", "enabled"],
        "value": False,
        "rationale": "test",
    }
    r = client_no_protocol.post("/studies/pilot/enrollment/toggles", json=body)
    assert r.status_code == 404


def test_toggle_works_on_a_designed_study(client_designed):
    """Toggling used to demand an ethics-approved snapshot to diff against."""
    catalog = client_designed.get("/studies/pilot/enrollment/toggles/catalog")
    assert catalog.status_code == 200, catalog.text
    assert catalog.json(), "a designed study has instruments to toggle"

    body = {
        "instrument": "studycode",
        "path": ["stuck", "enabled"],
        "value": False,
        "rationale": "quieter pilot",
    }
    r = client_designed.post("/studies/pilot/enrollment/toggles", json=body)
    assert r.status_code == 200, r.text
    assert r.json()["applied"] is True


def test_toggle_nested_enabled_applies(client_designed):
    """Toggling a nested 'enabled' field applies to the protocol."""
    body = {
        "instrument": "studycode",
        "path": ["stuck", "enabled"],
        "value": False,
        "rationale": "quieter pilot",
    }
    r = client_designed.post("/studies/pilot/enrollment/toggles", json=body)
    assert r.status_code == 200, r.text
    assert r.json()["applied"] is True


def test_toggle_threshold_change_applies(client_designed):
    """A threshold change applies the same way."""
    body = {
        "instrument": "studycode",
        "path": ["stuck", "thresholdSeconds"],
        "value": 120,
        "rationale": "fine-tune",
    }
    r = client_designed.post("/studies/pilot/enrollment/toggles", json=body)
    assert r.status_code == 200, r.text
    assert r.json()["applied"] is True


def test_toggle_catalog_reflects_changed_protocol(client_designed):
    """After a toggle, the catalog returns the new currentValue."""
    body = {
        "instrument": "studycode",
        "path": ["stuck", "enabled"],
        "value": False,
        "rationale": "turn off stuck",
    }
    client_designed.post("/studies/pilot/enrollment/toggles", json=body)
    r = client_designed.get("/studies/pilot/enrollment/toggles/catalog")
    stuck = [e for e in r.json() if e["path"] == ["stuck", "enabled"]]
    assert stuck[0]["currentValue"] is False


def test_session_length_toggle_syncs_the_whole_protocol(client_designed: TestClient):
    """The Run-tab session length is one fact: changing StudyCode's countdown must not
    leave session.durationMinutes stating the old length."""
    r = client_designed.post(
        "/studies/pilot/enrollment/toggles",
        json={
            "instrument": "studycode",
            "path": ["session", "durationMinutes"],
            "value": 480,
            "rationale": "full working day",
        },
    )
    assert r.status_code == 200, r.text
    doc = client_designed.get("/studies/pilot/protocol").json()["document"]
    assert doc["session"]["durationMinutes"] == 480
    assert doc["instruments"]["studycode"]["session"]["durationMinutes"] == 480
    # Recompiling from the ledger keeps both in step instead of reverting one.
    compiled = client_designed.post("/studies/pilot/conversation/compile", json={})
    assert compiled.status_code == 200, compiled.text
    protocol = compiled.json()["protocol"]
    assert protocol["session"]["durationMinutes"] == 480
    assert protocol["instruments"]["studycode"]["session"]["durationMinutes"] == 480


def test_toggle_invalid_path_returns_400(client_designed):
    body = {
        "instrument": "studycode",
        "path": ["nonexistent", "value"],
        "value": True,
        "rationale": "bad",
    }
    r = client_designed.post("/studies/pilot/enrollment/toggles", json=body)
    assert r.status_code == 422


def _events(pid, cond, session_id="s1"):
    return {
        "events": [
            {
                "sessionId": session_id,
                "seq": 0,
                "v": 3,
                "participantId": pid,
                "condition": cond,
                "type": "session_start",
            }
        ]
    }


def test_credentialed_ingest_server_stamps_join_keys(client_designed: TestClient):
    tok = client_designed.post(
        "/studies/pilot/enrollment/tokens", json={"count": 1, "grain": "participant"}
    ).json()[0]
    raw = tok["connectionString"].split("#", 1)[1]
    cred = client_designed.post("/pair/redeem", json={"token": raw}).json()[
        "sessionCredential"
    ]
    r = client_designed.post(
        "/ingest/events",
        json=_events("P08", "unassisted"),
        headers={"authorization": f"Bearer {cred}"},
    )
    assert r.status_code == 200
    row = client_designed.get("/sessions/s1/events").json()[0]
    assert row["participantId"] == "P01"
    assert row["condition"] == "ai-assisted"
    assert "credential-mismatch" in row["flags"]


def test_participants_are_blind_but_records_keep_the_arm(client_designed: TestClient):
    toks = client_designed.post(
        "/studies/pilot/enrollment/tokens", json={"count": 2, "grain": "participant"}
    ).json()
    arms = {t["participantId"]: t["condition"] for t in toks}
    assert set(arms.values()) == {"ai-assisted", "unassisted"}

    consents = set()
    for i, tok in enumerate(toks):
        raw = tok["connectionString"].split("#", 1)[1]
        body = client_designed.post("/pair/redeem", json={"token": raw}).json()
        consent = body["consentStatement"]
        assert not any(arm in consent for arm in arms.values())
        consents.add(consent)
        r = client_designed.post(
            "/ingest/events",
            json=_events("", "", f"b{i}"),
            headers={"authorization": f"Bearer {body['sessionCredential']}"},
        )
        assert r.status_code == 200
        row = client_designed.get(f"/sessions/b{i}/events").json()[0]
        assert row["condition"] == arms[tok["participantId"]]
        assert "credential-mismatch" not in row["flags"]

    assert len(consents) == 1
    listed = client_designed.get("/studies/pilot/enrollment/tokens").json()
    assert {t["participantId"]: t["condition"] for t in listed} == arms


def test_ingest_without_credential_still_lands_flagged(client_designed: TestClient):
    # Bearer present but bogus -> never 401, row stored and flagged.
    r = client_designed.post(
        "/ingest/events",
        json=_events("P01", "ai-assisted"),
        headers={"authorization": "Bearer not-a-real-credential"},
    )
    assert r.status_code == 200
    row = client_designed.get("/sessions/s1/events").json()[0]
    assert "unauthenticated" in row["flags"]


def _db_dependency(client: TestClient):
    """
    Find the ``open_session`` closure FastAPI resolved for ``/ingest/events``:
    dependency_overrides is keyed on callable identity, and it is a closure inside
    ``create_app`` with no importable name, so the override target must be recovered
    from the route's dependant tree.
    """
    for route in client.app.routes:
        if getattr(route, "path", None) == "/ingest/events":
            for dep in route.dependant.dependencies:
                if getattr(dep.call, "__name__", None) == "open_session":
                    return dep.call
    raise AssertionError("could not find the session dependency on /ingest/events")


def test_ingest_survives_a_failing_credential_lookup(client_designed: TestClient):
    """
    Task A7 (Critical): resolve_credential's docstring promises 'never raises', but its
    DB read was unguarded.
    """
    from middleware.db import make_session_factory

    db_dep = _db_dependency(client_designed)
    real_factory = make_session_factory(client_designed.db_path)

    class _FailFirstScalar:
        def __init__(self, real):
            self._real = real
            self._calls = 0

        def scalar(self, *args, **kwargs):
            self._calls += 1
            if self._calls == 1:
                raise RuntimeError("simulated DB error (lock/IO) on credential read")
            return self._real.scalar(*args, **kwargs)

        def __getattr__(self, name):
            return getattr(self._real, name)

    def failing_db():
        real = real_factory()
        try:
            yield _FailFirstScalar(real)
            real.commit()
        finally:
            real.close()

    client_designed.app.dependency_overrides[db_dep] = failing_db
    try:
        r = client_designed.post(
            "/ingest/events",
            json=_events("P01", "ai-assisted"),
            headers={"authorization": "Bearer anything"},
        )
        assert r.status_code == 200, r.text
        rows = client_designed.get("/sessions/s1/events").json()
        assert len(rows) == 1
        assert "unauthenticated" in rows[0]["flags"]
    finally:
        del client_designed.app.dependency_overrides[db_dep]


def test_credential_never_persists_into_stored_rows(client_designed: TestClient):
    tok = client_designed.post(
        "/studies/pilot/enrollment/tokens", json={"count": 1, "grain": "participant"}
    ).json()[0]
    raw = tok["connectionString"].split("#", 1)[1]
    cred = client_designed.post("/pair/redeem", json={"token": raw}).json()[
        "sessionCredential"
    ]
    client_designed.post(
        "/ingest/events",
        json=_events("P01", "ai-assisted"),
        headers={"authorization": f"Bearer {cred}"},
    )
    dump = client_designed.get("/sessions/s1/events").text
    assert cred not in dump


def test_a_run_tab_toggle_is_recorded_and_survives_the_next_compile(client_designed):
    """A capture change is an audited amendment: the ledger records it with its
    reason, and recompiling the draft keeps it instead of reverting it."""
    body = {
        "instrument": "studycode",
        "path": ["stuck", "enabled"],
        "value": False,
        "rationale": "quieter pilot",
    }
    response = client_designed.post("/studies/pilot/enrollment/toggles", json=body)
    assert response.status_code == 200, response.text
    conversation = client_designed.get("/studies/pilot/conversation").json()
    assert any("quieter pilot" in t["text"] for t in conversation["turns"])
    response = client_designed.post("/studies/pilot/conversation/compile", json={})
    assert response.status_code == 200, response.text
    compiled = response.json()
    assert compiled["protocol"]["instruments"]["studycode"]["stuck"]["enabled"] is False


def _paired_config(client: TestClient) -> tuple[str, dict]:
    tok = client.post(
        "/studies/pilot/enrollment/tokens", json={"count": 1, "grain": "participant"}
    ).json()[0]
    raw = tok["connectionString"].split("#", 1)[1]
    cred = client.post("/pair/redeem", json={"token": raw}).json()["sessionCredential"]
    headers = {"authorization": f"Bearer {cred}"}
    config = client.get("/studies/pilot/capture-config", headers=headers).json()
    return cred, config["settings"]


def test_a_capture_change_never_alters_an_issued_link(client_designed):
    """What a participant consented to stays what their sessions capture; the
    change applies to links issued after it."""
    issued_cred, before = _paired_config(client_designed)
    r = client_designed.post(
        "/studies/pilot/enrollment/toggles",
        json={
            "instrument": "studycode",
            "path": ["stuck", "thresholdSeconds"],
            "value": 120,
            "rationale": "fine-tune",
        },
    )
    assert r.status_code == 200, r.text
    assert (
        "Links already created keep"
        in client_designed.get("/studies/pilot/conversation").json()["turns"][-1][
            "text"
        ]
    )

    again = client_designed.get(
        "/studies/pilot/capture-config",
        headers={"authorization": f"Bearer {issued_cred}"},
    ).json()["settings"]
    assert again == before
    _, fresh = _paired_config(client_designed)
    assert {k: v for k, v in fresh.items() if k != "studycode.participantId"} != {
        k: v for k, v in before.items() if k != "studycode.participantId"
    }


def _stated_conditions(body: dict) -> dict:
    """Every place a redemption names the participant's condition."""
    config = body["captureConfig"]
    return {
        "response": body["condition"],
        "settings": config["settings"]["studycode.condition"],
        "block": config["block"]["condition"],
        "manifest": config["sessionManifest"]["condition"],
    }


@pytest.mark.parametrize(
    ("grain", "statuses"), [("participant", [200, 200]), ("session", [200, 410])]
)
def test_redemptions_racing_on_one_link_pair_it_once(
    client_designed: TestClient, monkeypatch, grain, statuses
):
    """Two redemptions of one link at once, such as a double click, used to mint a
    credential each. One was never stored, so its participant's sessions could not
    authenticate, and a single-use link paired twice."""
    import secrets
    from concurrent.futures import ThreadPoolExecutor
    from contextlib import suppress
    from threading import Barrier, BrokenBarrierError
    from types import SimpleNamespace

    from middleware.routes import participants

    _install_parallel_protocol(client_designed)
    link = client_designed.post(
        "/studies/pilot/enrollment/tokens", json={"count": 1, "grain": grain}
    ).json()[0]
    raw = link["connectionString"].split("#", 1)[1]
    # Each redemption mints its credential after reading the link. Holding both
    # there until the other arrives means both read the link before either writes.
    both_read = Barrier(2, timeout=10)

    def held_token(nbytes=None):
        with suppress(BrokenBarrierError):
            both_read.wait()
        return secrets.token_urlsafe(nbytes)

    monkeypatch.setattr(
        participants,
        "secrets",
        SimpleNamespace(
            token_urlsafe=held_token,
            token_hex=secrets.token_hex,
            choice=secrets.choice,
        ),
    )
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(
            pool.map(
                lambda _: client_designed.post("/pair/redeem", json={"token": raw}),
                range(2),
            )
        )
    assert sorted(r.status_code for r in responses) == statuses
    credentials = {
        r.json()["sessionCredential"] for r in responses if r.status_code == 200
    }
    assert len(credentials) == 1
    config = client_designed.get(
        "/studies/pilot/capture-config",
        headers={"authorization": f"Bearer {credentials.pop()}"},
    )
    assert config.status_code == 200, config.text


def _change_protocol(client: TestClient, edit) -> dict:
    """Apply a later version of the study's protocol."""
    import yaml
    from middleware.db import ProtocolDraftRow, make_session_factory

    factory = make_session_factory(client.db_path)
    with factory() as session:
        draft = session.get(ProtocolDraftRow, "pilot")
        protocol = yaml.safe_load(draft.yaml)
        edit(protocol)
        draft.yaml = yaml.safe_dump(protocol, sort_keys=False)
        session.commit()
    return protocol


def _issue_legacy_link(client: TestClient, token: str, condition: str) -> None:
    """A link issued before links kept their protocol, so it has no snapshot."""
    from datetime import UTC, datetime, timedelta

    from middleware.db import EnrollmentToken, make_session_factory

    factory = make_session_factory(client.db_path)
    with factory() as session:
        session.add(
            EnrollmentToken(
                id=token,
                study_id="pilot",
                participant_id="P01",
                participant_index=0,
                condition=condition,
                grain="participant",
                token=token,
                expires_at=(datetime.now(UTC) + timedelta(days=1)).isoformat(),
                created_at=datetime.now(UTC).isoformat(),
            )
        )
        session.commit()


def _reorder_conditions(protocol: dict) -> None:
    protocol["conditions"].reverse()


def _rename_conditions(protocol: dict) -> None:
    names = {"ai-assisted": "copilot", "unassisted": "no-copilot"}
    protocol["conditions"] = [names[c] for c in protocol["conditions"]]
    for task in protocol.get("tasks") or []:
        task["conditions"] = [names[c] for c in task.get("conditions") or []]


@pytest.mark.parametrize("legacy", [False, True], ids=["issued", "legacy"])
@pytest.mark.parametrize(
    "edit", [_reorder_conditions, _rename_conditions], ids=["reordered", "renamed"]
)
def test_redeeming_after_a_protocol_change_states_one_condition(
    client_designed: TestClient, legacy, edit
):
    """A link keeps the protocol it was issued under. A link issued before links
    kept one follows the current protocol. Either way its redemption names one
    condition everywhere."""
    from protocol.assignment import assign

    if legacy:
        _issue_legacy_link(client_designed, "legacy-link", "ai-assisted")
        raw = "legacy-link"
    else:
        link = client_designed.post(
            "/studies/pilot/enrollment/tokens",
            json={"count": 1, "grain": "participant"},
        ).json()[0]
        raw = link["connectionString"].split("#", 1)[1]
    current = _change_protocol(client_designed, edit)
    redeemed = client_designed.post("/pair/redeem", json={"token": raw})
    assert redeemed.status_code == 200, redeemed.text
    expected = assign(current, 0)[0].condition if legacy else "ai-assisted"
    assert set(_stated_conditions(redeemed.json()).values()) == {expected}


def test_a_legacy_link_its_protocol_no_longer_assigns_is_refused_unused(
    client_designed: TestClient,
):
    """A legacy parallel-group link keeps its stored arm. When the current protocol
    no longer declares that arm, pairing is refused with the reason, as creating
    links is, rather than failing with a server error, and the link stays unused."""
    from middleware.db import EnrollmentToken, make_session_factory
    from sqlalchemy import select

    _issue_legacy_link(client_designed, "legacy-link", "ai-assisted")
    _install_parallel_protocol(client_designed)
    refused = client_designed.post("/pair/redeem", json={"token": "legacy-link"})
    assert refused.status_code == 409
    assert "'ai-assisted' is not declared" in refused.json()["detail"]
    factory = make_session_factory(client_designed.db_path)
    with factory() as session:
        row = session.scalar(
            select(EnrollmentToken).where(EnrollmentToken.token == "legacy-link")
        )
        assert row.credential is None and row.redeemed_at is None


def test_a_session_on_a_legacy_link_whose_arm_was_renamed_is_refused(
    client_designed: TestClient,
):
    """A legacy parallel-group link paired under one arm name. When a later
    protocol renames that arm, the session's config request is refused with the
    reason, as pairing is, rather than failing with a server error, and no
    session block is recorded."""
    from middleware.db import SessionBlock, make_session_factory
    from sqlalchemy import func, select

    protocol = _install_parallel_protocol(client_designed)
    arm = protocol["conditions"][0]
    _issue_legacy_link(client_designed, "legacy-link", arm)
    paired = client_designed.post("/pair/redeem", json={"token": "legacy-link"})
    assert paired.status_code == 200, paired.text
    credential = paired.json()["sessionCredential"]

    def rename(current: dict) -> None:
        current["conditions"] = [f"{c}-v2" for c in current["conditions"]]
        for task in current.get("tasks") or []:
            if task.get("conditions"):
                task["conditions"] = [f"{c}-v2" for c in task["conditions"]]

    _change_protocol(client_designed, rename)
    config = client_designed.get(
        "/studies/pilot/capture-config",
        params={"sessionId": "S-after-rename"},
        headers={"authorization": f"Bearer {credential}"},
    )
    assert config.status_code == 409, config.text
    assert f"{arm!r} is not declared" in config.json()["detail"]
    factory = make_session_factory(client_designed.db_path)
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(SessionBlock)) == 0


def test_a_participant_of_an_existing_group_is_never_assigned(
    client_designed: TestClient, monkeypatch
):
    from middleware.routes import participants

    tokens = "/studies/pilot/enrollment/tokens"

    def add(status: int = 200, **body):
        answer = client_designed.post(tokens, json={"count": 1, **body})
        assert answer.status_code == status, answer.text
        return answer.json()

    _install_parallel_protocol(client_designed)
    assert client_designed.get("/studies/pilot/status").json()["existingGroups"] == []
    assert "condition itself" in add(400, condition="control")["detail"]

    _install_parallel_protocol(client_designed, groups=True)
    status = client_designed.get("/studies/pilot/status").json()
    assert status["existingGroups"] == ["control", "treatment"]
    monkeypatch.setattr(
        participants.secrets, "choice", lambda _: pytest.fail("a group was drawn")
    )
    assert "Choose the group" in add(422)["detail"]
    assert "Choose the group" in add(422, condition="someone else")["detail"]
    rows = add(count=3, condition="treatment") + add(condition="control")
    assert [row["condition"] for row in rows] == ["treatment"] * 3 + ["control"]


@pytest.mark.parametrize("belong", [True, False])
def test_each_of_two_groups_does_both_versions(client_designed, monkeypatch, belong):
    """Novices and experts each work with the old and the new tool."""
    from middleware.routes import participants
    from study_helpers import design

    protocol = design("groups-and-versions")
    protocol["study"]["id"] = "pilot"
    del protocol["instruments"]["recorders"]  # so that people get a link
    if not belong:
        del protocol["participants"]["groups"]
    _install(client_designed, protocol)
    tokens = "/studies/pilot/enrollment/tokens"
    pools = []

    def draw(pool):
        pools.append(pool)
        return pool[0]

    monkeypatch.setattr(participants.secrets, "choice", draw)

    def add(status: int = 200, **body):
        answer = client_designed.post(tokens, json={"count": 1, **body})
        assert answer.status_code == status, answer.text
        return answer.json()

    status = client_designed.get("/studies/pilot/status").json()
    assert status["existingGroups"] == (["Novices", "Experts"] if belong else [])
    if belong:
        assert "Choose the group" in add(422)["detail"]
        assert "Choose the group" in add(422, condition="New tool + Experts")["detail"]
        rows = add(count=2, condition="Experts") + add(count=2, condition="Novices")
        assert pools == []
    else:
        assert "condition itself" in add(400, condition="Novices")["detail"]
        rows = add(count=4)
        assert pools[0] == ["Novices", "Experts"]
        assert pools[1] == ["Novices", "Experts", "Experts"], (
            "the smaller one is likelier"
        )
    orders = [row["conditionOrder"] for row in rows]
    for order in orders:
        [group] = {condition.split(" + ")[1] for condition in order}
        assert set(order) == {f"Usual tool + {group}", f"New tool + {group}"}
    # A replacement takes the group, the order and the tasks of whom they replace.
    people = {p["participantId"]: p for p in client_designed.get(tokens).json()}
    [again] = add(replaces=rows[0]["id"])
    assert again["conditionOrder"] == orders[0]
    here = {p["participantId"]: p for p in client_designed.get(tokens).json()}
    first = people[rows[0]["participantId"]]["schedule"]
    assert here[again["participantId"]]["schedule"] == first and len(first) == 2
