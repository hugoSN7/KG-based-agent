"""The per-task report blocks added for the parameter sheet, and the trace split."""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault(name, module)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


generate_report = _load("generate_report")
export_results = _load("export_results")


def _payload() -> dict:
    operations = [
        {"operation": "get_running_config", "category": "read", "duration_seconds": 2.0, "ok": True},
        {"operation": "update_config", "category": "mutation", "duration_seconds": 5.0, "ok": True},
        {"operation": "execute_validation", "category": "validation", "duration_seconds": 3.0, "ok": False},
        {"operation": "execute_validation", "category": "validation", "duration_seconds": 4.0, "ok": True},
        {"operation": "build_knowledge_graph", "category": "graph_build", "duration_seconds": 20.0, "ok": True},
        {"operation": "merge_node", "category": "tool", "duration_seconds": 0.5, "ok": True},
        {"operation": "apply_graph_to_network", "category": "tool", "duration_seconds": 6.0, "ok": True},
        {"operation": "search_nodes", "category": "tool", "duration_seconds": 1.0, "ok": True},
    ]
    return {
        "scenario": {"id": "connectivity.remove_ip.high.m1"},
        "status": "completed",
        "metrics": {"success": True, "repair_score": 1.0},
        "operation_counts": {"input_tokens": 1000, "output_tokens": 50, "total_tokens": 1050,
                             "llm_calls": 5, "containerlab_reads": 1, "containerlab_mutations": 1,
                             "sut_validations": 2},
        "sut_result": {"status": "completed", "ani_operations": operations,
                       "final_observation": {"passed": True},
                       "execution": {"elapsed_seconds": 100.0, "llm_calls": 5}},
    }


def test_time_by_phase_splits_the_episode_by_what_each_call_did():
    steps = {"seconds": {"thinking": 40.0}}
    split = generate_report.time_by_phase(_payload(), steps)
    assert split["reflection_seconds"] == 40.0
    assert split["action_seconds"] == 11.0          # the mutation and the graph apply
    assert split["graph_editing_seconds"] == 0.5
    assert split["graph_building_seconds"] == 20.0
    assert split["reading_seconds"] == 3.0          # the ANI read and the graph read
    assert split["validation_seconds"] == 7.0
    assert split["episode_seconds"] == 100.0
    assert split["unaccounted_seconds"] == pytest.approx(100.0 - 81.5)


def _delegated_payload() -> dict:
    """A multi-agent SPARQL subject (KG_sparql_full_multiagent): the orchestrator validates, has the reader query
    twice and the writer write once, then applies. Each request is filed after its agent's rows, timed whole."""
    operations = [
        {"operation": "execute_validation", "category": "validation", "duration_seconds": 4.0, "ok": False,
         "agent": "orchestrator"},
        {"operation": "execute_sparql_query", "category": "tool", "duration_seconds": 1.0, "ok": True,
         "agent": "reader"},
        {"operation": "execute_sparql_query", "category": "tool", "duration_seconds": 0.5, "ok": True,
         "agent": "reader"},
        {"operation": "read_knowledge_graph", "category": "tool", "duration_seconds": 20.0, "ok": True,
         "agent": "orchestrator",
         "delegation": {"agent": "reader", "operations": [1, 2], "model_seconds": 17.0, "llm_calls": 3}},
        {"operation": "execute_sparql_update", "category": "tool", "duration_seconds": 0.8, "ok": True,
         "agent": "writer"},
        {"operation": "write_knowledge_graph", "category": "tool", "duration_seconds": 6.0, "ok": True,
         "agent": "orchestrator",
         "delegation": {"agent": "writer", "operations": [4], "model_seconds": 4.5, "llm_calls": 2}},
        {"operation": "apply_graph_to_network", "category": "mutation", "duration_seconds": 3.0, "ok": True,
         "agent": "orchestrator"},
    ]
    turns = [{"turn": 1, "seconds": 2.0, "operations": [1]}, {"turn": 2, "seconds": 3.0, "operations": [2, 3, 4]},
             {"turn": 3, "seconds": 2.5, "operations": [5, 6]}, {"turn": 4, "seconds": 2.5, "operations": [7]}]
    return {"sut_result": {"status": "completed", "ani_operations": operations,
                           "execution": {"elapsed_seconds": 60.0, "model_turns": turns}}}


def test_a_request_to_another_agent_is_split_into_its_agents_turns_and_calls():
    """Until 2026-12-16 a request's row was read as a graph read, its agent's turns with it, and the calls its agent
    made were counted again: reflection was the orchestrator's alone."""
    payload = _delegated_payload()
    steps = generate_report.timeline(payload, {"available": False})
    # The agents' calls are timed inside their request: 4 + 20 + 6 + 3.
    assert steps["seconds"]["thinking"] == 10.0 and steps["seconds"]["tools"] == 33.0
    assert steps["seconds"]["unaccounted"] == pytest.approx(17.0)
    split = generate_report.time_by_phase(payload, steps)
    assert split["reflection_seconds"] == 31.5        # the orchestrator's 10, the reader's 17, the writer's 4.5
    assert split["reflection_by_agent"] == {"orchestrator": 10.0, "reader": 17.0, "writer": 4.5}
    assert split["reading_seconds"] == 1.5 and split["graph_editing_seconds"] == 0.8
    assert split["action_seconds"] == 3.0 and split["validation_seconds"] == 4.0
    # What the requests took beyond their agents' turns and calls (20 - 18.5, 6 - 5.3) is unaccounted.
    assert split["unaccounted_seconds"] == pytest.approx(60.0 - 31.5 - 3.0 - 0.8 - 1.5 - 4.0)
    assert "reflection_by_agent" in split["note"]
    # Each agent's call is shown under its request, after it.
    calls = [(step["tool"], step.get("within"), step.get("agent")) for step in steps["steps"] if step["type"] == "call"]
    assert calls == [
        ("execute_validation", None, "orchestrator"),
        ("read_knowledge_graph", None, "orchestrator"),
        ("execute_sparql_query", "read_knowledge_graph", "reader"),
        ("execute_sparql_query", "read_knowledge_graph", "reader"),
        ("write_knowledge_graph", None, "orchestrator"),
        ("execute_sparql_update", "write_knowledge_graph", "writer"),
        ("apply_graph_to_network", None, "orchestrator"),
    ]
    html = generate_report.timeline_html(steps)
    assert "inside <code>read_knowledge_graph</code>, by the reader" in html
    assert generate_report.phase_seconds_text(split["reflection_by_agent"]) == (
        "orchestrator 10.000 s, reader 17.000 s, writer 4.500 s")


