"""Firewall preflight cannot leak applications of withheld native state."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from rdflib import Graph

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sut.KG_sparql_full.graph_management.kg2network import GraphContext, compile_delta, diff, load  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.tests.application_evidence_fixture import (  # noqa: E402
    fixture_application_evidence,
)


PREFIXES = """\
@prefix : <http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
"""


def _device(name: str) -> str:
    return f"""
:PhysicalChassis_{name} a :PhysicalChassis, owl:NamedIndividual ;
    rdfs:label "{name}"@en ; :factKind "configuration" .
:OS_{name} a :Device, owl:NamedIndividual ;
    rdfs:label "{name}_OS"@en ; :factKind "configuration" ;
    :hostedOn :PhysicalChassis_{name} .
"""


def _zones(device: str) -> str:
    return f"""
:SecurityZone_{device}_A a :SecurityZone, owl:NamedIndividual ;
    rdfs:label "A"@en ; :factKind "configuration" ;
    :zoneOnDevice :OS_{device} .
:SecurityZone_{device}_B a :SecurityZone, owl:NamedIndividual ;
    rdfs:label "B"@en ; :factKind "configuration" ;
    :zoneOnDevice :OS_{device} .
:L3_{device}_a a :L3Interface, owl:NamedIndividual ;
    rdfs:label "eth1"@en ; :factKind "configuration" ;
    :l3ManagedBy :OS_{device} ;
    :interfacePartOfZone :SecurityZone_{device}_A .
:L3_{device}_b a :L3Interface, owl:NamedIndividual ;
    rdfs:label "eth2"@en ; :factKind "configuration" ;
    :l3ManagedBy :OS_{device} ;
    :interfacePartOfZone :SecurityZone_{device}_B .
"""


def _ruleset(device: str, name: str = "BLOCKED",
             default: str = "drop") -> str:
    return f"""
:FWRuleset_{device}_{name} a :FirewallRuleset, owl:NamedIndividual ;
    rdfs:label "{name}"@en ; :factKind "configuration" ;
    :rulesetDefaultAction "{default}" .
"""


def _ambiguous_rule(device: str, name: str = "BLOCKED") -> str:
    return f"""
:FirewallRule_{device}_ambiguous a :FirewallRule, owl:NamedIndividual ;
    rdfs:label "ambiguous"@en ; :factKind "configuration" ;
    :ruleInRuleset :FWRuleset_{device}_{name}, "{name}" ;
    :fw_order "20"^^xsd:integer ; :fw_action "accept" .
"""


def _application(kind: str, device: str, reference: str,
                 suffix: str = "blocked") -> tuple[str, str]:
    if kind == "zone":
        iri = f":ZonePairPolicy_{device}_{suffix}"
        body = f"""
{iri} a :ZonePairPolicy, owl:NamedIndividual ;
    rdfs:label "A-TO-B"@en ; :factKind "configuration" ;
    :policyFromZone :SecurityZone_{device}_A ;
    :policyToZone :SecurityZone_{device}_B ;
    :policyUsesRuleset {reference} .
"""
    else:
        iri = f":HookPolicy_{device}_{suffix}"
        body = f"""
{iri} a :HookPolicy, owl:NamedIndividual ;
    rdfs:label "forward-filter-10"@en ; :factKind "configuration" ;
    :hookChain "forward" ; :hookTable "filter" ;
    :hookOrder "10"^^xsd:integer ;
    :policyAppliesAt :OS_{device} ;
    :policyUsesRuleset {reference} .
