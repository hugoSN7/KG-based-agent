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