def test_the_baseline_with_three_agents_is_split_as_the_sparql_subjects_and_has_no_graph_call():
    """full_baseline_multiagent: the reader reads the devices, the writer stages a change, the orchestrator previews then
    sends the batch. Staging is editing and the apply action, as a graph write and a graph apply; none is a graph call."""
    operations = [
        {"operation": "get_running_config", "category": "read", "duration_seconds": 1.0, "ok": True,
         "agent": "reader"},
        {"operation": "read_network", "category": "tool", "duration_seconds": 9.0, "ok": True,
         "agent": "orchestrator", "delegation": {"agent": "reader", "operations": [0], "model_seconds": 7.0}},
        {"operation": "stage_config_change", "category": "tool", "duration_seconds": 0.2, "ok": True,
         "agent": "writer"},
        {"operation": "write_network", "category": "tool", "duration_seconds": 3.0, "ok": True,
         "agent": "orchestrator", "delegation": {"agent": "writer", "operations": [2], "model_seconds": 2.5}},
        {"operation": "apply_changes_to_network", "category": "tool", "duration_seconds": 0.1, "ok": True,
         "agent": "orchestrator", "arguments": {"dry_run": True},
         "network_apply": {"outcome": "previewed", "dry_run": True, "commands": 1, "devices": ["firewall"]}},
        {"operation": "apply_changes_to_network", "category": "mutation", "duration_seconds": 2.0, "ok": True,
         "agent": "orchestrator", "arguments": {"dry_run": False},
         "network_apply": {"outcome": "applied", "dry_run": False, "commands": 1, "devices": ["firewall"]}},
    ]
    turns = [{"turn": 1, "seconds": 1.0, "operations": [1, 2]}, {"turn": 2, "seconds": 1.0, "operations": [3, 4]},
             {"turn": 3, "seconds": 1.0, "operations": [5]}, {"turn": 4, "seconds": 1.0, "operations": [6]}]
    payload = {"sut_result": {"status": "completed", "ani_operations": operations,
                              "execution": {"elapsed_seconds": 30.0, "model_turns": turns}}}
    assert generate_report.knowledge_graph_calls(payload) == []
    split = generate_report.time_by_phase(payload, generate_report.timeline(payload, {"available": False}))
    assert split["reflection_by_agent"] == {"orchestrator": 4.0, "reader": 7.0, "writer": 2.5}
    assert split["reading_seconds"] == 1.0 and split["graph_editing_seconds"] == 0.2
    assert split["action_seconds"] == 2.1
    assert "graph_editing is the staging" in split["note"]
    steps = generate_report.timeline(payload, {"available": False})
    applies = [step for step in steps["steps"] if step["type"] == "call" and step["tool"] == "apply_changes_to_network"]
    assert [step["network_apply"]["outcome"] for step in applies] == ["previewed", "applied"]
    assert "preview: previewed" in generate_report.sparql_cell(applies[0])


def test_a_subject_with_one_agent_has_no_reflection_by_agent():
    steps = generate_report.timeline(_payload(), {"available": False})
    assert "reflection_by_agent" not in generate_report.time_by_phase(_payload(), steps)


def _agents_payload() -> dict:
    """`_delegated_payload` as the subject records it since 2026-12-16: each request numbered, what was asked and
    answered (`delegations`), and each agent's own turns (`execution.agents`), positions from 1 as the lead's."""
    payload = _delegated_payload()
    sut_result = payload["sut_result"]
    operations = sut_result["ani_operations"]
    operations[3]["delegation"]["request_number"] = 1
    operations[5]["delegation"] |= {"request_number": 1, "writes": {"kept": 1, "pending": 1, "refused": 0}}
    operations[4]["error"] = None
    sut_result["delegations"] = [
        {"index": 3, "agent": "reader", "request_number": 1, "request": "Read the firewall's rules.",
         "answer": "rule 10 drops 172.16.2.10", "answer_chars": 25, "ok": True, "error": None},
        {"index": 5, "agent": "writer", "request_number": 1, "request": "Replace rule 10 on firewall.",
         "answer": "kept 1 write", "answer_chars": 12, "ok": True, "error": None},
    ]
    sut_result["execution"]["agents"] = {
        "orchestrator": {"llm_calls": 4, "model_seconds": 10.0, "token_usage": {"input_tokens": 900,
                                                                                "output_tokens": 90},
                         "tools": ["read_knowledge_graph", "write_knowledge_graph"]},
        "reader": {"llm_calls": 3, "model_seconds": 17.0, "token_usage": {"input_tokens": 600, "output_tokens": 60},
                   "tools": ["execute_sparql_query"], "requests": 1, "model_turns": [
                       {"request": 1, "turn_in_request": 1, "turn": 1, "seconds": 6.0, "operations": [2],
                        "kind": "tool_calls", "tool_calls": ["execute_sparql_query"], "finish_reason": "tool_calls"},
                       {"request": 1, "turn_in_request": 2, "turn": 2, "seconds": 6.0, "operations": [3],
                        "kind": "tool_calls", "tool_calls": ["execute_sparql_query"], "finish_reason": "length"},
                       {"request": 1, "turn_in_request": 3, "turn": 3, "seconds": 5.0, "operations": [],
                        "kind": "final", "finish_reason": "stop"}]},
        "writer": {"llm_calls": 2, "model_seconds": 4.5, "token_usage": {"input_tokens": 300, "output_tokens": 30},
                   "tools": ["execute_sparql_update"], "requests": 1, "model_turns": [
                       {"request": 1, "turn_in_request": 1, "turn": 1, "seconds": 3.0, "operations": [5],
                        "kind": "tool_calls", "tool_calls": ["execute_sparql_update"], "finish_reason": "tool_calls"},
                       {"request": 1, "turn_in_request": 2, "turn": 2, "seconds": 1.5, "operations": [],
                        "kind": "final", "finish_reason": "stop"}]},
    }
    return payload


