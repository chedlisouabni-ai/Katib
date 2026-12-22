"""Ollama client for structured (JSON-schema) generation.

* Only local URLs are accepted (checked in ``config``).
* temperature 0 and a fixed seed for repeatable output.
* The schema is passed to Ollama's ``format`` field *and* validated here; JSON that
  parses but does not match the schema triggers one retry with the errors shown to
  the model, then ``LLMError``. Callers fall back to rules on ``LLMError``.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from typing import Any, Callable

import httpx

from .i18n import encode
from .config import LLMConfig, get_settings
from .prompts import Prompt
from .schema import model_format, validation_errors
from .util import log


class LLMError(RuntimeError):
    pass


class LLMUnavailable(LLMError):
    pass


class LLMTruncated(LLMError):
    """The answer reached the output limit: the same request would be cut at the same place."""


@dataclass
class LLMResult:
    data: Any
    attempts: int
    seconds: float
    prompt_id: str
    model: str


Transport = Callable[[str, dict, float], dict]


def _http_post(url: str, payload: dict, timeout: float) -> dict:
    with httpx.Client(timeout=httpx.Timeout(timeout, connect=5.0), trust_env=False) as client:
        resp = client.post(url, json=payload)
        if resp.status_code == 404:
            raise LLMUnavailable(f"Ollama model not found: {payload.get('model')} (run: ollama pull {payload.get('model')})")
        resp.raise_for_status()
        return resp.json()


def _http_get(url: str, timeout: float) -> dict:
    with httpx.Client(timeout=httpx.Timeout(timeout, connect=3.0), trust_env=False) as client:
        resp = client.get(url)
        resp.raise_for_status()
        return resp.json()


def _extract_json(text: str) -> Any:
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.DOTALL)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start != -1 and end > start:
            return json.loads(text[start : end + 1])
        raise


SMALL_GPU_MB = 7000


def effective_num_ctx(cfg: LLMConfig) -> int:
    """Context size sent to Ollama. ``num_ctx = 0`` (auto): 4096 tokens when the GPU has at
    most ~7 GB, so that a 7B model and its cache fit entirely in VRAM (a model that spills
    onto the CPU is several times slower); 8192 otherwise. Constant for a given machine,
    because Ollama reloads the model whenever num_ctx changes."""
    if cfg.num_ctx:
        return int(cfg.num_ctx)
    from .resources import gpu_memory

    mem = gpu_memory(60)
    if mem is not None and mem.total_mb <= SMALL_GPU_MB:
        return 4096
    return 8192


def estimate_tokens(text: str) -> int:
    """Conservative token count (mixed English / French / Darija is ~3 characters per token)."""
    return len(text) // 3 + 1


class OllamaClient:
    def __init__(self, cfg: LLMConfig | None = None, transport: Transport | None = None, getter: Callable[[str, float], dict] | None = None):
        self.cfg = cfg or get_settings().llm
        self._post = transport or _http_post
        self._get = getter or _http_get
        self.calls: list[dict] = []  # measured stats of every /api/chat request (see take_calls)

    def take_calls(self) -> list[dict]:
        """Return and clear the per-request measurements (wall time, model load, tokens)."""
        out, self.calls = self.calls, []
        return out

    def loaded(self) -> dict | None:
        """The configured model's entry in Ollama's /api/ps (loaded models), or None."""
        try:
            ps = self._get(self.cfg.url.rstrip("/") + "/api/ps", 3.0)
        except Exception:  # noqa: BLE001
            return None
        wanted = self.cfg.model
        for m in (ps or {}).get("models", []) or []:
            name = m.get("name") or m.get("model") or ""
            if name == wanted or name == f"{wanted}:latest" or name.split(":")[0] == wanted:
                return m
        return None

    # ------------------------------------------------------------ status
    def status(self) -> dict:
        """{'server': bool, 'model': bool, 'models': [...], 'error': str|None}"""
        try:
            tags = self._get(self.cfg.url.rstrip("/") + "/api/tags", 3.0)
        except Exception as exc:  # noqa: BLE001 - report any connection problem
            return {"server": False, "model": False, "models": [], "error": encode("err.ollama_unreachable", url=self.cfg.url, error=type(exc).__name__)}
        names = [m.get("name", "") for m in tags.get("models", [])]
        wanted = self.cfg.model
        has = any(n == wanted or n.split(":")[0] == wanted or n == f"{wanted}:latest" for n in names)
        return {"server": True, "model": has, "models": names, "error": None if has else encode("err.llm_model_missing", model=wanted)}

    def available(self) -> bool:
        if not self.cfg.enabled:
            return False
        st = self.status()
        return st["server"] and st["model"]

    def unload(self) -> None:
        """Ask Ollama to free VRAM now (used before Whisper runs on the GPU)."""
        try:
            self._post(self.cfg.url.rstrip("/") + "/api/generate", {"model": self.cfg.model, "keep_alive": 0}, 10.0)
        except Exception:  # noqa: BLE001
            pass

    # --------------------------------------------------------- generation
    def generate(self, prompt: Prompt, values: dict, *, schema: str | None = None, validator: Callable[[Any], list[str]] | None = None) -> LLMResult:
        """Render ``prompt``, call the model with JSON-schema output, validate, retry once."""
        schema_name = schema or prompt.output_schema
        if not schema_name:
            raise LLMError(f"{prompt.id}: no output schema")
        system, user = prompt.render(**values)
        fmt = model_format(schema_name)
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        attempts = 0
        started = time.monotonic()
        last_error = ""
        num_ctx = effective_num_ctx(self.cfg)
        needed = estimate_tokens(system + user) + self.cfg.max_output_tokens
        if needed > num_ctx:
            log.warning("%s: prompt may not fit in num_ctx=%d (~%d tokens needed)", prompt.id, num_ctx, needed)
        for attempt in range(1 + max(0, self.cfg.retries)):
            attempts += 1
            payload = {
                "model": self.cfg.model,
                "messages": messages,
                "stream": False,
                "format": fmt,
                "keep_alive": self.cfg.keep_alive,
                "options": {
                    "temperature": self.cfg.temperature,
                    "seed": self.cfg.seed,
                    "num_ctx": num_ctx,
                    "num_predict": self.cfg.max_output_tokens,
                    "top_k": 1,
                },
            }
            t_call = time.monotonic()
            try:
                resp = self._post(self.cfg.url.rstrip("/") + "/api/chat", payload, float(self.cfg.timeout))
                self.calls.append(_call_stats(prompt.id, attempt + 1, time.monotonic() - t_call, resp))
            except LLMUnavailable:
                raise
            except httpx.TimeoutException as exc:
                raise LLMError(f"Ollama timeout after {self.cfg.timeout}s ({prompt.id})") from exc
            except httpx.HTTPError as exc:
                raise LLMUnavailable(f"Ollama request failed: {exc}") from exc
            content = ((resp or {}).get("message") or {}).get("content", "")
            try:
                data = _extract_json(content)
            except (json.JSONDecodeError, ValueError):
                if (resp or {}).get("done_reason") == "length":
                    raise LLMTruncated(f"{prompt.id}: answer cut at {self.cfg.max_output_tokens} tokens") from None
                last_error = "the answer was not valid JSON"
                errors = [last_error]
            else:
                errors = validation_errors(schema_name, data)
                if not errors and validator:
                    errors = validator(data)
                if not errors:
                    return LLMResult(data, attempts, time.monotonic() - started, prompt.id, self.cfg.model)
                last_error = "; ".join(errors[:5])
            # names and numbers of the meeting stay out of the log
            log.warning("%s attempt %d invalid: %s", prompt.id, attempt + 1, re.sub(r"\[.*?\]|'[^']*'", "…", last_error)[:200])
            messages = messages[:2] + [
                {"role": "assistant", "content": content[:4000]},
                {
                    "role": "user",
                    "content": "Your previous answer was rejected: "
                    + last_error
                    + ". Answer again with JSON only, following the schema exactly. Do not add facts.",
                },
            ]
        raise LLMError(f"{prompt.id}: invalid output after {attempts} attempts ({last_error})")


def _call_stats(prompt_id: str, attempt: int, wall: float, resp: dict | None) -> dict:
    r = resp or {}
    ns = 1e9
    return {
        "prompt": prompt_id,
        "attempt": attempt,
        "wall_s": round(wall, 3),
        "load_s": round((r.get("load_duration") or 0) / ns, 3),
        "prompt_tokens": r.get("prompt_eval_count"),
        "prompt_s": round((r.get("prompt_eval_duration") or 0) / ns, 3),
        "output_tokens": r.get("eval_count"),
        "output_s": round((r.get("eval_duration") or 0) / ns, 3),
    }


def get_client() -> OllamaClient:
    return OllamaClient(get_settings().llm)
