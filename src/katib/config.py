"""Centralised configuration: defaults < config.toml < KATIB_* environment variables.

Every path Katib writes into metadata is relative to a meeting folder; absolute paths
only live in memory (``Paths``), so a data folder can be moved between machines.
"""

from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass, field, fields, replace
from pathlib import Path
from typing import Any

SUPPORTED_OUTPUT_LANGUAGES = ("fr", "en", "ar")
SUPPORTED_SPOKEN_LANGUAGES = ("auto", "en", "fr", "ar", "aeb")
OUTPUT_LANGUAGE_NAMES = {"fr": "French", "en": "English", "ar": "Modern Standard Arabic"}


class ConfigError(ValueError):
    """Raised when a configuration value is invalid. The message says how to fix it."""


def _default_root() -> Path:
    env = os.environ.get("KATIB_HOME")
    if env:
        return Path(env).expanduser().resolve()
    # src/katib/config.py -> repo root (editable install, the supported layout)
    return Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class AppConfig:
    language: str = "auto"  # spoken language hint: auto | en | fr | ar | aeb
    output_language: str = "fr"  # language of minutes, brief and answers
    ui_language: str = "en"  # language of the interface and messages: en | fr (independent of the minutes)
    chunk_seconds: int = 600
    chunk_chars: int = 6000
    keep_audio: bool = True
    mic_device: str = ""  # command-line recording: device index or part of its name ("" = system default)


@dataclass(frozen=True)
class ASRConfig:
    model: str = "large-v3-turbo"
    device: str = "auto"  # auto | cuda | cpu
    compute_type: str = "auto"  # auto | int8_float16 | int8 | float16 | float32
    beam_size: int = 5
    vad: bool = True
    segment_language: bool = True  # detect the language of every segment
    darija_script: str = "latin"  # latin | arabic : how Tunisian Arabic is written
    word_timestamps: bool = True
    redecode: bool = True  # decode unsure segments again with their own language (code-switching)


@dataclass(frozen=True)
class LLMConfig:
    model: str = "qwen2.5:7b-instruct"
    url: str = "http://127.0.0.1:11434"
    timeout: int = 900
    num_ctx: int = 0  # 0 = auto: 4096 on GPUs with <= 7 GB of VRAM (less memory for the context), else 8192
    enabled: bool = True
    temperature: float = 0.0
    seed: int = 42
    keep_alive: str = "30m"  # Ollama keeps the model loaded between meetings
    retries: int = 1
    max_output_tokens: int = 1800  # upper bound of one answer (num_predict)
    extract_prompt: str = "v5"  # version of prompts/extract_notes.<v>.md (v4 = without key points, v3 = longer answers)
    minutes_prompt: str = "v5"  # version of prompts/minutes.<v>.md


@dataclass(frozen=True)
class TTSConfig:
    voice: str = "af_heart"  # English voice
    voice_fr: str = "ff_siwis"  # French voice
    speed: float = 1.0
    device: str = "auto"  # auto | cpu : GPU when onnxruntime offers CUDA / DirectML
    enabled: bool = True
    model_file: str = "kokoro-v1.0.onnx"
    voices_file: str = "voices-v1.0.bin"


@dataclass(frozen=True)
class DiarizeConfig:
    enabled: bool = True  # labels stay "approximate" in the UI; off = every speaker unknown
    method: str = "auto"  # auto: neural when its voice model is installed, else none | neural | mfcc (older, weaker)
    threshold: float = 0.2  # mfcc: cosine distance at which two voice clusters stop merging
    neural_threshold: float = 0.45  # neural: same, for WeSpeaker embeddings (chosen on synthetic meetings, see BENCHMARKS.md)
    max_speakers: int = 8


@dataclass(frozen=True)
class LiveConfig:
    model: str = ""  # empty = same model as [asr]
    window_s: float = 12.0
    step_s: float = 1.0


@dataclass(frozen=True)
class ResourcesConfig:
    keep_models: str = "auto"  # auto | always | never : keep Whisper / the LLM loaded on the GPU
    asr_vram_mb: int = 2000  # VRAM Whisper needs (large-v3-turbo, int8_float16)
    llm_vram_mb: int = 5800  # VRAM the LLM needs with its context (qwen2.5:7b, num_ctx 8192)
    margin_mb: int = 600
    warm_up: bool = True  # load the models in the background when the server starts


