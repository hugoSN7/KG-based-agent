"""Direct contract tests for complete-graph HTB leaf reconciliation.

Compiler wiring is deliberately outside this migration step.  These tests exercise
the native-seat projector directly so the legacy full renderer remains unchanged
until the structured path is integrated.
"""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path

import pytest
from rdflib import Graph

from sut.KG_sparql_full.graph_management.kg2network.backends import backend_for
from sut.KG_sparql_full.graph_management.kg2network.context import GraphContext
from sut.KG_sparql_full.graph_management.kg2network.diff import diff, load
from sut.KG_sparql_full.graph_management.kg2network.model import Plan
from sut.KG_sparql_full.graph_management.kg2network.order import QOS
from sut.KG_sparql_full.graph_management.kg2network.qos_reconcile import (QOS_RELEASE, QoSReconciliation,
                                      reconcile_qos)

from .native_state_reducer import apply_changes, apply_line, state_bytes
from .qos_evidence_fixture import fixture_qos_evidence

PREFIXES = """\
@prefix : <http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
"""

SCN_1A087 = (Path(__file__).resolve().parents[4]
             / "kg_constraint_agentic_ai")


def _key(text: str) -> str:
    return "".join(character if character.isalnum() else "_"
                   for character in text)


def _device_key(text: str) -> str:
    return "".join(character if character.isalnum() or character == "-" else "_"
                   for character in text)


def _infra(device: str, *interfaces: str) -> str:
    device_key = _device_key(device)
    text = f"""
:PhysicalChassis_{device_key} a :PhysicalChassis, owl:NamedIndividual ;
    rdfs:label "{device}" ; :factKind "configuration" .
:OS_{device_key} a :Device, owl:NamedIndividual ;
    rdfs:label "{device}_OS" ; :hostedOn :PhysicalChassis_{device_key} ;
    :factKind "configuration" .
"""
    for interface in interfaces:
        text += f"""
:L2_{device_key}_{_key(interface)} a :L2Interface, owl:NamedIndividual ;
    rdfs:label "{interface}" ; :l2ManagedBy :OS_{device_key} ;
    :factKind "configuration" .
"""
    return text


def _interface(device: str, interface: str) -> str:
    return f":L2_{_device_key(device)}_{_key(interface)}"


def _rule(name: str, classid: str = "1:10", *, device: str = "wan1",
          interface: str = "eth2", rate: str = "5Mbit",
          priority: str | None = "1", circuit: str = "10Mbit",
          class_ceiling: str | None = None,
          circuit_ceiling: str | None = None,
          prefix: str | None = None,
          preference: str | None = None) -> str:
    properties = [f'rdfs:label "{classid}"', ':factKind "configuration"',
                  f':activatedOnL2 {_interface(device, interface)}',
                  f':setTransmitRate "{rate}"',
                  f':enforceShapingRate "{circuit}"']
    if priority is not None:
        properties.append(f':setPriority "{priority}"')
    if class_ceiling is not None:
        properties.append(f':enforceClassCeiling "{class_ceiling}"')
    if circuit_ceiling is not None:
        properties.append(f':enforceCircuitCeiling "{circuit_ceiling}"')
    discriminant = ""
    if prefix is not None:
        properties.append(f":applyTo :Disc_{name}")
        band = f' :disc_filter_preference "{preference}" ;' if preference else ""
        discriminant = f"""
:Disc_{name} a :Discriminant, owl:NamedIndividual ;
    rdfs:label "{classid}" ; :disc_source_prefix "{prefix}" ;{band}
    :factKind "configuration" .
"""
    return (discriminant
            + f"\n:QoS_{name} a :QoSRule, owl:NamedIndividual ;\n    "
            + " ;\n    ".join(properties) + " .\n")


def _graph(text: str) -> Graph:
    return Graph().parse(data=PREFIXES + text, format="turtle")


def _reconcile(before: str, after: str,
               kinds: dict[str, str]) -> QoSReconciliation:
    old, new = _graph(before), _graph(after)
    old_ctx = GraphContext(old, kinds=kinds)
    new_ctx = GraphContext(new, kinds=kinds)
    return reconcile_qos(
        diff(old, new), old_ctx, new_ctx,
        evidence=fixture_qos_evidence(old_ctx, new_ctx))


def _plan(result: QoSReconciliation, kinds: dict[str, str]) -> Plan:
    return Plan(
        mutations=list(result.mutations), commits=list(result.commits),
        unrepresentable=list(result.unrepresentable), target_kinds=dict(kinds))


def _class_line(interface: str, classid: str, rate: str, *,
                ceiling: str = "10Mbit", priority: str | None = "1") -> str:
    backend = backend_for("linux")
    assert backend is not None
    return backend.qos_class(
        interface=interface, classid=classid,
        parent=f"{classid.split(':', 1)[0]}:1", rate=rate, ceil=ceiling,
        priority=priority)


def _delete_line(interface: str, classid: str) -> str:
    backend = backend_for("linux")
    assert backend is not None
    return backend.delete_qos_class(interface=interface, classid=classid)


def _root_line(interface: str, rate: str, ceiling: str) -> str:
    backend = backend_for("linux")
    assert backend is not None
    return backend.qos_class(
        interface=interface, classid="1:1", parent="1:", rate=rate,
        ceil=ceiling, priority=None)


def _filter_line(interface: str, prefix: str, classid: str,
                 preference: str) -> str:
    return (f"tc filter add dev {interface} parent 1: protocol ip "
            f"prio {preference} u32 match ip src {prefix} flowid {classid}")


def _state(*lines: tuple[str, str]) -> dict:
    state: dict = {}
    for target, line in lines:
        apply_line(state, target, line)
    return state


def _assert_round_trip(result: QoSReconciliation, kinds: dict[str, str],
                       initial: dict, expected: dict) -> list[dict]:
    assert result.unrepresentable == [], result.unrepresentable
    assert all(len(mutation.forward) == len(mutation.rollback) == 1
               for mutation in result.mutations)
    payload = _plan(result, kinds).to_ani()
    assert payload.get("dropped_targets") is None, payload
    assert all(len(change["commands"]) == len(change["rollback_commands"]) == 1
               for change in payload["changes"]), payload
    ended = apply_changes(initial, payload["changes"])
    restored = apply_changes(ended, payload["changes"], rollback=True)
    assert state_bytes(ended) == state_bytes(expected)
    assert state_bytes(restored) == state_bytes(initial)
    return payload["changes"]


def _assert_refused(result: QoSReconciliation, *iris: str) -> None:
    assert result.mutations == [] and result.commits == []
    assert result.unrepresentable
    assert set(iris) <= {item.iri for item in result.unrepresentable}
    payload = _plan(result, {"wan1": "linux"}).to_ani()
    assert payload["changes"] == []


