"""A firewall rule's destination port must survive the trip from graph to device.

The port used to be a literal on the rule (`:fw_port`). It is now an individual: the
rule points at a `:PortObject` through `:fwDestinationPort`, and `:port_spec` carries the
value -- the same shape `:fwDestinationAddress` has had on the address side all along.

That indirection is exactly the kind that fails silently. Reading the new predicate with
the old literal accessor returns an IRI where a port number is expected, and reading the
old predicate after the rename returns None; both compile to a rule with no port, which
is a *wider* policy than the graph describes and no error anywhere. The emitter's own
docstring records that this already happened once for `:fw_flow`.

What is checked here:

  - a rule naming a port compiles to a `destination port` line carrying it;
  - the unconstrained matcher (PortObject_any, ":port_spec 0-65535") emits no port
    line at all, rather than the literal range -- the two are different policies, and
    writing the range back would make the rule differ from the graph it came from;
  - a :PortObject with no :port_spec is treated as unconstrained rather than crashing
    or leaking an IRI into the configuration.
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

#: Everything the rule hangs off, minus the rule itself: the `before` graph. The device
#: is resolved from the rule's IRI (`:FirewallRule_<device>_...`), the ruleset name from
#: its label, and the addresses from `:addr_prefix`.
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

:PortObject_443 a :PortObject, owl:NamedIndividual ;
    rdfs:label "443"@en ; :factKind "configuration" ; :port_spec "443" .

:PortObject_any a :PortObject, owl:NamedIndividual ;
    rdfs:label "any"@en ; :factKind "configuration" ; :port_spec "0-65535" .

:PortObject_silent a :PortObject, owl:NamedIndividual ;
    rdfs:label "silent"@en ; :factKind "configuration" .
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
    :fwDestinationPort :{port} .
"""


def _commands(port: str) -> list[str]:
    """Commands compiled for a rule added to the ruleset, matching on `port`."""
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "before.ttl").write_text(HEADER, encoding="utf-8")
        (base / "after.ttl").write_text(HEADER + RULE.format(port=port), encoding="utf-8")
        before, after = load(base / "before.ttl"), load(base / "after.ttl")
        before_ctx = GraphContext(before, kinds=KINDS)
        after_ctx = GraphContext(after, kinds=KINDS)
        plan = compile_delta(
            diff(before, after), before_ctx, after_ctx,
            firewall_evidence=fixture_firewall_evidence(
                before_ctx, after_ctx))
    assert plan.unrepresentable == [], plan.unrepresentable
    payload = plan.to_ani()
    assert payload["changes"], "the added rule compiled to nothing"
    return [line for change in payload["changes"] for line in change["commands"]]


def test_named_port_reaches_the_device() -> None:
    commands = _commands("PortObject_443")
    assert "set firewall ipv4 name LAN rule 20 destination port 443" in commands, commands
    # The rest of the matcher must still be there: a port resolved through the wrong
    # accessor would be the first thing to go, but not the only thing.
    assert "set firewall ipv4 name LAN rule 20 action accept" in commands, commands
    assert "set firewall ipv4 name LAN rule 20 protocol tcp" in commands, commands
    print("  named port         : :port_spec 443 -> destination port 443")


def test_unconstrained_port_writes_no_port_line() -> None:
    """PortObject_any says "every port", which VyOS spells by saying nothing.

    Writing `destination port 0-65535` would configure a range the operator never set,
    and the rule would then differ from the graph on the very next diff.
    """
    for port in ("PortObject_any", "PortObject_silent"):
        commands = _commands(port)
        assert not any("destination port" in line for line in commands), (port, commands)
        assert "set firewall ipv4 name LAN rule 20 action accept" in commands, (port, commands)
        assert not any("PortObject" in line for line in commands), \
            f"an IRI leaked into the configuration: {commands}"
    print("  unconstrained port : no port line, no IRI in the configuration")


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
    print("\nfirewall port: every check passed")