@dataclass(frozen=True)
class ServerConfig:
    host: str = "127.0.0.1"
    port: int = 7860


@dataclass(frozen=True)
class Paths:
    root: Path
    data_dir: Path

    @property
    def meetings_dir(self) -> Path:
        return self.data_dir / "meetings"

    @property
    def trash_dir(self) -> Path:
        return self.data_dir / "trash"

    @property
    def db_path(self) -> Path:
        return self.data_dir / "katib.db"

    @property
    def models_dir(self) -> Path:
        return self.data_dir / "models"

    @property
    def whisper_dir(self) -> Path:
        return self.models_dir / "whisper"

    @property
    def kokoro_dir(self) -> Path:
        return self.models_dir / "kokoro"

    @property
    def demo_dir(self) -> Path:
        return self.data_dir / "demo"

    @property
    def prompts_dir(self) -> Path:
        return self.root / "prompts"

    @property
    def schemas_dir(self) -> Path:
        return self.root / "schemas"

    @property
    def webui_dir(self) -> Path:
        return Path(__file__).resolve().parent / "webui"

    @property
    def eval_dir(self) -> Path:
        return self.root / "eval"

    def ensure(self) -> None:
        for p in (self.data_dir, self.meetings_dir, self.models_dir):
            p.mkdir(parents=True, exist_ok=True)


@dataclass(frozen=True)
class Settings:
    paths: Paths
    app: AppConfig = field(default_factory=AppConfig)
    asr: ASRConfig = field(default_factory=ASRConfig)
    llm: LLMConfig = field(default_factory=LLMConfig)
    tts: TTSConfig = field(default_factory=TTSConfig)
    diarize: DiarizeConfig = field(default_factory=DiarizeConfig)
    live: LiveConfig = field(default_factory=LiveConfig)
    resources: ResourcesConfig = field(default_factory=ResourcesConfig)
    server: ServerConfig = field(default_factory=ServerConfig)
    config_file: Path | None = None

    def with_overrides(self, **sections: dict[str, Any]) -> "Settings":
        """Return a copy with some fields replaced, e.g. ``with_overrides(llm={"enabled": False})``."""
        updated = {}
        for name, values in sections.items():
            current = getattr(self, name)
            updated[name] = _validated(name, replace(current, **values))
        return replace(self, **updated)


# Environment variable -> (section, field)
ENV_MAP: dict[str, tuple[str, str]] = {
    "KATIB_LANGUAGE": ("app", "language"),
    "KATIB_OUTPUT_LANGUAGE": ("app", "output_language"),
    "KATIB_UI_LANGUAGE": ("app", "ui_language"),
    "KATIB_KEEP_AUDIO": ("app", "keep_audio"),
    "KATIB_MIC_DEVICE": ("app", "mic_device"),
    "KATIB_ASR_MODEL": ("asr", "model"),
    "KATIB_ASR_DEVICE": ("asr", "device"),
    "KATIB_ASR_COMPUTE_TYPE": ("asr", "compute_type"),
    "KATIB_ASR_BEAM_SIZE": ("asr", "beam_size"),
    "KATIB_ASR_SEGMENT_LANGUAGE": ("asr", "segment_language"),
    "KATIB_DARIJA_SCRIPT": ("asr", "darija_script"),
    "KATIB_ASR_REDECODE": ("asr", "redecode"),
    "KATIB_LLM_MODEL": ("llm", "model"),
    "KATIB_LLM_URL": ("llm", "url"),
    "KATIB_LLM_TIMEOUT": ("llm", "timeout"),
    "KATIB_LLM_NUM_CTX": ("llm", "num_ctx"),
    "KATIB_LLM_ENABLED": ("llm", "enabled"),
    "KATIB_LLM_SEED": ("llm", "seed"),
    "KATIB_LLM_EXTRACT_PROMPT": ("llm", "extract_prompt"),
    "KATIB_LLM_MINUTES_PROMPT": ("llm", "minutes_prompt"),
    "KATIB_TTS_VOICE": ("tts", "voice"),
    "KATIB_TTS_VOICE_FR": ("tts", "voice_fr"),
    "KATIB_TTS_SPEED": ("tts", "speed"),
    "KATIB_TTS_ENABLED": ("tts", "enabled"),
    "KATIB_TTS_DEVICE": ("tts", "device"),
    "KATIB_DIARIZE": ("diarize", "enabled"),
    "KATIB_DIARIZE_METHOD": ("diarize", "method"),
    "KATIB_LIVE_MODEL": ("live", "model"),
    "KATIB_KEEP_MODELS": ("resources", "keep_models"),
    "KATIB_WARM_UP": ("resources", "warm_up"),
    "KATIB_HOST": ("server", "host"),
    "KATIB_PORT": ("server", "port"),
}