def test_two_class_repair_keeps_each_rollback_with_its_seat() -> None:
    base = _infra("wan1", "eth2")
    before = (base
              + _rule("A", "1:10", rate="2Mbit", priority="1",
                      prefix="10.10.10.0/24")
              + _rule("B", "1:20", rate="8Mbit", priority="2",
                      prefix="10.20.20.0/24"))
    after = (base
             + _rule("A", "1:10", rate="8Mbit", priority="1",
                     prefix="10.10.10.0/24")
             + _rule("B", "1:20", rate="2Mbit", priority="2",
                     prefix="10.20.20.0/24"))
    kinds = {"wan1": "linux"}
    result = _reconcile(before, after, kinds)
    assert len(result.mutations) == 2
    by_classid = {mutation.seat.key[1]: mutation
                  for mutation in result.mutations}
    assert by_classid["1:10"].forward == (
        _class_line("eth2", "1:10", "8Mbit", priority="1"),)
    assert by_classid["1:10"].rollback == (
        _class_line("eth2", "1:10", "2Mbit", priority="1"),)
    assert by_classid["1:20"].forward == (
        _class_line("eth2", "1:20", "2Mbit", priority="2"),)
    assert by_classid["1:20"].rollback == (
        _class_line("eth2", "1:20", "8Mbit", priority="2"),)
    assert not any("tc filter" in line for mutation in result.mutations
                   for line in mutation.forward + mutation.rollback)

    initial = _state(
        ("wan1", _class_line("eth2", "1:10", "2Mbit", priority="1")),
        ("wan1", _class_line("eth2", "1:20", "8Mbit", priority="2")),
        # Native filter preferences are deliberately unrelated to class priorities.
        ("wan1", _filter_line("eth2", "10.10.10.0/24", "1:10", "71")),
        ("wan1", _filter_line("eth2", "10.20.20.0/24", "1:20", "72")),
    )
    expected = deepcopy(initial)
    apply_line(expected, "wan1", by_classid["1:10"].forward[0])
    apply_line(expected, "wan1", by_classid["1:20"].forward[0])
    _assert_round_trip(result, kinds, initial, expected)


def test_shipped_scn_1a087_priority_swap_has_exact_per_seat_rollback() -> None:
    scenario = "scn_1a08739aba271d386445b3be"
    if not (SCN_1A087 / "faulty_graph" / scenario).is_dir():
        pytest.skip(f"optional corpus fixture is not present: {SCN_1A087 / 'faulty_graph' / scenario}")
    faulty = load(SCN_1A087 / "faulty_graph" / scenario)
    resolved = load(SCN_1A087 / "resolv_graph" / scenario)
    contexts = (
        GraphContext(faulty, kinds={"wan1": "linux"}),
        GraphContext(resolved, kinds={"wan1": "linux"}),
    )
    result = reconcile_qos(
        diff(faulty, resolved), *contexts,
        evidence=fixture_qos_evidence(*contexts))
    assert result.unrepresentable == []
    assert len(result.mutations) == 2
    by_classid = {mutation.seat.key[1]: mutation
                  for mutation in result.mutations}
    assert by_classid["1:10"].forward == (
        _class_line("eth2", "1:10", "2Mbit", priority="2"),)
    assert by_classid["1:10"].rollback == (
        _class_line("eth2", "1:10", "2Mbit", priority="1"),)
    assert by_classid["1:20"].forward == (
        _class_line("eth2", "1:20", "8Mbit", priority="1"),)
    assert by_classid["1:20"].rollback == (
        _class_line("eth2", "1:20", "8Mbit", priority="2"),)
    assert not any("tc filter" in line for mutation in result.mutations
                   for line in mutation.forward + mutation.rollback)


def test_rate_only_change_preserves_an_unchanged_classifier() -> None:
    base = _infra("wan1", "eth2")
    old_rule = _rule("A", rate="2Mbit", prefix="10.10.10.0/24")
    new_rule = _rule("A", rate="8Mbit", prefix="10.10.10.0/24")
    kinds = {"wan1": "linux"}
    result = _reconcile(base + old_rule, base + new_rule, kinds)
    assert len(result.mutations) == 1
    assert result.mutations[0].forward == (
        _class_line("eth2", "1:10", "8Mbit"),)
    assert "filter" not in result.mutations[0].forward[0]
    filter_line = _filter_line("eth2", "10.10.10.0/24", "1:10", "91")
    initial = _state(
        ("wan1", _class_line("eth2", "1:10", "2Mbit")),
        ("wan1", filter_line))
    expected = deepcopy(initial)
    apply_line(expected, "wan1", _class_line("eth2", "1:10", "8Mbit"))
    _assert_round_trip(result, kinds, initial, expected)


def test_class_priority_change_is_not_a_filter_preference_change() -> None:
    base = _infra("wan1", "eth2")
    before = base + _rule(
        "A", rate="5Mbit", priority="1", prefix="10.10.10.0/24")
    after = base + _rule(
        "A", rate="5Mbit", priority="7", prefix="10.10.10.0/24")
    kinds = {"wan1": "linux"}
    result = _reconcile(before, after, kinds)
    assert len(result.mutations) == 1
    mutation = result.mutations[0]
    assert mutation.forward == (
        _class_line("eth2", "1:10", "5Mbit", priority="7"),)
    assert mutation.rollback == (
        _class_line("eth2", "1:10", "5Mbit", priority="1"),)
    assert all("tc filter" not in line
               for line in mutation.forward + mutation.rollback)
    filter_line = _filter_line("eth2", "10.10.10.0/24", "1:10", "123")
    initial = _state(
        ("wan1", _class_line("eth2", "1:10", "5Mbit", priority="1")),
        ("wan1", filter_line))
    expected = deepcopy(initial)
    apply_line(expected, "wan1", mutation.forward[0])
    _assert_round_trip(result, kinds, initial, expected)


def test_class_ceiling_change_preserves_an_unchanged_classifier() -> None:
    base = _infra("wan1", "eth2")
    before = base + _rule(
        "A", rate="5Mbit", class_ceiling="8Mbit",
        prefix="10.10.10.0/24")
    after = base + _rule(
        "A", rate="5Mbit", class_ceiling="9Mbit",
        prefix="10.10.10.0/24")
    kinds = {"wan1": "linux"}
    result = _reconcile(before, after, kinds)
    assert len(result.mutations) == 1
    mutation = result.mutations[0]
    assert mutation.forward == (
        _class_line("eth2", "1:10", "5Mbit", ceiling="9Mbit"),)
    assert mutation.rollback == (
        _class_line("eth2", "1:10", "5Mbit", ceiling="8Mbit"),)
    assert all("tc filter" not in line
               for line in mutation.forward + mutation.rollback)