def _agents_trace(tmp_path: Path) -> Path:
    """The lead's messages, and the reader's and the writer's, titled with their agent (delegation.py)."""
    def said(title: str, text: str, **payload) -> dict:
        return {"title": title, "payload": {**payload, "generations": [{"text": text, "tool_calls": []}]}}
    entries = [said("SUT model response", f"lead {turn}", turn=turn) for turn in (1, 2)]
    entries += [said("SUT model response [reader]", f"reader {turn}", turn=turn, agent="reader", request=1)
                for turn in (1, 2, 3)]
    entries += [said("SUT model response", "lead 3", turn=3),
                said("SUT model response [writer]", "writer 2", turn=2, agent="writer", request=1),
                said("SUT model response", "lead 4", turn=4)]
    path = tmp_path / "trace.jsonl"
    path.write_text("\n".join(json.dumps(entry) for entry in entries) + "\n", encoding="utf-8")
    return path


def test_each_agents_turns_stand_under_the_request_it_answers_before_the_calls_they_made(tmp_path):
    """Until 2026-12-17 the timeline held the lead's turns alone: a call made for a request was shown under it, and
    which of the reader's turns made it, or what the reader answered, was not."""
    payload = _agents_payload()
    trace = generate_report.read_trace(_agents_trace(tmp_path))
    assert [message["text"] for message in trace["messages"]] == ["lead 1", "lead 2", "lead 3", "lead 4"]
    assert [(item["agent"], item["turn"]) for item in trace["agent_messages"]] == [
        ("reader", 1), ("reader", 2), ("reader", 3), ("writer", 2)]
    steps = generate_report.timeline(payload, trace)
    assert [(step["type"], step.get("agent"), step.get("tool") or step.get("turn")) for step in steps["steps"]] == [
        ("thinking", "orchestrator", 1), ("call", "orchestrator", "execute_validation"),
        ("thinking", "orchestrator", 2), ("call", "orchestrator", "read_knowledge_graph"),
        ("thinking", "reader", 1), ("call", "reader", "execute_sparql_query"),
        ("thinking", "reader", 2), ("call", "reader", "execute_sparql_query"),
        ("thinking", "reader", 3),
        ("thinking", "orchestrator", 3), ("call", "orchestrator", "write_knowledge_graph"),
        ("thinking", "writer", 1), ("call", "writer", "execute_sparql_update"),
        ("thinking", "writer", 2),
        ("thinking", "orchestrator", 4), ("call", "orchestrator", "apply_graph_to_network"),
    ]
    by_turn = {(step.get("agent"), step.get("turn")): step for step in steps["steps"] if step["type"] == "thinking"}
    assert by_turn[("reader", 3)]["text"] == "reader 3" and by_turn[("reader", 3)]["within"] == "read_knowledge_graph"
    assert by_turn[("writer", 1)]["text"] is None and by_turn[("writer", 2)]["text"] == "writer 2"
    assert by_turn[("orchestrator", 3)]["text"] == "lead 3"
    request = next(step for step in steps["steps"] if step.get("tool") == "write_knowledge_graph")
    assert request["delegation"]["agent"] == "writer" and request["delegation"]["answer"] == "kept 1 write"
    assert steps["turns"] == 4
    assert steps["turns_by_agent"] == {"orchestrator": 4, "reader": 3, "writer": 2}
    assert steps["cut_turns_by_agent"] == {"orchestrator": None, "reader": 1, "writer": 0}
    # The agents' turns are inside their requests' seconds: thinking stays the lead's.
    assert steps["seconds"]["thinking"] == 10.0 and steps["seconds"]["tools"] == 33.0
    html = generate_report.timeline_html(steps)
    assert "<th>Agent</th>" in html and '<tr class="agent-reader">' in html and '<tr class="agent-writer">' in html
    assert "request 1 · turn 2 · tool_calls · execute_sparql_query · <strong>cut at max_tokens</strong>" in html
    assert "request 1 to the writer · 2 model calls · 4.5 s of model time · 1 kept, 1 pending" in html
    assert "rule 10 drops 172.16.2.10" in html
    assert "orchestrator 4 · reader 3 (1 cut at max_tokens) · writer 2" in html
    # One agent: no Agent column.
    assert "<th>Agent</th>" not in generate_report.timeline_html(
        generate_report.timeline(_payload(), {"available": False}))


