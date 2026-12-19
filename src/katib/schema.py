"""JSON Schema loading and validation (draft 2020-12) for data files and model outputs."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator
from referencing import Registry, Resource

from .config import get_settings

BASE_URI = "https://katib.local/schemas/"


class SchemaValidationError(ValueError):
    def __init__(self, name: str, errors: list[str]):
        self.name = name
        self.errors = errors
        super().__init__(f"{name}: " + "; ".join(errors[:5]))


def _schemas_dir() -> Path:
    return get_settings().paths.schemas_dir


@lru_cache(maxsize=4)
def _registry(schemas_dir: str) -> tuple[Registry, dict[str, dict]]:
    root = Path(schemas_dir)
    if not root.is_dir():
        raise FileNotFoundError(f"schemas folder not found: {root}")
    resources = []
    by_name: dict[str, dict] = {}
    for path in sorted(root.rglob("*.schema.json")):
        doc = json.loads(path.read_text(encoding="utf-8"))
        rel = path.relative_to(root).as_posix()
        uri = doc.get("$id") or BASE_URI + rel
        resources.append((uri, Resource.from_contents(doc)))
        by_name[rel.removesuffix(".schema.json")] = doc
    return Registry().with_resources(resources), by_name


def load_schema(name: str) -> dict:
    """Return the schema document, e.g. ``load_schema("notes")`` or ``load_schema("llm/qa_output")``."""
    _, by_name = _registry(str(_schemas_dir()))
    if name not in by_name:
        raise KeyError(f"unknown schema {name!r}; available: {sorted(by_name)}")
    return by_name[name]


def validation_errors(name: str, data: Any) -> list[str]:
    registry, _ = _registry(str(_schemas_dir()))
    validator = Draft202012Validator(load_schema(name), registry=registry)
    errors = []
    for err in sorted(validator.iter_errors(data), key=lambda e: list(e.absolute_path)):
        where = "/".join(str(p) for p in err.absolute_path) or "(root)"
        errors.append(f"{where}: {err.message}")
    return errors


def validate(name: str, data: Any) -> Any:
    errors = validation_errors(name, data)
    if errors:
        raise SchemaValidationError(name, errors)
    return data


def model_format(name: str) -> dict:
    """Schema as sent to Ollama's ``format`` field (metadata keys stripped)."""
    doc = dict(load_schema(name))
    for key in ("$schema", "$id", "title", "description"):
        doc.pop(key, None)
    return doc