"""
    return iri, body


def _plan(before_ttl: str, after_ttl: str, kinds: dict[str, str]):
    before = Graph().parse(data=before_ttl, format="turtle")
    after = Graph().parse(data=after_ttl, format="turtle")
    before_ctx = GraphContext(before, kinds=kinds)
    after_ctx = GraphContext(after, kinds=kinds)
    return compile_delta(
        diff(before, after), before_ctx, after_ctx,
        application_evidence=fixture_application_evidence(
            before_ctx, after_ctx))


@pytest.mark.parametrize("kind", ["zone", "hook"])
@pytest.mark.parametrize("literal", [False, True])
def test_application_of_a_withheld_ruleset_is_blocked(kind: str,
                                                       literal: bool) -> None:
    before = PREFIXES + _device("fw") + _zones("fw")
    reference = '"BLOCKED"' if literal else ":FWRuleset_fw_BLOCKED"
    application_iri, application = _application(kind, "fw", reference)
    ruleset_iri = ":FWRuleset_fw_BLOCKED"
    rule_iri = ":FirewallRule_fw_ambiguous"
    after = before + _ruleset("fw") + _ambiguous_rule("fw") + application

    plan = _plan(before, after, {"fw": "vyos"})

    assert plan.to_ani()["changes"] == [], plan.to_ani()
    failures = {item.iri: item.why for item in plan.unrepresentable}
    assert {rule_iri, ruleset_iri, application_iri} <= set(failures), failures
    assert "withheld" in failures[ruleset_iri]
    assert "withheld" in failures[application_iri]


@pytest.mark.parametrize("kind", ["zone", "hook"])
@pytest.mark.parametrize("literal", [False, True])
def test_application_cannot_borrow_a_ruleset_from_another_device(
        kind: str, literal: bool) -> None:
    before = (PREFIXES + _device("fw-a") + _device("fw-b") + _zones("fw-b")
              + _ruleset("fw-a", "R"))
    reference = '"R"' if literal else ":FWRuleset_fw-a_R"
    application_iri, application = _application(
        kind, "fw-b", reference, suffix="foreign")

    plan = _plan(before, before + application,
                 {"fw-a": "vyos", "fw-b": "vyos"})

    assert plan.to_ani()["changes"] == [], plan.to_ani()
    failures = {item.iri: item.why for item in plan.unrepresentable}
    assert application_iri in failures, failures
    assert "fw-b" in failures[application_iri]


def test_withholding_is_scoped_by_native_ruleset_seat() -> None:
    before = (PREFIXES + _device("fw-a") + _device("fw-b") + _zones("fw-b")
              + _ruleset("fw-a", "R") + _ruleset("fw-b", "R"))
    application_iri, application = _application(
        "zone", "fw-b", ":FWRuleset_fw-b_R", suffix="local")
    after = before + _ambiguous_rule("fw-a", "R") + application

    plan = _plan(before, after, {"fw-a": "vyos", "fw-b": "vyos"})

    failures = {item.iri: item.why for item in plan.unrepresentable}
    assert ":FirewallRule_fw-a_ambiguous" in failures, failures
    assert application_iri not in failures, failures
    commands = [line for change in plan.to_ani()["changes"]
                for line in change["commands"]]
    assert commands == ["set firewall zone B from A firewall name R"], commands


def _minted_ruleset(fact_kind: str = "configuration",
                    iri: str = ":Ruleset_agent_AAA") -> str:
    return f"""
{iri} a :FirewallRuleset, owl:NamedIndividual ;
    rdfs:label "AAA"@en ; :factKind "{fact_kind}" ;
    :rulesetDefaultAction "drop" .
