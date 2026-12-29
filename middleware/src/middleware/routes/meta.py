"""Meta API routes."""

import logging

from fastapi import (
    FastAPI,
    HTTPException,
)
from protocol.capture import contract_schema
from protocol.measure_catalog import CATALOG_VERSION, catalog_digest, measure_catalog
from sqlalchemy import text as sqltext

from middleware import (
    auth,
)
from middleware.route_helpers import (
    KNOWN_EVENT_SCHEMA_VERSIONS,
)
from middleware.routes.deps import ApiDeps

log = logging.getLogger("middleware.app")


def register(app: FastAPI, deps: ApiDeps):
    @app.get("/measure-catalog", dependencies=[deps.researcher])
    def list_measure_catalog() -> dict:
        return {
            "version": CATALOG_VERSION,
            "digest": catalog_digest(),
            "measures": measure_catalog(),
        }

    @app.get("/schemas/event")
    def event_schema() -> dict:
        """Return the machine-readable event contract for integrations."""
        return contract_schema("study-event")

    @app.get("/schemas/recorder")
    def recorder_schema() -> dict:
        """Return the recorder.json contract that describes a recorder's folder."""
        return contract_schema("recorder")

    @app.get("/health")
    def health() -> dict:
        try:
            with deps.session_factory() as s:
                s.execute(sqltext("SELECT 1"))
            db_ok = True
        except Exception:  # noqa: BLE001 - /health reports degraded, never raises
            db_ok = False
        payload = {
            "status": "ok" if db_ok else "degraded",
            "database": "ok" if db_ok else "unreachable",
            "instance": app.state.instance,
            "studyId": deps.check.study_id,
            "protocolLoaded": deps.protocol_loaded(),
            "knownEventSchemaVersions": sorted(KNOWN_EVENT_SCHEMA_VERSIONS),
            "web": {
                "available": deps.web_index.is_file(),
                "buildHash": deps.web_hash.hexdigest()
                if deps.web_index.is_file()
                else None,
            },
        }
        if not db_ok:
            raise HTTPException(status_code=503, detail=payload)
        return payload

    @app.get("/auth/config")
    def auth_config() -> dict:
        """Which sign-in surface the platform should render."""
        return auth.public_config(deps.settings)
