import pytest

from katib.config import ConfigError, load_settings


def env(tmp_path, **extra):
    base = {"KATIB_DATA_DIR": str(tmp_path / "d"), "KATIB_CONFIG": str(tmp_path / "none.toml")}
    base.update(extra)
    return base


def test_defaults_follow_the_imposed_stack(tmp_path):
    s = load_settings(environ=env(tmp_path))
    assert s.asr.model == "large-v3-turbo"
    assert s.llm.model == "qwen2.5:7b-instruct"
    assert s.llm.temperature == 0 and s.llm.seed == 42
    assert s.llm.url.startswith("http://127.0.0.1")
    assert s.paths.db_path.name == "katib.db"
    assert s.server.host == "127.0.0.1"


def test_env_overrides_and_types(tmp_path):
    s = load_settings(environ=env(tmp_path, KATIB_LLM_ENABLED="0", KATIB_OUTPUT_LANGUAGE="en", KATIB_ASR_DEVICE="cpu"))
    assert s.llm.enabled is False
    assert s.app.output_language == "en"
    assert s.asr.device == "cpu"


def test_toml_file_is_read(tmp_path):
    cfg = tmp_path / "config.toml"
    cfg.write_text('[app]\noutput_language = "en"\n[asr]\nbeam_size = 3\n', encoding="utf-8")
    s = load_settings(environ={"KATIB_DATA_DIR": str(tmp_path / "d"), "KATIB_CONFIG": str(cfg)})
    assert s.app.output_language == "en"
    assert s.asr.beam_size == 3


def test_unknown_section_is_an_error(tmp_path):
    cfg = tmp_path / "config.toml"
    cfg.write_text("[nope]\nx = 1\n", encoding="utf-8")
    with pytest.raises(ConfigError):
        load_settings(environ={"KATIB_DATA_DIR": str(tmp_path / "d"), "KATIB_CONFIG": str(cfg)})


def test_remote_llm_url_is_refused(tmp_path):
    with pytest.raises(ConfigError):
        load_settings(environ=env(tmp_path, KATIB_LLM_URL="https://api.example.com"))


def test_invalid_output_language_is_refused(tmp_path):
    with pytest.raises(ConfigError):
        load_settings(environ=env(tmp_path, KATIB_OUTPUT_LANGUAGE="de"))


def test_example_config_is_valid(tmp_path):
    from pathlib import Path

    example = Path(__file__).resolve().parents[1] / "config.example.toml"
    s = load_settings(environ={"KATIB_DATA_DIR": str(tmp_path / "d"), "KATIB_CONFIG": str(example)})
    assert s.app.output_language == "fr" and s.llm.temperature == 0
