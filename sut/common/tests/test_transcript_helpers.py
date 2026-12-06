"""The transcript helpers of `sut/common/self_execute.py` the LangChain base still uses.

`v2_agent.KeepRecentReads` stubs older reads with `_elide_older_reads`, and the tool calls of
a reply are read with `messages.tool_call_parts`. These tests were part of the golden tests of
the shared `self_execute` loop, which drove the graph subjects removed on 2026-11-30.
"""
from __future__ import annotations

import json
from typing import Any


def test_a_tool_call_with_an_empty_argument_string_is_a_call_with_no_argument():
    """A provider serialises a call of a tool that takes no argument as an empty string
    (vLLM does, for `apply_graph_to_network`). That is the empty object, not broken JSON:
    main04 kg_constraint_v2 combined wrong_routing_table + dhcp_provisioning +
    vlan_misconfiguration m1 ended at turn 60 on such a call, after the same tool had run
    112 times with `{}`. Broken JSON is still refused."""
    from sut.common.messages import ModelActionError, tool_call_parts

    for blank in ("", "   ", "\n"):
        call = {"id": "c1", "type": "function",
                "function": {"name": "apply_graph_to_network", "arguments": blank}}
        assert tool_call_parts(call) == ("apply_graph_to_network", {}, "c1"), repr(blank)
    try:
        tool_call_parts({"id": "c2", "function": {"name": "get_state", "arguments": "{"}})
    except ModelActionError as exc:
        assert "invalid JSON arguments" in str(exc)
    else:
        raise AssertionError("broken JSON arguments must still be refused")


def test_the_character_budget_walks_back_from_the_last_answer_and_never_restores_a_stub():
    from sut.common.self_execute import _elide_older_reads

    def answer(call_id: str, size: int) -> list[dict[str, Any]]:
        return [{"role": "assistant", "tool_calls": [{"id": call_id, "function": {"name": "get_state",
                                                                                   "arguments": "{}"}}]},
                {"role": "tool", "tool_call_id": call_id, "content": "x" * size}]

    def stubbed(messages: list[dict[str, Any]]) -> list[bool]:
        return ['"elided": true' in message["content"] for message in messages if message["role"] == "tool"]

    messages = [{"role": "system", "content": "s"}]
    for index in range(4):
        messages += answer(f"c{index}", 100)
    elided: set[int] = set()
    assert _elide_older_reads(messages, elided, None, keep_chars=250) == (2, 200)
    assert stubbed(messages) == [True, True, False, False]
    # A newer, smaller answer leaves room the older stubs do not get back.
    messages += answer("c4", 10)
    assert _elide_older_reads(messages, elided, None, keep_chars=250) == (0, 0)
    assert stubbed(messages) == [True, True, False, False, False]
    # The answer to the last turn stays whole above the budget; the next turn stubs it.
    large = [{"role": "system", "content": "s"}, *answer("c0", 100), *answer("c1", 500)]
    assert _elide_older_reads(large, set(), None, keep_chars=250) == (1, 100)
    assert stubbed(large) == [True, False]
    large += [{"role": "assistant", "content": "thinking"}]
    assert _elide_older_reads(large, {2}, None, keep_chars=250) == (1, 500)
    # With both rules a result stays whole only if each keeps it.
    small = [{"role": "system", "content": "s"}]
    for index in range(5):
        small += answer(f"c{index}", 10)
    assert _elide_older_reads(small, set(), 2, keep_chars=1000) == (3, 30)


def test_an_elided_entry_keeps_its_unattached_nodes():
    """E19 kg_constraint zone_policy.m1: the orphan ruleset the repair needed was listed
    under the firewall entry's `unattached`, and elided by the time the pair was recreated.
    The stub keeps those nodes by ID, class and name, in a device entry's shape (a list of
    devices) and a layer entry's (one object)."""
    from sut.common.self_execute import _elide_older_reads

    orphan = {"node_id": "http://x#FWRuleset_firewall_TRUST-UNTRUST", "class": "FirewallRuleset",
              "name": "TRUST-UNTRUST", "properties": {"rulesetDefaultAction": "drop"}}
    device_entry = {"ok": True, "operation": "get_node",
                    "result": [{"node_id": "http://x#OS_VyOS_firewall", "links": "x" * 300,
                                "unattached": [orphan]}]}
    layer_entry = {"ok": True, "operation": "read_l4",
                   "result": {"layer": "L4", "nodes": [], "unattached": [orphan]}}
    plain = {"ok": True, "operation": "get_state", "nodes": ["x" * 300]}

    def call(call_id: str, name: str) -> dict[str, Any]:
        return {"id": call_id, "type": "function", "function": {"name": name, "arguments": "{}"}}

    messages = [
        {"role": "assistant", "content": "", "tool_calls": [
            call("a", "get_node"), call("b", "read_l4"), call("c", "get_state"), call("d", "get_state")]},
        {"role": "tool", "tool_call_id": "a", "content": json.dumps(device_entry)},
        {"role": "tool", "tool_call_id": "b", "content": json.dumps(layer_entry)},
        {"role": "tool", "tool_call_id": "c", "content": json.dumps(plain)},
        {"role": "tool", "tool_call_id": "d", "content": json.dumps(plain)},
    ]
    count, _chars = _elide_older_reads(messages, set(), keep=1)

    assert count == 3
    compact = {"node_id": orphan["node_id"], "class": "FirewallRuleset", "name": "TRUST-UNTRUST"}
    for index in (1, 2):
        stub = json.loads(messages[index]["content"])
        assert stub["elided"] is True and stub["unattached"] == [compact]
        assert "unattached nodes are kept" in stub["note"]
    assert "unattached" not in json.loads(messages[3]["content"]), "an answer with none keeps none"
    assert json.loads(messages[4]["content"]) == plain, "the most recent read stays whole"
