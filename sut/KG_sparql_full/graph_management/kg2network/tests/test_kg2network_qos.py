"""Legacy QoS spellings and incremental safety boundaries.

The one-context renderer intentionally still uses the legacy emitter. Real
before/after compilation now projects complete HTB class seats: leaf-only edits carry
exact compensation. General classifier transitions remain refused because the graph
has no distinct u32 filter preference/handle identity; the one bounded exception adds
one source-prefix classifier to a proven-empty inventory and owns its whole preference
band. In particular ``:setPriority`` is an HTB class value and is never proof of filter
identity.
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

# tests/ -> kg2network/ -> graph_management/: the package is imported by name.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sut.KG_sparql_full.graph_management.kg2network import GraphContext, compile_delta, diff, load  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.emitters import STRUCTURAL  # noqa: E402
from .qos_evidence_fixture import fixture_qos_evidence

HEALTHY = Path(__file__).resolve().parents[5] / \
    "benchmarks" / "testbeds" / "containerlab" / "sme01-qos" / "states" / "healthy.json"

LINUX = {"wan1": "linux"}

BASE = """\
@prefix : <http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .

:PhysicalChassis_wan1 a :PhysicalChassis, owl:NamedIndividual ;
    rdfs:label "wan1"@en ; :factKind "configuration" .

:OS_linux_wan1 a :Device, owl:NamedIndividual ;
    rdfs:label "wan1_linux"@en ; :factKind "configuration" ;
    :hostedOn :PhysicalChassis_wan1 .

:L2_wan1_eth2 a :L2Interface, owl:NamedIndividual ;
    rdfs:label "eth2"@en ; :factKind "configuration" ;
    :l2ManagedBy :OS_linux_wan1 .

:ShapingRate_wan1_eth2_10Mbit a :ShapingRate, owl:NamedIndividual ;
    rdfs:label "10Mbit"@en ; :factKind "configuration" .

:Priority_1 a :Priority, owl:NamedIndividual ;
    rdfs:label "1"@en ; :factKind "configuration" .

:Priority_2 a :Priority, owl:NamedIndividual ;
    rdfs:label "2"@en ; :factKind "configuration" .
"""

#: The assured class as the cos parser records it. `{disc10}` spells the
#: :disc_source_prefix triple, or nothing for a class whose filter is absent (the
#: generator's na_values drop the "N/A" literal entirely).
ASSURED = """
:Discriminant_wan1_1_10 a :Discriminant, owl:NamedIndividual ;
    rdfs:label "1:10"@en ; :factKind "configuration" {disc10}.

:TransmitRate_wan1_1_10 a :TransmitRate, owl:NamedIndividual ;
    rdfs:label "{rate10}"@en ; :factKind "configuration" .

:QoSRule_wan1_1_10 a :QoSRule, owl:NamedIndividual ;
    rdfs:label "1:10"@en ; :factKind "configuration" ;
    :activatedOnL2 :L2_wan1_eth2 ;
    :setTransmitRate :TransmitRate_wan1_1_10 ;
    :setPriority :Priority_1 ;
    :applyTo :Discriminant_wan1_1_10 ;
    :enforceShapingRate :ShapingRate_wan1_eth2_10Mbit .
"""

DEFAULT = """
:Discriminant_wan1_1_20 a :Discriminant, owl:NamedIndividual ;
    rdfs:label "1:20"@en ; :factKind "configuration" ;
    :disc_source_prefix "default" .

:TransmitRate_wan1_1_20 a :TransmitRate, owl:NamedIndividual ;
    rdfs:label "{rate20}"@en ; :factKind "configuration" .

:QoSRule_wan1_1_20 a :QoSRule, owl:NamedIndividual ;
    rdfs:label "1:20"@en ; :factKind "configuration" ;
    :activatedOnL2 :L2_wan1_eth2 ;
    :setTransmitRate :TransmitRate_wan1_1_20 ;
    :setPriority :Priority_2 ;
    :applyTo :Discriminant_wan1_1_20 ;
    :enforceShapingRate :ShapingRate_wan1_eth2_10Mbit .
