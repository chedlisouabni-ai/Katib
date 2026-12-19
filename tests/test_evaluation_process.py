"""Evaluation process: provisional scores, human sign-off, review sheet, prompt comparison."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from katib import cli
from katib import evaluate as ev

from .conftest import FakeOllama

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def gold_dir(tmp_path) -> Path:
    """A copy of the demo annotation (the real eval/gold files are never written by tests)."""
    d = tmp_path / "gold"
    d.mkdir()
    data = json.loads((ROOT / "eval" / "gold" / "demo-multilingual.json").read_text(encoding="utf-8"))
    data["transcript"] = str(ROOT / "eval" / "gold" / "transcripts" / "demo-multilingual.json")
    (d / "demo-multilingual.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return d


def test_unverified_annotations_make_the_report_provisional(settings, gold_dir):
    report = ev.evaluate(settings, gold_dir, mode="rules")
    assert report["annotations"] == {"verified": 0, "unverified": 1, "provisional": True}
    assert "PROVISIONAL" in ev.format_report(report)
    assert report["seconds_per_meeting_mean"] is not None


def test_mark_verified_changes_only_the_verified_block(settings, gold_dir):
    path = gold_dir / "demo-multilingual.json"
    before = json.loads(path.read_text(encoding="utf-8"))
    v = ev.mark_verified(path, "Afif", "checked against the audio")
    after = json.loads(path.read_text(encoding="utf-8"))
    assert v["by"] == "Afif" and after.pop("verified") == v
    assert after == before  # every annotated item is untouched
    report = ev.evaluate(settings, gold_dir, mode="rules")
    assert report["annotations"]["provisional"] is False
    assert "PROVISIONAL" not in ev.format_report(report)
    with pytest.raises(ValueError):
        ev.mark_verified(path, "  ")


def test_review_sheet_lists_items_with_their_sentences(settings, gold_dir):
    sheet = ev.review_sheet(gold_dir / "demo-multilingual.json", settings)
    gold = json.loads((gold_dir / "demo-multilingual.json").read_text(encoding="utf-8"))
    for key in ("decisions", "actions", "questions"):
        for g in gold.get(key, []):
            assert f"**{g['id']}**" in sheet
    assert "- [ ] correct" in sheet and "## Full transcript" in sheet and "[S0 00:00]" in sheet
    assert "katib eval --mark-verified demo-multilingual" in sheet


def test_cli_review_sheet_and_sign_off(settings, gold_dir, monkeypatch, capsys):
    monkeypatch.setattr(ev, "gold_paths", lambda s, d=None: sorted(gold_dir.glob("*.json")))
    assert cli.main(["--lang", "en", "eval", "--review-sheet", "demo-multilingual"]) == 0
    assert (settings.paths.eval_dir / "review" / "demo-multilingual.md").exists() is True
    shutil.rmtree(settings.paths.eval_dir / "review")  # eval_dir is the repository's: leave it clean
    assert cli.main(["--lang", "en", "eval", "--mark-verified", "demo-multilingual"]) == 2  # --by is required
    assert cli.main(["--lang", "en", "eval", "--mark-verified", "demo-multilingual", "--by", "Afif"]) == 0
    assert "marked as checked by Afif" in capsys.readouterr().out


def test_prompt_comparison_runs_each_version_on_the_same_meetings(llm_settings, gold_dir):
    fake = FakeOllama(extract={"items": []})
    client = fake.client(llm_settings)
    reports = {v: ev.evaluate(llm_settings, gold_dir, mode="auto", client=client, extract_prompt=v) for v in ("v3", "v4")}
    assert reports["v3"]["extract_prompt"] == "v3" and reports["v4"]["extract_prompt"] == "v4"
    schemas = {json.dumps(c["format"], sort_keys=True) for c in fake.calls_of("extract")}
    assert len(schemas) == 2  # each version sent its own answer format
    cmp = ev.compare(reports)
    text = ev.format_comparison(cmp)
    assert cmp["versions"] == ["v3", "v4"] and "action recall" in text and "PROVISIONAL" in text


def test_prompt_version_is_validated():
    with pytest.raises(SystemExit):
        cli.main(["eval", "--prompts", "latest"])