"""


def _commands(plan) -> list[str]:
    return [line for change in plan.to_ani()["changes"]
            for line in change["commands"]]


@pytest.mark.parametrize("literal", [True, False])
def test_zone_pair_removal_does_not_vacate_a_ruleset_used_by_a_hook(
        literal: bool) -> None:
    base = PREFIXES + _device("fw") + _zones("fw")
    pair_iri, pair = _application(
        "zone", "fw", ":Ruleset_agent_AAA", suffix="owner")
    del pair_iri
    hook_reference = '"AAA"' if literal else ":Ruleset_agent_AAA"
    hook_iri, hook = _application(
        "hook", "fw", hook_reference, suffix="survivor")
    del hook_iri
    before = (base + _minted_ruleset() + _ruleset("fw", "BBB", "drop")
              + pair + hook)
    after = (base + _minted_ruleset() + _ruleset("fw", "BBB", "accept")
             + hook)

    plan = _plan(before, after, {"fw": "vyos"})
    commands = _commands(plan)

    assert "delete firewall ipv4 name AAA" not in commands, commands
    if literal:
        failures = {item.iri: item.why for item in plan.unrepresentable}
        assert ":Ruleset_agent_AAA" in failures, failures
        assert ":HookPolicy_fw_survivor" in failures[":Ruleset_agent_AAA"]
    else:
        assert plan.unrepresentable == [], plan.unrepresentable
        assert "set firewall ipv4 name BBB default-action accept" in commands


def test_ambiguous_inverse_ownership_reports_the_vacated_source_seat() -> None:
    base = (PREFIXES + _device("fw-a") + _device("fw-b")
            + _zones("fw-a") + _zones("fw-b"))
    pair_a_iri, pair_a = _application(
        "zone", "fw-a", ":Ruleset_agent_AAA", suffix="owner")
    pair_b_iri, pair_b = _application(
        "zone", "fw-b", ":Ruleset_agent_AAA", suffix="contender")
    before = (base + _minted_ruleset() + _ruleset("fw-a", "BBB", "drop")
              + pair_a)
    after = (base + _minted_ruleset() + _ruleset("fw-a", "BBB", "accept")
             + pair_a + pair_b)

    plan = _plan(before, after, {"fw-a": "vyos", "fw-b": "vyos"})
    failures = {item.iri: item.why for item in plan.unrepresentable}

    assert pair_b_iri in failures, failures
    assert ":Ruleset_agent_AAA" in failures, failures
    assert pair_a_iri in failures[":Ruleset_agent_AAA"]
    assert "delete firewall ipv4 name AAA" not in _commands(plan)
    assert not any("firewall name AAA" in line for line in _commands(plan))


@pytest.mark.parametrize("literal", [True, False])
def test_observed_ruleset_cannot_turn_a_surviving_application_into_a_delete(
        literal: bool) -> None:
    base = PREFIXES + _device("fw")
    reference = '"AAA"' if literal else ":FWRuleset_fw_AAA"
    hook_iri, hook = _application(
        "hook", "fw", reference, suffix="observed-survivor")
    del hook_iri
    before = (base + _minted_ruleset(
        "configuration", ":FWRuleset_fw_AAA")
        + _ruleset("fw", "BBB", "drop") + hook)
    after = (base + _minted_ruleset("observed", ":FWRuleset_fw_AAA")
             + _ruleset("fw", "BBB", "accept") + hook)

    plan = _plan(before, after, {"fw": "vyos"})
    failures = {item.iri: item.why for item in plan.unrepresentable}

    assert ":FWRuleset_fw_AAA" in failures, failures
    assert ":HookPolicy_fw_observed-survivor" in failures[":FWRuleset_fw_AAA"]
    assert "delete firewall ipv4 name AAA" not in _commands(plan)


def test_shipped_ambiguous_rules_do_not_leak_missing_bindings() -> None:
    bench = Path(__file__).resolve().parents[5]
    scenario = "scn_559cc10b977eda18a954117c"
    source = bench / "sut" / "kg_constraint_agentic_ai"
    if not (source / "faulty_graph" / scenario).is_dir():
        pytest.skip(f"optional corpus fixture is not present: {source / 'faulty_graph' / scenario}")
    before = load(source / "faulty_graph" / scenario)
    after = load(source / "resolv_graph" / scenario / "instances_resolved.ttl")
    kinds = {
        "fw-ext": "vyos",
        "fw-int": "vyos",
        "leaf1": "nokia_srlinux",
        "leaf2": "nokia_srlinux",
        "spine1": "nokia_srlinux",
    }
    delta = diff(before, after)
    plan = compile_delta(
        delta,
        GraphContext(before, kinds=kinds),
        GraphContext(after, kinds=kinds),
    )

    assert plan.to_ani()["changes"] == [], plan.to_ani()
    failed = {item.iri for item in plan.unrepresentable}
    assert {
        ":FirewallRule_DMZ_TO_GUEST_20_web1_ping_guest1",
        ":FirewallRule_GUEST_TO_DMZ_20_guest1_ping_web1",
        ":FirewallRuleset_DMZ_TO_GUEST",
        ":FirewallRuleset_GUEST_TO_DMZ",
        ":ZonePairPolicy_DMZ_TO_GUEST",
        ":ZonePairPolicy_GUEST_TO_DMZ",
    } <= failed

    # These closure changes alter only rule-level from/to-zone annotations while
    # the native rule seats stay byte-identical. Under the old projection they
    # were silent no-ops; then the compiler certified the shortcut against the
    # authoritative ZonePairPolicy binding and refused these corrupted literals
    # ('GUEST' where the attached policy declares INTERNAL) by name.
    #
    # The ontology has since retracted :fromZone / :toZone from :FirewallRule,
    # so the assertion is written to hold on both sides of that line: a corpus
    # generated before it still carries the annotations and their change is now
    # refused as an unrepresented fact naming the property, while a corpus
    # regenerated after it carries none and these rules raise nothing at all.
    # What must never come back is the silent no-op.
    whys = {item.iri: item.why for item in plan.unrepresentable}
    for iri in (
        ":FWRule_fw-ext_DMZ_INTERNAL_DMZ-TO-INTERNAL-40__web1-ping-guest1_",
        ":FWRule_fw-ext_INTERNAL_DMZ_INTERNAL-TO-DMZ-60__guest1-to-web_",
        ":FWRule_fw-ext_INTERNAL_DMZ_INTERNAL-TO-DMZ-70__guest1-ping-web_",
    ):
        if iri not in whys:
            assert not any(
                str(rule).endswith(iri[1:]) and (str(predicate).endswith("fromZone")
                                                 or str(predicate).endswith("toZone"))
                for rule, predicate, _ in after), (
                "the corpus still states a retracted zone property on "
                f"{iri}, so its change owes a named refusal")
            continue
        assert ":fromZone" in whys[iri] or ":toZone" in whys[iri], whys[iri]
