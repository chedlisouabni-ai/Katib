"""Windows support, simulated on any OS: CUDA DLLs from pip packages, GPU compute type,
commands shown to the user, console encoding, file replacement, PDF fonts, and the
PowerShell / .cmd files themselves (encoding and line endings that Windows needs)."""

from __future__ import annotations

import io
import os
import shutil
import sys
import types
from pathlib import Path

import pytest

from katib import i18n
from katib import asr, export, util

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def windows(monkeypatch):
    """Pretend to be on Windows for the modules that branch on it."""
    for mod in (util, asr, export):
        monkeypatch.setattr(mod, "IS_WINDOWS", True)
    from katib import audio, cli, web

    for mod in (audio, cli, web):
        if hasattr(mod, "IS_WINDOWS"):
            monkeypatch.setattr(mod, "IS_WINDOWS", True)
    return True


# --- CUDA libraries shipped by pip (nvidia-cublas-cu12, nvidia-cudnn-cu12) -------------


def _fake_nvidia(root: Path) -> None:
    for rel in (
        "nvidia/cublas/bin/cublas64_12.dll",
        "nvidia/cublas/bin/cublasLt64_12.dll",
        "nvidia/cublas/bin/nvblas64_12.dll",
        "nvidia/cudnn/bin/cudnn64_9.dll",
        "nvidia/cudnn/bin/cudnn_ops64_9.dll",
        "nvidia/cudnn/bin/cudnn_cnn64_9.dll",
    ):
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"MZ")


def test_windows_cuda_dlls_are_found_in_pip_packages(tmp_path, monkeypatch, windows):
    _fake_nvidia(tmp_path)
    added: list[str] = []
    loaded: list[str] = []
    monkeypatch.setattr(os, "add_dll_directory", lambda d: added.append(d) or object(), raising=False)
    monkeypatch.setattr(asr.ctypes, "WinDLL", lambda p: loaded.append(Path(p).name), raising=False)
    monkeypatch.setattr(asr, "_CUDA_PRELOADED", False)
    monkeypatch.setattr(asr, "_DLL_DIR_HANDLES", [])
    monkeypatch.setenv("PATH", "C:\\Windows\\System32")

    files = asr.preload_cuda_libraries([tmp_path])

    cublas_bin, cudnn_bin = str(tmp_path / "nvidia/cublas/bin"), str(tmp_path / "nvidia/cudnn/bin")
    assert added == [cublas_bin, cudnn_bin]
    # The bin folders come first on PATH, so cuDNN finds cudnn_ops64_9.dll & co. by name.
    assert os.environ["PATH"].split(os.pathsep)[:2] == [cublas_bin, cudnn_bin]
    assert os.environ["PATH"].endswith("C:\\Windows\\System32")
    # Only the entry points are loaded, cuBLASLt before cuBLAS; sub-libraries load on demand.
    assert loaded == ["cublasLt64_12.dll", "cublas64_12.dll", "cudnn64_9.dll"]
    assert len(files) == 3
    # Second call does nothing (already done for this process).
    assert asr.preload_cuda_libraries([tmp_path]) == []


def test_windows_without_gpu_packages_changes_nothing(tmp_path, monkeypatch, windows):
    monkeypatch.setattr(asr, "_CUDA_PRELOADED", False)
    monkeypatch.setenv("PATH", "C:\\Windows")
    assert asr.preload_cuda_libraries([tmp_path]) == []
    assert os.environ["PATH"] == "C:\\Windows"


def test_linux_preload_untouched(tmp_path, monkeypatch):
    monkeypatch.setattr(asr, "IS_WINDOWS", False)
    monkeypatch.setattr(asr, "_CUDA_PRELOADED", False)
    monkeypatch.setattr(sys, "platform", "linux")
    lib = tmp_path / "nvidia/cublas/lib/libcublas.so.12"
    lib.parent.mkdir(parents=True)
    lib.write_bytes(b"\x7fELF")
    calls: list[tuple[str, int]] = []
    monkeypatch.setattr(asr.ctypes, "CDLL", lambda p, mode=0: calls.append((Path(p).name, mode)))
    assert asr.preload_cuda_libraries([tmp_path]) == [str(lib)]
    assert calls == [("libcublas.so.12", asr.ctypes.RTLD_GLOBAL)]


