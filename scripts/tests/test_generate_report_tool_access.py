"""The report says which knowledge-graph tools the subject was given."""
from __future__ import annotations

from scripts.generate_report import tool_access, tool_access_rows


def test_the_selection_and_its_tools_come_from_the_result() -> None:
    payload = {
        "provenance": {"model_parameters": {"tool_sets": ["generic_read"]}},
        "sut_result": {"graph_tool_access": {
            "tool_sets": ["generic_read"],
            "tools": {"generic_read": ["list_nodes", "get_node"]},
            "graph_tools": ["list_nodes", "get_node"],
            "apply_tool": False,
        }},
    }
    access = tool_access(payload)

    assert access == {
        "tool_sets": ["generic_read"],
        "tools": {"generic_read": ["list_nodes", "get_node"]},
        "graph_tools": ["list_nodes", "get_node"],
        "apply_tool": False,
        "graph_only": None,
    }
    rows = tool_access_rows(access)
    assert rows["tool sets"] == "generic_read"
    assert "<code>get_node</code>" in rows["· generic_read"]
    assert "not offered" in rows["apply_graph_to_network"]
    # A result recorded before the subjects said whether the writes were withdrawn
    # gets no row rather than a guess.
    assert "direct device writes" not in rows


def test_graph_only_is_read_from_the_surface_and_shown() -> None:
    def payload(surface, parameter):
        return {
            "provenance": {"model_parameters": {"tool_sets": ["generic_write"], "graph_only": parameter}},
            "sut_result": {"graph_tool_access": {"tool_sets": ["generic_write"], "apply_tool": True,
                                                 **({} if surface is None else {"graph_only": surface})}},
        }

    withdrawn = tool_access(payload(True, True))
    assert withdrawn["graph_only"] is True
    assert "withdrawn: graph only" in tool_access_rows(withdrawn)["direct device writes"]
    offered = tool_access(payload(False, False))
    assert offered["graph_only"] is False
    assert "<code>update_object</code>" in tool_access_rows(offered)["direct device writes"]
    # The subject's statement of its surface wins; the recorded parameter is the fallback.
    assert tool_access(payload(None, True))["graph_only"] is True


def test_a_recorded_selection_without_the_subject_report_is_still_shown() -> None:
    access = tool_access({"provenance": {"model_parameters": {"tool_sets": ["domain_read"]}}})
    assert access["tool_sets"] == ["domain_read"] and access["graph_tools"] is None


def test_a_subject_without_tool_sets_has_no_tool_access() -> None:
    assert tool_access({"provenance": {"model_parameters": {"model": "m"}}, "sut_result": {}}) is None
    assert tool_access_rows(None) == {}


def test_a_request_to_a_specialist_is_a_graph_call_whatever_its_name() -> None:
    from scripts.generate_report import knowledge_graph_calls

    rows = [{"operation": name, "category": "tool", "ok": True, "duration_seconds": 1.0,
             "delegation": {"agent": agent, "operations": []}}
            for name, agent in (("read_qos", "qos"), ("read_routing", "routing"), ("read_knowledge_graph", "reader"))]
    rows.append({"operation": "read_qos", "category": "tool", "ok": True, "duration_seconds": 1.0})
    calls = knowledge_graph_calls({"sut_result": {"ani_operations": rows}})
    # kg_layer_agentic_ai's read_qos, which no agent answered, stays a graph read.
    assert [call["kind"] for call in calls] == ["graph_call", "graph_call", "graph_call", "graph_read"]


def test_a_sparql_update_and_an_apply_are_shown_as_kg_sparql_full_records_them() -> None:
    from scripts.generate_report import call_step, kg_call_kind, sparql_cell

    assert kg_call_kind("execute_sparql_update", "tool") == "graph_write"
    assert kg_call_kind("search_sparql_update_examples", "tool") == "graph_read"
    write = call_step(3, {"operation": "execute_sparql_update", "category": "tool", "ok": False,
                          "arguments": {"sparql_update": "DELETE DATA { :a :b 1 }"},
                          "graph_write": {"update": "DELETE DATA { :a :b 1 }", "kind": "no_change",
                                          "refusal": "the update changes nothing", "shacl": None}})
    cell = sparql_cell(write)
    assert "DELETE DATA { :a :b 1 }" in cell and "refused (no_change)" in cell
    applied = call_step(4, {"operation": "apply_graph_to_network", "category": "tool", "ok": False,
                            "arguments": {"dry_run": False},
                            "graph_apply": {"outcome": "compiler_refused", "dry_run": False,
                                            "kinds": {"not_expressible": 2}, "commands": None}})
    assert "application: compiler_refused" in sparql_cell(applied)
    assert "not_expressible ×2" in sparql_cell(applied)
