"""Load the bundled or deployment-supplied model registry on demand."""

import tomllib
from pathlib import Path

REGISTRY_PATH = Path(__file__).with_name("models.toml")


def load_model_registry(path: str | Path | None = None) -> dict:
    with (Path(path) if path else REGISTRY_PATH).open("rb") as handle:
        return tomllib.load(handle)
