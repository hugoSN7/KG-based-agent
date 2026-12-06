"""The intermediate step of evaluation parameter 13, on the subject's side.

The subject states the fault it identified: in its own final JSON when it reaches one,
or in one tool-less turn after the clock. What is pinned here is how that statement is
parsed and that every prompt on the shared stanza asks for it. (The tests that drove the
shared loop through the graph subjects went with those subjects on 2026-11-30; the LangChain
base's diagnosis turn is tested in test_langchain_v2.py.)

Run: python -m pytest sut/common/tests/test_diagnosis_step.py
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from sut.common.messages import (
    DIAGNOSIS_REQUEST, FINAL_STATUS_CONTRACT, parse_diagnosis, parse_final_response,
)
from sut.common.prompt_variants import DEFAULT_VARIANT, resolve_system_prompt

REPO_ROOT = Path(__file__).resolve().parents[3]


# --- the parsers -----------------------------------------------------------------

def test_the_final_response_carries_the_diagnosis_and_says_when_it_is_missing():
    parsed = parse_final_response(json.dumps({"status": "failed", "summary": "s", "diagnosis": " x "}))
    assert parsed == {"status": "failed", "summary": "s", "diagnosis": "x"}
    assert parse_final_response(json.dumps({"status": "completed", "summary": "s"}))["diagnosis"] is None
    assert parse_final_response(json.dumps({"status": "completed", "diagnosis": ""}))["diagnosis"] is None


def test_the_diagnosis_turn_is_read_as_json_or_as_prose():
    assert parse_diagnosis('{"diagnosis": "leaf2 lost an address"}') == "leaf2 lost an address"
    assert parse_diagnosis("```json\n{\"diagnosis\": \"x\"}\n```") == "x"
    assert parse_diagnosis("The fault is on leaf2.") == "The fault is on leaf2."
    assert parse_diagnosis("   ") is None
    assert parse_diagnosis('{"diagnosis": ""}') is None


def test_the_shared_stanza_asks_for_a_diagnosis():
    assert '"diagnosis"' in FINAL_STATUS_CONTRACT
    assert "Do not call a tool" in DIAGNOSIS_REQUEST


# --- the prompts -----------------------------------------------------------------

def test_every_prompt_on_the_shared_stanza_asks_for_the_diagnosis():
    # The subjects whose prompt files take the shared stanza. A prompt that still
    # spells the old two-field JSON out (the RAG subject, by decision) states no
    # diagnosis and is scored from its summary instead.
    subjects = sorted({path.parent.parent for path in (REPO_ROOT / "sut").glob("*/prompts/*.txt")
                       if "{FINAL_STATUS_CONTRACT}" in path.read_text(encoding="utf-8")})
    if not subjects:
        pytest.skip("no shipped prompt asks for the shared stanza on this branch; "
                    "the judge then scores each subject's final summary")
    for subject in subjects:
        variants = [DEFAULT_VARIANT] + sorted(
            path.stem for path in (subject / "prompts").glob("*.txt")
            if path.stem not in {DEFAULT_VARIANT, "question"})
        for variant in variants:
            text = resolve_system_prompt(subject, variant)
            assert FINAL_STATUS_CONTRACT in text, (subject.name, variant)
            assert "{FINAL_STATUS_CONTRACT}" not in text, (subject.name, variant)
            assert "`diagnosis`" in text, (subject.name, variant)
