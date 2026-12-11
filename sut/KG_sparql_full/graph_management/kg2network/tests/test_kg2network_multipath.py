"""An ECMP route must keep the paths the target graph gives it.

The WAN edge is dual-homed and its routing table is now collected, so the graph
carries one :Route per leg. iproute2 replaces a destination rather than adding a path
to it, which made a repair that restored one leg remove the sibling that was still
working, with nothing in the plan or the ping matrix saying so.

What is checked here:

  - restoring one leg of a two-leg route emits both legs in one command;
  - its rollback restores the previous graph's set, not a delete of the destination;
  - a single-path route renders exactly as before, so nothing regressed;
  - VyOS rebuilds the complete prefix leaf set with an exact rollback.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sut.KG_sparql_full.graph_management.kg2network import GraphContext, compile_delta, diff, load  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.tests.route_evidence_fixture import (  # noqa: E402
    fixture_route_evidence,
)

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

:RoutingTable_wan1_default a :Routing_Table, owl:NamedIndividual ;
    rdfs:label "default"@en ; :factKind "configuration" ;
    :routingConfiguredOn :OS_linux_wan1 .

:Subnet_10_10_0_0_16 a :Subnet, owl:NamedIndividual ;
    rdfs:label "10.10.0.0/16"@en ; :factKind "configuration" .

:IP_10_255_1_0 a :L3Address, owl:NamedIndividual ;
    rdfs:label "10.255.1.0"@en ; :factKind "configuration" ; :hasIpValue "10.255.1.0" .

:IP_10_255_1_2 a :L3Address, owl:NamedIndividual ;
    rdfs:label "10.255.1.2"@en ; :factKind "configuration" ; :hasIpValue "10.255.1.2" .
"""

LEG = """
:Route_wan1_default_10_10_0_0_16_{san} a :Route, owl:NamedIndividual ;
    rdfs:label "10.10.0.0/16 via {hop}"@en ; :factKind "configuration" ;
    :routePartOfTable :RoutingTable_wan1_default ;
    :routeTargetSubnet :Subnet_10_10_0_0_16 ;
    :routeProtocol "static" ;
    :routeNextHop :IP_{san} .
"""


def _leg(hop: str) -> str:
    return LEG.format(hop=hop, san=hop.replace(".", "_"))


BOTH = BASE + _leg("10.255.1.0") + _leg("10.255.1.2")
ONE = BASE + _leg("10.255.1.2")


def _plan(before_ttl: str, after_ttl: str, kinds=LINUX):
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "b.ttl").write_text(before_ttl, encoding="utf-8")
        (base / "a.ttl").write_text(after_ttl, encoding="utf-8")
        before, after = load(base / "b.ttl"), load(base / "a.ttl")
        old_ctx = GraphContext(before, kinds=kinds)
        new_ctx = GraphContext(after, kinds=kinds)
        return compile_delta(
            diff(before, after), old_ctx, new_ctx,
            route_evidence=fixture_route_evidence(old_ctx, new_ctx))


def _payload(plan):
    assert plan.unrepresentable == [], plan.unrepresentable
    return plan.to_ani()["changes"]


def _lines(changes, key="commands"):
    return [line for change in changes for line in change[key]]


def test_restored_leg_carries_its_sibling() -> None:
    changes = _payload(_plan(ONE, BOTH))
    commands = _lines(changes)
    assert commands == ["ip route replace 10.10.0.0/16 "
                        "nexthop via 10.255.1.0 nexthop via 10.255.1.2"], commands
    print("  restore: both legs in one replace")


def test_rollback_restores_the_previous_set() -> None:
    # Not a delete of the destination: `ip route del <prefix> via <leg>` removes the
    # whole multipath route on Linux, so undoing an added leg has to restate the
    # legs that were there before.
    rollbacks = _lines(_payload(_plan(ONE, BOTH)), "rollback_commands")
    assert rollbacks == ["ip route replace 10.10.0.0/16 via 10.255.1.2"], rollbacks
    print("  rollback: previous single-leg set, not a delete of the destination")


def test_withdrawing_one_leg_replaces_the_complete_prefix() -> None:
    changes = _payload(_plan(BOTH, ONE))
    assert _lines(changes) == [
        "ip route replace 10.10.0.0/16 via 10.255.1.2"]
    assert _lines(changes, "rollback_commands") == [
        "ip route replace 10.10.0.0/16 "
        "nexthop via 10.255.1.0 nexthop via 10.255.1.2"]
    print("  withdrawal: whole-prefix forward and exact ECMP rollback")


def test_single_path_route_is_unchanged() -> None:
    commands = _lines(_payload(_plan(BASE, ONE)))
    assert commands == ["ip route replace 10.10.0.0/16 via 10.255.1.2"], commands
    print("  single path: rendering unchanged")


def test_discard_route_is_untouched() -> None:
    discard = BASE + """
:Route_wan1_default_10_10_0_0_16_discard a :Route, owl:NamedIndividual ;
    rdfs:label "10.10.0.0/16 discard"@en ; :factKind "configuration" ;
    :routePartOfTable :RoutingTable_wan1_default ;
    :routeTargetSubnet :Subnet_10_10_0_0_16 ;
    :routeProtocol "static" ;
    :routeDiscard "true" .
"""
    commands = _lines(_payload(_plan(BASE, discard)))
    assert commands == ["ip route replace blackhole 10.10.0.0/16"], commands
    print("  discard: unchanged")


def test_vyos_rebuilds_the_complete_prefix_leaf_set() -> None:
    changes = _payload(_plan(ONE, BOTH, {"wan1": "vyosnetworks_vyos"}))
    assert _lines(changes) == [
        "delete protocols static route 10.10.0.0/16",
        "set protocols static route 10.10.0.0/16 next-hop 10.255.1.0",
        "set protocols static route 10.10.0.0/16 next-hop 10.255.1.2",
    ]
    assert _lines(changes, "rollback_commands") == [
        "delete protocols static route 10.10.0.0/16",
        "set protocols static route 10.10.0.0/16 next-hop 10.255.1.2",
    ]
    print("  vyos: complete prefix leaf-set forward and rollback")


if __name__ == "__main__":
    test_restored_leg_carries_its_sibling()
    test_rollback_restores_the_previous_set()
    test_withdrawing_one_leg_replaces_the_complete_prefix()
    test_single_path_route_is_unchanged()
    test_discard_route_is_untouched()
    test_vyos_rebuilds_the_complete_prefix_leaf_set()
    print("\nmultipath: every check passed")
