"""The subject's actions reach its log as they happen, and the trace does not bury them."""
from __future__ import annotations

import json

import pytest
from loguru import logger

from sut.common.langchain.baseline_tools import ANITrace
from sut.common.trace import Tracer


def test_each_operation_is_printed_as_it_is_recorded_numbered_as_the_report_numbers_it(capsys):
    trace = ANITrace()
    trace.record({"operation": "get_running_config", "category": "read", "ok": True,
                  "duration_seconds": 15.5, "arguments": {"nodes": ["firewall"]},
                  "source": "knowledge_graph_before_first_turn"})
    assert trace.operations[-1]["operation"] == "get_running_config"
    first = capsys.readouterr().out
    trace.record({"operation": "execute_sparql_query", "category": "tool", "ok": False,
                  "duration_seconds": 0.01, "arguments": {"sparql_query": "SELECT"},
                  "error": "refused: the query does not parse"})
    second = capsys.readouterr().out
    trace.record({"operation": "update_object", "category": "mutation", "ok": True,
                  "duration_seconds": 12.2, "arguments": {"node": "firewall"}})
    third = capsys.readouterr().out

    # A read the subject made on its own behalf is not one of the model's calls: no number.
    assert " action    ↳ (knowledge_graph_before_first_turn) [read] get_running_config " in first
    assert " action 1. [tool] execute_sparql_query {\"sparql_query\": \"SELECT\"} · ok=False · 0.0s" in second
    assert "error: refused: the query does not parse" in second
    assert " action 2. [mutation] update_object " in third and "· ok=True · 12.2s" in third
    assert len(trace.operations) == 3
    assert all(line.count("\n") == 1 for line in (first, second, third))


@pytest.fixture
def log_lines():
    lines: list[str] = []
    sink = logger.add(lambda message: lines.append(str(message)), format="{message}")
    yield lines
    logger.remove(sink)


def test_a_full_entry_kept_in_the_file_is_one_line_in_the_log(tmp_path, log_lines):
    tracer = Tracer("full", tmp_path)
    path = tracer.begin_episode("openrouter/qwen/qwen3.5-9b-connectivity.disable_interface.m1")
    prompt = "system prompt\n" + "x" * 50_000
    tracer("full", "SUT prompt to model", {"turn": 3, "prompts": [prompt]})
    tracer("summary", "SUT received public A2A task", {"scenario_id": "s"})

    entries = [json.loads(line) for line in path.read_text().splitlines()]
    assert entries[0] == {"title": "SUT prompt to model", "payload": {"turn": 3, "prompts": [prompt]}}
    assert entries[1]["title"] == "SUT received public A2A task"
    assert log_lines[0].strip() == f"SUT prompt to model (turn 3) · whole in {path.name}"
    # A summary entry is small: the log still shows it.
    assert '"scenario_id": "s"' in log_lines[1]


def test_without_a_file_the_log_gets_the_whole_full_entry(log_lines):
    tracer = Tracer("full")
    assert tracer.begin_episode("episode") is None
    tracer("full", "SUT model response", {"turn": 1, "generations": ["y" * 5_000]})
    assert "y" * 5_000 in log_lines[0]