@pytest.mark.parametrize(("old_prefix", "new_prefix"), [
    (None, "10.10.10.0/24"),
    ("10.10.10.0/24", None),
    ("10.10.10.0/24", "10.10.11.0/24"),
], ids=["add", "remove", "edit"])
def test_classifier_change_without_filter_identity_is_refused(
        old_prefix: str | None, new_prefix: str | None) -> None:
    base = _infra("wan1", "eth2")
    result = _reconcile(
        base + _rule("A", prefix=old_prefix),
        base + _rule("A", prefix=new_prefix), {"wan1": "linux"})
    _assert_refused(result, ":QoS_A")
    why = " ".join(item.why for item in result.unrepresentable)
    assert "filter preference/handle" in why
    assert ":setPriority is HTB class priority" in why


def test_classifier_swap_is_refused_even_when_the_set_of_prefixes_survives() -> None:
    base = _infra("wan1", "eth2")
    before = (base
              + _rule("A", "1:10", prefix="10.10.10.0/24")
              + _rule("B", "1:20", prefix="10.20.20.0/24"))
    after = (base
             + _rule("A", "1:10", prefix="10.20.20.0/24")
             + _rule("B", "1:20", prefix="10.10.10.0/24"))
    result = _reconcile(before, after, {"wan1": "linux"})
    _assert_refused(result, ":QoS_A", ":QoS_B")


def test_cross_device_classifier_move_is_refused_even_if_tuple_text_matches() -> None:
    base = _infra("left", "eth2") + _infra("right", "eth2")
    result = _reconcile(
        base + _rule("A", device="left", prefix="10.10.10.0/24"),
        base + _rule("A", device="right", prefix="10.10.10.0/24"),
        {"left": "linux", "right": "linux"})
    _assert_refused(result, ":QoS_A")


@pytest.mark.parametrize(("before_rules", "after_rules"), [
    (_rule("OLD", prefix="10.10.10.0/24"),
     _rule("NEW", prefix="10.10.10.0/24")),
    (_rule("B", prefix="10.10.10.0/24"),
     _rule("A", prefix="10.10.10.0/24")
     + _rule("B", prefix="10.10.10.0/24")),
    (_rule("A", prefix="10.10.10.0/24")
     + _rule("B", prefix="10.10.10.0/24"),
     _rule("B", prefix="10.10.10.0/24")),
], ids=["iri-churn", "alias-add", "alias-remove"])
def test_identical_alias_churn_is_a_native_noop(
        before_rules: str, after_rules: str) -> None:
    base = _infra("wan1", "eth2")
    result = _reconcile(base + before_rules, base + after_rules,
                        {"wan1": "linux"})
    assert result.unrepresentable == []
    assert result.mutations == [] and result.commits == []


def test_conflicting_occupants_of_one_class_seat_are_refused() -> None:
    base = _infra("wan1", "eth2")
    existing = _rule("B", rate="5Mbit")
    conflicting = _rule("A", rate="8Mbit")
    result = _reconcile(base + existing, base + existing + conflicting,
                        {"wan1": "linux"})
    _assert_refused(result, ":QoS_A", ":QoS_B")
    assert "conflicting occupants" in " ".join(
        item.why for item in result.unrepresentable)


@pytest.mark.parametrize("rewrite", [
    lambda text: text.replace(
        'rdfs:label "1:10" ;\n    :factKind',
        'rdfs:label "1:10", "1:20" ;\n    :factKind'),
    lambda text: text.replace(
        ':activatedOnL2 :L2_wan1_eth2',
        ':activatedOnL2 :L2_wan1_eth2, :L2_wan1_eth3'),
    lambda text: text.replace(
        ':setTransmitRate "5Mbit"',
        ':setTransmitRate "5Mbit", "6Mbit"'),
    lambda text: text.replace(
        ':setPriority "1"', ':setPriority "1", "2"'),
    lambda text: text.replace(
        ':enforceShapingRate "10Mbit"',
        ':enforceShapingRate "10Mbit", "11Mbit"'),
    lambda text: text.replace(
        ':enforceClassCeiling "9Mbit"',
        ':enforceClassCeiling "8Mbit", "9Mbit"'),
    lambda text: text.replace(
        ':applyTo :Disc_A', ':applyTo :Disc_A, :Disc_B'),
    lambda text: text.replace(
        ':disc_source_prefix "10.10.10.0/24"',
        ':disc_source_prefix "10.10.10.0/24", "10.20.20.0/24"'),
], ids=[
    "class-label", "attachment", "rate", "priority", "circuit-rate",
    "class-ceiling", "discriminant", "prefix",
])
def test_multi_cardinality_is_refused_not_first_wins(rewrite) -> None:
    base = _infra("wan1", "eth2", "eth3")
    before_rule = _rule(
        "A", class_ceiling="9Mbit", prefix="10.10.10.0/24")
    after_rule = rewrite(before_rule)
    assert after_rule != before_rule
    result = _reconcile(base + before_rule, base + after_rule,
                        {"wan1": "linux"})
    _assert_refused(result, ":QoS_A")


@pytest.mark.parametrize(("old_circuit", "old_ceiling", "new_circuit",
                          "new_ceiling"), [
    ("10Mbit", "12Mbit", "11Mbit", "12Mbit"),
    ("10Mbit", "12Mbit", "10Mbit", "13Mbit"),
], ids=["circuit-rate", "circuit-ceiling"])
def test_root_value_change_replaces_one_root_with_exact_preimage(
        old_circuit: str, old_ceiling: str,
        new_circuit: str, new_ceiling: str) -> None:
    base = _infra("wan1", "eth2")
    before = base + _rule(
        "A", class_ceiling="8Mbit", circuit=old_circuit,
        circuit_ceiling=old_ceiling)
    after = base + _rule(
        "A", class_ceiling="8Mbit", circuit=new_circuit,
        circuit_ceiling=new_ceiling)
    result = _reconcile(before, after, {"wan1": "linux"})
    assert result.unrepresentable == [] and len(result.mutations) == 1
    mutation = result.mutations[0]
    assert mutation.seat.kind == "qos-root-class"
    assert mutation.forward == (
        _root_line("eth2", new_circuit, new_ceiling),)
    assert mutation.rollback == (
        _root_line("eth2", old_circuit, old_ceiling),)


def test_root_value_referent_change_emits_one_root_mutation() -> None:
    base = _infra("wan1", "eth2")
    value_before = """
:Circuit a :ShapingRate, owl:NamedIndividual ;
    rdfs:label "10Mbit" ; :factKind "configuration" .
"""
    value_after = value_before.replace("10Mbit", "11Mbit")
    rule = _rule("A", class_ceiling="8Mbit").replace(
        ':enforceShapingRate "10Mbit"', ':enforceShapingRate :Circuit')
    result = _reconcile(base + value_before + rule,
                        base + value_after + rule, {"wan1": "linux"})
    assert result.unrepresentable == [] and len(result.mutations) == 1
    assert result.mutations[0].forward == (
        _root_line("eth2", "11Mbit", "11Mbit"),)
    assert result.mutations[0].rollback == (
        _root_line("eth2", "10Mbit", "10Mbit"),)


