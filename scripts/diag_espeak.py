r"""Diagnostic espeak-ng pour Katib sous Windows. Usage : .venv\Scripts\python scripts\diag_espeak.py"""
import os, subprocess, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from katib import tts
import espeakng_loader

data = Path(espeakng_loader.get_data_path())
print("data_path      :", data, "| phontab:", (data / "phontab").exists())
print("short path     :", tts._short_path(data))
print("TEMP           :", tempfile.gettempdir())
print("ProgramData    :", os.environ.get("ProgramData"), "| PUBLIC:", os.environ.get("PUBLIC"))
try:
    safe = tts.c_safe_data_dir(data)
    print("chemin choisi  :", safe, "| ascii:", str(safe).isascii(), "| phontab:", (safe / "phontab").exists())
except Exception as exc:
    print("c_safe_data_dir a échoué :", repr(exc))
code = "import sys; from katib import tts; print('OK', tts._probe_in_process('fr-fr'))"
p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, encoding="utf-8", errors="replace")
print("--- test espeak (processus séparé) : code", p.returncode)
print(p.stdout.strip())
print(p.stderr.strip()[-2000:])