"""

#: What the parser sees after the m1 fault: the circuit survives with one bare
#: default class -- rate 10Mbit, no priority, no filter of its own.
FAULTY_M1_DEFAULT = """
:Discriminant_wan1_1_20 a :Discriminant, owl:NamedIndividual ;
    rdfs:label "1:20"@en ; :factKind "configuration" ;
    :disc_source_prefix "default" .

:TransmitRate_wan1_1_20 a :TransmitRate, owl:NamedIndividual ;
    rdfs:label "10Mbit"@en ; :factKind "configuration" .

:QoSRule_wan1_1_20 a :QoSRule, owl:NamedIndividual ;
    rdfs:label "1:20"@en ; :factKind "configuration" ;
    :activatedOnL2 :L2_wan1_eth2 ;
    :setTransmitRate :TransmitRate_wan1_1_20 ;
    :applyTo :Discriminant_wan1_1_20 ;
    :enforceShapingRate :ShapingRate_wan1_eth2_10Mbit .
"""

WITH_FILTER = '; :disc_source_prefix "10.10.10.0/24" '

REFERENCE_FILTER = ("tc filter add dev eth2 parent 1: protocol ip prio 1 u32 "
                    "match ip src 10.10.10.0/24 flowid 1:10")


def _graph(rate10: str = "8Mbit", rate20: str = "2Mbit",
           disc10: str = WITH_FILTER) -> str:
    return (BASE + ASSURED.format(rate10=rate10, disc10=disc10)
            + DEFAULT.format(rate20=rate20))


def _plan(before_ttl: str, after_ttl: str, kinds: dict[str, str]):
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "before.ttl").write_text(before_ttl, encoding="utf-8")
        (base / "after.ttl").write_text(after_ttl, encoding="utf-8")
        before, after = load(base / "before.ttl"), load(base / "after.ttl")
        before_ctx = GraphContext(before, kinds=kinds)
        after_ctx = GraphContext(after, kinds=kinds)
        return compile_delta(
            diff(before, after), before_ctx, after_ctx,
            qos_evidence=fixture_qos_evidence(before_ctx, after_ctx))


def _payload(plan):
    assert plan.unrepresentable == [], plan.unrepresentable
    return plan.to_ani()["changes"]


def _assert_filter_identity_refusal(plan, *iris: str) -> str:
    assert plan.commands == [] and plan.mutations == [] and plan.commits == []
    assert set(iris) <= {item.iri for item in plan.unrepresentable}
    why = " ".join(item.why for item in plan.unrepresentable)
    assert "filter preference/handle" in why, why
    assert ":setPriority is HTB class priority" in why, why
    assert plan.to_ani()["changes"] == []
    return why


def _lines(changes, key):
    return [line for change in changes for line in change[key]]


def _reference_lines(prefix: str) -> list[str]:
    state = json.loads(HEALTHY.read_text(encoding="utf-8"))
    return [entry["command"] for entry in state["commands"]
            if entry["command"].startswith(prefix)]


def test_invert_fault_compiles_to_reference_spelling() -> None:
    changes = _payload(_plan(_graph(rate10="2Mbit", rate20="8Mbit"),
                             _graph(), LINUX))
    commands = _lines(changes, "commands")
    rollbacks = _lines(changes, "rollback_commands")
    expected = [line.replace("tc class add ", "tc class replace ", 1)
                for line in _reference_lines("tc class add ")
                if "classid 1:1 " not in line]
    assert expected, f"no leaf-class reference lines found in {HEALTHY}"
    assert sorted(commands) == sorted(expected), (commands, expected)
    assert ("tc class replace dev eth2 parent 1:1 classid 1:10 htb "
            "rate 2mbit ceil 10mbit prio 1") in rollbacks, rollbacks
    print(f"  invert: {len(expected)} reference lines matched, no filter noise")


def test_starve_fault_restores_rate_and_ceiling() -> None:
    changes = _payload(_plan(_graph(rate10="200Kbit"), _graph(), LINUX))
    commands = _lines(changes, "commands")
    assert commands == ["tc class replace dev eth2 parent 1:1 classid 1:10 htb "
                        "rate 8mbit ceil 10mbit prio 1"], commands
    print("  starve: single class restored, ceiling from the circuit")


def test_policy_removed_with_classifier_is_refused_without_native_identity() -> None:
    plan = _plan(BASE + FAULTY_M1_DEFAULT, _graph(), LINUX)
    _assert_filter_identity_refusal(plan, ":QoSRule_wan1_1_10")
    # No class half may leak when the filter half cannot be installed or undone.
    assert {item.iri for item in plan.unrepresentable} >= {
        ":QoSRule_wan1_1_10", ":QoSRule_wan1_1_20"}


def test_classifier_removed_fault_restores_one_proven_empty_filter_band() -> None:
    plan = _plan(_graph(disc10=""), _graph(), LINUX)
    assert plan.unrepresentable == [] and plan.structural == []
    assert len(plan.mutations) == 1
    mutation = plan.mutations[0]
    assert mutation.seat.kind == "qos-filter-band"
    assert mutation.seat.key == ("eth2", "1:", "ip", "1", "u32")
    assert mutation.forward == (REFERENCE_FILTER,)
    assert mutation.rollback == (
        "tc filter del dev eth2 parent 1: protocol ip prio 1 u32",)
    assert mutation.provenance == frozenset({":QoSRule_wan1_1_10"})


def test_class_with_classifier_removal_is_refused_without_delete_identity() -> None:
    plan = _plan(_graph(), BASE + DEFAULT.format(rate20="2Mbit"), LINUX)
    _assert_filter_identity_refusal(plan, ":QoSRule_wan1_1_10")


def test_rule_without_rate_or_filter_priority_is_refused() -> None:
    no_rate = _graph() + """
