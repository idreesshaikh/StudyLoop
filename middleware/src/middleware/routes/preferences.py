"""The Settings page's API routes."""

from fastapi import FastAPI, HTTPException, Request
from pydantic import BaseModel, Field

from middleware import literature, preferences
from middleware.routes.deps import ApiDeps


class ModelIn(BaseModel):
    baseUrl: str = Field(max_length=400)
    #: Left out to keep the saved key, which only its own provider gets.
    key: str | None = Field(default=None, max_length=1000)


class AssistantIn(ModelIn):
    model: str = Field(max_length=200)


class PapersIn(BaseModel):
    key: str = Field(max_length=1000)


def register(app: FastAPI, deps: ApiDeps):
    settings = deps.settings

    def answer(request: Request, s) -> dict:
        found = preferences.state(settings, request)
        library = {**literature.status(s), "filling": settings.library}
        return {**found, "papers": {**found["papers"], **library}}

    def refuse(refused: preferences.Refused):
        return HTTPException(422, str(refused))

    @app.get("/preferences", dependencies=[deps.researcher])
    def read(request: Request, s=deps.db) -> dict:
        return answer(request, s)

    @app.post("/preferences/models", dependencies=[deps.researcher])
    def list_models(body: ModelIn, request: Request) -> dict:
        preferences.require(settings, request)
        try:
            return {"models": preferences.models(body.baseUrl, body.key)}
        except preferences.Refused as refused:
            raise refuse(refused) from refused

    @app.put("/preferences/assistant", dependencies=[deps.researcher])
    def connect(body: AssistantIn, request: Request, s=deps.db) -> dict:
        path = preferences.require(settings, request)
        try:
            preferences.connect(path, body.baseUrl, body.key, body.model)
        except preferences.Refused as refused:
            raise refuse(refused) from refused
        return answer(request, s)

    @app.delete("/preferences/assistant", dependencies=[deps.researcher])
    def disconnect(request: Request, s=deps.db) -> dict:
        preferences.disconnect(preferences.require(settings, request))
        return answer(request, s)

    @app.put("/preferences/papers", dependencies=[deps.researcher])
    def papers(body: PapersIn, request: Request, s=deps.db) -> dict:
        path = preferences.require(settings, request)
        try:
            preferences.connect_papers(path, body.key)
        except preferences.Refused as refused:
            raise refuse(refused) from refused
        return answer(request, s)