_SECTION_TYPES = {
    "app": AppConfig,
    "asr": ASRConfig,
    "llm": LLMConfig,
    "tts": TTSConfig,
    "diarize": DiarizeConfig,
    "live": LiveConfig,
    "resources": ResourcesConfig,
    "server": ServerConfig,
}


def _coerce(value: Any, target_type: Any, where: str) -> Any:
    type_name = target_type if isinstance(target_type, str) else getattr(target_type, "__name__", str(target_type))
    try:
        if type_name == "bool":
            if isinstance(value, bool):
                return value
            text = str(value).strip().lower()
            if text in {"1", "true", "yes", "on"}:
                return True
            if text in {"0", "false", "no", "off"}:
                return False
            raise ValueError(value)
        if type_name == "int":
            return int(value)
        if type_name == "float":
            return float(value)
        return str(value)
    except (TypeError, ValueError):
        raise ConfigError(f"{where}: cannot read {value!r} as {type_name}") from None


def _validated(section: str, cfg: Any) -> Any:
    def bad(msg: str) -> ConfigError:
        return ConfigError(f"[{section}] {msg}")

    if section == "app":
        if cfg.language not in SUPPORTED_SPOKEN_LANGUAGES:
            raise bad(f"language must be one of {SUPPORTED_SPOKEN_LANGUAGES}, got {cfg.language!r}")
        if cfg.output_language not in SUPPORTED_OUTPUT_LANGUAGES:
            raise bad(f"output_language must be one of {SUPPORTED_OUTPUT_LANGUAGES}, got {cfg.output_language!r}")
        if cfg.ui_language not in ("en", "fr"):
            raise bad(f"ui_language must be 'en' or 'fr', got {cfg.ui_language!r}")
        if cfg.chunk_seconds < 60:
            raise bad("chunk_seconds must be at least 60")
        if cfg.chunk_chars < 1000:
            raise bad("chunk_chars must be at least 1000")
    elif section == "asr":
        if cfg.device not in ("auto", "cuda", "cpu"):
            raise bad(f"device must be auto, cuda or cpu, got {cfg.device!r}")
        if cfg.compute_type not in ("auto", "int8_float16", "int8", "float16", "float32", "int8_float32"):
            raise bad(f"unsupported compute_type {cfg.compute_type!r}")
        if cfg.darija_script not in ("latin", "arabic"):
            raise bad("darija_script must be 'latin' or 'arabic'")
        if not 1 <= cfg.beam_size <= 10:
            raise bad("beam_size must be between 1 and 10")
    elif section == "llm":
        if not cfg.url.startswith(("http://127.0.0.1", "http://localhost", "http://[::1]")):
            raise bad(
                f"url must point to a local Ollama server (127.0.0.1 or localhost), got {cfg.url!r}. "
                "Katib never sends meeting content off the machine."
            )
        if cfg.timeout < 10:
            raise bad("timeout must be at least 10 seconds")
        if cfg.num_ctx != 0 and cfg.num_ctx < 2048:
            raise bad("num_ctx must be 0 (auto) or at least 2048")
        for key in ("extract_prompt", "minutes_prompt"):
            if not re.fullmatch(r"v\d+", getattr(cfg, key)):
                raise bad(f"{key} must look like v3 or v4, got {getattr(cfg, key)!r}")
    elif section == "tts":
        if not 0.5 <= cfg.speed <= 2.0:
            raise bad("speed must be between 0.5 and 2.0")
        if cfg.device not in ("auto", "cpu"):
            raise bad(f"device must be auto or cpu, got {cfg.device!r}")
    elif section == "diarize":
        if not 0.05 <= cfg.threshold <= 1.5:
            raise bad("threshold must be between 0.05 and 1.5")
        if not 0.05 <= cfg.neural_threshold <= 1.5:
            raise bad("neural_threshold must be between 0.05 and 1.5")
        if cfg.method not in ("auto", "neural", "mfcc"):
            raise bad(f"method must be auto, neural or mfcc, got {cfg.method!r}")
        if not 1 <= cfg.max_speakers <= 20:
            raise bad("max_speakers must be between 1 and 20")
    elif section == "live":
        if not 4 <= cfg.window_s <= 30:
            raise bad("window_s must be between 4 and 30")
    elif section == "resources":
        if cfg.keep_models not in ("auto", "always", "never"):
            raise bad(f"keep_models must be auto, always or never, got {cfg.keep_models!r}")
        if cfg.asr_vram_mb < 0 or cfg.llm_vram_mb < 0 or cfg.margin_mb < 0:
            raise bad("VRAM sizes must be positive")
    return cfg