# --- GPU compute type (int8 refused on some recent cards) --------------------------------


def _fake_ct2(monkeypatch, supported: set[str], devices: int = 1) -> None:
    mod = types.SimpleNamespace(get_supported_compute_types=lambda device: supported, get_cuda_device_count=lambda: devices)
    monkeypatch.setitem(sys.modules, "ctranslate2", mod)


def test_gpu_compute_type_prefers_int8_float16(monkeypatch):
    _fake_ct2(monkeypatch, {"int8_float16", "float16", "float32", "int8"})
    assert asr.gpu_compute_type("auto") == "int8_float16"


def test_gpu_compute_type_float16_when_int8_is_disabled(monkeypatch):
    _fake_ct2(monkeypatch, {"float16", "float32", "bfloat16"})
    assert asr.gpu_compute_type("auto") == "float16"


def test_gpu_compute_type_keeps_explicit_choice(monkeypatch):
    _fake_ct2(monkeypatch, {"float16"})
    assert asr.gpu_compute_type("int8_float16") == "int8_float16"


class _FakeWhisperModel:
    """Fails on the GPU for the compute types listed in ``refuse``."""

    refuse: set[tuple[str, str]] = set()
    created: list[tuple[str, str]] = []

    def __init__(self, source, device, compute_type, **_):
        _FakeWhisperModel.created.append((device, compute_type))
        if (device, compute_type) in self.refuse or (device, "*") in self.refuse:
            raise RuntimeError(f"{compute_type} not supported on this {device} device")
        self.model = types.SimpleNamespace(is_multilingual=True)

    def transcribe(self, *a, **k):
        return iter([]), None


def _local_model(settings, monkeypatch, refuse):
    (settings.paths.whisper_dir / settings.asr.model).mkdir(parents=True, exist_ok=True)
    (settings.paths.whisper_dir / settings.asr.model / "model.bin").write_bytes(b"0")
    _FakeWhisperModel.refuse = refuse
    _FakeWhisperModel.created = []
    monkeypatch.setitem(sys.modules, "faster_whisper", types.SimpleNamespace(WhisperModel=_FakeWhisperModel))
    monkeypatch.setattr(asr, "preload_cuda_libraries", lambda roots=None: [])


def test_gpu_retries_float16_before_cpu(settings, monkeypatch):
    _fake_ct2(monkeypatch, {"int8_float16", "float16"})
    _local_model(settings, monkeypatch, refuse={("cuda", "int8_float16")})
    lm = asr._load_model(settings, settings.asr.model)
    assert (lm.device, lm.compute_type) == ("cuda", "float16")
    assert lm.warning is None
    assert _FakeWhisperModel.created == [("cuda", "int8_float16"), ("cuda", "float16")]


def test_gpu_failure_falls_back_to_cpu_with_warning(settings, monkeypatch):
    _fake_ct2(monkeypatch, {"int8_float16", "float16"})
    _local_model(settings, monkeypatch, refuse={("cuda", "*")})
    lm = asr._load_model(settings, settings.asr.model)
    assert (lm.device, lm.compute_type) == ("cpu", "int8")
    assert lm.warning and "CPU" in i18n.render(lm.warning)


# --- Commands shown to the user ----------------------------------------------------------


def test_commands_shown_on_windows(windows):
    assert util.script_cmd("start_ollama") == "powershell -ExecutionPolicy Bypass -File scripts\\start_ollama.ps1"
    assert util.venv_cmd("python scripts/download_whisper.py --model tiny") == ".venv\\Scripts\\python scripts\\download_whisper.py --model tiny"
    assert util.venv_cmd("katib doctor") == ".venv\\Scripts\\katib doctor"


def test_commands_shown_on_linux(monkeypatch):
    monkeypatch.setattr(util, "IS_WINDOWS", False)
    assert util.script_cmd("bootstrap") == "bash scripts/bootstrap.sh"
    assert util.venv_cmd("python scripts/download_whisper.py") == ".venv/bin/python scripts/download_whisper.py"


