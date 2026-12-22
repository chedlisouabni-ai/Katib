r"""Drive the real Katib server on THIS machine like a user would, and measure it.

    .venv\Scripts\python scripts\real_test.py migrate            # opens a COPY of your library
    .venv\Scripts\python scripts\real_test.py meetings FILE...   # real Whisper, voices, Qwen, Kokoro
    .venv\Scripts\python scripts\real_test.py questions
    .venv\Scripts\python scripts\real_test.py failures FILE      # stop, kill, restart, Ollama down
    .venv\Scripts\python scripts\real_test.py long FILE

Everything happens in bench/qa-data (and bench/qa-library for "migrate"): your meetings and
your database are only read, and nothing is deleted. The models are used through a link to
data/models. Results go to bench/results/real-<step>.json.
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BENCH = ROOT / "bench"
PORT = int(os.environ.get("QA_PORT", "7911"))
URL = f"http://127.0.0.1:{PORT}"
WINDOWS = platform.system() == "Windows"
for stream in (sys.stdout, sys.stderr):
    stream.reconfigure(encoding="utf-8", errors="replace")

out: dict = {"checks": [], "measures": {}}


def check(name: str, ok: object, info: object = "") -> bool:
    print(("PASS  " if ok else "FAIL  ") + name + ("" if ok else f"  -> {info}"), flush=True)
    out["checks"].append({"name": name, "ok": bool(ok), "info": "" if ok else str(info)[:500]})
    return bool(ok)


def call(method: str, path: str, body: object = None, data: bytes | None = None, ctype: str = "application/json", timeout: float = 300):
    if body is not None:
        data = json.dumps(body).encode()
    req = urllib.request.Request(URL + path, data=data, method=method, headers={"Content-Type": ctype, "X-Katib-Lang": "fr"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return r.status, json.loads(raw) if "json" in (r.headers.get("content-type") or "") else raw
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            return exc.code, json.loads(raw)
        except ValueError:
            return exc.code, raw


def upload(path: Path, **fields: str):
    b = uuid.uuid4().hex
    parts = [f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in fields.items()]
    parts.append(f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{path.name}"\r\nContent-Type: application/octet-stream\r\n\r\n'.encode() + path.read_bytes() + b"\r\n")
    return call("POST", "/api/meetings", data=b"".join(parts) + f"--{b}--\r\n".encode(), ctype=f"multipart/form-data; boundary={b}")


def link_models(data: Path) -> None:
    data.mkdir(parents=True, exist_ok=True)
    link = data / "models"
    if link.exists():
        return
    if WINDOWS:
        subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(ROOT / "data" / "models")], check=True, capture_output=True)
    else:
        link.symlink_to(ROOT / "data" / "models")


class Server:
    def __init__(self, data: Path, **env: str) -> None:
        self.data, self.env = data, env

    def __enter__(self) -> "Server":
        try:
            urllib.request.urlopen(URL + "/api/health", timeout=1)
            raise SystemExit(f"port {PORT} is already used: set QA_PORT")
        except OSError:
            pass
        env = {**os.environ, "KATIB_DATA_DIR": str(self.data), "PYTHONUTF8": "1", **self.env}
        self.log = open(BENCH / f"real-server-{PORT}.log", "ab")
        t = time.perf_counter()
        self.p = subprocess.Popen([sys.executable, "-m", "katib.cli", "ui", "--port", str(PORT)], cwd=ROOT, env=env, stdout=self.log, stderr=self.log)
        while time.perf_counter() - t < 120:
            try:
                if call("GET", "/api/health", timeout=5)[0] == 200:
                    break
            except OSError:
                time.sleep(0.1)
        else:
            raise SystemExit("the server did not start: see bench/real-server log")
        self.start_s = round(time.perf_counter() - t, 2)
        return self

    def kill(self) -> None:
        self.p.kill()
        self.p.wait(30)

    def __exit__(self, *_a: object) -> None:
        if self.p.poll() is None:
            self.kill()
        self.log.close()

    def ram_mb(self) -> float:
        """Memory of the server (a venv python on Windows is a launcher: add its child)."""
        if WINDOWS:
            ps = f"$p={self.p.pid}; (Get-CimInstance Win32_Process | ? {{$_.ProcessId -eq $p -or $_.ParentProcessId -eq $p}} | Measure-Object WorkingSetSize -Sum).Sum"
            v = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True).stdout.strip()
            return round(float(v) / 1e6) if v else 0
        for line in Path(f"/proc/{self.p.pid}/status").read_text().splitlines():
            if line.startswith("VmRSS"):
                return round(int(line.split()[1]) / 1e3)
        return 0


class Vram:
    """Highest GPU memory in use on the whole card, sampled every half second."""

    def __enter__(self) -> "Vram":
        self.peak, self.first, self.on = 0, None, True
        self.t = threading.Thread(target=self._run, daemon=True)
        self.t.start()
        return self

    def _run(self) -> None:
        while self.on:
            v = vram()
            if v is None:
                return
            self.first = v if self.first is None else self.first
            self.peak = max(self.peak, v)
            time.sleep(0.5)

    def __exit__(self, *_a: object) -> None:
        self.on = False
        self.t.join(5)


def vram() -> int | None:
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=10)
        return int(r.stdout.split()[0])
    except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
        return None


def follow(job: str, until=None, timeout: float = 900) -> dict:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        j = call("GET", f"/api/jobs/{job}")[1]
        if j["status"] not in ("queued", "running") or (until and until(j)):
            return j
        time.sleep(0.3)
    raise SystemExit(f"job {job} still running after {timeout} s: {j}")


def job_of(created: dict) -> str:
    return (created.get("job") or {}).get("id") or created["job_id"]


def meeting_of(created: dict) -> str:
    return created.get("meeting_id") or (created.get("meeting") or {}).get("id") or created["id"]


def summary(mid: str) -> dict:
    d = call("GET", f"/api/meetings/{mid}")[1]
    m, tr = d.get("minutes") or {}, d.get("transcript") or {}
    return {
        "id": mid,
        "transcript": [[s["t_start"], s.get("speaker"), s.get("lang"), s["text"]] for s in tr.get("segments") or []],
        "voices": sorted({s.get("speaker") or "-" for s in tr.get("segments") or []}),
        "words_timed": sum(len(s.get("words") or []) for s in tr.get("segments") or []),
        "method": m.get("method"),
        "summary": m.get("summary"),
        **{k: [{f: i.get(f) for f in ("id", "text", "owner", "due", "confidence")} | {"quote": i["evidence"]["quote"]} for i in m.get(k) or []] for k in ("decisions", "action_items", "open_questions", "key_points")},
        "warnings": m.get("warnings"),
        "brief": d.get("brief_text"),
        "brief_audio": d.get("has_brief_audio"),
        "timings": (d.get("meta") or {}).get("timings") or d.get("timings"),
    }


# ---------------------------------------------------------------------- steps
def migrate() -> None:
    data = BENCH / "qa-library"
    if not data.exists():
        data.mkdir(parents=True)
        shutil.copytree(ROOT / "data" / "meetings", data / "meetings")
        shutil.copy2(ROOT / "data" / "katib.db", data / "katib.db")
    link_models(data)
    folders = len([p for p in (ROOT / "data" / "meetings").iterdir() if p.is_dir()])
    with Server(data) as s:
        out["measures"]["start_s"] = s.start_s
        found = call("GET", "/api/meetings")[1]["meetings"]
        check(f"copy of the real library opens: {folders} meetings", len(found) == folders, len(found))
        t = time.perf_counter()
        codes = [call("GET", f"/api/meetings/{m['id']}")[0] for m in found]
        out["measures"]["open_one_ms"] = round((time.perf_counter() - t) * 1000 / max(1, len(codes)))
        check("every meeting opens", all(c == 200 for c in codes), codes)
        bad = [m["id"] for m in found if m.get("status") == "ready" for f in ("pdf", "docx", "md") if call("GET", f"/api/meetings/{m['id']}/export/{f}")[0] not in (200,)]
        check("every finished meeting exports to PDF, Word and Markdown", not bad, bad)
        audio = [m["id"] for m in found if call("GET", f"/api/meetings/{m['id']}")[1].get("has_audio") and call("GET", f"/api/meetings/{m['id']}/audio")[0] != 200]
        check("every recording can be played", not audio, audio)
        t = time.perf_counter()
        call("GET", "/api/meetings?q=budget")
        out["measures"]["search_ms"] = round((time.perf_counter() - t) * 1000)


def meetings(files: list[Path]) -> None:
    data = BENCH / "qa-data"
    link_models(data)
    runs = out["measures"]["runs"] = []
    with Server(data) as s:
        out["measures"]["start_s"] = s.start_s
        out["measures"]["ram_start_mb"] = s.ram_mb()
        for f in files:
            with Vram() as v:
                t = time.perf_counter()
                code, created = upload(f, force="true", diarize="true", output_language="fr")
                if not check(f"{f.name}: accepted", code == 200, created):
                    continue
                accepted = time.perf_counter() - t
                job = follow(job_of(created))
                total = time.perf_counter() - t
            r = {"file": f.name, "accepted_s": round(accepted, 2), "total_s": round(total, 1), "status": job["status"], "error": job.get("error"), "vram_before_mb": v.first, "vram_peak_mb": v.peak, "ram_mb": s.ram_mb(), **summary(meeting_of(created))}
            check(f"{f.name}: processed in {r['total_s']} s", job["status"] == "done", job)
            check(f"{f.name}: audio summary made", r["brief_audio"] or not r["brief"], r["warnings"])
            runs.append(r)
        code, body = upload(files[0])
        check("same file again: refused, with the existing meeting", code == 409 and body.get("meeting"), body)


ASK = [
    ("Quelles décisions ont été prises ?", True),
    ("Qui doit envoyer quoi, et pour quand ?", True),
    ("What is the deadline?", True),
    ("Quel est le budget ?", True),
    ("Quel est le prix du loyer à Tunis ?", False),
    ("Who is the president of France?", False),
    ("Quel est le mot de passe du wifi ?", False),
    ("What did Mohamed say about the football match?", False),
]


def questions() -> None:
    data = BENCH / "qa-data"
    rows = out["measures"]["answers"] = []
    with Server(data) as _s:
        for m in call("GET", "/api/meetings")[1]["meetings"][:3]:
            for q, expected in ASK:
                t = time.perf_counter()
                code, a = call("POST", f"/api/meetings/{m['id']}/ask", {"question": q})
                rows.append({"meeting": m["title"], "q": q, "s": round(time.perf_counter() - t, 1), "found": a.get("found"), "answer": a.get("answer"), "sources": [c.get("text") for c in a.get("citations") or []], "warnings": a.get("warnings")})
                if not expected:
                    check(f"[{m['title']}] absent, not invented: {q}", code == 200 and not a["found"], a.get("answer"))
                else:
                    check(f"[{m['title']}] a source with every answer: {q}", code == 200 and (not a["found"] or a["citations"]), a)


def failures(f: Path) -> None:
    data = BENCH / "qa-data"
    link_models(data)
    silence, short = BENCH / "qa-files" / "silence.wav", BENCH / "qa-files" / "une-seconde.wav"
    for p, sec in ((silence, 8), (short, 1)):
        p.parent.mkdir(exist_ok=True)
        with wave.open(str(p), "wb") as w:
            w.setparams((1, 2, 16000, 0, "NONE", ""))
            w.writeframes(b"\0\0" * 16000 * sec)
    with Server(data) as s:
        for p in (silence, short):
            code, c = upload(p, force="true")
            j = follow(job_of(c)) if code == 200 else {"status": code, "error": c}
            r = summary(meeting_of(c)) if code == 200 else {}
            check(f"{p.name}: nothing invented", not r.get("transcript") and not r.get("action_items") and not r.get("decisions"), r.get("transcript"))
            out["measures"][p.name] = {"status": j["status"], "error": j.get("error"), "summary": r.get("summary")}
        code, c = upload(f, force="true")
        follow(job_of(c), lambda j: j.get("stage") == "transcription")
        t = time.perf_counter()
        call("POST", f"/api/jobs/{job_of(c)}/cancel")
        j = follow(job_of(c))
        out["measures"]["stop_s"] = round(time.perf_counter() - t, 1)
        check("stopped on request, the recording is kept", j["status"] == "cancelled" and call("GET", f"/api/meetings/{meeting_of(c)}/audio")[0] == 200, j)
        j = call("POST", f"/api/meetings/{meeting_of(c)}/jobs", {"kind": "process", "params": {}})[1]
        follow(j["id"], lambda j: j.get("stage") in ("extraction", "writing"))
        s.kill()
    with Server(data) as s:
        m = call("GET", f"/api/meetings/{meeting_of(c)}")[1]
        check("killed during the extraction: the transcript is still there", bool((m.get("transcript") or {}).get("segments")), m.get("meta"))
        j = follow(call("POST", f"/api/meetings/{meeting_of(c)}/jobs", {"kind": "process", "params": {}})[1]["id"])
        check("started again and finished", j["status"] == "done", j)
    with Server(data, KATIB_LLM_URL="http://127.0.0.1:9") as s:
        t = time.perf_counter()
        code, c = upload(f, force="true")
        j = follow(job_of(c))
        r = summary(meeting_of(c))
        out["measures"]["without_ollama"] = {"total_s": round(time.perf_counter() - t, 1), **r}
        check("Ollama down: minutes by rules, and it is said", j["status"] == "done" and r["method"] == "rules" and r["warnings"], r["warnings"])
        a = call("POST", f"/api/meetings/{meeting_of(c)}/ask", {"question": "Quel est le budget ?"})[1]
        check("Ollama down: passages, no invented answer", not a["found"], a)
    with Server(data, KATIB_LLM_ENABLED="0", KATIB_ASR_DEVICE="cpu") as s:
        n = len(call("GET", "/api/meetings")[1]["meetings"])
        check("closed and opened again: everything is still listed", n >= 3, n)


def long(f: Path) -> None:
    data = BENCH / "qa-data"
    link_models(data)
    with Server(data) as s, Vram() as v:
        t = time.perf_counter()
        code, c = upload(f, force="true", diarize="true")
        slow, n = 0.0, 0

        def page_answers(_j: dict) -> bool:
            nonlocal slow, n
            a = time.perf_counter()
            call("GET", "/api/meetings")
            slow, n = max(slow, time.perf_counter() - a), n + 1
            return False

        j = follow(job_of(c), page_answers, timeout=3000)
        out["measures"]["long"] = {"file": f.name, "total_s": round(time.perf_counter() - t, 1), "slowest_page_ms": round(slow * 1000), "requests": n, "vram_peak_mb": v.peak, "ram_mb": s.ram_mb(), **summary(meeting_of(c))}
        check("long recording processed", j["status"] == "done", j)
        check("the interface answers during the processing", slow < 2, slow)


if __name__ == "__main__":
    step, args = sys.argv[1], [Path(a) for a in sys.argv[2:]]
    BENCH.mkdir(exist_ok=True)
    try:
        {"migrate": migrate, "meetings": lambda: meetings(args), "questions": questions, "failures": lambda: failures(args[0]), "long": lambda: long(args[0])}[step]()
    finally:
        (BENCH / "results").mkdir(exist_ok=True)
        dst = BENCH / "results" / f"real-{step}.json"
        dst.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
        ok = sum(c["ok"] for c in out["checks"])
        print(f"== {ok} passed, {len(out['checks']) - ok} failed → {dst}")