@pytest.mark.parametrize("kind", ["nokia_srlinux", "vyosnetworks_vyos", "unknown"])
def test_non_linux_target_is_explicitly_refused(kind: str) -> None:
    base = _infra("wan1", "eth2")
    result = _reconcile(
        base + _rule("A", rate="2Mbit"),
        base + _rule("A", rate="8Mbit"), {"wan1": kind})
    _assert_refused(result, ":QoS_A")
    assert "supported only on Linux" in " ".join(
        item.why for item in result.unrepresentable)


def test_add_and_delete_are_exact_single_command_transitions() -> None:
    base = _infra("wan1", "eth2")
    rule = _rule("A", rate="8Mbit", priority="3")
    kinds = {"wan1": "linux"}
    install = _class_line("eth2", "1:10", "8Mbit", priority="3")

    added = _reconcile(base, base + rule, kinds)
    assert len(added.mutations) == 1
    assert added.mutations[0].forward == (install,)
    assert added.mutations[0].rollback == (_delete_line("eth2", "1:10"),)
    _assert_round_trip(added, kinds, {}, _state(("wan1", install)))

    removed = _reconcile(base + rule, base, kinds)
    assert len(removed.mutations) == 1
    assert removed.mutations[0].forward == (_delete_line("eth2", "1:10"),)
    assert removed.mutations[0].rollback == (install,)
    _assert_round_trip(removed, kinds, _state(("wan1", install)), {})


def test_same_device_class_move_installs_new_seat_before_release() -> None:
    base = _infra("wan1", "eth2")
    before = base + _rule("A", "1:10", rate="5Mbit")
    after = base + _rule("A", "1:20", rate="5Mbit")
    kinds = {"wan1": "linux"}
    result = _reconcile(before, after, kinds)
    assert [(mutation.seat.key, mutation.order) for mutation in result.mutations] == [
        (("eth2", "1:20"), QOS), (("eth2", "1:10"), QOS_RELEASE)]
    old_line = _class_line("eth2", "1:10", "5Mbit")
    new_line = _class_line("eth2", "1:20", "5Mbit")
    changes = _assert_round_trip(
        result, kinds, _state(("wan1", old_line)),
        _state(("wan1", new_line)))
    assert [change["commands"][0] for change in changes] == [
        new_line, _delete_line("eth2", "1:10")]


@pytest.mark.parametrize(("source", "target"), [
    ("z-source", "a-target"), ("a-source", "z-target"),
])
def test_cross_device_class_only_move_is_target_first_and_prefix_rollback(
        source: str, target: str) -> None:
    base = _infra(source, "eth2") + _infra(target, "eth2")
    before = base + _rule("A", device=source, rate="5Mbit")
    after = base + _rule("A", device=target, rate="5Mbit")
    kinds = {source: "linux", target: "linux"}
    result = _reconcile(before, after, kinds)
    assert [(mutation.target, mutation.order) for mutation in result.mutations] == [
        (target, QOS), (source, QOS_RELEASE)]
    old_line = _class_line("eth2", "1:10", "5Mbit")
    new_line = _class_line("eth2", "1:10", "5Mbit")
    changes = _assert_round_trip(
        result, kinds, _state((source, old_line)),
        _state((target, new_line)))
    assert [change["target"] for change in changes] == [target, source]
    # ANI reverses groups on compensation: source is restored before target release.
    rolled = apply_changes(
        _state((target, new_line)), changes, rollback=True)
    assert state_bytes(rolled) == state_bytes(_state((source, old_line)))


def test_one_bad_rule_withholds_and_diagnoses_healthy_sibling_transition() -> None:
    base = _infra("wan1", "eth2")
    before = (base + _rule("A", "1:10", rate="5Mbit")
              + _rule("B", "1:20", rate="5Mbit"))
    after = (base + _rule("A", "1:10", rate="not-a-rate")
             + _rule("B", "1:20", rate="6Mbit"))
    result = _reconcile(before, after, {"wan1": "linux"})
    _assert_refused(result, ":QoS_A", ":QoS_B")
    by_iri = {item.iri: item.why for item in result.unrepresentable}
    assert "failed preflight" in by_iri[":QoS_B"]


@pytest.mark.parametrize(("classid", "rate", "ceiling", "interface"), [
    ("1:1", "5Mbit", "9Mbit", "eth2"),
    ("not-a-class", "5Mbit", "9Mbit", "eth2"),
    ("0:10", "5Mbit", "9Mbit", "eth2"),
    ("10000:10", "5Mbit", "9Mbit", "eth2"),
    ("1:10", "0Mbit", "9Mbit", "eth2"),
    ("1:10", "10Mbit", "9Mbit", "eth2"),
    ("1:10", "5Mbit", "9Mbit", "eth2;touch"),
], ids=[
    "root-class", "classid", "zero-major", "oversize-major", "zero-rate",
    "rate-over-ceil", "interface",
])
def test_unsafe_or_incoherent_values_are_refused(
        classid: str, rate: str, ceiling: str, interface: str) -> None:
    before_base = _infra("wan1", "eth2")
    after_base = _infra("wan1", interface)
    before = before_base + _rule(
        "A", classid="1:10", rate="5Mbit", class_ceiling="9Mbit")
    after = after_base + _rule(
        "A", classid=classid, rate=rate, class_ceiling=ceiling,
        interface=interface)
    result = _reconcile(before, after, {"wan1": "linux"})
    _assert_refused(result, ":QoS_A")


@pytest.mark.parametrize(("class_ceiling", "circuit", "circuit_ceiling"), [
    ("11Mbit", "10Mbit", None),
    ("9Mbit", "10Mbit", "8Mbit"),
])
def test_leaf_and_root_rate_hierarchy_must_be_coherent(
        class_ceiling: str, circuit: str,
        circuit_ceiling: str | None) -> None:
    base = _infra("wan1", "eth2")
    before = base + _rule(
        "A", class_ceiling="9Mbit", circuit="10Mbit",
        circuit_ceiling="12Mbit")
    after = base + _rule(
        "A", class_ceiling=class_ceiling, circuit=circuit,
        circuit_ceiling=circuit_ceiling)
    result = _reconcile(before, after, {"wan1": "linux"})
    _assert_refused(result, ":QoS_A")


