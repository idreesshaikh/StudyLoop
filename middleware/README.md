# Study server

The FastAPI service behind StudyLoop: study design, participant links, event and metric
ingest, the literature library, and exports. It serves the built web app from the same
address.

`studyloop` starts it for one person on their own computer (`launch.py`).
`python -m middleware` starts it with settings from the environment: see
[Run StudyLoop on a server](../docs/reference/configuration.md) for the settings and
commands, and [Connect a model](../docs/reference/model-providers.md) for the language
model. To work on it, follow [Contributing](../CONTRIBUTING.md).

## Data flow

`POST /ingest/events` accepts event batches. An event is identified by
`(sessionId, source, seq)` and a metric by the hash of its content, so sending either
again changes nothing. Rows with an unknown schema version or from another protocol are
stored with a flag. The credentials a participant's link gives set the session's identity
when a row arrives.

`GET /sessions/{id}/gaps` lists what is missing in a session, and
`GET /studies/{id}/dataset?format=json|csv` exports the rows of a study. Datasets,
notebooks and replication kits contain only sessions that belong to the study. The running
server's `/docs` page lists the complete API.

`POST /studies/{id}/plan` stores a recruitment plan together with the protocol it was made
for; see [planner methods](../docs/develop/planner.md). Recorders other than StudyCode use
the same ingest route and the same derived manifest; see
[agent capture](../agent-capture/README.md).

## Tests

```bash
uv run --no-sync pytest middleware
```

[Architecture](../docs/develop/architecture.md) names the modules and what each is
responsible for. [Finding designs in the literature](docs/templates.md) covers the
mining script.
