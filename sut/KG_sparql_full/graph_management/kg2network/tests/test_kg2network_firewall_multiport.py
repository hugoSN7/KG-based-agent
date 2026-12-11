"""A rule naming several ports must keep every one of them.

The generator writes one row per (port, flow) pair, so a rule matching 80 and 443
carries two `:fwDestinationPort` links. The first-value accessor (`Individual.value`)
silently dropped all but the first sorted port -- a *narrower* match than the graph
describes, compiled with no error anywhere, against model.py's own rule of reading
`values` wherever a second object would change the command.

What is checked here:

  - two ports compile to one comma-separated `destination port` list (VyOS's spelling
    of a multi-port match), in stable numeric-ish order;
  - an unconstrained matcher among the ports dominates: the rule matches every port,
    so no port line is written at all.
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

HEADER = """\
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

:PortObject_80 a :PortObject, owl:NamedIndividual ;
    rdfs:label "80"@en ; :factKind "configuration" ; :port_spec "80" .

:PortObject_443 a :PortObject, owl:NamedIndividual ;
    rdfs:label "443"@en ; :factKind "configuration" ; :port_spec "443" .

:PortObject_any a :PortObject, owl:NamedIndividual ;
    rdfs:label "any"@en ; :factKind "configuration" ; :port_spec "0-65535" .
"""

RULE = """
:FirewallRule_firewall_LAN_20 a :FirewallRule, owl:NamedIndividual ;
    rdfs:label "LAN-20"@en ; :factKind "configuration" ;
    :ruleInRuleset :FirewallRuleset_firewall_LAN ;
    :fw_order "20"^^xsd:integer ;
    :fw_action "accept" ;
    :fw_flow "tcp" ;
    :fwSourceAddress :AddressObject_any ;
    :fwDestinationAddress :AddressObject_any ;
    :fwDestinationPort {ports} .
"""


def _commands(ports: str) -> list[str]:
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "before.ttl").write_text(HEADER, encoding="utf-8")
        (base / "after.ttl").write_text(HEADER + RULE.format(ports=ports),
                                        encoding="utf-8")
        before, after = load(base / "before.ttl"), load(base / "after.ttl")
        before_ctx = GraphContext(before, kinds=KINDS)
        after_ctx = GraphContext(after, kinds=KINDS)
        plan = compile_delta(
            diff(before, after), before_ctx, after_ctx,
            firewall_evidence=fixture_firewall_evidence(
                before_ctx, after_ctx))
    assert plan.unrepresentable == [], plan.unrepresentable
    return [line for change in plan.to_ani()["changes"]
            for line in change["commands"]]


def test_every_port_survives() -> None:
    commands = _commands(":PortObject_443 , :PortObject_80")
    assert "set firewall ipv4 name LAN rule 20 destination port 80,443" in commands, \
        commands
    print("  two ports          : destination port 80,443")


def test_an_unconstrained_matcher_dominates() -> None:
    commands = _commands(":PortObject_443 , :PortObject_any")
    assert not any("destination port" in line for line in commands), commands
    assert "set firewall ipv4 name LAN rule 20 action accept" in commands, commands
    print("  any among ports    : matches every port, no port line")


def _plan_for(ports: str, kinds: dict[str, str] = KINDS):
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "before.ttl").write_text(HEADER, encoding="utf-8")
        (base / "after.ttl").write_text(HEADER + RULE.format(ports=ports),
                                        encoding="utf-8")
        before, after = load(base / "before.ttl"), load(base / "after.ttl")
        before_ctx = GraphContext(before, kinds=kinds)
        after_ctx = GraphContext(after, kinds=kinds)
        return compile_delta(
            diff(before, after), before_ctx, after_ctx,
            firewall_evidence=fixture_firewall_evidence(
                before_ctx, after_ctx))


def test_a_dangling_port_reference_is_refused() -> None:
    """A reference to nowhere is not the any-matcher.

    Treating it as match-all silently erased the sibling constraint that DID resolve
    and widened the rule to every port -- refuse-to-invent applies here exactly as it
    does to a rule with no action.
    """
    plan = _plan_for(":PortObject_443 , :PortObject_ghost")
    assert plan.unrepresentable, "a reference to nowhere compiled as match-all"
    assert "resolves to no PortObject" in plan.unrepresentable[0].why, \
        plan.unrepresentable
    print("  dangling reference : refused, not widened")


def test_srlinux_refuses_a_multi_port_rule() -> None:
    """The comma list is VyOS spelling; SR Linux's value leaf takes one number."""
    plan = _plan_for(":PortObject_443 , :PortObject_80",
                     kinds={"firewall": "nokia_srlinux"})
    assert plan.unrepresentable, "a comma list reached an SR Linux command"
    assert "single port number" in plan.unrepresentable[0].why, plan.unrepresentable
    print("  SR Linux multiport : refused, not committed to fail")


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
    print("\nfirewall multiport: every check passed")