def test_missing_model_message_uses_windows_paths(settings, monkeypatch, windows):
    monkeypatch.setattr(asr, "venv_cmd", util.venv_cmd)
    s = settings.with_overrides(asr={"device": "cpu", "model": "tiny"})
    asr.MODELS.release()
    with pytest.raises(asr.ASRError) as err:
        asr.MODELS.get(s)
    assert ".venv\\Scripts\\python scripts\\download_whisper.py --model tiny" in str(err.value)


def test_doctor_hints_on_windows(settings, monkeypatch, capsys, windows):
    from katib import cli

    monkeypatch.setattr(asr, "preload_cuda_libraries", lambda roots=None: [])
    monkeypatch.setattr(asr, "cuda_device_count", lambda: 0)
    cli.main(["doctor"])
    out = capsys.readouterr().out
    assert "bash scripts" not in out
    assert "powershell -ExecutionPolicy Bypass -File scripts\\start_ollama.ps1" in out


# --- Console encoding, file replacement ---------------------------------------------------


def test_console_never_crashes_on_arabic(monkeypatch, windows):
    raw = io.BytesIO()
    stream = io.TextIOWrapper(raw, encoding="cp1252")
    monkeypatch.setattr(sys, "stdout", stream)
    util.utf8_console()
    print("✓ Réunion — اجتماع")
    stream.flush()
    assert raw.getvalue().decode("utf-8").startswith("✓ Réunion — اجتماع")


def test_console_replaces_on_linux_legacy_locale(monkeypatch):
    monkeypatch.setattr(util, "IS_WINDOWS", False)
    raw = io.BytesIO()
    stream = io.TextIOWrapper(raw, encoding="ascii")
    monkeypatch.setattr(sys, "stdout", stream)
    util.utf8_console()
    print("✓ Réunion")
    stream.flush()
    assert raw.getvalue().splitlines() == [b"? R?union"]


def test_replace_file_retries_when_windows_holds_the_file(tmp_path, monkeypatch):
    src, dst = tmp_path / "a.tmp", tmp_path / "a.json"
    src.write_text("new", encoding="utf-8")
    dst.write_text("old", encoding="utf-8")
    real = os.replace
    fails = {"n": 2}

    def flaky(a, b):
        if fails["n"]:
            fails["n"] -= 1
            raise PermissionError(13, "The process cannot access the file")
        return real(a, b)

    monkeypatch.setattr(util.os, "replace", flaky)
    monkeypatch.setattr(util.time, "sleep", lambda s: None)
    util.replace_file(src, dst)
    assert dst.read_text(encoding="utf-8") == "new" and not src.exists()


def test_replace_file_gives_up(tmp_path, monkeypatch):
    def locked(a, b):
        raise PermissionError(13, "locked")

    monkeypatch.setattr(util.os, "replace", locked)
    monkeypatch.setattr(util.time, "sleep", lambda s: None)
    with pytest.raises(PermissionError):
        util.replace_file(tmp_path / "a", tmp_path / "b", attempts=3)


# --- PDF fonts on Windows --------------------------------------------------------------------


def test_pdf_uses_windows_fonts(tmp_path, monkeypatch, windows):
    fonts = tmp_path / "Windows" / "Fonts"
    fonts.mkdir(parents=True)
    linux_font = next((Path(r) for r, _ in export._FONT_CANDIDATES if Path(r).exists()), None)
    if linux_font is None:
        pytest.skip("no TrueType font on this machine to stand in for arial.ttf")
    shutil.copy(linux_font, fonts / "arial.ttf")
    monkeypatch.setenv("WINDIR", str(tmp_path / "Windows"))
    regular, bold = export._pdf_font()
    assert regular == str(fonts / "arial.ttf")
    assert bold == regular  # arialbd.ttf missing: regular is used for bold
    minutes = {
        "title": "Réunion du club — اجتماع",
        "output_language": "fr",
        "summary": "Résumé « vérifié ».",
        "decisions": [],
        "actions": [],
        "open_questions": [],
    }
    out = export.export_pdf(minutes, tmp_path / "cr.pdf")
    assert out.read_bytes()[:4] == b"%PDF"


# --- PowerShell and .cmd files -----------------------------------------------------------------