def test_ambiguous_target_ownership_is_refused() -> None:
    base = (_infra("left", "eth2") + _infra("right")
            + _rule("A", device="left"))
    forked = base.replace(
        ':l2ManagedBy :OS_left', ':l2ManagedBy :OS_left, :OS_right')
    result = _reconcile(base, forked, {"left": "linux", "right": "linux"})
    _assert_refused(result, ":QoS_A")


def test_same_context_is_left_to_the_legacy_full_renderer() -> None:
    graph = _graph(_infra("wan1", "eth2") + _rule("A"))
    context = GraphContext(graph, kinds={"wan1": "linux"})
    result = reconcile_qos(diff(Graph(), graph), context, context)
    assert result.handled == set()
    assert result.mutations == result.commits == result.unrepresentable == []


def _band_repair(preference: str) -> tuple[str, str]:
    """(classifier absent, classifier present) for one rule naming a band."""
    present = _rule("A", "1:10", rate="5Mbit", priority="1",
                    prefix="10.10.10.0/24", preference=preference)
    return present.replace(':disc_source_prefix "10.10.10.0/24" ;', ""), present


@pytest.mark.parametrize("preference", ["65536", "70000"])
def test_a_filter_preference_outside_the_tc_band_range_is_refused_by_name(
        preference: str) -> None:
    base = _infra("wan1", "eth2")
    absent, present = _band_repair(preference)

    result = _reconcile(base + absent, base + present, {"wan1": "linux"})

    _assert_refused(result, ":QoS_A")
    why = " ".join(item.why for item in result.unrepresentable)
    assert preference in why and "65535" in why


def test_the_highest_band_tc_accepts_still_compiles() -> None:
    base = _infra("wan1", "eth2")
    absent, present = _band_repair("65535")

    result = _reconcile(base + absent, base + present, {"wan1": "linux"})

    assert result.unrepresentable == [], result.unrepresentable
    (mutation,) = result.mutations
    assert mutation.forward == (
        "tc filter add dev eth2 parent 1: protocol ip prio 65535 u32 "
        "match ip src 10.10.10.0/24 flowid 1:10",)


# --- qos_1 mutation regressions -----------------------------------------------------
# Filter bands need real running-state evidence (the module fixture models an empty
# native filter inventory), so these drive the same compile_delta/qos_native_evidence
# path the running-state suite uses. Helper names are local to this block.
from sut.KG_sparql_full.graph_management.kg2network.compile import compile_delta  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.qos_evidence import qos_native_evidence  # noqa: E402

_QOS1_ROOT_QDISC = "qdisc htb 1: root refcnt 2 default 0x20\n"


_QOS1_ROOT_CLASS = ("class htb 1:1 root rate 10Mbit ceil 10Mbit "
                    "burst 1600b cburst 1600b\n")


def _qos1_leaf(classid: str, rate: str, priority: str,
               ceil: str = "10Mbit") -> str:
    return (f"class htb {classid} parent 1:1 prio {priority} rate {rate} "
            f"ceil {ceil} burst 1600b cburst 1600b\n")


def _qos1_band_filter(preference: str, flowid: str, prefix_hex: str,
                      mask_hex: str = "ffffff00",
                      handle: str = "800::800", chain: str = "0") -> str:
    return (f"filter parent 1: protocol ip pref {preference} u32 chain {chain} "
            f"fh {handle} order 2048 key ht 800 bkt 0 flowid {flowid} "
            f"not_in_hw\n  match {prefix_hex}/{mask_hex} at 12\n")


def _qos1_device(*, classes: str = _QOS1_ROOT_CLASS, filters: str = "",
                 qdisc: str = _QOS1_ROOT_QDISC) -> dict:
    return {"wan1": {"running": {"interfaces": {"eth2": {
        "qdisc": qdisc,
        "class": classes,
        "filter": filters,
        "_command_ok": {"qdisc": True, "class": True, "filter": True},
    }}}}}


def _qos1_compile(before: str, after: str, device_data: dict) -> Plan:
    old, new = _graph(before), _graph(after)
    old_ctx = GraphContext(old, kinds={"wan1": "linux"})
    new_ctx = GraphContext(new, kinds={"wan1": "linux"})
    return compile_delta(
        diff(old, new), old_ctx, new_ctx,
        qos_evidence=qos_native_evidence(device_data, old_ctx, new_ctx))


def _qos1_banded_rule(name: str, classid: str, prefix: str, preference: str,
                      *, rate: str = "8Mbit", priority: str = "7") -> str:
    return _rule(name, classid, rate=rate, priority=priority, prefix=prefix,
                 preference=preference)


def _qos1_without_prefix(rule: str, prefix: str) -> str:
    absent = rule.replace(f':disc_source_prefix "{prefix}" ;', "")
    assert absent != rule
    return absent


# --- qos_2 filter-band regressions (commit f23ad2a) --------------------------------
# A Discriminant that states :disc_filter_preference gives its classifier a native
# seat: the u32 band (parent qdisc, protocol ip, pref) on its interface. The legacy
# fixture evidence carries no native filters, so a band occupant is stated
# explicitly where one is the point of the test.
from dataclasses import replace as _qos_2_dc_replace  # noqa: E402

from sut.KG_sparql_full.graph_management.kg2network.qos_reconcile import \
    QoSFilterNativeValue as _QoS2Filter  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.qos_reconcile import \
    QoSInterfaceSeat as _QoS2InterfaceSeat  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.qos_reconcile import \
    QoSQdiscNativeValue as _QoS2Qdisc  # noqa: E402

_QOS_2_PREFIX = "10.10.10.0/24"


_QOS_2_KINDS = {"wan1": "linux"}


def _qos_2_rules(preference: str = "5",
                 prefix: str = _QOS_2_PREFIX) -> tuple[str, str]:
    """(before, after) rules whose Discriminant only gains :disc_source_prefix."""
    present = _rule("Assured", "1:10", rate="8Mbit", priority="7",
                    prefix=prefix, preference=preference)
    absent = present.replace(f':disc_source_prefix "{prefix}" ;', "")
    assert absent != present
    return absent, present


def _qos_2_filter(*, parent: str = "1:", protocol: str = "ip",
                  preference: str = "5", chain: str = "0",
                  flowid: str = "1:20", handle: str = "800::800",
                  source_prefix: str | None = "10.20.20.0/24") -> _QoS2Filter:
    """One native u32 filter row as the collector reports it.

    ``chain`` is stated because a band is the (parent, protocol, pref, chain) slot
    one ``tcf_proto`` occupies; chain 0 is the one a bare ``tc filter add`` writes
    and the one the whole-band delete addresses.
    """
    return _QoS2Filter(
        parent=parent, protocol=protocol, preference=preference, chain=chain,
        handle=handle, order="2048", flowid=flowid,
        lines=(f"filter parent {parent} protocol {protocol} pref {preference} "
               f"u32 chain {chain} fh {handle} order 2048 key ht 800 bkt 0 "
               f"flowid {flowid}",),
        ordinal=0, source_prefix=source_prefix)