:QoSRule_wan1_1_30 a :QoSRule, owl:NamedIndividual ;
    rdfs:label "1:30"@en ; :factKind "configuration" ;
    :activatedOnL2 :L2_wan1_eth2 ;
    :setPriority :Priority_1 ;
    :enforceShapingRate :ShapingRate_wan1_eth2_10Mbit .
"""
    plan = _plan(_graph(), no_rate, LINUX)
    assert plan.unrepresentable, "an unstated guarantee must not be invented"
    assert "setTransmitRate" in plan.unrepresentable[0].why

    no_prio = _graph() + """
:Discriminant_wan1_1_40 a :Discriminant, owl:NamedIndividual ;
    rdfs:label "1:40"@en ; :factKind "configuration" ;
    :disc_source_prefix "10.10.30.0/24" .

:TransmitRate_wan1_1_40 a :TransmitRate, owl:NamedIndividual ;
    rdfs:label "1Mbit"@en ; :factKind "configuration" .

:QoSRule_wan1_1_40 a :QoSRule, owl:NamedIndividual ;
    rdfs:label "1:40"@en ; :factKind "configuration" ;
    :activatedOnL2 :L2_wan1_eth2 ;
    :setTransmitRate :TransmitRate_wan1_1_40 ;
    :applyTo :Discriminant_wan1_1_40 ;
    :enforceShapingRate :ShapingRate_wan1_eth2_10Mbit .
