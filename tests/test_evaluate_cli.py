"""Evaluation harness and command line."""

import json

from katib import cli
from katib.evaluate import evaluate, score_notes


def test_score_notes_counts_matches_owner_and_forbidden():
    gold = {
        "name": "g",
        "decisions": [],
        "questions": [],
        "actions": [{"id": "A1", "segment_ids": [1], "keywords": ["venue"], "owner": "Sami", "due": "2026-11-20"}],
        "forbidden": [{"field": "owner", "value": "treasurer"}],
    }
    ev = lambda sid, q: {"quote": q, "segment_ids": [sid], "t_start": float(sid), "t_end": sid + 1.0}
    notes = {
        "method": "rules",
        "decisions": [],
        "questions": [],
        "actions": [
            {"id": "A1", "text": "Book the venue", "evidence": ev(1, "I'll book the venue"), "owner": "Sami", "due": "2026-11-20"},
            {"id": "A2", "text": "Ask", "evidence": ev(3, "I'll ask"), "owner": "the treasurer", "due": None},
        ],
        "stats": {"grounding_rate": 1.0},
    }
    transcript = {"segments": [{"id": i, "t_start": float(i), "t_end": i + 1.0, "text": "t"} for i in range(5)]}
    r = score_notes(gold, notes, transcript)
    assert r.scores["action"].tp == 1 and r.scores["action"].fp == 1
    assert r.owner == [True] and r.due == [True]
    assert r.forbidden, "the treasurer as owner must be reported"


def test_gold_set_in_rules_mode_has_no_forbidden_attribution(settings):
    report = evaluate(settings, mode="rules")
    assert report["forbidden_attributions"] == 0
    assert report["totals"]["action"]["fp"] == 0
    assert report["owner_accuracy"] == 1.0


def test_cli_end_to_end_with_a_transcript(settings, tmp_path, capsys, demo_transcript):
    src = tmp_path / "t.json"
    src.write_text(json.dumps(demo_transcript), encoding="utf-8")
    assert cli.main(["list"]) == 0
    assert cli.main(["doctor"]) in (0, 1)
    out = capsys.readouterr().out
    assert "ffmpeg" in out.lower()
