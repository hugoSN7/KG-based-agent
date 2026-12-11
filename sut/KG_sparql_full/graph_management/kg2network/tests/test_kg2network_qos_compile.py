"""Compiler seam tests for complete-graph HTB leaf reconciliation."""
from __future__ import annotations

from pathlib import Path

import pytest

from sut.KG_sparql_full.graph_management.kg2network import GraphContext, diff, load, render
from sut.KG_sparql_full.graph_management.kg2network.compile import compile_delta

from .test_kg2network_qos_reconcile import (
    _class_line, _graph, _infra, _root_line, _rule,
)
from .qos_evidence_fixture import fixture_qos_evidence

CORPUS = (Path(__file__).resolve().parents[4]
          / "kg_constraint_agentic_ai")


def _compile(before: str, after: str, kinds: dict[str, str]):
    old, new = _graph(before), _graph(after)
    old_ctx = GraphContext(old, kinds=kinds)
    new_ctx = GraphContext(new, kinds=kinds)
    return compile_delta(
        diff(old, new), old_ctx, new_ctx,
        qos_evidence=fixture_qos_evidence(old_ctx, new_ctx))


@pytest.mark.parametrize(("old_rule", "new_rule", "old_line", "new_line"), [
    (
        _rule("A", rate="2Mbit", prefix="10.10.10.0/24"),
        _rule("A", rate="8Mbit", prefix="10.10.10.0/24"),
        _class_line("eth2", "1:10", "2Mbit"),
        _class_line("eth2", "1:10", "8Mbit"),
    ),
    (
        _rule("A", rate="5Mbit", class_ceiling="8Mbit",
              prefix="10.10.10.0/24"),
        _rule("A", rate="5Mbit", class_ceiling="9Mbit",
              prefix="10.10.10.0/24"),
        _class_line("eth2", "1:10", "5Mbit", ceiling="8Mbit"),
        _class_line("eth2", "1:10", "5Mbit", ceiling="9Mbit"),
    ),
    (
        _rule("A", rate="5Mbit", priority="1",
              prefix="10.10.10.0/24"),
        _rule("A", rate="5Mbit", priority="7",
              prefix="10.10.10.0/24"),
        _class_line("eth2", "1:10", "5Mbit", priority="1"),
        _class_line("eth2", "1:10", "5Mbit", priority="7"),
    ),
], ids=["rate", "class-ceiling", "class-priority"])
def test_real_two_context_compile_claims_class_only_edits_without_filter_noise(
        old_rule: str, new_rule: str, old_line: str, new_line: str) -> None:
    base = _infra("wan1", "eth2")
    plan = _compile(base + old_rule, base + new_rule, {"wan1": "linux"})
    assert plan.commands == []
    assert len(plan.mutations) == 1 and plan.commits == []
    assert plan.unrepresentable == []
    mutation = plan.mutations[0]
    assert mutation.forward == (new_line,)
    assert mutation.rollback == (old_line,)
    assert "tc filter" not in new_line + old_line
    assert plan.to_ani()["changes"] == [{
        "target": "wan1",
        "commands": [new_line],
        "rollback_commands": [old_line],
        "reason": "replace the complete HTB leaf class 1:10 on eth2",
    }]