def test_the_agents_block_says_which_agent_made_each_call_and_each_request():
    block = generate_report.agents_block(_agents_payload())
    assert block["lead"] == "orchestrator" and list(block["agents"]) == ["orchestrator", "reader", "writer"]
    lead, reader, writer = (block["agents"][role] for role in ("orchestrator", "reader", "writer"))
    assert lead["requests_made"] == {"reader": 1, "writer": 1} and lead["calls"] == 4
    assert lead["calls_by_tool"] == {"execute_validation": 1, "read_knowledge_graph": 1, "write_knowledge_graph": 1,
                                     "apply_graph_to_network": 1}
    # A validation that found the fault is not an error.
    assert lead["calls_with_error"] == 0
    assert (reader["requests_answered"], reader["calls"], reader["turns"], reader["cut_turns"]) == (1, 2, 3, 1)
    assert (reader["llm_calls"], reader["input_tokens"], reader["output_tokens"]) == (3, 600, 60)
    assert writer["calls_by_tool"] == {"execute_sparql_update": 1} and writer["calls_by_category"] == {"tool": 1}
    assert [(item["position"], item["agent"], item["request"], item["calls"]) for item in block["requests"]] == [
        (4, "reader", "Read the firewall's rules.", 2), (6, "writer", "Replace rule 10 on firewall.", 1)]
    assert generate_report.agents_block(_payload()) is None
    # A record without the agents' own counts still says who made each call, from its rows.
    older = _delegated_payload()
    assert generate_report.agents_block(older)["agents"]["reader"]["calls"] == 2
    html = generate_report.agents_html(block)
    assert "Agents (who did what)" in html and "Requests, in order" in html and "1 to the reader, 1 to the writer" in html
    assert generate_report.agents_html(None) == ""
    lines = export_results.agent_lines(_agents_payload())
    assert lines[0] == "## Agents"
    assert "| reader | 3 | 3 (1) | 17 s | 600 / 60 | answered 1 | 2 | execute_sparql_query 2 |" in lines
    assert ("| 6 | writer 1 | Replace rule 10 on firewall. | 1 (execute_sparql_update 1) | 2 "
            "| 12 characters; 1 kept, 1 pending |") in lines
    assert export_results.agent_lines(_payload()) == []
    assert export_results._cell("a | b\nc", 5) == "a \\|…"


def test_a_call_made_inside_the_apply_is_timed_once_and_counted_never():
    """apply_graph_to_network reads the devices before compiling; the read is listed,
    with its own seconds, and those seconds are already the apply's."""
    payload = _payload()
    payload["sut_result"]["ani_operations"].insert(6, {
        "operation": "get_running_config", "category": "read", "duration_seconds": 5.5,
        "ok": True, "source": "apply_evidence_refresh"})
    steps = generate_report.timeline(payload, {"available": False})
    split = generate_report.time_by_phase(payload, {"seconds": {"thinking": 40.0}})
    assert split["reading_seconds"] == 3.0 and split["action_seconds"] == 11.0
    assert steps["seconds"]["tools"] == 41.5
    shown = [step for step in steps["steps"] if step.get("source")]
    assert [step["tool"] for step in shown] == ["get_running_config"]
    # Read before the apply, shown after it: it is inside the apply, not a call before it.
    tools = [step.get("tool") for step in steps["steps"] if step["type"] == "call"]
    apply = tools.index("apply_graph_to_network")
    assert tools[apply + 1] == "get_running_config" and shown[0]["within"] == "apply_graph_to_network"
    html = generate_report.timeline_html(steps)
    assert "inside <code>apply_graph_to_network</code> (apply_evidence_refresh)" in html

    from benchmarks.core.sut_client import _operation_counts
    counts = _operation_counts({"ani_operations": [
        {"operation": "apply_graph_to_network", "category": "mutation", "ok": False},
        {"operation": "get_running_config", "category": "read", "ok": True,
         "source": "apply_evidence_refresh"},
        {"operation": "rollback_config", "category": "mutation", "ok": True,
         "source": "apply_compensation_rollback"}]})
    assert (counts.ani_reads, counts.ani_mutations, counts.failed_operations) == (0, 1, 1)


def _prepared_payload(first_turn_operations: list[int]) -> dict:
    """KG_full_context on combined.remove_ip... seed 933279148 (campaign-remove-ip-20261120T085344Z):
    the graph read before the first turn, one write, the graph rebuilt after it, a validation."""
    operations = [
        {"operation": "get_running_config", "category": "read", "duration_seconds": 16.8, "ok": True,
         "source": "knowledge_graph_before_first_turn"},
        {"operation": "get_topology", "category": "read", "duration_seconds": 0.0, "ok": True,
         "source": "knowledge_graph_before_first_turn"},
        {"operation": "update_config", "category": "mutation", "duration_seconds": 1.1, "ok": True},
        {"operation": "get_running_config", "category": "read", "duration_seconds": 15.8, "ok": True,
         "source": "knowledge_graph_after_change"},
        {"operation": "execute_validation", "category": "validation", "duration_seconds": 125.0, "ok": False},
    ]
    turns = [
        {"turn": 1, "seconds": 16.5, "kind": "tool_calls", "finish_reason": "tool_calls",
         "tool_calls": ["update_config"], "operations": first_turn_operations},
        {"turn": 2, "seconds": 3.5, "kind": "tool_calls", "finish_reason": "tool_calls",
         "tool_calls": ["execute_validation"], "operations": [5]},
        {"turn": 3, "seconds": 15.5, "kind": "text", "finish_reason": "length", "tool_calls": [], "operations": []},
    ]
    return {"sut_result": {"ani_operations": operations, "execution": {
        "elapsed_seconds": 224.6, "model_turns": turns,
        # The read is 16.8 s of the 30.9 s the graph took: the rest is the pipeline's stages.
        "knowledge_graph_before_first_turn": {"ok": True, "seconds": 30.9}}}}


@pytest.mark.parametrize("first_turn_operations", [[3, 4], []],
                         ids=["turn 1 wrote", "turn 1 claims no call"])
def test_what_the_subject_read_before_the_first_turn_stands_before_turn_1(first_turn_operations):
    """Until 2026-11-20 the graph read waited for the model's first call and was shown
    inside it ("get_running_config · inside update_config"), and its seconds sat in
    unaccounted."""
    payload = _prepared_payload(first_turn_operations)
    steps = generate_report.timeline(payload, {"available": False})
    shown = [(step["type"], step.get("tool") or step.get("turn"), step.get("within"),
              step.get("before_first_turn", False)) for step in steps["steps"]]
    assert shown[:3] == [
        ("call", "get_running_config", None, True),
        ("call", "get_topology", None, True),
        ("thinking", 1, None, False),
    ]
    # The rebuild after the write still sits inside the write that triggered it.
    assert ("call", "get_running_config", "update_config", False) in shown

    seconds = steps["seconds"]
    assert seconds["before_first_turn"] == 30.9 and seconds["tools"] == pytest.approx(126.1)
    assert seconds["thinking"] == pytest.approx(35.5)
    # What is left is the rebuild after the write: 224.6 - 35.5 - 126.1 - 30.9.
    assert seconds["unaccounted"] == pytest.approx(32.1)
    split = generate_report.time_by_phase(payload, steps)
    assert split["before_first_turn_seconds"] == 30.9
    assert split["unaccounted_seconds"] == pytest.approx(32.1)

    html = generate_report.timeline_html(steps)
    assert ("<code>get_running_config</code> · by the subject, before the model's first turn "
            "(knowledge_graph_before_first_turn)") in html
    assert "inside <code>update_config</code> (knowledge_graph_before_first_turn)" not in html
    assert "inside <code>update_config</code> (knowledge_graph_after_change)" in html
    assert "before the first turn (subject)" in html


