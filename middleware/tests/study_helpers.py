"""Helpers for tests that need a study whose protocol has been applied."""

from __future__ import annotations

import copy

from fastapi.testclient import TestClient

from middleware import designs


def design(ident: str) -> dict:
    """The protocol one of the Templates page's designs starts a study with."""
    found = next(row for row in designs.catalogue() if row["id"] == ident)
    return copy.deepcopy(found["protocol"])


def apply_draft(client: TestClient, study_id: str, headers: dict | None = None) -> dict:
    """Compile the study's draft and apply it, as Review protocol → Apply does.

    A study created from a template starts with that template as an unapplied
    draft; planning, links and data wait for this step."""
    compiled = client.post(
        f"/studies/{study_id}/conversation/compile", json={}, headers=headers or {}
    )
    assert compiled.status_code == 200, compiled.text
    result = compiled.json()
    assert result["valid"], (result["errors"], result["unresolved"])
    approved = client.post(
        f"/studies/{study_id}/conversation/approve",
        json={"compilationId": result["compilationId"], "approvedBy": "Owner"},
        headers=headers or {},
    )
    assert approved.status_code == 200, approved.text
    return result


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def make_study(client: TestClient, owner: str) -> str:
    created = client.post("/studies", json={"name": "Pilot"}, headers=bearer(owner))
    assert created.status_code == 200, created.text
    return created.json()["id"]
