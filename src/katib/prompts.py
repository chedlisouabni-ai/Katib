"""Versioned prompt loader.

A prompt file ``prompts/<name>.<version>.md`` has a small front-matter block, a
``## system`` section and a ``## user`` section. Placeholders use ``${name}`` so
literal JSON braces in examples need no escaping.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from string import Template

from .config import get_settings

DEFAULT_VERSION = "v2"
# Current version of each prompt. Older files stay in prompts/ for traceability
# (minutes.json records the prompt id that produced it).
CURRENT = {"minutes": "v5", "extract_notes": "v5", "qa_grounded": "v3"}


class PromptError(ValueError):
    pass


@dataclass(frozen=True)
class Prompt:
    name: str
    version: str
    output_schema: str | None
    system_template: str
    user_template: str

    @property
    def id(self) -> str:
        return f"{self.name}.{self.version}"

    def placeholders(self) -> set[str]:
        pattern = re.compile(r"\$\{([a-z_]+)\}")
        return set(pattern.findall(self.system_template)) | set(pattern.findall(self.user_template))

    def render(self, **values: object) -> tuple[str, str]:
        missing = self.placeholders() - values.keys()
        if missing:
            raise PromptError(f"{self.id}: missing values for {sorted(missing)}")
        text_values = {k: ("" if v is None else str(v)) for k, v in values.items()}
        try:
            system = Template(self.system_template).substitute(text_values)
            user = Template(self.user_template).substitute(text_values)
        except (KeyError, ValueError) as exc:
            raise PromptError(f"{self.id}: {exc}") from exc
        return system, user


def _parse(path: Path) -> Prompt:
    raw = path.read_text(encoding="utf-8")
    meta: dict[str, str] = {}
    body = raw
    if raw.startswith("---"):
        end = raw.find("\n---", 3)
        if end == -1:
            raise PromptError(f"{path}: unterminated front matter")
        for line in raw[3:end].strip().splitlines():
            if ":" in line:
                key, value = line.split(":", 1)
                meta[key.strip()] = value.strip()
        body = raw[end + 4 :]
    sections = re.split(r"^## (system|user)\s*$", body, flags=re.MULTILINE)
    parts: dict[str, str] = {}
    for i in range(1, len(sections) - 1, 2):
        parts[sections[i]] = sections[i + 1].strip()
    if "system" not in parts or "user" not in parts:
        raise PromptError(f"{path}: needs '## system' and '## user' sections")
    stem = path.name.removesuffix(".md")
    name, _, version = stem.rpartition(".")
    return Prompt(
        name=meta.get("name", name),
        version=meta.get("version", version),
        output_schema=meta.get("output_schema"),
        system_template=parts["system"],
        user_template=parts["user"],
    )


@lru_cache(maxsize=32)
def _load(prompts_dir: str, name: str, version: str) -> Prompt:
    path = Path(prompts_dir) / f"{name}.{version}.md"
    if not path.exists():
        raise PromptError(f"prompt not found: {path}")
    return _parse(path)


def current_version(name: str, settings=None) -> str:
    """Version in use: the [llm] setting for the two main prompts, else CURRENT.
    ``settings`` wins over the global settings (an evaluation can compare versions)."""
    llm = (settings or get_settings()).llm
    configured = {"extract_notes": llm.extract_prompt, "minutes": llm.minutes_prompt}.get(name)
    return configured or CURRENT.get(name, DEFAULT_VERSION)


def load_prompt(name: str, version: str | None = None, settings=None) -> Prompt:
    s = settings or get_settings()
    return _load(str(s.paths.prompts_dir), name, version or current_version(name, s))


def list_prompts() -> list[str]:
    return sorted(p.name.removesuffix(".md") for p in get_settings().paths.prompts_dir.glob("*.md"))