@pytest.mark.parametrize("execution,operations,expected", [
    # KG_subgraph_context: its block covers the validation and the graph build the other reports.
    ({"knowledge_graph_before_first_turn": {"seconds": 29.8},
      "knowledge_subgraph_before_first_turn": {"seconds": 96.1}}, [], 96.1),
    # No block recorded: the rows' own durations.
    ({}, [{"operation": "get_topology", "source": "configurations_before_first_turn", "duration_seconds": 0.1},
          {"operation": "get_running_config", "source": "configurations_before_first_turn",
           "duration_seconds": 2.4}], 2.5),
    # A subject that prepares nothing, or rows another call made.
    ({}, [{"operation": "get_running_config", "source": "apply_evidence_refresh", "duration_seconds": 5.5}], None),
])
def test_the_preparation_is_the_subjects_own_record_first(execution, operations, expected):
    assert generate_report.before_first_turn_seconds(execution, operations) == expected


def test_a_subject_that_prepares_nothing_shows_no_preparation_line():
    steps = generate_report.timeline(_payload(), {"available": False})
    assert steps["seconds"]["before_first_turn"] is None
    assert not any(step.get("before_first_turn") for step in steps["steps"])
    assert "before the first turn (subject)" not in generate_report.timeline_html(steps)
    assert generate_report.time_by_phase(_payload(), steps)["before_first_turn_seconds"] is None


def test_a_turn_cut_at_max_tokens_is_counted_and_marked():
    payload = _payload()
    payload["sut_result"]["execution"]["model_turns"] = [
        {"turn": 1, "seconds": 350.0, "kind": "no_action", "content_chars": 27_000, "finish_reason": "length",
         "tool_calls": [], "operations": [], "error": "neither ANI tool calls nor a final status object"},
        {"turn": 2, "seconds": 12.0, "kind": "tool_calls", "content_chars": 0, "finish_reason": "tool_calls",
         "tool_calls": ["get_running_config"], "operations": [1], "error": None},
    ]
    steps = generate_report.timeline(payload, {"available": False})
    thinking = [step for step in steps["steps"] if step["type"] == "thinking"]
    assert [step["finish_reason"] for step in thinking] == ["length", "tool_calls"]
    assert steps["cut_turns"] == 1
    html = generate_report.timeline_html(steps)
    assert html.count("<strong>cut at max_tokens</strong>") == 1
    assert "finish_reason tool_calls" not in html       # an ordinary end is not called out

    # Turns recorded before finish_reason was kept: unknown, not "none cut".
    for turn in payload["sut_result"]["execution"]["model_turns"]:
        del turn["finish_reason"]
    old = generate_report.timeline(payload, {"available": False})
    assert old["cut_turns"] is None
    assert "not recorded (finish_reason is kept from 2026-10-27 on)" in generate_report.timeline_html(old)


def test_tokens_block_says_when_the_subject_recorded_nothing():
    block = generate_report.tokens_block(_payload())
    assert block["recorded"] is True and block["total_tokens"] == 1050 and block["output_tokens_per_call"] == 10.0
    silent = _payload()
    silent["operation_counts"] = {"input_tokens": None, "output_tokens": None, "llm_calls": 5}
    assert generate_report.tokens_block(silent)["recorded"] is False


def test_validation_block_counts_the_public_validations_and_their_failures():
    block = generate_report.validation_block(_payload(), {})
    assert block["public_validations"] == 2
    assert block["public_validations_failed"] == 1
    assert block["last_public_validation_passed"] is True


def test_report_information_names_every_sheet_item_once():
    document = {"tokens": {"recorded": True, "total_tokens": 1050}, "validation": {"public_validations_failed": 1},
                "operation_counts": {"containerlab_reads": 1, "containerlab_mutations": 1, "sut_validations": 2},
                "timeline": {"steps": [{"type": "call", "ok": True}, {"type": "call", "ok": False},
                                       {"type": "thinking", "reasoning": "x"}],
                             "budget": {"exhausted": False}},
                "knowledge_graph": {"summary": {"calls": 3}}, "run": {"success": True},
                "time_by_phase": {"reflection_seconds": 1.0, "note": "n"}}
    rows = generate_report.report_information(document)
    assert len(rows) == len(generate_report.REPORT_INFORMATION_ITEMS) == 13
    assert [row["item"] for row in rows] == [item for item, _ in generate_report.REPORT_INFORMATION_ITEMS]
    assert rows[1]["value"] == "1 of 2 succeeded"
    assert rows[6]["value"] == 4
    assert rows[12]["value"] == "1 turns carry a reasoning span"


