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


def test_what_a_tool_answered_is_printed_under_its_call_a_querys_rows_as_a_table(capsys):
    from sut.common.ani_report import ANSWER_PREFIX

    trace = ANITrace()
    answer = json.dumps({"ok": True, "form": "SELECT", "results": {
        "columns": ["device", "next_hop"], "rows": [["dns-dmz", "172.16.3.254"], ["firewall", None]],
        "row_count": 2}})
    trace.record({"operation": "execute_sparql_query", "category": "tool", "ok": True,
                  "duration_seconds": 0.1, "arguments": {"sparql_query": "SELECT"}}, answer=answer)
    lines = capsys.readouterr().out.splitlines()

    assert " action 1. [tool] execute_sparql_query " in lines[0]
    assert all(line.startswith(ANSWER_PREFIX) for line in lines[1:])
    assert [line[len(ANSWER_PREFIX):] for line in lines[1:]] == [
        "form: SELECT",
        "row_count: 2",
        "device   | next_hop",
        "---------+-------------",
        "dns-dmz  | 172.16.3.254",
        "firewall |",
    ]


def test_a_long_answer_is_cut_and_says_how_much_was_left_out():
    from sut.common.ani_report import answer_lines

    answer = json.dumps({"ok": True, "results": {"columns": ["n"], "rows": [[i] for i in range(100)]}})
    lines = answer_lines(answer, max_lines=10, width=50)
    assert len(lines) == 10
    assert lines[-1].startswith("… 93 more lines (")
    assert all(len(line) <= 50 for line in answer_lines("x" * 500, width=50))
    assert answer_lines(None) == [] and answer_lines("") == []


def test_the_models_words_follow_its_response_line(tmp_path, log_lines):
    tracer = Tracer("full", tmp_path)
    path = tracer.begin_episode("episode")
    tracer("full", "SUT model response", {"turn": 2, "generations": []}, excerpt="Let me check the routes.")
    tracer("full", "SUT model response", {"turn": 3, "generations": []})

    from sut.common.trace import EXCERPT_PREFIX
    assert log_lines[0].rstrip("\n").splitlines() == [
        f"SUT model response (turn 2) · whole in {path.name}", f"{EXCERPT_PREFIX}Let me check the routes."]
    # Neither words nor reasoning, no second line: the model only called tools, and the action lines say which.
    assert log_lines[1].strip() == f"SUT model response (turn 3) · whole in {path.name}"


def test_a_thinking_models_reasoning_follows_its_response_line(tmp_path, log_lines):
    """A model that thinks returns its reasoning apart and no words beside its calls: without a line of its own the
    log of such an episode said nothing of why each call was made (2026-12-11)."""
    from types import SimpleNamespace

    from langchain_core.messages import AIMessage
    from langchain_core.outputs import ChatGeneration, LLMResult

    from sut.common.langchain.baseline_agent import REASONING_EXCERPT, RunUsageCallback
    from sut.common.trace import EXCERPT_PREFIX, REASONING_PREFIX

    tracer = Tracer("full", tmp_path)
    path = tracer.begin_episode("episode")
    callback = RunUsageCallback(tracer)

    def answers(words: str, reasoning: str | None) -> list[str]:
        log_lines.clear()
        message = AIMessage(words, additional_kwargs={"reasoning_content": reasoning} if reasoning else {})
        callback.on_llm_end(LLMResult(generations=[[ChatGeneration(message=message)]]), run_id=SimpleNamespace())
        return log_lines[0].rstrip("\n").splitlines()

    assert answers("", "No route to\n10.0.2.0/24.\n")[1:] == [f"{REASONING_PREFIX}No route to 10.0.2.0/24."]
    assert answers("Checking.", "Why?")[1:] == [f"{REASONING_PREFIX}Why?", f"{EXCERPT_PREFIX}Checking."]
    assert answers("Checking.", None)[1:] == [f"{EXCERPT_PREFIX}Checking."]
    [cut] = answers("", "x" * 60_000)[1:]
    assert len(cut) == len(REASONING_PREFIX) + REASONING_EXCERPT and cut.endswith("…")
    # The file keeps it whole.
    last = json.loads(path.read_text().splitlines()[-1])
    assert len(last["payload"]["generations"][0]["reasoning_content"]) == 60_000