def _qos_2_reconcile(before: str, after: str, *,
                     filters: tuple = (),
                     qdiscs: tuple = ()) -> QoSReconciliation:
    """Reconcile with the file's fixture evidence, plus stated native filters."""
    old, new = _graph(before), _graph(after)
    old_ctx = GraphContext(old, kinds=_QOS_2_KINDS)
    new_ctx = GraphContext(new, kinds=_QOS_2_KINDS)
    evidence = fixture_qos_evidence(old_ctx, new_ctx)
    if filters or qdiscs:
        seat = _QoS2InterfaceSeat("wan1", "eth2")
        snapshot = evidence.interfaces[seat]
        evidence.interfaces[seat] = _qos_2_dc_replace(
            snapshot, filters=tuple(filters),
            qdiscs=snapshot.qdiscs + tuple(qdiscs))
    return reconcile_qos(diff(old, new), old_ctx, new_ctx, evidence=evidence)


def test_qos_1_band_removal_refuses_a_same_prefix_filter_with_another_flowid(
        ) -> None:
    """Commit f23ad2a: a classifier is removed only from a band the evidence proves
    holds exactly it, with 'flowid and source prefix read back from the match line'.

    A band whose single filter carries the graph's source prefix but a different
    flowid is not that classifier, so deleting the band is not an exact rollback:
    the compensating add would install a filter the band never held.
    """
    base = _infra("wan1", "eth2")
    present = _qos1_banded_rule("Assured", "1:10", "10.10.10.0/24", "5")
    absent = _qos1_without_prefix(present, "10.10.10.0/24")
    data = _qos1_device(
        classes=(_QOS1_ROOT_CLASS + _qos1_leaf("1:10", "8Mbit", "7")
                 + _qos1_leaf("1:20", "2Mbit", "2")),
        # Band 5 holds one filter: the graph's own source prefix, another flowid.
        filters=_qos1_band_filter("5", "1:20", "0a0a0a00"),
    )

    plan = _qos1_compile(base + present, base + absent, data)

    assert plan.mutations == [], [
        (mutation.forward, mutation.rollback) for mutation in plan.mutations]
    assert plan.to_ani()["changes"] == []
    why = " ".join(item.why for item in plan.unrepresentable)
    assert "not exactly the classifier" in why, why
    assert "flowid 1:20" in why, why


def test_qos_1_a_filter_in_another_chain_does_not_occupy_the_removed_band() -> None:
    """A band is the (parent, protocol, pref, chain) slot one ``tcf_proto`` occupies,
    and the emitted ``tc filter del dev eth2 parent 1: protocol ip prio 5 u32``
    names no chain, so it addresses chain 0 alone.

    A pref 5 filter the device prints under chain 5 therefore survives that delete
    untouched and is not an occupant of the band being emptied.  Counting it made
    the band read as holding two filters and refused an exact removal; chains
    number their preferences independently, which is what the recorded chain is
    for.
    """
    base = _infra("wan1", "eth2")
    present = _qos1_banded_rule("Assured", "1:10", "10.10.10.0/24", "5")
    absent = _qos1_without_prefix(present, "10.10.10.0/24")
    data = _qos1_device(
        classes=(_QOS1_ROOT_CLASS + _qos1_leaf("1:10", "8Mbit", "7")
                 + _qos1_leaf("1:20", "2Mbit", "2")),
        # Chain 0 holds exactly the graph's classifier; chain 5 holds an unrelated
        # filter that happens to reuse preference 5 within its own chain.
        filters=(_qos1_band_filter("5", "1:10", "0a0a0a00")
                 + _qos1_band_filter("5", "1:20", "0a0a0a00", chain="5")),
    )

    plan = _qos1_compile(base + present, base + absent, data)

    assert plan.unrepresentable == [], [
        (item.iri, item.why) for item in plan.unrepresentable]
    (mutation,) = plan.mutations
    assert mutation.forward == (
        "tc filter del dev eth2 parent 1: protocol ip prio 5 u32",)

    # The same row in chain 0 is an occupant, so the chain is what separates them.
    occupied = _qos1_compile(base + present, base + absent, _qos1_device(
        classes=(_QOS1_ROOT_CLASS + _qos1_leaf("1:10", "8Mbit", "7")
                 + _qos1_leaf("1:20", "2Mbit", "2")),
        filters=(_qos1_band_filter("5", "1:10", "0a0a0a00")
                 + _qos1_band_filter("5", "1:20", "0a0a0a00",
                                     handle="800::801")),
    ))
    assert occupied.mutations == []
    assert "not exactly the classifier" in " ".join(
        item.why for item in occupied.unrepresentable)


def test_qos_1_two_classifiers_claiming_one_band_are_refused() -> None:
    """The band is the rollback unit: a second graph classifier naming the same
    (target, interface, parent, pref) band must be refused, not planned.

    Two mutations on one band seat would each roll back with a whole-band
    ``tc filter del ... prio 5``, so compensating either one takes the other's
    filter with it. Both classifiers are otherwise plannable here.
    """
    base = _infra("wan1", "eth2")
    after = (base
             + _qos1_banded_rule("Assured", "1:10", "10.10.10.0/24", "5")
             + _qos1_banded_rule("Bulk", "1:20", "10.20.20.0/24", "5",
                                 rate="2Mbit", priority="2"))
    data = _qos1_device(classes=_QOS1_ROOT_CLASS, filters="")

    plan = _qos1_compile(base, after, data)

    assert plan.mutations == [], [
        (mutation.seat.key, mutation.forward) for mutation in plan.mutations]
    assert plan.to_ani()["changes"] == []
    assert ":QoS_Bulk" in {item.iri for item in plan.unrepresentable}
    why = " ".join(item.why for item in plan.unrepresentable)
    assert "two classifiers claim filter band 5" in why, why


@pytest.mark.parametrize("classes", [
    _QOS1_ROOT_CLASS,
    _QOS1_ROOT_CLASS + _qos1_leaf("1:10", "4Mbit", "3"),
], ids=["absent-class", "mismatched-class"])
def test_qos_1_band_addition_needs_an_exact_native_class_for_an_untouched_flowid(
        classes: str) -> None:
    """'A filter is installed after its class': when the classifier's class is not
    part of this transaction, the evidence must still show an exact matching native
    HTB class occupant before the filter is added.

    Only the Discriminant changes here, so class 1:10 is untouched by the delta and
    the device is the only witness that it exists with the graph's values. Pointing
    a new filter at an absent or differently-shaped class is not a repair.
    """
    base = _infra("wan1", "eth2")
    present = _qos1_banded_rule("Assured", "1:10", "10.10.10.0/24", "5")
    absent = _qos1_without_prefix(present, "10.10.10.0/24")
    data = _qos1_device(classes=classes, filters="")

    plan = _qos1_compile(base + absent, base + present, data)

    assert plan.mutations == [], [
        mutation.forward for mutation in plan.mutations]
    assert plan.to_ani()["changes"] == []
    why = " ".join(item.why for item in plan.unrepresentable)
    assert "flowid 1:10" in why and "no exact matching native HTB class" in why, why