def test_split_trace_cuts_by_kind_and_stores_prompts_as_what_they_appended(tmp_path):
    lines = [
        {"title": "SUT received public A2A task", "payload": {"scenario_id": "x"}},
        {"title": "SUT prompt to model", "payload": {"turn": "1", "prompts": ["System: hello\nHuman: fix it"]}},
        {"title": "SUT model response", "payload": {"turn": "1", "text": "calling"}},
        {"title": "ANI update_config", "payload": {"arguments": {"device": "leaf1"}}},
        {"title": "ANI update_config result", "payload": {"ok": True}},
        {"title": "SUT prompt to model", "payload": {"turn": "2", "prompts": ["System: hello\nHuman: fix it\nAI: calling\nTool: ok"]}},
        {"title": "SUT prompt to model", "payload": {"turn": "3", "prompts": ["a different context"]}},
    ]
    source = tmp_path / "trace.jsonl"
    source.write_text("\n".join(json.dumps(line) for line in lines) + "\nnot json\n", encoding="utf-8")
    index = export_results.split_trace(source, tmp_path / "split")
    assert index["files"] == {"task.jsonl": 1, "prompts.jsonl": 3, "model_messages.jsonl": 1,
                              "ani_operations.jsonl": 2, "other.jsonl": 1}
    prompts = [json.loads(line) for line in (tmp_path / "split" / "prompts.jsonl").read_text().splitlines()]
    assert prompts[0]["seq"] == 1 and prompts[0]["payload"]["prompts"] == ["System: hello\nHuman: fix it"]
    assert prompts[1]["payload"] == {"turn": "2", "prompt_chars": len(lines[5]["payload"]["prompts"][0]), "continues_previous": True,
                                     "appended": "\nAI: calling\nTool: ok"}
    assert prompts[0]["payload"]["prompts"][0] + prompts[1]["payload"]["appended"] == lines[5]["payload"]["prompts"][0]
    assert prompts[2]["payload"]["prompts"] == ["a different context"]   # a restart is stored in full
    operations = [json.loads(line) for line in (tmp_path / "split" / "ani_operations.jsonl").read_text().splitlines()]
    assert [entry["seq"] for entry in operations] == [3, 4]
    other = json.loads((tmp_path / "split" / "other.jsonl").read_text())
    assert other == {"seq": 7, "raw": "not json"}
    assert json.loads((tmp_path / "split" / "index.json").read_text())["lines"] == 8


def test_split_trace_replaces_an_earlier_split(tmp_path):
    source = tmp_path / "trace.jsonl"
    source.write_text(json.dumps({"title": "SUT prompt to model", "payload": {"turn": "1", "prompts": ["p"]}}) + "\n")
    target = tmp_path / "split"
    export_results.split_trace(source, target)
    assert (target / "prompts.jsonl").exists()
    source.write_text(json.dumps({"title": "ANI get_routes", "payload": {}}) + "\n")
    export_results.split_trace(source, target)
    assert not (target / "prompts.jsonl").exists() and (target / "ani_operations.jsonl").exists()


def test_testbed_of_follows_the_experiment_binding():
    assert export_results.testbed_of("connectivity.remove_ip.high.m2") == "sme01-small"
    assert export_results.testbed_of("qos.link_impairment.high.m1") == "sme01-small"
    assert export_results.testbed_of("dhcp_dns.dhcp_provisioning.high.m3") == "sme01-dns"
    assert export_results.testbed_of("filtering.zone_policy_enforcement.high.m1") == "sme01-fw"
    assert export_results.testbed_of("qos.wan_shaping_policy_repair.high.m4") == "sme01-qos"
    assert export_results.testbed_of("qos.assured_bandwidth.m1") == "sme01-qos-greenfield"
    assert export_results.testbed_of("unknown.family.m1") == ""


def _langchain_trace(tmp_path: Path) -> Path:
    entries = [
        {"title": "SUT received public A2A task", "payload": {"scenario_id": "x"}},
        {"title": "SUT prompt to model", "payload": {"turn": 1, "prompts": ["p"]}},
        {"title": "SUT model response", "payload": {"turn": 1, "generations": [{
            "text": "", "content": [{"type": "thinking", "thinking": "look at leaf1"}],
            "reasoning_content": "look at leaf1",
            "tool_calls": [{"name": "get_state", "args": {}, "id": "a", "type": "tool_call"},
                           {"name": "update_config", "args": {}, "id": "b", "type": "tool_call"},
                           {"name": "update_config", "args": {}, "id": "c", "type": "tool_call"}]}]}},
        {"title": "SUT prompt to model", "payload": {"turn": 2, "prompts": ["pp"]}},
        {"title": "SUT model response", "payload": {"turn": 2, "generations": [{
            "text": "done", "content": [{"type": "text", "text": "done"}], "tool_calls": []}]}},
    ]
    path = tmp_path / "trace.jsonl"
    path.write_text("\n".join(json.dumps(entry) for entry in entries) + "\n", encoding="utf-8")
    return path


def test_the_baseline_trace_yields_turns_with_reasoning_and_matched_operations(tmp_path):
    trace = generate_report.read_trace(_langchain_trace(tmp_path))
    assert [message["turn"] for message in trace["messages"]] == [1, 2]
    assert trace["messages"][0]["reasoning"] == "look at leaf1"
    assert trace["messages"][0]["tool_calls"] == ["get_state", "update_config", "update_config"]
    assert trace["messages"][1]["text"] == "done" and trace["messages"][1]["reasoning"] is None
    payload = {"sut_result": {"execution": {"elapsed_seconds": 50.0},
                              # the repeated update_config was refused before the ANI
                              "ani_operations": [{"operation": "get_state", "category": "read", "duration_seconds": 1.0, "ok": True},
                                                 {"operation": "update_config", "category": "mutation", "duration_seconds": 2.0, "ok": True}]}}
    steps = generate_report.timeline(payload, trace)
    assert steps["turns"] == 2 and steps["turns_source"].startswith("trace (inferred")
    assert [(step["type"], step.get("tool") or step.get("turn")) for step in steps["steps"]] == [
        ("thinking", 1), ("call", "get_state"), ("call", "update_config"), ("thinking", 2)]
    assert steps["steps"][0]["reasoning"] == "look at leaf1"
    assert steps["seconds"]["thinking"] is None and steps["seconds"]["unaccounted"] == 47.0
    split = generate_report.time_by_phase(payload, steps)
    assert split["reflection_seconds"] is None and "recorded no turn timing" in split["note"]
    assert split["unaccounted_seconds"] == 47.0


