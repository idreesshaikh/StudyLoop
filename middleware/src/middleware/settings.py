"""Environment-driven configuration."""

import os
from dataclasses import dataclass, field
from pathlib import Path

_PREFERENCES = "~/.config/studyloop/settings.json"

#: What StudyLoop brings along (the built web app, the guide, the templates) lies in
#: an installed copy's own folder, and otherwise in the repository. Same paths in both.
_INSTALLED = Path(__file__).with_name("shipped")
ROOT = _INSTALLED if _INSTALLED.is_dir() else Path(__file__).resolve().parents[3]


def literature_setting() -> bool | None:
    """``MIDDLEWARE_LITERATURE``: off keeps a server from asking Semantic Scholar at
    all, on keeps a library too."""
    said = os.environ.get("MIDDLEWARE_LITERATURE", "").strip().lower()
    return said not in {"0", "false", "no", "off"} if said else None


def _sqlite_path(raw: str) -> Path:
    """``MIDDLEWARE_DB`` as a filesystem path."""
    if raw.startswith("sqlite:"):
        rest = raw[len("sqlite:") :]
        stripped = rest.lstrip("/")
        return Path("/" + stripped if rest.startswith("////") else stripped)
    return Path(raw)


@dataclass(frozen=True)
class Settings:
    """Runtime configuration from process environment variables."""

    database_url: str | None = field(
        default_factory=lambda: os.environ.get("DATABASE_URL") or None
    )
    db_path: Path | None = field(
        default_factory=lambda: (
            None
            if os.environ.get("DATABASE_URL")
            else _sqlite_path(
                os.environ.get("MIDDLEWARE_DB", ".study-data/middleware.sqlite3")
            )
        )
    )

    @property
    def db_url(self) -> str:
        if self.database_url:
            url = self.database_url
            if url.startswith("postgres://"):
                url = "postgresql+psycopg://" + url[len("postgres://") :]
            elif url.startswith("postgresql://"):
                url = "postgresql+psycopg://" + url[len("postgresql://") :]
            return url
        return f"sqlite:///{self.db_path}"

    data_dir: Path = field(
        default_factory=lambda: Path(
            os.environ.get("MIDDLEWARE_DATA_DIR", ".study-data")
        )
    )
    protocol_path: Path | None = field(
        default_factory=lambda: (
            Path(p) if (p := os.environ.get("MIDDLEWARE_PROTOCOL")) else None
        )
    )
    # Where the Settings page saves what a researcher sets there; empty for nowhere.
    preferences: Path | None = field(
        default_factory=lambda: (
            Path(named).expanduser()
            if (named := os.environ.get("MIDDLEWARE_SETTINGS", _PREFERENCES))
            else None
        )
    )
    # Whether this server keeps a library of published studies. Unless it is said, one
    # that stays does; a test's database is gone in a second.
    library: bool | None = field(default_factory=literature_setting)
    # Deployments keep their existing bind address. The local sample uses loopback.
    host: str = field(
        default_factory=lambda: os.environ.get("MIDDLEWARE_HOST") or "0.0.0.0",  # noqa: S104
    )
    port: int = field(
        default_factory=lambda: int(os.environ.get("MIDDLEWARE_PORT") or "8000")
    )
    spa_dist: Path = field(
        default_factory=lambda: Path(os.environ.get("MIDDLEWARE_WEB", "platform/dist"))
    )
    spa_required: bool = field(
        default_factory=lambda: os.environ.get("MIDDLEWARE_API_ONLY") != "1"
    )

    # What `mkdocs build` writes.
    guide_dist: Path = Path("site")

    def __post_init__(self) -> None:
        for folder in ("spa_dist", "guide_dist"):
            path = (ROOT / getattr(self, folder)).resolve()
            object.__setattr__(self, folder, path)
        if self.library is None:
            lasting = bool(self.database_url) or (
                self.db_path is not None and self.db_path.name == "middleware.sqlite3"
            )
            object.__setattr__(self, "library", lasting)

    token: str | None = field(
        default_factory=lambda: os.environ.get("MIDDLEWARE_TOKEN") or None
    )
    auth: str | None = field(
        default_factory=lambda: os.environ.get("MIDDLEWARE_AUTH") or None
    )
