"""Defects an audit of the compiler found, each pinned by the case that exposed it.

Every one of these produced a plan that reported success while the network was left in
a state neither graph describes, or refused a repair the graph fully supported. They
are gathered in one file because what they share is that shape, not a subsystem.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sut.KG_sparql_full.graph_management.kg2network import GraphContext, compile_delta, diff, load  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.model import Command, Plan  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.order import FILTERING  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.tests.application_evidence_fixture import (  # noqa: E402
    fixture_application_evidence,
)
from sut.KG_sparql_full.graph_management.kg2network.tests.firewall_evidence_fixture import (  # noqa: E402
    fixture_firewall_evidence,
)
from sut.KG_sparql_full.graph_management.kg2network.tests.interface_evidence_fixture import (  # noqa: E402
    fixture_address_evidence,
)

HEALTHY = Path(__file__).resolve().parents[5] / \
    "benchmarks" / "testbeds" / "containerlab" / "sme01-fw" / "states" / "healthy.json"

VYOS = {"fw": "vyos"}

BASE = """\
@prefix : <http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .

:PhysicalChassis_fw a :PhysicalChassis, owl:NamedIndividual ;
    rdfs:label "fw"@en ; :factKind "configuration" .

:OS_VyOS_fw a :Device, owl:NamedIndividual ;
    rdfs:label "fw_VyOS"@en ; :factKind "configuration" ;
    :hostedOn :PhysicalChassis_fw .

:L3_fw_eth1 a :L3Interface, owl:NamedIndividual ;
    rdfs:label "eth1"@en ; :factKind "configuration" ;
    :l3ManagedBy :OS_VyOS_fw .

:FirewallRuleset_fw_R a :FirewallRuleset, owl:NamedIndividual ;
    rdfs:label "R"@en ; :factKind "configuration" ;
    :rulesetDefaultAction "drop" .

:AddressObject_any a :AddressObject, owl:NamedIndividual ;
    rdfs:label "any"@en ; :factKind "configuration" ; :addr_prefix "0.0.0.0/0" .

:AddressObject_finance a :AddressObject, owl:NamedIndividual ;
    rdfs:label "finance"@en ; :factKind "configuration" ;
    :addr_prefix "10.10.30.0/24" .
"""

RULE = """
:FirewallRule_fw_R_10 a :FirewallRule, owl:NamedIndividual ;
    rdfs:label "10"@en ; :factKind "configuration" ;
    :ruleInRuleset :FirewallRuleset_fw_R ;
    :fw_order "10"^^xsd:integer ;
    :fw_action "{action}" {matchers} .