PS1 = sorted((ROOT / "scripts").glob("*.ps1")) + sorted(ROOT.glob("*.ps1"))
CMD = sorted(ROOT.glob("*.cmd"))


def test_windows_scripts_exist():
    names = {p.name for p in PS1 + CMD}
    for expected in ("bootstrap.ps1", "start_ollama.ps1", "build_web.ps1", "start_katib.ps1", "_windows.ps1", "tasks.ps1", "windows-install.cmd", "windows-start.cmd"):
        assert expected in names


@pytest.mark.parametrize("path", PS1, ids=lambda p: p.name)
def test_ps1_is_utf8_bom_crlf(path):
    data = path.read_bytes()
    # Windows PowerShell 5.1 reads a file without BOM as ANSI: accents would be garbled.
    assert data.startswith(b"\xef\xbb\xbf"), "UTF-8 BOM required"
    data.decode("utf-8")
    assert b"\n" not in data.replace(b"\r\n", b""), "CRLF line endings required"


@pytest.mark.parametrize("path", PS1, ids=lambda p: p.name)
def test_ps1_avoids_powershell7_only_syntax(path):
    """Windows 10/11 ship Windows PowerShell 5.1: no ``??``, ``?.``, ``&&``, ``||`` or ternary."""
    for n, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        code = line.split("#", 1)[0]
        code_no_strings = _strip_strings(code)
        for token in ("??", "?.", "&&", "||", "-Parallel", "Clean {"):
            assert token not in code_no_strings, f"{path.name}:{n}: {token!r} is PowerShell 7 only"
        assert " ? " not in code_no_strings, f"{path.name}:{n}: ternary is PowerShell 7 only"


@pytest.mark.parametrize("path", PS1, ids=lambda p: p.name)
def test_ps1_braces_balanced(path):
    text = _strip_strings(_strip_comments(path.read_text(encoding="utf-8-sig")))
    for o, c in ("{}", "()", "[]"):
        assert text.count(o) == text.count(c), f"{path.name}: unbalanced {o}{c}"


@pytest.mark.parametrize("path", CMD, ids=lambda p: p.name)
def test_cmd_is_ascii_crlf(path):
    data = path.read_bytes()
    data.decode("ascii")  # cmd.exe uses the OEM code page: keep .cmd files plain ASCII
    assert b"\n" not in data.replace(b"\r\n", b""), "CRLF line endings required"


def _strip_comments(text: str) -> str:
    import re

    text = re.sub(r"<#.*?#>", "", text, flags=re.S)
    return "\n".join(_strip_strings_keep(line).split("#", 1)[0] if "#" in line else line for line in text.splitlines())


def _strip_strings_keep(line: str) -> str:
    """Line with string contents blanked (so a # inside a string is not a comment)."""
    return _strip_strings(line)


def _strip_strings(text: str) -> str:
    import re

    text = re.sub(r"@'.*?'@", "''", text, flags=re.S)
    text = re.sub(r'@".*?"@', '""', text, flags=re.S)
    text = re.sub(r"'[^'\n]*'", "''", text)
    text = re.sub(r'"(?:`.|[^"`\n])*"', '""', text)
    return text


# --- config.toml written on Windows ------------------------------------------------------------


def test_config_with_bom_and_windows_path(tmp_path):
    from katib.config import load_settings

    cfg = tmp_path / "config.toml"
    cfg.write_bytes("\ufeff[paths]\ndata_dir = 'D:/Katib/data'\n[app]\noutput_language = \"fr\"\n".encode("utf-8"))
    s = load_settings(environ={"KATIB_CONFIG": str(cfg), "KATIB_HOME": str(tmp_path)})
    assert s.paths.data_dir.as_posix().endswith("Katib/data")


def test_config_backslash_error_explains_windows_paths(tmp_path):
    from katib.config import ConfigError, load_settings

    cfg = tmp_path / "config.toml"
    cfg.write_text('[paths]\ndata_dir = "C:\\Users\\afif\\katib"\n', encoding="utf-8")
    with pytest.raises(ConfigError) as err:
        load_settings(environ={"KATIB_CONFIG": str(cfg), "KATIB_HOME": str(tmp_path)})
    assert "single quotes" in str(err.value)