def test_actual_scn_1a087_priority_swap_stays_one_to_one_per_native_seat() -> None:
    scenario = "scn_1a08739aba271d386445b3be"
    if not (CORPUS / "faulty_graph" / scenario).is_dir():
        pytest.skip(f"optional corpus fixture is not present: {CORPUS / 'faulty_graph' / scenario}")
    faulty = load(CORPUS / "faulty_graph" / scenario)
    resolved = load(CORPUS / "resolv_graph" / scenario)
    old_ctx = GraphContext(faulty, kinds={"wan1": "linux"})
    new_ctx = GraphContext(resolved, kinds={"wan1": "linux"})
    plan = compile_delta(
        diff(faulty, resolved), old_ctx, new_ctx,
        qos_evidence=fixture_qos_evidence(old_ctx, new_ctx))
    assert plan.commands == [] and plan.commits == []
    assert plan.unrepresentable == []
    assert len(plan.mutations) == 2
    by_classid = {mutation.seat.key[1]: mutation
                  for mutation in plan.mutations}
    assert by_classid["1:10"].forward == (
        _class_line("eth2", "1:10", "2Mbit", priority="2"),)
    assert by_classid["1:10"].rollback == (
        _class_line("eth2", "1:10", "2Mbit", priority="1"),)
    assert by_classid["1:20"].forward == (
        _class_line("eth2", "1:20", "8Mbit", priority="1"),)
    assert by_classid["1:20"].rollback == (
        _class_line("eth2", "1:20", "8Mbit", priority="2"),)
    changes = plan.to_ani()["changes"]
    assert len(changes) == 2
    assert all(len(change["commands"]) == 1
               and len(change["rollback_commands"]) == 1
               and not any("tc filter" in line
                           for line in (change["commands"]
                                        + change["rollback_commands"]))
               for change in changes)


def test_classifier_change_is_claimed_and_refused_without_legacy_filter_leak() -> None:
    base = _infra("wan1", "eth2")
    plan = _compile(
        base + _rule("A", prefix="10.10.10.0/24"),
        base + _rule("A", prefix="10.10.11.0/24"),
        {"wan1": "linux"},
    )
    assert plan.commands == [] and plan.mutations == [] and plan.commits == []
    assert {item.iri for item in plan.unrepresentable} == {":QoS_A"}
    assert "filter preference/handle" in plan.unrepresentable[0].why
    assert plan.to_ani()["changes"] == []


def test_root_change_compiles_as_one_exact_native_root_transition() -> None:
    base = _infra("wan1", "eth2")
    before = base + _rule(
        "A", class_ceiling="8Mbit", circuit="10Mbit",
        circuit_ceiling="12Mbit")
    after = base + _rule(
        "A", class_ceiling="8Mbit", circuit="11Mbit",
        circuit_ceiling="12Mbit")
    plan = _compile(before, after, {"wan1": "linux"})
    assert plan.commands == [] and plan.commits == []
    assert plan.unrepresentable == [] and len(plan.mutations) == 1
    assert plan.mutations[0].forward == (
        _root_line("eth2", "11Mbit", "12Mbit"),)
    assert plan.mutations[0].rollback == (
        _root_line("eth2", "10Mbit", "12Mbit"),)


@pytest.mark.parametrize("kind", ["nokia_srlinux", "vyosnetworks_vyos"])
def test_non_linux_change_is_claimed_and_refused_without_legacy_payload(
        kind: str) -> None:
    base = _infra("wan1", "eth2")
    plan = _compile(
        base + _rule("A", rate="2Mbit"),
        base + _rule("A", rate="8Mbit"), {"wan1": kind})
    assert plan.commands == [] and plan.mutations == [] and plan.commits == []
    assert {item.iri for item in plan.unrepresentable} == {":QoS_A"}
    assert "supported only on Linux" in plan.unrepresentable[0].why
    assert plan.to_ani()["changes"] == []


def test_same_context_full_render_keeps_qos_and_unrelated_legacy_emitters() -> None:
    infra = _infra("wan1", "eth2").replace(
        ':l2ManagedBy :OS_wan1 ;\n    :factKind',
        ':l2ManagedBy :OS_wan1 ;\n    :interfaceAdminStatus "up" ;\n    :factKind')
    graph = _graph(
        infra + _rule("A", rate="5Mbit", prefix="10.10.10.0/24"))
    plan = render(graph, GraphContext(graph, kinds={"wan1": "linux"}))
    assert plan.mutations == [] and plan.commits == []
    assert plan.unrepresentable == []
    lines = [command.command for command in plan.commands]
    assert "ip link set eth2 up" in lines
    assert _class_line("eth2", "1:10", "5Mbit") in lines
    # This is a compatibility assertion for the existing one-context renderer.  The
    # incremental path above never emits a filter without a distinct native identity.
    assert any(line is not None and line.startswith("tc filter add dev eth2 ")
               for line in lines)