"""


def _plan(before_ttl: str, after_ttl: str, kinds=VYOS):
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "b.ttl").write_text(before_ttl, encoding="utf-8")
        (base / "a.ttl").write_text(after_ttl, encoding="utf-8")
        before, after = load(base / "b.ttl"), load(base / "a.ttl")
        before_ctx = GraphContext(before, kinds=kinds)
        after_ctx = GraphContext(after, kinds=kinds)
        return compile_delta(
            diff(before, after), before_ctx, after_ctx,
            application_evidence=fixture_application_evidence(
                before_ctx, after_ctx),
            address_evidence=fixture_address_evidence(
                before_ctx, after_ctx),
            firewall_evidence=fixture_firewall_evidence(
                before_ctx, after_ctx))


def _lines(plan, key="commands"):
    assert plan.unrepresentable == [], plan.unrepresentable
    return [line for change in plan.to_ani()["changes"] for line in change[key]]


def test_modified_rule_is_not_rebuilt_from_scratch() -> None:
    """A rule the graph describes in six fields carries more on the device.

    20 of the 57 rules in the shipped firewall state match on `state established`
    and 17 on `icmp type-name`, and the graph has no vocabulary for either. Deleting
    the rule to set the six fields back destroyed them; on rule 10, the first rule of
    a drop-default ruleset, that turns the whole zone pair into accept-any.
    """
    before = BASE + RULE.format(action="drop", matchers="")
    after = BASE + RULE.format(action="accept", matchers="")
    commands = _lines(_plan(before, after))
    assert not any(line.startswith("delete firewall ipv4 name R rule 10")
                   and line.endswith("rule 10") for line in commands), commands
    assert commands == ["set firewall ipv4 name R rule 10 action accept"], commands
    print("  rule rebuild: action overwritten in place, invisible matchers survive")


def test_dropped_matcher_is_cleared_on_its_own() -> None:
    before = BASE + RULE.format(
        action="accept", matchers="; :fwSourceAddress :AddressObject_finance")
    after = BASE + RULE.format(action="accept", matchers="")
    commands = _lines(_plan(before, after))
    assert "delete firewall ipv4 name R rule 10 source address" in commands, commands
    assert not any(line == "delete firewall ipv4 name R rule 10" for line in commands)
    print("  dropped matcher: cleared by its own leaf, rule left standing")


def test_wildcard_matcher_emits_no_line() -> None:
    """`0.0.0.0/0` is the any sentinel, as `0-65535` already is on the port side."""
    before = BASE
    after = BASE + RULE.format(
        action="accept",
        matchers="; :fwSourceAddress :AddressObject_any ;\n    "
                 ":fwDestinationAddress :AddressObject_any")
    commands = _lines(_plan(before, after))
    assert commands == ["set firewall ipv4 name R rule 10 action accept"], commands
    assert "0.0.0.0/0" not in HEALTHY.read_text(encoding="utf-8"), \
        "the shipped state started spelling wildcards; revisit the sentinel"
    print("  wildcard: no line, matching the shipped state")


def test_unresolvable_matcher_is_refused_not_widened() -> None:
    after = BASE + RULE.format(
        action="accept", matchers="; :fwSourceAddress :AddressObject_ghost")
    plan = _plan(BASE, after)
    assert plan.unrepresentable, "a dangling matcher must not read as no constraint"
    assert "resolves to no address" in plan.unrepresentable[0].why
    print("  dangling matcher: refused, not silently widened to any")


def test_closure_byproduct_does_not_veto_the_plan() -> None:
    """An unregistered class pulled in by the closure, identical on both sides."""
    pool = """
:DHCPPool_fw_lan a :DHCPPool, owl:NamedIndividual ;
    rdfs:label "lan"@en ; :factKind "configuration" ;
    :poolOnInterface :L3_fw_eth1 ; :poolRange "10.0.0.100-10.0.0.200" .
"""
    address = """
:L3_fw_eth1 :interfaceAddress "10.0.0.1/24" .
"""
    plan = _plan(BASE + pool, BASE + pool + address)
    assert plan.unrepresentable == [], plan.unrepresentable
    assert any("address" in line for line in _lines(plan)), _lines(plan)
    print("  closure by-product: recorded as ignored, plan survives")


def test_any_is_read_as_no_constraint() -> None:
    """An agent writes what it means where the graph has a sentinel.

    The port side pins `0-65535` and the address side `0.0.0.0/0`, but a model
    writes `any`. Refusing that spelling turned an otherwise clear repair into an
    unrepresentable diff 18 times in one observed episode.
    """
    after = BASE + RULE.format(
        action="accept",
        matchers='; :fwDestinationPort "any" ;\n    :fwSourceAddress "any"')
    commands = _lines(_plan(BASE, after))
    assert commands == ["set firewall ipv4 name R rule 10 action accept"], commands

    garbage = BASE + RULE.format(
        action="accept", matchers='; :fwDestinationPort "the web port"')
    plan = _plan(BASE, garbage)
    assert plan.unrepresentable, "a stray phrase must not read as no constraint"
    print("  any: read as no constraint, garbage still refused")


def test_agent_created_ruleset_finds_its_device() -> None:
    """A ruleset an agent minted names no device anywhere.

    The generated ones get away with it because their IRI spells the device
    (`FWRuleset_fw-int_...`); an agent names its individuals however it likes. The
    zone pair that applies the ruleset does reach a device, so the walk goes
    backwards through `:policyUsesRuleset`. Observed live: an agent building a
    GUEST-to-DMZ policy had every one of its four individuals refused.
    """
    zones = BASE + """