# --- Kokoro / espeak-ng under a Windows user folder with an accent (C:\Users\USERµ) ----------


@pytest.fixture
def ascii_tmp(tmp_path, monkeypatch):
    """These tests describe the way out to a folder without accents. When the user name itself
    has one (C:\\Users\\USERµ), so does the temporary folder: use the public one instead."""
    base = os.environ.get("PUBLIC") if os.name == "nt" else "/tmp"
    monkeypatch.setenv("PUBLIC", str(tmp_path / "Public"))  # nothing is written in the real one
    if str(tmp_path).isascii():
        yield tmp_path
        return
    import tempfile

    with tempfile.TemporaryDirectory(dir=base, prefix="katib-test-") as folder:
        yield Path(folder)


def test_espeak_data_copied_to_ascii_folder(ascii_tmp, monkeypatch):
    from katib import tts

    monkeypatch.setattr(tts, "IS_WINDOWS", True)
    monkeypatch.setattr(tts, "_short_path", lambda p: None)  # 8.3 names disabled
    src = ascii_tmp / "USERµ" / "espeak-ng-data"
    (src / "fr_dict").parent.mkdir(parents=True)
    (src / "phontab").write_bytes(b"x")
    (src / "fr_dict").write_bytes(b"y")
    monkeypatch.setenv("ProgramData", str(ascii_tmp / "ProgramData"))
    out = tts.c_safe_data_dir(src)
    assert out == ascii_tmp / "ProgramData" / "Katib" / "espeak-ng-data"
    assert str(out).isascii() and (out / "phontab").exists() and (out / "fr_dict").exists()
    assert tts.c_safe_data_dir(src) == out  # copied once, reused


def test_espeak_data_uses_short_name_when_available(ascii_tmp, monkeypatch):
    from katib import tts

    monkeypatch.setattr(tts, "IS_WINDOWS", True)
    ascii_dir = ascii_tmp / "USER~1"
    ascii_dir.mkdir()
    (ascii_dir / "phontab").write_bytes(b"x")
    monkeypatch.setattr(tts, "_short_path", lambda p: str(ascii_dir))
    assert tts.c_safe_data_dir(ascii_tmp / "USERµ") == ascii_dir


def test_espeak_short_name_rejected_when_it_resolves_to_the_accented_name(ascii_tmp, monkeypatch):
    """Seen on Windows: phonemizer calls Path.resolve(), which turns USER~1 back into USERµ."""
    from katib import tts

    monkeypatch.setattr(tts, "IS_WINDOWS", True)
    real = ascii_tmp / "USERµ" / "espeak-ng-data"
    real.mkdir(parents=True)
    (real / "phontab").write_bytes(b"x")
    alias = ascii_tmp / "USER~1"
    try:
        alias.symlink_to(ascii_tmp / "USERµ")
    except OSError:
        pytest.skip("Windows allows links only to administrators or in developer mode")
    monkeypatch.setattr(tts, "_short_path", lambda p: str(alias / "espeak-ng-data"))
    monkeypatch.setenv("ProgramData", str(ascii_tmp / "ProgramData"))
    out = tts.c_safe_data_dir(real)
    assert out == ascii_tmp / "ProgramData" / "Katib" / "espeak-ng-data"
    assert str(out.resolve()).isascii()


def test_espeak_never_gets_an_unreadable_folder(tmp_path, monkeypatch):
    """espeak-ng exits the process on a missing phontab: Katib must refuse first."""
    from katib import tts

    fake_loader = types.SimpleNamespace(get_data_path=lambda: str(tmp_path / "missing"), get_library_path=lambda: "espeak-ng.dll")
    monkeypatch.setitem(sys.modules, "espeakng_loader", fake_loader)
    monkeypatch.setattr(tts, "IS_WINDOWS", False)
    with pytest.raises(tts.TTSUnavailable):
        tts._espeak_config()


def test_linux_espeak_path_unchanged(tmp_path, monkeypatch):
    from katib import tts

    monkeypatch.setattr(tts, "IS_WINDOWS", False)
    assert tts.c_safe_data_dir(tmp_path / "USERµ") == tmp_path / "USERµ"


