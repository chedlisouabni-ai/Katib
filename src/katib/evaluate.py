"""Quantitative evaluation against reference annotations in ``eval/gold/*.json``.

For each gold file the transcript is processed (notes extraction + grounding, no ASR by
default) and compared with the annotation:

* recall / precision of decisions, actions and questions (one-to-one matching on
  overlapping segments + keywords; ``optional`` gold items count neither way);
* owner, recipient and deadline accuracy on matched actions;
* timestamp error (seconds between the evidence start and the annotated segment);
* grounding rate (share of extracted items whose quote was found);
* forbidden attributions (e.g. "treasurer" as owner) — must be 0;
* stability: with ``runs > 1``, share of runs producing exactly the same actions;
* time: mean seconds per meeting for the extraction (model calls included).

Annotations carry a ``verified`` block once a person has checked them (``katib eval
--mark-verified``). Until then every score built on them is reported as PROVISIONAL.
``--prompts v3 v4`` runs the same evaluation once per extraction prompt and compares them.

Nothing is invented: a metric with no data is reported as null with the reason.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from statistics import mean
from typing import Any

from . import extraction
from .i18n import t
from .attribution import same_person
from .config import Settings
from .llm import OllamaClient
from .textnorm import content_tokens, fold
from .util import now_iso, write_json

KIND_KEYS = {"decision": "decisions", "action": "actions", "question": "questions"}


@dataclass
class KindScore:
    tp: int = 0
    fp: int = 0
    fn: int = 0

    @property
    def precision(self) -> float | None:
        return self.tp / (self.tp + self.fp) if (self.tp + self.fp) else None

    @property
    def recall(self) -> float | None:
        return self.tp / (self.tp + self.fn) if (self.tp + self.fn) else None


@dataclass
class GoldResult:
    name: str
    scores: dict[str, KindScore] = field(default_factory=dict)
    owner: list[bool] = field(default_factory=list)
    recipient: list[bool] = field(default_factory=list)
    due: list[bool] = field(default_factory=list)
    ts_error: list[float] = field(default_factory=list)
    grounding_rate: float | None = None
    forbidden: list[str] = field(default_factory=list)
    misses: list[str] = field(default_factory=list)
    extras: list[str] = field(default_factory=list)
    stability: float | None = None
    method: str = ""
    verified: dict | None = None
    seconds: float | None = None


def load_gold(path: Path, root: Path, meetings_dir: Path | None = None) -> tuple[dict, dict]:
    """Read an annotation and its transcript: ``"transcript"`` is a path relative to the
    repository, ``"meeting"`` a meeting id in the library (private annotations)."""
    gold = json.loads(path.read_text(encoding="utf-8"))
    if gold.get("meeting"):
        tpath = (meetings_dir or root / "data" / "meetings") / gold["meeting"] / "transcript.json"
    else:
        tpath = Path(gold["transcript"])
        tpath = tpath if tpath.is_absolute() else root / tpath
    if not tpath.exists():
        raise FileNotFoundError(f"{path.name}: transcript not found: {tpath}")
    transcript = json.loads(tpath.read_text(encoding="utf-8"))
    return gold, transcript


def _matches(pred: dict, g: dict, kind: str) -> bool:
    kinds = g.get("kinds") or [kind]
    if pred["_kind"] not in kinds:
        return False
    pred_ids = set(pred["evidence"]["segment_ids"]) | set(pred.get("support_segment_ids") or [])
    if not pred_ids & set(g["segment_ids"]):
        return False
    kws = [fold(k) for k in g.get("keywords", [])]
    if not kws:
        return True
    toks = content_tokens(pred["evidence"]["quote"]) | content_tokens(pred.get("text", ""))
    return any(k in toks or any(k in t for t in toks) for k in kws)


def _norm_person(value: str | None, aliases: dict[str, list[str]]) -> str | None:
    if not value:
        return None
    for canon, names in aliases.items():
        if same_person(value, canon) or any(same_person(value, n) for n in names):
            return canon
    return value


def score_notes(gold: dict, notes: dict, transcript: dict) -> GoldResult:
    res = GoldResult(gold["name"], method=notes.get("method", ""))
    aliases = gold.get("aliases", {})
    seg_by_id = {s["id"]: s for s in transcript["segments"]}
    preds = []
    for kind, key in KIND_KEYS.items():
        for item in notes.get(key, []):
            preds.append(dict(item, _kind=kind))
    used: set[int] = set()
    for kind, key in KIND_KEYS.items():
        res.scores[kind] = KindScore()
    all_gold = [(kind, g) for kind, key in KIND_KEYS.items() for g in gold.get(key, [])]
    for kind, g in all_gold:
        match_idx = next((i for i, p in enumerate(preds) if i not in used and _matches(p, g, kind)), None)
        if match_idx is None:
            if not g.get("optional"):
                res.scores[kind].fn += 1
                res.misses.append(f"{g['id']}: {g.get('note', '')}")
            continue
        used.add(match_idx)
        p = preds[match_idx]
        if g.get("optional"):
            continue
        res.scores[p["_kind"]].tp += 1
        first = seg_by_id.get(g["segment_ids"][0])
        if first:
            closest = min((seg_by_id[s] for s in g["segment_ids"] if s in seg_by_id), key=lambda s: abs(s["t_start"] - p["evidence"]["t_start"]))
            res.ts_error.append(abs(float(p["evidence"]["t_start"]) - float(closest["t_start"])))
        if p["_kind"] == "action":
            if "owner" in g:
                res.owner.append(_norm_person(p.get("owner"), aliases) == _norm_person(g["owner"], aliases))
            if "recipient" in g:
                res.recipient.append(_norm_person(p.get("recipient"), aliases) == _norm_person(g["recipient"], aliases))
            if "due" in g:
                res.due.append(p.get("due") == g["due"])
    for i, p in enumerate(preds):
        if i not in used:
            res.scores[p["_kind"]].fp += 1
            res.extras.append(f"{p['id']}: {p['evidence']['quote'][:80]}")
    for rule in gold.get("forbidden", []):
        for p in preds:
            if p["_kind"] != "action":
                continue
            val = p.get(rule["field"])
            if val and same_person(val, rule["value"]):
                res.forbidden.append(f"{p['id']}.{rule['field']} = {val}")
    res.grounding_rate = notes.get("stats", {}).get("grounding_rate")
    return res


def _signature(notes: dict) -> tuple:
    return tuple(sorted((tuple(a["evidence"]["segment_ids"]), a.get("owner") or "", a.get("due") or "") for a in notes.get("actions", [])))


def is_verified(gold: dict) -> bool:
    v = gold.get("verified")
    return isinstance(v, dict) and bool(str(v.get("by") or "").strip()) and bool(v.get("date"))


def gold_paths(settings: Settings, gold_dir: Path | None = None) -> list[Path]:
    gold_dirs = [gold_dir] if gold_dir else [settings.paths.eval_dir / "gold", settings.paths.eval_dir / "private"]
    return sorted(p for d in gold_dirs if d.exists() for p in d.glob("*.json"))


def find_gold(settings: Settings, name: str) -> Path:
    for path in gold_paths(settings):
        if path.stem == name or json.loads(path.read_text(encoding="utf-8")).get("name") == name:
            return path
    raise FileNotFoundError(name)


def evaluate(
    settings: Settings,
    gold_dir: Path | None = None,
    *,
    mode: str = "auto",
    runs: int = 1,
    client: OllamaClient | None = None,
    only: list[str] | None = None,
    extract_prompt: str | None = None,
) -> dict:
    if extract_prompt:
        settings = settings.with_overrides(llm={"extract_prompt": extract_prompt})
    root = settings.paths.root
    skipped: list[str] = []
    if mode == "rules":
        client = None
        eff = settings.with_overrides(llm={"enabled": False})
    else:
        eff = settings
        client = client or OllamaClient(settings.llm)
        if mode == "llm":
            st = client.status()
            if not (st["server"] and st["model"]):
                raise RuntimeError(t("err.eval_llm_unavailable", error=st["error"]))
    results: list[GoldResult] = []
    for path in gold_paths(settings, gold_dir):
        try:
            gold, transcript = load_gold(path, root, settings.paths.meetings_dir)
        except FileNotFoundError as exc:
            skipped.append(str(exc))
            continue
        if only and gold["name"] not in only:
            continue
        if gold.get("skip"):
            continue
        meta = {
            "meeting_id": gold["name"],
            "title": gold.get("title", gold["name"]),
            "started_at": gold.get("meeting_date"),
            "participants": [{"name": n} for n in gold.get("participants", [])],
            "glossary": gold.get("glossary"),
            "output_language": gold.get("output_language", eff.app.output_language),
        }
        sigs = []
        last = None
        started = time.perf_counter()
        for _ in range(max(1, runs)):
            notes = extraction.build_notes(transcript, meta, eff, client)
            sigs.append(_signature(notes))
            last = notes
        assert last is not None
        r = score_notes(gold, last, transcript)
        r.seconds = (time.perf_counter() - started) / max(1, runs)
        r.verified = gold.get("verified") if is_verified(gold) else None
        if runs > 1:
            r.stability = sum(1 for s in sigs if s == sigs[0]) / len(sigs)
        results.append(r)
    report = summarize_results(results, mode=mode, runs=runs, settings=eff)
    report["skipped"] = skipped
    return report


def _avg(values: list[bool | float]) -> float | None:
    return round(mean(float(v) for v in values), 3) if values else None


def summarize_results(results: list[GoldResult], *, mode: str, runs: int, settings: Settings) -> dict:
    total = {k: KindScore() for k in KIND_KEYS}
    for r in results:
        for k, s in r.scores.items():
            total[k].tp += s.tp
            total[k].fp += s.fp
            total[k].fn += s.fn
    owners = [x for r in results for x in r.owner]
    recips = [x for r in results for x in r.recipient]
    dues = [x for r in results for x in r.due]
    ts = [x for r in results for x in r.ts_error]
    grounding = [r.grounding_rate for r in results if r.grounding_rate is not None]
    report: dict[str, Any] = {
        "generated_at": now_iso(),
        "mode": mode,
        "methods": sorted({r.method for r in results}),
        "model": settings.llm.model if settings.llm.enabled else None,
        "runs": runs,
        "extract_prompt": settings.llm.extract_prompt if settings.llm.enabled else None,
        "annotations": {
            "verified": sum(1 for r in results if r.verified),
            "unverified": sum(1 for r in results if not r.verified),
            "provisional": any(not r.verified for r in results) or not results,
        },
        "seconds_per_meeting_mean": _avg([r.seconds for r in results if r.seconds is not None]),
        "totals": {
            k: {"tp": s.tp, "fp": s.fp, "fn": s.fn, "precision": _round(s.precision), "recall": _round(s.recall)} for k, s in total.items()
        },
        "owner_accuracy": _avg(owners),
        "recipient_accuracy": _avg(recips),
        "due_accuracy": _avg(dues),
        "timestamp_error_max_s": round(max(ts), 2) if ts else None,
        "timestamp_error_mean_s": round(mean(ts), 2) if ts else None,
        "grounding_rate_mean": _avg(grounding),
        "forbidden_attributions": sum(len(r.forbidden) for r in results),
        "stability": _avg([r.stability for r in results if r.stability is not None]) if runs > 1 else None,
        "per_file": [
            {
                "name": r.name,
                "method": r.method,
                "scores": {k: {"tp": s.tp, "fp": s.fp, "fn": s.fn} for k, s in r.scores.items()},
                "owner": _avg(r.owner),
                "recipient": _avg(r.recipient),
                "due": _avg(r.due),
                "forbidden": r.forbidden,
                "misses": r.misses,
                "extras": r.extras,
                "stability": r.stability,
                "verified": r.verified,
                "seconds": round(r.seconds, 2) if r.seconds is not None else None,
            }
            for r in results
        ],
        "notes": [] if runs > 1 else ["stability not measured (use --runs 5)"],
    }
    return report


def _round(v: float | None) -> float | None:
    return round(v, 3) if v is not None else None


def save_report(report: dict, settings: Settings, suffix: str = "") -> Path:
    out = settings.paths.eval_dir / "results" / f"{date.today().isoformat()}-{report['mode']}{suffix}.json"
    write_json(out, report)
    return out


def format_report(report: dict) -> str:
    lines = [t("eval.header", mode=report["mode"], methods=", ".join(report["methods"]), runs=report["runs"])]
    ann = report.get("annotations") or {}
    if ann.get("provisional"):
        lines.append(t("eval.provisional", unverified=ann.get("unverified", 0), total=ann.get("verified", 0) + ann.get("unverified", 0)))
    lines.append("")
    lines.append(f"{'':12} {t('eval.recall'):>8} {t('eval.precision'):>10} {'TP':>4} {'FP':>4} {'FN':>4}")
    for k, s in report["totals"].items():
        r = "—" if s["recall"] is None else f"{s['recall']:.0%}"
        p = "—" if s["precision"] is None else f"{s['precision']:.0%}"
        lines.append(f"{k:12} {r:>8} {p:>10} {s['tp']:>4} {s['fp']:>4} {s['fn']:>4}")
    lines.append("")

    def pct(v: float | None) -> str:
        return "—" if v is None else f"{v:.0%}"

    lines.append(t("eval.owner_line", owner=pct(report["owner_accuracy"]), recipient=pct(report["recipient_accuracy"]), due=pct(report["due_accuracy"])))
    lines.append(t("eval.timestamp_line", error=report["timestamp_error_max_s"], grounding=pct(report["grounding_rate_mean"])))
    lines.append(t("eval.forbidden_line", forbidden=report["forbidden_attributions"], stability=pct(report["stability"])))
    for f in report["per_file"]:
        if f["misses"] or f["extras"] or f["forbidden"]:
            lines.append(f"\n[{f['name']}]")
            lines += [f"  {t('eval.missed')}  {m}" for m in f["misses"]]
            lines += [f"  {t('eval.extra')} {e}" for e in f["extras"]]
            lines += [f"  {t('eval.forbidden')} {x}" for x in f["forbidden"]]
    files = ", ".join(f["name"] for f in report["per_file"])
    lines.append("\n" + t("eval.files", n=len(report["per_file"]), files=files))
    for skip in report.get("skipped", []):
        lines.append(t("eval.skipped", item=skip))
    return "\n".join(lines)


# ------------------------------------------------------------ comparison of prompts
COMPARE_ROWS = (
    ("decision recall", lambda r: r["totals"]["decision"]["recall"]),
    ("decision precision", lambda r: r["totals"]["decision"]["precision"]),
    ("action recall", lambda r: r["totals"]["action"]["recall"]),
    ("action precision", lambda r: r["totals"]["action"]["precision"]),
    ("question recall", lambda r: r["totals"]["question"]["recall"]),
    ("question precision", lambda r: r["totals"]["question"]["precision"]),
    ("owner accuracy", lambda r: r["owner_accuracy"]),
    ("due accuracy", lambda r: r["due_accuracy"]),
    ("forbidden attributions", lambda r: r["forbidden_attributions"]),
    ("stability", lambda r: r["stability"]),
    ("seconds per meeting", lambda r: r["seconds_per_meeting_mean"]),
)


def compare(reports: dict[str, dict]) -> dict:
    """Side by side metrics of several reports (one per prompt version)."""
    names = list(reports)
    rows = [{"metric": label, **{n: get(reports[n]) for n in names}} for label, get in COMPARE_ROWS]
    provisional = any((r.get("annotations") or {}).get("provisional") for r in reports.values())
    return {"generated_at": now_iso(), "versions": names, "rows": rows, "provisional": provisional, "reports": reports}


def format_comparison(cmp: dict) -> str:
    names = cmp["versions"]
    lines = [t("eval.compare_header", versions=" / ".join(names))]
    if cmp["provisional"]:
        any_report = next(iter(cmp["reports"].values()))
        ann = any_report.get("annotations") or {}
        lines.append(t("eval.provisional", unverified=ann.get("unverified", 0), total=ann.get("verified", 0) + ann.get("unverified", 0)))
    lines.append("")
    lines.append(f"{'':24}" + "".join(f"{n:>10}" for n in names))

    def cell(v: Any, label: str) -> str:
        if v is None:
            return "—"
        if label in ("forbidden attributions",):
            return str(v)
        if label == "seconds per meeting":
            return f"{v:.1f} s"
        return f"{v:.0%}"

    for row in cmp["rows"]:
        lines.append(f"{row['metric']:24}" + "".join(f"{cell(row[n], row['metric']):>10}" for n in names))
    return "\n".join(lines)


# --------------------------------------------------------- human verification aids
def review_sheet(gold_path: Path, settings: Settings) -> str:
    """Markdown sheet a person fills in to check one annotation against its transcript."""
    gold, transcript = load_gold(gold_path, settings.paths.root, settings.paths.meetings_dir)
    segs = {s["id"]: s for s in transcript["segments"]}

    def lines_of(ids: list[int]) -> list[str]:
        out = []
        for i in ids:
            s = segs.get(i)
            if s:
                who = f"{s['speaker']}: " if s.get("speaker") else ""
                out.append(f"    > [S{i} {_mmss(s['t_start'])}] {who}{s.get('text', '').strip()}")
        return out

    md = [
        f"# Review sheet: {gold['name']}",
        "",
        f"Annotation file: `{gold_path.name}` · meeting date: {gold.get('meeting_date') or '?'} · written by: {gold.get('annotator') or '?'}",
        "",
        "For each item: tick **correct** or write the correction. Then list what is missing.",
        "When everything is checked, record it with:",
        f"`katib eval --mark-verified {gold['name']} --by \"Your name\"`",
        "",
    ]
    for kind, key in KIND_KEYS.items():
        items = gold.get(key) or []
        md.append(f"## {key.capitalize()} ({len(items)})")
        md.append("")
        for g in items:
            extra = []
            if kind == "action":
                for f in ("owner", "recipient", "due"):
                    if f in g:
                        extra.append(f"{f}: {g[f] if g[f] is not None else 'unknown (must stay empty)'}")
            if g.get("optional"):
                extra.append("optional")
            md.append(f"- **{g['id']}** {g.get('note', '')}" + (f" ({'; '.join(extra)})" if extra else ""))
            md += lines_of(g.get("segment_ids", []))
            md.append("  - [ ] correct   - [ ] wrong, correction: ______")
        md.append("")
    if gold.get("forbidden"):
        md.append("## Forbidden attributions")
        md += [f"- {r['field']} must never be \"{r['value']}\"  - [ ] agree" for r in gold["forbidden"]]
        md.append("")
    md += ["## Missing items (decisions, actions, questions not listed above)", "", "- ______", "", "## Full transcript", ""]
    for s in transcript["segments"]:
        who = f"{s['speaker']}: " if s.get("speaker") else ""
        md.append(f"[S{s['id']} {_mmss(s['t_start'])}] {who}{s.get('text', '').strip()}  ")
    return "\n".join(md) + "\n"


def _mmss(seconds: float) -> str:
    s = int(float(seconds or 0))
    return f"{s // 60:02d}:{s % 60:02d}"


def mark_verified(gold_path: Path, by: str, note: str = "") -> dict:
    """Record that a person checked this annotation. Only the ``verified`` block is written;
    the annotated items are left exactly as they are."""
    if not by.strip():
        raise ValueError("by")
    raw = gold_path.read_text(encoding="utf-8")
    data = json.loads(raw)
    before = {k: v for k, v in data.items() if k != "verified"}
    data["verified"] = {"by": by.strip(), "date": date.today().isoformat(), **({"note": note} if note else {})}
    gold_path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    after = {k: v for k, v in json.loads(gold_path.read_text(encoding="utf-8")).items() if k != "verified"}
    assert before == after  # nothing else changed
    return data["verified"]
