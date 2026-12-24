"""Schema checks against the platform's own contract files."""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

from jsonschema import Draft202012Validator

FOLDER = Path(__file__).parent / "schemas"


@lru_cache(maxsize=None)
def _schema(name: str) -> Draft202012Validator:
    return Draft202012Validator(json.loads((FOLDER / f"{name}.schema.json").read_text("utf-8")))


def matches(name: str, document: object) -> bool:
    return _schema(name).is_valid(document)
