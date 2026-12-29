"""A complete, fixed configuration for tests (the library has no defaults, so tests state every value)."""

from dataclasses import replace
from pathlib import Path

from studytrace.config import Config, load_config

FIXTURE = Path(__file__).parent / "fixtures" / "config.toml"


def make_config(display=None, codegrits=None, **quality) -> Config:
    """The fixture config with overrides: quality keys as keywords, or whole replacement sections."""
    base = load_config(FIXTURE)
    return Config(
        display=display if display is not None else base.display,
        quality=replace(base.quality, **quality),
        codegrits=codegrits if codegrits is not None else base.codegrits,
    )
