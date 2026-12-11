"""A :PortObject appearing in one graph only must not veto the plan.

Port objects are global (`PortObject_443` is port 443 whoever names it), so the faulty
and desired graphs of one network usually share them and the existing firewall-port test
never sees one change. But the realistic remediation is exactly the other case: the
desired rule matches a port no rule matched before, so its `:PortObject` exists in the
desired graph only and the diff reports an ADDED individual of a class no emitter
covers. Before `:PortObject` joined STRUCTURAL, that single descriptive node made the
whole plan Unrepresentable -- the rule change the FirewallRule emitter could express was
refused along with it.

What is checked here:

  - a rule matching a brand-new port compiles: the new PortObject lands in
    plan.structural, the port line reaches the device, nothing is Unrepresentable;
  - a PortObject changing alone (no rule touches it) compiles to no commands at all,
    reported as structural rather than as a coverage gap.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

# tests/ -> kg2network/ -> graph_management/: the package is imported by name.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sut.KG_sparql_full.graph_management.kg2network import GraphContext, compile_delta, diff, load  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.tests.firewall_evidence_fixture import (  # noqa: E402
    fixture_firewall_evidence,
)

KINDS = {"firewall": "vyosnetworks_vyos"}

#: The before graph: everything the rule will hang off, and no PortObject at all.
BASE = """\
@prefix : <http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .

:PhysicalChassis_firewall a :PhysicalChassis, owl:NamedIndividual ;
    rdfs:label "firewall"@en ; :factKind "configuration" .

:OS_VyOS_firewall a :Device, owl:NamedIndividual ;
    rdfs:label "firewall_VyOS"@en ; :factKind "configuration" ;
    :hostedOn :PhysicalChassis_firewall .

:FirewallRuleset_firewall_LAN a :FirewallRuleset, owl:NamedIndividual ;
    rdfs:label "LAN"@en ; :factKind "configuration" ;
    :rulesetDefaultAction "drop" .

:AddressObject_any a :AddressObject, owl:NamedIndividual ;
    rdfs:label "any"@en ; :factKind "configuration" ; :addr_prefix "0.0.0.0/0" .
"""

NEW_PORT = """
:PortObject_8443 a :PortObject, owl:NamedIndividual ;
    rdfs:label "8443"@en ; :factKind "configuration" ; :port_spec "8443" .
"""

NEW_RULE = """
:FirewallRule_firewall_LAN_30 a :FirewallRule, owl:NamedIndividual ;
    rdfs:label "LAN-30"@en ; :factKind "configuration" ;
    :ruleInRuleset :FirewallRuleset_firewall_LAN ;
    :fw_order "30"^^xsd:integer ;
    :fw_action "accept" ;
    :fw_flow "tcp" ;
    :fwSourceAddress :AddressObject_any ;
    :fwDestinationAddress :AddressObject_any ;
    :fwDestinationPort :PortObject_8443 .
"""


def _plan(after_extra: str):
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "before.ttl").write_text(BASE, encoding="utf-8")
        (base / "after.ttl").write_text(BASE + after_extra, encoding="utf-8")
        before, after = load(base / "before.ttl"), load(base / "after.ttl")
        before_ctx = GraphContext(before, kinds=KINDS)
        after_ctx = GraphContext(after, kinds=KINDS)
        return compile_delta(
            diff(before, after), before_ctx, after_ctx,
            firewall_evidence=fixture_firewall_evidence(
                before_ctx, after_ctx))


def test_a_rule_matching_a_brand_new_port_compiles() -> None:
    plan = _plan(NEW_PORT + NEW_RULE)
    assert plan.unrepresentable == [], \
        f"a descriptive PortObject vetoed the plan: {plan.unrepresentable}"
    assert ":PortObject_8443" in plan.structural, plan.structural
    commands = [line for change in plan.to_ani()["changes"]
                for line in change["commands"]]
    assert "set firewall ipv4 name LAN rule 30 destination port 8443" in commands, commands
    print("  new port + rule    : rule compiles, PortObject is expected-silent")


def test_a_port_object_alone_configures_nothing() -> None:
    plan = _plan(NEW_PORT)
    assert plan.unrepresentable == [], plan.unrepresentable
    assert plan.commands == [], \
        f"a PortObject with no rule compiled to commands: {plan.commands}"
    assert ":PortObject_8443" in plan.structural, plan.structural
    print("  port alone         : no commands, reported structural")


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
    print("\nport object structural: every check passed")
