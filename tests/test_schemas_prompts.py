"""JSON schemas, strict validation and versioned prompts."""

import pytest

from katib.prompts import list_prompts, load_prompt
from katib.schema import SchemaValidationError, model_format, validate, validation_errors


def test_prompts_v2_exist_with_output_schemas():
    names = list_prompts()
    for name in ("extract_notes", "minutes", "tts_brief", "qa_grounded"):
        p = load_prompt(name, "v2")
        assert p.output_schema, name
        assert any(n.startswith(name) for n in names)


def test_prompt_rendering_requires_every_placeholder():
    p = load_prompt("qa_grounded", "v2")
    values = {k: "x" for k in p.placeholders()}
    system, user = p.render(**values)
    assert system and user and "${" not in system + user
    missing = dict(values)
    missing.pop(next(iter(p.placeholders())))
    with pytest.raises(Exception):
        p.render(**missing)


def test_extract_prompt_teaches_owner_rules():
    p = load_prompt("extract_notes", "v2")
    text = (p.system_template + p.user_template).lower()
    assert "treasurer" in text and "quote" in text and "owner" in text


def test_model_format_is_plain_json_schema():
    fmt = model_format("llm/extract_output")
    assert "$id" not in fmt and "$schema" not in fmt and fmt["type"] == "object"


def test_transcript_schema_rejects_bad_segments():
    good = {"schema_version": 2, "segments": [{"id": 0, "t_start": 0.0, "t_end": 1.0, "text": "hi"}]}
    assert not validation_errors("transcript", good)
    bad = {"schema_version": 2, "segments": [{"id": 0, "t_start": "zero", "text": "hi"}]}
    assert validation_errors("transcript", bad)
    with pytest.raises(SchemaValidationError):
        validate("transcript", bad)


def test_notes_schema_requires_evidence():
    notes = {
        "schema_version": 2,
        "meeting_id": "m",
        "method": "rules",
        "decisions": [{"id": "D1", "text": "x", "confidence": "high"}],
        "actions": [],
        "questions": [],
    }
    assert validation_errors("notes", notes), "a decision without evidence is invalid"