def test_espeak_probe_runs_in_a_child_process(monkeypatch):
    """A crash of espeak-ng (exit in C) must only kill the probe, never the server."""
    from katib import tts

    monkeypatch.setattr(tts, "_PROBE", {})

    class Proc:
        returncode = 1
        stdout = b""
        stderr = b"Error processing file 'D:/a/espeakng-loader/.../phontab': No such file or directory.\n"

    calls = []
    monkeypatch.setattr(tts.subprocess, "run", lambda cmd, **k: calls.append(cmd) or Proc())
    ok, detail = tts.probe_espeak()
    assert not ok and "phontab" in detail
    assert calls[0][0] == sys.executable
    assert tts.probe_espeak() == (ok, detail) and len(calls) == 1  # once per process


def test_espeak_probe_real_child():
    from katib import tts

    tts._PROBE.clear()
    ok, detail = tts.probe_espeak()
    if not ok and "No module named" in detail:
        pytest.skip(detail)
    assert ok, detail


# --- Lot 5: English messages by default, Whisper profiles, shortcut, microphone -------------


def test_bootstrap_whisper_profiles_match_the_catalog():
    import re

    from katib.whisper_models import CATALOG

    text = (ROOT / "scripts" / "bootstrap.ps1").read_text(encoding="utf-8-sig")
    found = dict(re.findall(r'"(\w+)"\s*=\s*@\{\s*Model\s*=\s*"([\w.-]+)"', text))
    assert found == {m.profile: m.name for m in CATALOG}


def test_bootstrap_installs_the_microphone_and_makes_a_shortcut():
    text = (ROOT / "scripts" / "bootstrap.ps1").read_text(encoding="utf-8-sig")
    assert '"$extras,mic"' in text and "New-KatibShortcut" in text and "-NoShortcut" in text.replace("$NoShortcut", "-NoShortcut")
    helpers = (ROOT / "scripts" / "_windows.ps1").read_text(encoding="utf-8-sig")
    assert 'GetFolderPath("Desktop")' in helpers and "WScript.Shell" in helpers
    assert "windows-start.cmd" in helpers
    assert (ROOT / "scripts" / "katib.ico").read_bytes()[:4] == b"\x00\x00\x01\x00"  # ICO header


def test_bootstrap_never_rewrites_an_existing_config():
    text = (ROOT / "scripts" / "bootstrap.ps1").read_text(encoding="utf-8-sig")
    write_at = text.index("WriteAllLines($configPath")
    guard = text.rindex("if (Test-Path -LiteralPath $configPath)", 0, write_at)
    assert "} else {" in text[guard:write_at]


@pytest.mark.parametrize("path", PS1, ids=lambda p: p.name)
def test_ps1_messages_are_bilingual(path):
    """Every message shown to the user goes through T "English" "Français" (English by default)."""
    import re

    for n, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        code = line.strip()
        if code.startswith("#"):
            continue
        m = re.match(r'(Write-Host|Write-Warn|Write-Step|throw)\s+"(.+)"', code)
        if m and re.search(r"[A-Za-z]{3,}\s+[A-Za-z]{3,}", m.group(2)):
            pytest.fail(f"{path.name}:{n}: untranslated message {m.group(2)!r}")


def test_ps1_language_helper_defaults_to_english():
    helpers = (ROOT / "scripts" / "_windows.ps1").read_text(encoding="utf-8-sig")
    assert 'return "en"' in helpers and "KATIB_UI_LANGUAGE" in helpers and "function T" in helpers


def test_damaged_espeak_copy_is_replaced(ascii_tmp, monkeypatch):
    from katib import tts

    monkeypatch.setattr(tts, "IS_WINDOWS", True)
    monkeypatch.setattr(tts, "_short_path", lambda p: None)
    src = ascii_tmp / "USERµ" / "espeak-ng-data"
    src.mkdir(parents=True)
    (src / "phontab").write_bytes(b"complete")
    monkeypatch.setenv("ProgramData", str(ascii_tmp / "ProgramData"))
    bad = ascii_tmp / "ProgramData" / "Katib" / "espeak-ng-data"
    bad.mkdir(parents=True)
    (bad / "phontab").write_bytes(b"x")
    assert (tts.c_safe_data_dir(src) / "phontab").read_bytes() == b"complete"