:SecurityZone_fw_GUEST a :SecurityZone, owl:NamedIndividual ;
    rdfs:label "GUEST"@en ; :factKind "configuration" ; :zoneOnDevice :OS_VyOS_fw .
:SecurityZone_fw_DMZ a :SecurityZone, owl:NamedIndividual ;
    rdfs:label "DMZ"@en ; :factKind "configuration" ; :zoneOnDevice :OS_VyOS_fw .
:L3_fw_guest a :L3Interface, owl:NamedIndividual ;
    rdfs:label "eth2"@en ; :factKind "configuration" ;
    :l3ManagedBy :OS_VyOS_fw ; :interfacePartOfZone :SecurityZone_fw_GUEST .
:L3_fw_dmz a :L3Interface, owl:NamedIndividual ;
    rdfs:label "eth3"@en ; :factKind "configuration" ;
    :l3ManagedBy :OS_VyOS_fw ; :interfacePartOfZone :SecurityZone_fw_DMZ .
"""
    minted = zones + """
:FirewallRuleset_GUEST_TO_DMZ a :FirewallRuleset, owl:NamedIndividual ;
    rdfs:label "GUEST-TO-DMZ"@en ; :factKind "configuration" ;
    :rulesetDefaultAction "drop" .
:ZonePairPolicy_agent a :ZonePairPolicy, owl:NamedIndividual ; :factKind "configuration" ;
    :policyFromZone :SecurityZone_fw_GUEST ;
    :policyToZone :SecurityZone_fw_DMZ ;
    :policyUsesRuleset :FirewallRuleset_GUEST_TO_DMZ .
:FirewallRule_GUEST_TO_DMZ_20 a :FirewallRule, owl:NamedIndividual ;
    rdfs:label "20"@en ; :factKind "configuration" ;
    :ruleInRuleset :FirewallRuleset_GUEST_TO_DMZ ;
    :fw_order "20"^^xsd:integer ; :fw_action "accept" .
"""
    commands = _lines(_plan(zones, minted))
    assert "set firewall ipv4 name GUEST-TO-DMZ default-action drop" in commands, commands
    assert "set firewall zone DMZ from GUEST firewall name GUEST-TO-DMZ" in commands, commands
    ruleset = commands.index("set firewall ipv4 name GUEST-TO-DMZ default-action drop")
    binding = commands.index("set firewall zone DMZ from GUEST firewall name GUEST-TO-DMZ")
    assert ruleset < binding, f"the binding must follow the ruleset: {commands}"
    print("  minted ruleset: device resolved backwards through its zone pair")


def test_duplicate_forward_keeps_a_distinct_rollback() -> None:
    """Two individuals can render one line and still undo it differently."""
    plan = Plan()
    plan.commands = [
        Command(target="fw", command="set X", rollback="delete X", reason="a",
                order=FILTERING),
        Command(target="fw", command="set X", rollback="set X_old", reason="b",
                order=FILTERING),
    ]
    payload = plan.to_ani()["changes"][0]
    assert payload["commands"] == ["set X"], payload["commands"]
    assert payload["rollback_commands"].count("set X_old") == 1, payload
    print("  dedup: repeat forward dropped, its distinct compensation kept")


if __name__ == "__main__":
    test_modified_rule_is_not_rebuilt_from_scratch()
    test_dropped_matcher_is_cleared_on_its_own()
    test_wildcard_matcher_emits_no_line()
    test_unresolvable_matcher_is_refused_not_widened()
    test_closure_byproduct_does_not_veto_the_plan()
    test_any_is_read_as_no_constraint()
    test_agent_created_ruleset_finds_its_device()
    test_duplicate_forward_keeps_a_distinct_rollback()
    print("\naudit regressions: every check passed")