def test_recorded_turns_win_over_the_trace(tmp_path):
    trace = generate_report.read_trace(_langchain_trace(tmp_path))
    payload = {"sut_result": {"execution": {"elapsed_seconds": 50.0,
                                            "model_turns": [{"turn": 1, "seconds": 4.0, "kind": "tool_calls",
                                                             "tool_calls": ["get_state"], "operations": [1]}]},
                              "ani_operations": [{"operation": "get_state", "category": "read", "duration_seconds": 1.0, "ok": True}]}}
    steps = generate_report.timeline(payload, trace)
    assert steps["turns_source"].startswith("record") and steps["seconds"]["thinking"] == 4.0
    assert steps["steps"][0]["reasoning"] == "look at leaf1"    # the words still come from the trace


def test_device_configuration_summary_reads_the_judge_manifest():
    payload = {"device_configurations": {
        "directory": "/runs/x/devices/plate-1",
        "snapshots": {label: {"ok": True, "devices": {"leaf1": {"kind": "nokia_srlinux", "ok": True, "file": f"leaf1/{label}.txt"},
                                                       "host1": {"kind": "linux", "ok": label != "after_sut", "file": f"host1/{label}.txt"}}}
                      for label in ("healthy", "before_sut", "after_sut")},
        "changes": {"healthy_to_before_sut": {"leaf1": {"lines_added": 1, "lines_removed": 1, "file": "leaf1/healthy_to_before_sut.diff"}},
                    "before_sut_to_after_sut": {"leaf1": {"lines_added": 2, "lines_removed": 1, "file": "leaf1/before_sut_to_after_sut.diff"}}},
        "changed_by_sut": ["leaf1"], "note": "n"}}
    block = generate_report.device_configuration_summary(payload)
    assert block["available"] is True and block["changed_by_sut"] == ["leaf1"]
    assert block["snapshots_taken"] == ["after_sut", "before_sut", "healthy"] and block["snapshots_failed"] == []
    leaf, host = block["devices"][1], block["devices"][0]
    assert leaf["device"] == "leaf1" and leaf["changed_by_fault"] and leaf["changed_by_sut"] and leaf["sut_change"]["lines_added"] == 2
    assert host["device"] == "host1" and not host["changed_by_sut"] and host["snapshots"]["after_sut"] is False
    html = generate_report.device_configurations_html(block)
    assert "yes (+2 -1)" in html and "after_sut (failed)" in html
    assert generate_report.device_configuration_summary({})["available"] is False
    assert "no device snapshots" in generate_report.device_configurations_html(
        generate_report.device_configuration_summary({}))


def test_tools_given_reads_the_split_record_and_names_the_two_older_cases():
    split = {"provenance": {"sut_identity": "tool-kg", "model_parameters": {"tool_sets": ["generic_read", "generic_write"]}},
             "sut_result": {"graph_tool_access": {"tool_sets": ["generic_read", "generic_write"],
                                                  "tools": {"generic_read": ["list_nodes", "get_node"], "generic_write": ["merge_node"]},
                                                  "apply_tool": True}}}
    lines = export_results.tools_given(split)
    assert lines[0] == "* tool sets: generic_read, generic_write"
    assert "* generic_read: `list_nodes`, `get_node`" in lines and "* apply_graph_to_network: offered" in lines
    before = {"provenance": {"sut_identity": "tool-kg-based-agentic-ai", "model_parameters": {}}, "sut_result": {}}
    assert "predates the tool-set split" in export_results.tools_given(before)[0]
    baseline = {"provenance": {"sut_identity": "langchain-agent", "model_parameters": {}}, "sut_result": {}}
    assert export_results.tools_given(baseline)[0].startswith("* no graph tools")


def _layer_record() -> dict:
    """A kg_layer_agentic_ai episode: L2 at app1, a refused hop, L3 at app1, one write."""
    sequence = [
        {"step": 1, "tool": "read_l2", "layer": "L2", "kind": "entry", "device": "app1", "node": None, "ok": True},
        {"step": 2, "tool": "read_l3", "layer": "L3", "kind": "hop", "device": "app1",
         "node": "Route_app1_default", "ok": False, "refused": "unreached"},
        {"step": 3, "tool": "read_l3", "layer": "L3", "kind": "entry", "device": "app1", "node": None, "ok": True},
        {"step": 4, "tool": "write_l2", "layer": "L2", "kind": "write", "device": "app1",
         "node": "L2_app1_eth1", "action": "set_node_property", "ok": True},
    ]
    layers = ["L1", "L2", "L3", "L4", "QoS", "services"]
    return {"sut_result": {"graph_layer": {
        "order": ["L2", "L3", "L2"], "first_layer": "L2",
        "entries_by_device": {"app1": ["L2", "L3"]}, "first_visits_in_order": {"app1": True},
        "reads_by_layer": {layer: {"L2": 1, "L3": 1}.get(layer, 0) for layer in layers},
        "writes_by_layer": {layer: {"L2": 1}.get(layer, 0) for layer in layers},
        "refused_by_kind": {"withdrawn": 0, "unreached": 1, "wrong_layer": 0},
        "sequence": sequence}}}


def test_the_layer_walk_is_reported_in_the_order_the_layers_were_visited():
    record = _layer_record()
    walk = generate_report.layer_walk(record)
    assert walk["order"] == ["L2", "L3", "L2"] and len(walk["sequence"]) == 4

    rows = generate_report.layer_walk_rows(walk)
    assert rows["layer order"] == "L2 → L3 → L2"
    assert rows["layers entered, by device"] == "app1: L2 → L3"
    assert "L2 1/1" in rows["layer reads / writes"] and rows["layer refusals"] == "unreached 1"
    html = generate_report.layer_walk_html(walk)
    assert "<h2>Layer walk</h2>" in html and "refused: unreached" in html

    lines = export_results.layer_walk_lines(record)
    assert lines[0] == "## Layer walk"
    assert "| layers in the order visited | L2 → L3 → L2 |" in lines
    assert "| first entries into L1-L4 bottom-up | app1: yes |" in lines
    assert "2. `read_l3` hop Route_app1_default — refused (unreached)" in lines
    assert "4. `write_l2` write set_node_property L2_app1_eth1" in lines