def test_qos_1_a_band_this_transaction_empties_is_vacant_for_the_new_filter() -> None:
    """A classifier whose band this same transaction removes is added back into that
    band: the natural source-prefix repair is remove-then-add on one band.

    The stale snapshot still shows the old filter sitting in band 5, so vacancy has
    to be read against the removals this plan already carries; otherwise the only
    way to edit a prefix in place is refused as an occupied band.
    """
    base = _infra("wan1", "eth2")
    before = base + _qos1_banded_rule("Assured", "1:10", "10.10.10.0/24", "5")
    after = base + _qos1_banded_rule("Assured", "1:10", "10.10.11.0/24", "5")
    data = _qos1_device(
        classes=_QOS1_ROOT_CLASS + _qos1_leaf("1:10", "8Mbit", "7"),
        filters=_qos1_band_filter("5", "1:10", "0a0a0a00"),
    )

    plan = _qos1_compile(before, after, data)

    assert plan.unrepresentable == [], plan.unrepresentable
    changes = plan.to_ani()["changes"]
    assert [line for change in changes for line in change["commands"]] == [
        "tc filter del dev eth2 parent 1: protocol ip prio 5 u32",
        "tc filter add dev eth2 parent 1: protocol ip prio 5 u32 "
        "match ip src 10.10.11.0/24 flowid 1:10",
    ], changes
    assert [line for change in changes
            for line in change["rollback_commands"]] == [
        "tc filter add dev eth2 parent 1: protocol ip prio 5 u32 "
        "match ip src 10.10.10.0/24 flowid 1:10",
        "tc filter del dev eth2 parent 1: protocol ip prio 5 u32",
    ], changes


def test_qos_2_discriminant_only_band_addition_is_claimed_as_handled() -> None:
    """A Discriminant whose only change is a gained :disc_source_prefix is claimed
    by the QoS reconciler when its band addition is emitted, so compile.py does not
    file that individual as an unhandled structural change (commit f23ad2a).
    """
    base = _infra("wan1", "eth2")
    absent, present = _qos_2_rules()
    result = _qos_2_reconcile(base + absent, base + present)
    assert result.unrepresentable == [], result.unrepresentable
    (mutation,) = result.mutations
    assert mutation.seat.kind == "qos-filter-band"
    assert mutation.seat.key == ("eth2", "1:", "ip", "5", "u32")
    # The rule and the Discriminant that carries the new filter are both claimed.
    assert result.handled == {":QoS_Assured", ":Disc_Assured"}


def test_qos_1_an_n_a_filter_preference_means_no_band_not_a_bad_band() -> None:
    """'Classifiers without a band keep the previous single-addition rule': a
    Discriminant carrying :disc_filter_preference "N/A" names no band at all.

    N/A is the corpus spelling for an absent value, exactly as it is for
    :disc_dscp and :disc_application. Reading it as a band number turns a
    plannable repair into a refusal about a preference that is not a positive
    integer.
    """
    base = _infra("wan1", "eth2")
    present = _qos1_banded_rule("Assured", "1:10", "10.10.10.0/24", "N/A")
    assert ':disc_filter_preference "N/A"' in present
    absent = _qos1_without_prefix(present, "10.10.10.0/24")
    data = _qos1_device(
        classes=_QOS1_ROOT_CLASS + _qos1_leaf("1:10", "8Mbit", "7"),
        filters="")

    plan = _qos1_compile(base + absent, base + present, data)

    assert plan.unrepresentable == [], plan.unrepresentable
    (mutation,) = plan.mutations
    assert mutation.seat.kind == "qos-filter-band"
    assert mutation.seat.key == ("eth2", "1:", "ip", "1", "u32")
    assert mutation.forward == (
        "tc filter add dev eth2 parent 1: protocol ip prio 1 u32 "
        "match ip src 10.10.10.0/24 flowid 1:10",)
    assert mutation.rollback == (
        "tc filter del dev eth2 parent 1: protocol ip prio 1 u32",)


def test_qos_2_zero_padded_filter_preference_lands_in_the_band_it_names() -> None:
    """A :disc_filter_preference of "05" is normalised to the band tc calls 5: it is
    emitted as prio 5, and the occupancy check reads that same band rather than an
    empty "05" one (commit f23ad2a).
    """
    base = _infra("wan1", "eth2")
    absent, present = _qos_2_rules(preference="05")
    result = _qos_2_reconcile(base + absent, base + present)
    assert result.unrepresentable == [], result.unrepresentable
    (mutation,) = result.mutations
    assert mutation.seat.key == ("eth2", "1:", "ip", "5", "u32")
    assert mutation.forward == (
        _filter_line("eth2", _QOS_2_PREFIX, "1:10", "5"),)
    assert mutation.rollback == (
        "tc filter del dev eth2 parent 1: protocol ip prio 5 u32",)

    # Native band 5 is held by another filter. The addition must be refused, not
    # slipped into that band behind an unnormalised "05" whose rollback
    # (tc filter del ... prio 05) would take the sitting filter too.
    occupied = _qos_2_reconcile(base + absent, base + present,
                                filters=(_qos_2_filter(),))
    assert occupied.mutations == []
    why = " ".join(item.why for item in occupied.unrepresentable)
    assert "filter band 5 on wan1/eth2 already holds" in why, why
    assert "flowid 1:20" in why, why


def test_qos_2_two_filter_preferences_on_one_discriminant_are_refused() -> None:
    """A Discriminant stating more than one :disc_filter_preference is refused rather
    than resolved to whichever value the graph store yields first, because the band
    the filter would occupy is then ambiguous (commit f23ad2a).
    """
    base = _infra("wan1", "eth2")
    absent, present = _qos_2_rules(preference="5")
    ambiguous = present.replace(':disc_filter_preference "5"',
                                ':disc_filter_preference "5", "6"')
    assert ambiguous != present
    result = _qos_2_reconcile(base + absent, base + ambiguous)
    _assert_refused(result, ":QoS_Assured")
    why = " ".join(item.why for item in result.unrepresentable)
    assert "states 2 :disc_filter_preference values" in why, why


