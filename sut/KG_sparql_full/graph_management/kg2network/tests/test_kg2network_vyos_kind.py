"""The VyOS backend must answer to both names the platform travels under.

The concrete containerlab kind is `vyosnetworks_vyos` (the clab YAML, standalone
inventories). The abstract topology descriptor says just `vyos`, and that is what
`get_topology` reports -- so it is the kind apply_graph's inventory actually carries at
runtime. Until eac6f8d the mismatch was latent, because VyOS nodes were not graphable
and no firewall-owned individual could reach the compiler; the moment they became
graphable, an inventory built from `get_topology` made every firewall change compile to
Unrepresentable ("no backend for platform 'vyos'") and apply_graph refused the plan.

What is checked here:

  - both kind strings resolve to a registered backend, and to the same one;
  - the production path end to end: a firewall rule compiles to VyOS commands when the
    inventory says `vyos` (as get_topology does), and the two spellings compile to
    byte-identical command lists.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

# tests/ -> kg2network/ -> graph_management/: the package is imported by name.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sut.KG_sparql_full.graph_management.kg2network import GraphContext, compile_delta, diff, load  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.backends import backend_for  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.tests.firewall_evidence_fixture import (  # noqa: E402
    fixture_firewall_evidence,
)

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
    :fwDestinationPort :PortObject_443 .
"""


def _commands(kinds: dict[str, str]) -> list[str]:
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "before.ttl").write_text(HEADER, encoding="utf-8")
        (base / "after.ttl").write_text(HEADER + RULE, encoding="utf-8")
        before, after = load(base / "before.ttl"), load(base / "after.ttl")
        before_ctx = GraphContext(before, kinds=kinds)
        after_ctx = GraphContext(after, kinds=kinds)
        plan = compile_delta(
            diff(before, after), before_ctx, after_ctx,
            firewall_evidence=fixture_firewall_evidence(
                before_ctx, after_ctx))
    assert plan.unrepresentable == [], plan.unrepresentable
    payload = plan.to_ani()
    assert payload["changes"], "the added rule compiled to nothing"
    return [line for change in payload["changes"] for line in change["commands"]]


def test_both_kind_spellings_are_registered() -> None:
    concrete = backend_for("vyosnetworks_vyos")
    abstract = backend_for("vyos")
    assert concrete is not None, "concrete containerlab kind lost its backend"
    assert abstract is not None, \
        "abstract descriptor kind has no backend: a get_topology inventory would " \
        "make every firewall change Unrepresentable"
    assert concrete is abstract, "the two spellings must share one dialect"
    print("  registration       : vyos and vyosnetworks_vyos share one backend")


def test_abstract_kind_compiles_the_production_path() -> None:
    commands = _commands({"firewall": "vyos"})
    assert "set firewall ipv4 name LAN rule 20 destination port 443" in commands, commands
    print("  abstract inventory : {'firewall': 'vyos'} compiles to VyOS commands")


def test_the_two_spellings_compile_identically() -> None:
    assert _commands({"firewall": "vyos"}) == \
        _commands({"firewall": "vyosnetworks_vyos"})
    print("  parity             : both spellings emit byte-identical commands")


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
    print("\nvyos kind alias: every check passed")
