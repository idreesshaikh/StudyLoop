"""Collaborators shared by route modules, built once in create_app."""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from middleware.settings import Settings


@dataclass(frozen=True)
class ApiDeps:
    """Route modules read these collaborators and never import middleware.app."""

    settings: Settings
    session_factory: Callable[[], Any]
    check: Any
    protocol_loaded: Callable[[], bool]
    web_index: Path
    web_hash: Any
    # The request's session, as a parameter default: `s: Session = deps.db`. It is
    # committed before the answer is sent, so whoever reads the answer can read
    # what it wrote. A streamed answer writes while it is sent and takes the other.
    db: Any
    streaming_db: Any
    now: Callable[[], str]
    resolve_credential: Callable[..., Any]
    session_scope: Callable[..., Any]
    # Who may call a route, as in `dependencies=[deps.study]`: the researcher, and
    # for a study that exists.
    researcher: Any
    study: Any
    resolve_study_protocol: Callable[..., Any]
    joined_rows: Callable[..., Any]
    conversation_moves: Callable[..., Any]
    clock: Callable[[], datetime]
    export_elicitation: Callable[..., Any]
    conversation_seq: Callable[..., Any]