def test_qos_2_a_filter_of_another_protocol_does_not_occupy_the_ip_band() -> None:
    """The band is the (parent, pref, protocol ip) u32 chain: a filter of another
    protocol at the same pref is not its occupant, because the whole-band rollback
    `tc filter del ... protocol ip prio 5 u32` does not touch it (commit f23ad2a).
    """
    base = _infra("wan1", "eth2")
    absent, present = _qos_2_rules()

    ipv6_neighbour = _qos_2_filter(protocol="ipv6", flowid="1:20",
                                   source_prefix=None)
    result = _qos_2_reconcile(base + absent, base + present,
                              filters=(ipv6_neighbour,))
    assert result.unrepresentable == [], result.unrepresentable
    (mutation,) = result.mutations
    assert mutation.seat.key == ("eth2", "1:", "ip", "5", "u32")
    assert mutation.forward == (
        _filter_line("eth2", _QOS_2_PREFIX, "1:10", "5"),)

    # The same row on protocol ip is an occupant, so protocol is what separates them.
    same_row_on_ip = _qos_2_dc_replace(ipv6_neighbour, protocol="ip")
    occupied = _qos_2_reconcile(base + absent, base + present,
                                filters=(same_row_on_ip,))
    assert occupied.mutations == []
    assert "filter band 5 on wan1/eth2 already holds" in " ".join(
        item.why for item in occupied.unrepresentable)


def test_qos_2_a_filter_in_another_chain_does_not_occupy_the_band() -> None:
    """The band a new classifier claims is the chain 0 slot a bare ``tc filter add``
    writes: a pref 5 filter printed under chain 5 does not occupy it, because the
    whole-band rollback ``tc filter del ... protocol ip prio 5 u32`` addresses
    chain 0 and leaves that row alone.
    """
    base = _infra("wan1", "eth2")
    absent, present = _qos_2_rules()

    other_chain = _qos_2_filter(chain="5", flowid="1:20", source_prefix=None)
    result = _qos_2_reconcile(base + absent, base + present,
                              filters=(other_chain,))
    assert result.unrepresentable == [], result.unrepresentable
    (mutation,) = result.mutations
    assert mutation.seat.key == ("eth2", "1:", "ip", "5", "u32")
    assert mutation.forward == (
        _filter_line("eth2", _QOS_2_PREFIX, "1:10", "5"),)

    # The same row in chain 0 is an occupant, so the chain is what separates them.
    same_row_in_chain_zero = _qos_2_dc_replace(other_chain, chain="0")
    occupied = _qos_2_reconcile(base + absent, base + present,
                                filters=(same_row_in_chain_zero,))
    assert occupied.mutations == []
    assert "filter band 5 on wan1/eth2 already holds" in " ".join(
        item.why for item in occupied.unrepresentable)


def test_qos_2_a_filter_under_another_qdisc_does_not_occupy_the_band() -> None:
    """Only filters under the classifier's own parent qdisc are the band's occupants:
    a pref 5 filter attached to a nested qdisc 2: is untouched by the whole-band
    rollback `tc filter del dev eth2 parent 1: ... prio 5 u32` (commit f23ad2a).
    """
    base = _infra("wan1", "eth2")
    absent, present = _qos_2_rules()

    nested_qdisc = _QoS2Qdisc(
        kind="htb", handle="2:", parent="1:10", default_classid=None,
        effective_options=("parent", "1:10"),
        raw="qdisc htb 2: parent 1:10 r2q 10", ordinal=9)
    nested_filter = _qos_2_filter(parent="2:", flowid="2:20")
    result = _qos_2_reconcile(base + absent, base + present,
                              filters=(nested_filter,), qdiscs=(nested_qdisc,))
    assert result.unrepresentable == [], result.unrepresentable
    (mutation,) = result.mutations
    assert mutation.seat.key == ("eth2", "1:", "ip", "5", "u32")
    assert mutation.forward == (
        _filter_line("eth2", _QOS_2_PREFIX, "1:10", "5"),)

    # The same row under the classifier's own qdisc is an occupant, so the parent
    # qdisc is what separates them.
    same_row_under_parent = _qos_2_dc_replace(
        nested_filter, parent="1:", flowid="1:20")
    occupied = _qos_2_reconcile(base + absent, base + present,
                                filters=(same_row_under_parent,),
                                qdiscs=(nested_qdisc,))
    assert occupied.mutations == []
    assert "filter band 5 on wan1/eth2 already holds" in " ".join(
        item.why for item in occupied.unrepresentable)


# --- campus labs: a VyOS shaper elsewhere does not hide a WAN-edge classifier ------
# The campus firewall carries VyOS shaper rules the compiler cannot reconcile (HTB is
# Linux only), so they fail to project. Taken as evidence about every interface, they
# refused the classifier a WAN-edge repair re-adds (E20 wan_shaping m3).

CAMPUS_KINDS = {"wan1": "linux", "fw1": "vyosnetworks_vyos"}


def _campus_band_repair() -> tuple[str, str]:
    """(classifier absent, classifier present) on the WAN edge beside a firewall shaper.
    The classifier states no filter band, as the campus graphs' do, so the compiler has to
    allocate one from an inventory it must prove complete."""
    base = _infra("wan1", "eth2") + _infra("fw1", "eth1")
    firewall_shaper = _rule("FW", "1:10", device="fw1", interface="eth1", rate="5Mbit")
    present = _rule("A", "1:10", rate="5Mbit", priority="1", prefix="10.10.10.0/24")
    absent = present.replace(':disc_source_prefix "10.10.10.0/24" ;', "")
    return base + firewall_shaper + absent, base + firewall_shaper + present


def test_a_classifier_on_the_wan_edge_compiles_beside_a_vyos_shaper() -> None:
    before, after = _campus_band_repair()

    result = _reconcile(before, after, CAMPUS_KINDS)

    assert result.unrepresentable == [], result.unrepresentable
    (mutation,) = result.mutations
    (command,) = mutation.forward
    assert command.startswith("tc filter add dev eth2 parent 1: protocol ip prio ")
    assert command.endswith(" u32 match ip src 10.10.10.0/24 flowid 1:10")


def test_a_rule_that_fails_on_the_same_device_still_withholds_the_classifier() -> None:
    before, after = _campus_band_repair()
    broken = _rule("BROKEN", "1:30", device="wan1", interface="eth2", rate="5Mbit") + \
        f"\n:QoS_BROKEN :activatedOnL2 {_interface('fw1', 'eth1')} .\n"

    result = _reconcile(before + broken, after + broken, CAMPUS_KINDS)

    assert result.mutations == [] and result.commits == []
    why = " ".join(item.why for item in result.unrepresentable)
    assert "graph classifier inventory is not provably complete" in why
    assert ":QoS_BROKEN" in why and ":QoS_FW" not in why