"""
    plan = _plan(_graph(), no_prio, LINUX)
    assert plan.unrepresentable, "a classifier without a priority must not guess one"
    assert "priority" in plan.unrepresentable[0].why
    print("  refusals: missing rate and missing filter priority both refused")


def test_agent_written_literals_are_tolerated() -> None:
    # The write tools let an agent replace the value-individual reference with the
    # value itself; the wan_shaping episodes write exactly this shape.
    literal_edit = _graph().replace(
        ":setTransmitRate :TransmitRate_wan1_1_10 ;",
        ':setTransmitRate "5Mbit" ;').replace(
        ":setPriority :Priority_1 ;", ':setPriority "3" ;')
    changes = _payload(_plan(_graph(), literal_edit, LINUX))
    commands = _lines(changes, "commands")
    assert ("tc class replace dev eth2 parent 1:1 classid 1:10 htb "
            "rate 5mbit ceil 10mbit prio 3") in commands, commands

    garbage = _graph().replace(
        ":setTransmitRate :TransmitRate_wan1_1_10 ;",
        ':setTransmitRate "quite fast" ;')
    plan = _plan(_graph(), garbage, LINUX)
    assert plan.unrepresentable, "a stray string must not become a rate"
    assert "expected a positive tc rate" in plan.unrepresentable[0].why
    assert plan.commands == [] and plan.mutations == [] and plan.commits == []
    assert plan.to_ani()["changes"] == []
    print("  agent literals: value-shaped tolerated, garbage refused")


def test_unverified_platforms_are_refused() -> None:
    for kind in ("nokia_srlinux", "vyosnetworks_vyos"):
        plan = _plan(_graph(rate10="2Mbit", rate20="8Mbit"), _graph(),
                     {"wan1": kind})
        assert plan.unrepresentable, f"{kind} must refuse, not guess"
    print("  srlinux/vyos: refused (unverified syntax)")


def test_value_objects_are_structural() -> None:
    for cls in (":TransmitRate", ":Priority", ":ShapingRate", ":QoSProtocol"):
        assert cls in STRUCTURAL, f"{cls} missing from STRUCTURAL"
    print("  value objects: expected-silent")


#: Two classes sharing priority 1, which is the shape `tc filter del ... prio 1 u32`
#: cannot address one member of. Built here rather than from ASSURED/DEFAULT so the
#: prefixes are stated literally and a rewrite of those fixtures cannot quietly make
#: this one stop testing anything.
SHARED_BAND = """
:Discriminant_band_10 a :Discriminant, owl:NamedIndividual ;
    rdfs:label "1:10"@en ; :factKind "configuration" ;
    :disc_source_prefix "{prefix10}" .
:Discriminant_band_20 a :Discriminant, owl:NamedIndividual ;
    rdfs:label "1:20"@en ; :factKind "configuration" ;
    :disc_source_prefix "10.0.20.0/24" .

:TransmitRate_band a :TransmitRate, owl:NamedIndividual ;
    rdfs:label "5Mbit"@en ; :factKind "configuration" .

:QoSRule_band_10 a :QoSRule, owl:NamedIndividual ;
    rdfs:label "1:10"@en ; :factKind "configuration" ;
    :activatedOnL2 :L2_wan1_eth2 ;
    :setTransmitRate :TransmitRate_band ;
    :setPriority :Priority_1 ;
    :applyTo :Discriminant_band_10 ;
    :enforceShapingRate :ShapingRate_wan1_eth2_10Mbit .

:QoSRule_band_20 a :QoSRule, owl:NamedIndividual ;
    rdfs:label "1:20"@en ; :factKind "configuration" ;
    :activatedOnL2 :L2_wan1_eth2 ;
    :setTransmitRate :TransmitRate_band ;
    :setPriority :Priority_1 ;
    :applyTo :Discriminant_band_20 ;
    :enforceShapingRate :ShapingRate_wan1_eth2_10Mbit .
"""


def test_editing_a_classifier_does_not_take_its_siblings_down() -> None:
    """`tc filter del ... prio N u32` takes the whole band, on edit as well as removal.

    The removal path already refused a shared band. The edit path reached the same
    delete without the guard, so changing one class's prefix removed every classifier
    that shared its priority: the plan reported success while the sibling's traffic
    fell into the qdisc default.
    """
    before = BASE + SHARED_BAND.format(prefix10="10.0.10.0/24")
    after = BASE + SHARED_BAND.format(prefix10="10.0.11.0/24")
    assert before != after, "the fixture must actually change the classifier"

    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "b.ttl").write_text(before, encoding="utf-8")
        (base / "a.ttl").write_text(after, encoding="utf-8")
        b, a = load(base / "b.ttl"), load(base / "a.ttl")
        delta = diff(b, a)
        touched = [c.subject.iri for c in delta.changes if "QoSRule_band_10" in c.subject.iri]
        assert touched, [c.subject.iri for c in delta.changes]
        ctx_before = GraphContext(b, kinds={"wan1": "linux"})
        ctx_after = GraphContext(a, kinds={"wan1": "linux"})
        assert ctx_before.qos_classifier_band(
            interface=":L2_wan1_eth2", priority="1") == ("1:10", "1:20")
        plan = compile_delta(
            delta, ctx_before, ctx_after,
            qos_evidence=fixture_qos_evidence(ctx_before, ctx_after))

    _assert_filter_identity_refusal(plan, ":QoSRule_band_10")


CEIL_BAND = """
:ShapingRate_wan1_eth2_8Mbit a :ShapingRate, owl:NamedIndividual ;
    rdfs:label "8Mbit"@en ; :factKind "configuration" .