def load_settings(config_file: str | Path | None = None, environ: dict[str, str] | None = None) -> Settings:
    """Load settings. ``environ`` defaults to ``os.environ`` (injectable for tests)."""
    env = dict(os.environ if environ is None else environ)
    root = Path(env["KATIB_HOME"]).expanduser().resolve() if env.get("KATIB_HOME") else _default_root()
    data_dir = Path(env.get("KATIB_DATA_DIR") or (root / "data")).expanduser().resolve()

    values: dict[str, dict[str, Any]] = {name: {} for name in _SECTION_TYPES}

    path = Path(config_file) if config_file else Path(env.get("KATIB_CONFIG") or (root / "config.toml"))
    used_file: Path | None = None
    if path.exists():
        try:
            raw = tomllib.loads(path.read_text(encoding="utf-8-sig"))  # Notepad may add a BOM
        except tomllib.TOMLDecodeError as exc:
            hint = ""
            if "\\" in path.read_text(encoding="utf-8-sig", errors="replace"):
                hint = " — Windows paths: use single quotes ('C:\\Katib\\data') or forward slashes (\"C:/Katib/data\")"
            raise ConfigError(f"{path}: invalid TOML ({exc}){hint}") from exc
        used_file = path
        for section, table in raw.items():
            if section == "paths" and isinstance(table, dict):
                if "data_dir" in table and not env.get("KATIB_DATA_DIR"):
                    p = Path(str(table["data_dir"])).expanduser()
                    data_dir = (p if p.is_absolute() else root / p).resolve()
                continue
            if section not in _SECTION_TYPES or not isinstance(table, dict):
                raise ConfigError(f"{path}: unknown section [{section}]")
            known = {f.name: f for f in fields(_SECTION_TYPES[section])}
            for key, value in table.items():
                if key not in known:
                    raise ConfigError(f"{path}: unknown key {key!r} in [{section}]")
                values[section][key] = _coerce(value, known[key].type, f"{path} [{section}].{key}")
    elif config_file:
        raise ConfigError(f"config file not found: {path}")

    for var, (section, key) in ENV_MAP.items():
        if var in env and env[var] != "":
            ftype = {f.name: f.type for f in fields(_SECTION_TYPES[section])}[key]
            values[section][key] = _coerce(env[var], ftype, var)

    sections = {name: _validated(name, cls(**values[name])) for name, cls in _SECTION_TYPES.items()}
    return Settings(paths=Paths(root=root, data_dir=data_dir), config_file=used_file, **sections)


_settings: Settings | None = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = load_settings()
    return _settings


def set_settings(settings: Settings | None) -> None:
    """Replace the process-wide settings (used by tests and the CLI)."""
    global _settings
    _settings = settings