def test_a_subject_without_layer_tools_has_no_layer_walk():
    assert generate_report.layer_walk({"sut_result": {}}) is None
    assert generate_report.layer_walk_rows(None) == {} and generate_report.layer_walk_html(None) == ""
    assert export_results.layer_walk_lines({"sut_result": {}}) == []


NS = "http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#"


def _guided() -> dict:
    """Two pointers; both nodes reached after them; only the first then written."""
    return {"pointers": 2, "reached": 2,
            "pointer_log": [{"operation": "get_node", "node": "L3Address_10_255_0_4",
                             "via": "Route_leaf2_x", "relation": "routeNextHop"},
                            {"operation": "get_node", "node": "Subnet_10_10_20_0_24",
                             "via": "L3Address_10_10_20_1", "relation": "ipBelongsToSubnet"}],
            "reached_log": [{"operation": "get_neighbors", "node": "L3Address_10_255_0_4",
                             "via": "Route_leaf2_x"},
                            {"operation": "get_neighbors", "node": "Subnet_10_10_20_0_24",
                             "via": "L3Address_10_10_20_1"}]}


def _writes() -> list[dict]:
    return [
        # Accepted, and names the first guided node as a value: it counts.
        {"operation": "update_node", "ok": True, "arguments": {
            "node_id": f"{NS}Route_leaf2_x", "properties": {"routeNextHop": f"{NS}L3Address_10_255_0_4"}}},
        # Refused: an attempt is not a write.
        {"operation": "update_node", "ok": False, "arguments": {"node_id": f"{NS}Subnet_10_10_20_0_24"}},
        # A read naming the second node is not a write either.
        {"operation": "get_node", "ok": True, "arguments": {"node_id": f"{NS}Subnet_10_10_20_0_24"}},
        # A longer name that merely starts like the node does not count.
        {"operation": "update_node", "ok": True, "arguments": {"node_id": f"{NS}Subnet_10_10_20_0_24_old"}},
    ]


def test_the_walk_the_refusals_guided_is_reported_with_the_nodes_then_written():
    """pistes_e17 B4: 7 of the 19 successes E16 gained wrote a node the router had
    pointed at, and no report showed `guided`."""
    record = _layer_record()
    record["sut_result"]["graph_layer"].update(reached=12, guided=_guided())
    record["sut_result"]["ani_operations"] = _writes()
    walk = generate_report.layer_walk(record)
    assert walk["reached"] == 12
    assert walk["guided"]["written"] == ["L3Address_10_255_0_4"]
    rows = generate_report.layer_walk_rows(walk)
    assert rows["nodes reached"] == "12"
    assert rows["guided by refusals"] == (
        "2 pointer(s); 2 node(s) reached after one, 1 then named by an accepted write: "
        "L3Address_10_255_0_4 [written] (via Route_leaf2_x), "
        "Subnet_10_10_20_0_24 (via L3Address_10_10_20_1)")
    lines = export_results.layer_walk_lines(record)
    assert "| nodes reached | 12 |" in lines
    assert any(line.startswith("| guided by refusals | 2 pointer(s)") for line in lines)


def test_the_hop_walk_is_reported_with_its_refusals_and_guided_walk():
    record = {"sut_result": {"ani_operations": _writes(), "graph_hop": {
        "entry_label": "VirtualMachine", "reached": 40, "refused": 5,
        "refused_by_kind": {"withdrawn": 0, "unreached": 4, "unread": 1},
        "refusals": [], "guided": _guided()}}}
    walk = generate_report.hop_walk(record)
    assert walk["refused_by_kind"]["unread"] == 1
    rows = generate_report.hop_walk_rows(walk)
    assert rows["nodes reached"] == "40"
    assert rows["hop refusals"] == "unreached 4, unread 1"
    assert "1 then named by an accepted write" in rows["guided by refusals"]
    lines = export_results.hop_walk_lines(record)
    assert lines[0] == "## Hop walk"
    assert "| refused | unreached 4, unread 1 |" in lines
    # The record is in the run summary the HTML report renders from.
    assert generate_report.run_summary(record)["hop_walk"] == walk


def test_tool_kg_write_refusals_are_reported_apart_from_the_write_count():
    record = {"sut_result": {"graph_writes": {
        "refused": 3, "refused_by_kind": {"retired": 1, "unread": 2}, "refusals": []}}}
    refusals = generate_report.write_refusals(record)
    assert generate_report.write_refusal_rows(refusals) == {
        "graph writes refused": "retired 1, unread 2"}
    assert export_results.write_refusal_lines(record) == [
        "## Graph writes refused before they ran", "", "retired 1, unread 2.", ""]
    none = {"sut_result": {"graph_writes": {"refused": 0, "refused_by_kind": {"retired": 0, "unread": 0}}}}
    assert generate_report.write_refusal_rows(generate_report.write_refusals(none)) == {
        "graph writes refused": "none"}


def test_a_record_before_the_hints_says_so_and_other_subjects_show_nothing():
    walk = generate_report.hop_walk({"sut_result": {"graph_hop": {
        "reached": 3, "refused_by_kind": {"unreached": 1}}}})
    assert walk["guided"] is None
    assert generate_report.hop_walk_rows(walk)["guided by refusals"] == (
        "not recorded (the record predates the hints)")
    baseline = {"sut_result": {"ani_operations": []}}
    assert generate_report.hop_walk(baseline) is None and generate_report.write_refusals(baseline) is None
    assert generate_report.hop_walk_rows(None) == {} and generate_report.write_refusal_rows(None) == {}
    assert export_results.hop_walk_lines(baseline) == [] and export_results.write_refusal_lines(baseline) == []