:Discriminant_ceil a :Discriminant, owl:NamedIndividual ;
    rdfs:label "1:30"@en ; :factKind "configuration" ;
    :disc_source_prefix "10.0.30.0/24" .
:TransmitRate_ceil a :TransmitRate, owl:NamedIndividual ;
    rdfs:label "5Mbit"@en ; :factKind "configuration" .
:QoSRule_ceil a :QoSRule, owl:NamedIndividual ;
    rdfs:label "1:30"@en ; :factKind "configuration" ;
    :activatedOnL2 :L2_wan1_eth2 ;
    :setTransmitRate :TransmitRate_ceil ;
    :setPriority :Priority_2 ;
    :enforceShapingRate :ShapingRate_wan1_eth2_10Mbit{ceiling} .
"""


def _class_line(after_ttl: str) -> str:
    plan = _plan(BASE, after_ttl, {"wan1": "linux"})
    assert plan.unrepresentable == [], [u.why for u in plan.unrepresentable]
    assert plan.commands == [] and len(plan.mutations) == 1
    mutation = plan.mutations[0]
    assert len(mutation.forward) == len(mutation.rollback) == 1
    assert mutation.rollback == ("tc class del dev eth2 classid 1:30",)
    payload = plan.to_ani()
    assert all("tc filter" not in line for change in payload["changes"]
               for line in change["commands"] + change["rollback_commands"])
    lines = [c for change in payload["changes"] for c in change["commands"]
             if "tc class" in c]
    assert len(lines) == 1, lines
    return lines[0]


def test_a_class_ceiling_caps_the_class_not_the_circuit() -> None:
    """`:enforceClassCeiling` states what one class may borrow up to.

    Before the ontology carried it, the circuit's own rate stood in, which is right
    only when a class may borrow the whole link. Reading the circuit rate for a class
    that states its own ceiling sent a class capped at 8Mbit out uncapped at 10.
    """
    capped = _class_line(BASE + CEIL_BAND.format(
        ceiling=" ;\n    :enforceClassCeiling :ShapingRate_wan1_eth2_8Mbit"))
    assert "ceil 8mbit" in capped, capped
    assert "ceil 10mbit" not in capped, capped
    print("  class ceiling: the class is capped where the graph caps it")


def test_a_graph_without_a_class_ceiling_still_borrows_the_circuit() -> None:
    """Graphs written before the term keep the reading they were written under."""
    uncapped = _class_line(BASE + CEIL_BAND.format(ceiling=""))
    assert "ceil 10mbit" in uncapped, uncapped
    print("  no class ceiling: falls back to the circuit rate, as before")


if __name__ == "__main__":
    test_invert_fault_compiles_to_reference_spelling()
    test_starve_fault_restores_rate_and_ceiling()
    test_policy_removed_fault_restores_the_classifier_too()
    test_classifier_removed_fault_is_not_an_empty_plan()
    test_removal_deletes_filter_before_class()
    test_rule_without_rate_or_filter_priority_is_refused()
    test_agent_written_literals_are_tolerated()
    test_unverified_platforms_are_refused()
    test_value_objects_are_structural()
    test_editing_a_classifier_does_not_take_its_siblings_down()
    test_a_class_ceiling_caps_the_class_not_the_circuit()
    test_a_graph_without_a_class_ceiling_still_borrows_the_circuit()
    print("\nqos: every check passed")
