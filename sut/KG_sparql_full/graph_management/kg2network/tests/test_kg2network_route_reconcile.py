"""Native-seat route reduction and SR Linux next-hop-group lifecycle."""
from __future__ import annotations

import importlib
import re
import sys
from pathlib import Path

import pytest
from rdflib import Graph

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sut.KG_sparql_full.graph_management.kg2network import GraphContext, diff, render  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.context import NextHopGroupInventory  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.model import Plan  # noqa: E402
import sut.KG_sparql_full.graph_management.kg2network.route_reconcile as route_reconcile  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.route_reconcile import reconcile_routes  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.tests.route_evidence_fixture import (  # noqa: E402
    fixture_route_evidence,
)

KINDS = {"leaf1": "nokia_srlinux", "leaf2": "nokia_srlinux"}

BASE = """\
@prefix : <http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .

:PhysicalChassis_leaf1 a :PhysicalChassis, owl:NamedIndividual ;
    rdfs:label "leaf1"@en ; :factKind "configuration" .
:OS_leaf1 a :Device, owl:NamedIndividual ;
    rdfs:label "leaf1_os"@en ; :factKind "configuration" ;
    :hostedOn :PhysicalChassis_leaf1 .
:Table_leaf1 a :Routing_Table, owl:NamedIndividual ;
    rdfs:label "default"@en ; :factKind "configuration" ;
    :routingConfiguredOn :OS_leaf1 .

:PhysicalChassis_leaf2 a :PhysicalChassis, owl:NamedIndividual ;
    rdfs:label "leaf2"@en ; :factKind "configuration" .
:OS_leaf2 a :Device, owl:NamedIndividual ;
    rdfs:label "leaf2_os"@en ; :factKind "configuration" ;
    :hostedOn :PhysicalChassis_leaf2 .
:Table_leaf2 a :Routing_Table, owl:NamedIndividual ;
    rdfs:label "default"@en ; :factKind "configuration" ;
    :routingConfiguredOn :OS_leaf2 .

:Subnet_p1 a :Subnet, owl:NamedIndividual ;
    rdfs:label "10.10.20.0/24"@en ; :subnetPrefix "10.10.20.0/24" ;
    :factKind "configuration" .
:Subnet_p2 a :Subnet, owl:NamedIndividual ;
    rdfs:label "10.10.10.0/24"@en ; :subnetPrefix "10.10.10.0/24" ;
    :factKind "configuration" .
"""

#: baseV2 states a next hop as the address literal; the names the tests use for them.
HOPS = {"wrong": "10.10.50.10", "a": "10.255.0.0", "b": "10.255.0.2",
        "c": "10.255.0.3", "own": "10.255.0.1", "bad": "not-an-ip"}

PEER_A = """
:PhysicalChassis_spine1 a :PhysicalChassis, owl:NamedIndividual ;
    rdfs:label "spine1"@en ; :factKind "configuration" .
:OS_spine1 a :Device, owl:NamedIndividual ;
    rdfs:label "spine1_os"@en ; :factKind "configuration" ;
    :hostedOn :PhysicalChassis_spine1 .
:L3_spine1 a :L3Interface, owl:NamedIndividual ;
    rdfs:label "ethernet-1/1.0"@en ; :factKind "configuration" ;
    :l3ManagedBy :OS_spine1 ; :interfaceAddress "10.255.0.0/31" .
"""


def _route(owner: str, prefix: str, hop: str | None, *, device: str = "leaf1",
           discard: bool = False) -> str:
    next_hop = f'    :routeNextHop "{HOPS[hop]}" ;\n' if hop else ""
    return f"""
:Route_{owner} a :Route, owl:NamedIndividual ;
    rdfs:label "{owner}"@en ; :factKind "configuration" ;
    :routePartOfTable :Table_{device} ;
    :routeTargetSubnet :Subnet_{prefix} ;
    :routeProtocol "static" ;
{next_hop}    :routeDiscard "{'true' if discard else 'false'}" .
"""


def _reconcile(before_extra: str, after_extra: str, *, kinds=KINDS,
               groups: object | None = None,
               template: str = "to-{gateway}"):
    before, after = Graph(), Graph()
    before.parse(data=BASE + before_extra, format="turtle")
    after.parse(data=BASE + after_extra, format="turtle")
    old = GraphContext(before, kinds=kinds, next_hop_groups=groups,
                       next_hop_group_template=template)
    new = GraphContext(after, kinds=kinds, next_hop_groups=groups,
                       next_hop_group_template=template)
    result = reconcile_routes(
        diff(before, after), old, new,
        evidence=fixture_route_evidence(old, new))
    return result, Plan(
        mutations=list(result.mutations), commits=list(result.commits),
        unrepresentable=list(result.unrepresentable), target_kinds=dict(kinds))


_SET_GROUP = re.compile(
    r"^set / network-instance default next-hop-groups group (\S+) "
    r"nexthop (\d+) ip-address (\S+)(?: admin-state enable)?$")
_SET_GROUP_LEAF = re.compile(
    r"^set / network-instance default next-hop-groups group (\S+) "
    r"(?:nexthop (\d+) (?!ip-address\b).+|blackhole)$")
_DELETE_GROUP = re.compile(
    r"^delete / network-instance default next-hop-groups group (\S+)$")
_SET_ROUTE = re.compile(
    r"^set / network-instance default static-routes route (\S+) "
    r"next-hop-group (\S+)(?: admin-state enable)?$")
_SET_ROUTE_LEAF = re.compile(
    r"^set / network-instance default static-routes route (\S+) "
    r"(?!next-hop-group\b).+$")
_DELETE_ROUTE = re.compile(
    r"^delete / network-instance default static-routes route (\S+)$")


class _SRState:
    def __init__(self, *, groups: dict[str, dict[int, str]], routes: dict[str, str],
                 operator: set[str] | frozenset[str] = frozenset()) -> None:
        self.groups = {name: dict(entries) for name, entries in groups.items()}
        self.routes = dict(routes)
        self.operator = set(operator)

    def apply(self, lines: list[str]) -> None:
        for line in lines:
            if match := _SET_GROUP.match(line):
                group, index, address = match.groups()
                self.groups.setdefault(group, {})[int(index)] = address
            elif match := _SET_GROUP_LEAF.match(line):
                group, _index = match.groups()
                self.groups.setdefault(group, {})
            elif match := _DELETE_GROUP.match(line):
                group = match.group(1)
                assert group not in self.routes.values(), (group, self.routes)
                self.groups.pop(group, None)
            elif match := _SET_ROUTE.match(line):
                prefix, group = match.groups()
                assert group in self.groups, (line, self.groups)
                self.routes[prefix] = group
            elif _SET_ROUTE_LEAF.match(line):
                continue
            elif match := _DELETE_ROUTE.match(line):
                self.routes.pop(match.group(1), None)
            else:
                raise AssertionError(f"unsupported test command: {line}")

    def compiler_orphans(self) -> set[str]:
        return (set(self.groups) - self.operator) - set(self.routes.values())

    def snapshot(self):
        return ({name: dict(entries) for name, entries in self.groups.items()},
                dict(self.routes))


def _entry(plan: Plan) -> dict:
    assert plan.unrepresentable == [], plan.unrepresentable
    changes = plan.to_ani()["changes"]
    assert len(changes) == 1, changes
    return changes[0]


def test_graph_derived_wrong_group_repair_switches_then_deletes_old_group() -> None:
    wrong = _route("repair", "p1", "wrong")
    fixed = _route("repair", "p1", "a")
    stable = _route("stable", "p2", "a")
    inventory = {"leaf1": {
        "10.255.0.0": "to-spine1",
    }}
    kinds = dict(KINDS, spine1="nokia_srlinux")
    _, plan = _reconcile(PEER_A + wrong + stable,
                         PEER_A + fixed + stable,
                         groups=inventory, kinds=kinds)
    entry = _entry(plan)
    switch = entry["commands"].index(
        "set / network-instance default static-routes route 10.10.20.0/24 "
        "next-hop-group to-spine1")
    delete = entry["commands"].index(
        "delete / network-instance default next-hop-groups group "
        "kgnet-nhg-25f4d31136e38699")
    assert switch < delete, entry

    initial = _SRState(
        groups={"kgnet-nhg-25f4d31136e38699": {1: "10.10.50.10"},
                "to-spine1": {1: "10.255.0.0"}},
        routes={"10.10.20.0/24": "kgnet-nhg-25f4d31136e38699",
                "10.10.10.0/24": "to-spine1"},
        operator={"to-spine1"})
    before = initial.snapshot()
    initial.apply(entry["commands"])
    assert initial.routes["10.10.20.0/24"] == "to-spine1"
    assert "kgnet-nhg-25f4d31136e38699" not in initial.groups
    assert initial.compiler_orphans() == set()
    initial.apply(entry["rollback_commands"])
    assert initial.snapshot() == before
    assert initial.compiler_orphans() == set()


def test_inventory_group_is_operator_owned_even_when_its_name_looks_generated() -> None:
    wrong = _route("repair", "p1", "wrong")
    fixed = _route("repair", "p1", "a")
    inventory = {"leaf1": {
        "10.10.50.10": "to-10-10-50-10",
        "10.255.0.0": "to-10-255-0-0",
    }}
    _, plan = _reconcile(wrong, fixed, groups=inventory)
    entry = _entry(plan)
    assert not any("next-hop-groups group" in line for line in
                   entry["commands"] + entry["rollback_commands"]), entry


def test_addition_rollback_never_deletes_a_shared_existing_group() -> None:
    stable = _route("stable", "p2", "a")
    added = _route("added", "p1", "a")
    inventory = {"leaf1": {"10.255.0.0": "to-10-255-0-0"}}
    _, plan = _reconcile(stable, stable + added, groups=inventory)
    entry = _entry(plan)
    assert not any("next-hop-groups group" in line for line in
                   entry["commands"] + entry["rollback_commands"]), entry
    state = _SRState(
        groups={"to-10-255-0-0": {1: "10.255.0.0"}},
        routes={"10.10.10.0/24": "to-10-255-0-0"})
    before = state.snapshot()
    state.apply(entry["commands"])
    assert state.compiler_orphans() == set()
    state.apply(entry["rollback_commands"])
    assert state.snapshot() == before
    assert state.compiler_orphans() == set()


def test_rollback_removes_a_new_compiler_group() -> None:
    old = _route("repair", "p1", "a")
    new = _route("repair", "p1", "b")
    inventory = {"leaf1": {"10.255.0.0": "to-leaf1"}}
    _, plan = _reconcile(old, new, groups=inventory, template="to-spine1")
    entry = _entry(plan)
    group = "kgnet-nhg-0a9738c1ecaf814e"
    assert entry["commands"][0].startswith(
        f"set / network-instance default next-hop-groups group {group} ")
    assert entry["rollback_commands"][-1] == (
        f"delete / network-instance default next-hop-groups group {group}")
    assert not any("next-hop-groups group to-leaf1" in line for line in
                   entry["commands"] + entry["rollback_commands"])


def test_target_reuses_unique_exact_observed_group_without_renaming() -> None:
    old = _route("repair", "p1", "b")
    new = _route("repair", "p2", "b")
    inventory = NextHopGroupInventory(
        groups={"leaf1": {"ibn-wrt-m1": ("10.255.0.2",)}},
        route_bindings={"leaf1": {"10.10.20.0/24": ("ibn-wrt-m1",)}})
    _, plan = _reconcile(old, new, groups=inventory, template="to-spine1")
    entry = _entry(plan)
    assert not any("next-hop-groups group" in line for line in
                   entry["commands"] + entry["rollback_commands"])
    assert any("route 10.10.10.0/24 next-hop-group ibn-wrt-m1" in line
               for line in entry["commands"])
    assert not any("delete" in line and "ibn-wrt-m1" in line
                   for line in entry["commands"] + entry["rollback_commands"])
    assert any("route 10.10.20.0/24 next-hop-group ibn-wrt-m1" in line
               for line in entry["rollback_commands"])

    state = _SRState(
        groups={"ibn-wrt-m1": {1: "10.255.0.2"}},
        routes={"10.10.20.0/24": "ibn-wrt-m1"},
        operator={"ibn-wrt-m1"})
    before = state.snapshot()
    state.apply(entry["commands"])
    assert state.routes == {"10.10.10.0/24": "ibn-wrt-m1"}
    assert state.compiler_orphans() == set()
    state.apply(entry["rollback_commands"])
    assert state.snapshot() == before
    assert state.compiler_orphans() == set()


def test_equal_route_value_does_not_repair_group_name_incidentally() -> None:
    inventory = NextHopGroupInventory(
        groups={"leaf1": {"ibn-wrt-m1": ("10.255.0.2",)}},
        route_bindings={"leaf1": {"10.10.20.0/24": ("ibn-wrt-m1",)}})
    result, plan = _reconcile(
        _route("old", "p1", "b"), _route("new", "p1", "b"),
        groups=inventory, template="to-spine1")
    assert result.unrepresentable == []
    assert plan.to_ani()["changes"] == []


def test_content_addressed_group_collision_with_inventory_refuses(
        monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        route_reconcile, "_compiler_group_name", lambda _entries: "occupied")
    inventory = NextHopGroupInventory(
        groups={"leaf1": {"occupied": ("10.255.0.0",)}},
        route_bindings={})
    result, plan = _reconcile(
        "", _route("repair", "p2", "c"), groups=inventory)
    assert plan.mutations == [] and plan.commits == []
    assert result.unrepresentable
    assert "collides with an inventory group" in \
        result.unrepresentable[0].why


def test_healthy_ecmp_exact_content_is_a_native_noop() -> None:
    one = _route("a", "p1", "a")
    both = one + _route("b", "p1", "b")
    inventory = NextHopGroupInventory(
        groups={"leaf1": {
            "to-leaf2": ("10.255.0.0", "10.255.0.2"),
            "to-wan1": ("10.255.0.0", "10.255.0.2"),
        }},
        route_bindings={"leaf1": {"10.10.20.0/24": ("to-leaf2",)}})
    result, plan = _reconcile(one, both, groups=inventory)
    assert result.unrepresentable == []
    assert plan.to_ani()["changes"] == []


def test_existing_seat_whose_own_next_hops_contain_the_requested_ones_is_refused(
        ) -> None:
    """The only shape a bound seat cannot be repaired into: an omitted leg.

    The route goes through the requested hop and one more on the device, which is
    what a graph that dropped an ECMP member looks like and also what an intent
    that removes one looks like. The compiler refuses instead of choosing, and
    says it in next hops: the graph has no group to name.
    """
    inventory = NextHopGroupInventory(
        groups={"leaf1": {"to-leaf2": ("10.255.0.0", "10.255.0.2")}},
        route_bindings={"leaf1": {"10.10.20.0/24": ("to-leaf2",)}})
    result, plan = _reconcile(
        _route("old", "p1", "b"), _route("new", "p1", "a"), groups=inventory)
    assert plan.mutations == [] and plan.commits == []
    assert result.unrepresentable
    why = result.unrepresentable[0].why
    assert ("existing route 10.10.20.0/24 on leaf1 goes through next hops "
            "('10.255.0.0', '10.255.0.2') on the device, and the graph names only "
            "('10.255.0.0',)") in why
    assert "group" not in why


def test_existing_seat_gains_a_leg_through_a_compiler_owned_group() -> None:
    """A bound seat whose requested set no live group contains is repairable.

    The bound group holds no leg the graph omits, so nothing here reads as a
    dropped ECMP member. The compiler builds its own content-addressed group --
    the very commands it already emits for this hop set the moment the prefix
    happens to be unbound -- and switches the route to it; the operator's group
    is read and never written, and rollback switches the route back to it.
    """
    inventory = NextHopGroupInventory(
        groups={"leaf1": {"to-leaf2": ("10.255.0.0",)}},
        route_bindings={"leaf1": {"10.10.20.0/24": ("to-leaf2",)}})
    _, plan = _reconcile(
        _route("old", "p1", "a"),
        _route("a", "p1", "a") + _route("b", "p1", "b"), groups=inventory)
    entry = _entry(plan)
    group = "kgnet-nhg-d332143603bdf9f6"
    assert entry["commands"] == [
        f"set / network-instance default next-hop-groups group {group} "
        "nexthop 1 ip-address 10.255.0.0 admin-state enable",
        f"set / network-instance default next-hop-groups group {group} "
        "nexthop 2 ip-address 10.255.0.2 admin-state enable",
        "set / network-instance default static-routes route 10.10.20.0/24 "
        f"next-hop-group {group}",
    ]
    assert entry["rollback_commands"] == [
        "set / network-instance default static-routes route 10.10.20.0/24 "
        "next-hop-group to-leaf2",
        f"delete / network-instance default next-hop-groups group {group}",
    ]


def test_bound_seat_is_repaired_onto_a_hop_no_live_group_carries() -> None:
    """The blackhole plate: the destination group is not already on the device.

    Repair worked only where the fault injector happened to leave a group with
    exactly the healthy content behind. A hop set nothing on the device carries
    is the ordinary case, and it compiles the same way.
    """
    inventory = NextHopGroupInventory(
        groups={"leaf1": {"to-leaf2": ("10.255.0.0",)}},
        route_bindings={"leaf1": {"10.10.20.0/24": ("to-leaf2",)}})
    _, plan = _reconcile(
        _route("old", "p1", "a"), _route("new", "p1", "b"), groups=inventory)
    entry = _entry(plan)
    group = "kgnet-nhg-0a9738c1ecaf814e"
    assert entry["commands"][-1] == (
        "set / network-instance default static-routes route 10.10.20.0/24 "
        f"next-hop-group {group}")
    assert entry["rollback_commands"][0] == (
        "set / network-instance default static-routes route 10.10.20.0/24 "
        "next-hop-group to-leaf2")
    assert not any("to-leaf2" in line and "next-hop-groups group" in line
                   for line in entry["commands"] + entry["rollback_commands"])


def test_new_prefix_may_share_hops_with_existing_group() -> None:
    inventory = NextHopGroupInventory(
        groups={"leaf1": {"to-leaf2": (
            "10.255.0.0", "10.255.0.2")}}, route_bindings={})
    _, plan = _reconcile("", _route("new", "p1", "a"), groups=inventory)
    entry = _entry(plan)
    group = "kgnet-nhg-894a480eac2b89c9"
    assert entry["commands"] == [
        f"set / network-instance default next-hop-groups group {group} "
        "nexthop 1 ip-address 10.255.0.0 admin-state enable",
        "set / network-instance default static-routes route 10.10.20.0/24 "
        f"next-hop-group {group} admin-state enable",
    ]


def test_duplicate_group_addresses_and_route_bindings_survive_inventory() -> None:
    from sut.KG_sparql_full.graph_management.kg2network import prepare as apply_graph
    instance = {
        "next-hop-groups": {"group": [
            {"name": "to-leaf2", "nexthop": [
                {"ip-address": "10.255.0.0"},
                {"ip-address": "10.255.0.2"}]},
            {"name": "to-wan1", "nexthop": [
                {"ip-address": "10.255.0.0"},
                {"ip-address": "10.255.0.2"}]},
        ]},
        "static-routes": {"route": [
            {"prefix": "10.10.30.0/24", "next-hop-group": "to-leaf2"},
            {"prefix": "203.0.113.0/24", "next-hop-group": "to-wan1"},
        ]},
    }
    # Running and state may repeat identical YANG claims, with state nested under the
    # collector's underscore key and module-prefixed fields.  That is not ambiguity.
    evidence = {"leaf1": {
        "running": {"network-instance": [instance]},
        "state": {"network_instance": {
            "srl_nokia-network-instance:network-instance": [instance]}},
    }}
    inventory = apply_graph.existing_next_hop_groups(evidence)
    assert inventory.groups["leaf1"] == {
        "to-leaf2": ("10.255.0.0", "10.255.0.2"),
        "to-wan1": ("10.255.0.0", "10.255.0.2"),
    }
    assert inventory.route_bindings["leaf1"] == {
        "10.10.30.0/24": ("to-leaf2",),
        "203.0.113.0/24": ("to-wan1",),
    }
    assert inventory.ambiguous_groups == {}


def test_conflicting_running_state_evidence_is_preserved_as_ambiguity() -> None:
    from sut.KG_sparql_full.graph_management.kg2network import prepare as apply_graph
    evidence = {"leaf1": {
        "running": {"network-instance": [{
            "next-hop-groups": {"group": [{
                "name": "g", "nexthop": [{"ip-address": "10.255.0.0"}]}]},
            "static-routes": {"route": [{
                "prefix": "10.10.20.0/24", "next-hop-group": "g"}]},
        }]},
        "state": {"network-instance": [{
            "next-hop-groups": {"group": [{
                "name": "g", "nexthop": [{"ip-address": "10.255.0.2"}]}]},
            "static-routes": {"route": [{
                "prefix": "10.10.20.0/24", "next-hop-group": "other"}]},
        }]},
    }}
    inventory = apply_graph.existing_next_hop_groups(evidence)
    assert inventory.ambiguous_groups == {"leaf1": frozenset({"g"})}
    assert inventory.route_bindings["leaf1"]["10.10.20.0/24"] == (
        "g", "other")


def test_conflicting_prefix_binding_refuses_only_when_seat_needs_preimage() -> None:
    inventory = NextHopGroupInventory(
        groups={"leaf1": {
            "g1": ("10.255.0.0",), "g2": ("10.255.0.0",)}},
        route_bindings={"leaf1": {
            "10.10.20.0/24": ("g1", "g2")}})
    result, plan = _reconcile(
        _route("old", "p1", "a"), _route("new", "p1", "b"),
        groups=inventory)
    assert plan.mutations == [] and plan.commits == []
    assert "conflicting bindings" in result.unrepresentable[0].why


def test_structured_blackhole_group_is_preserved_as_exact_preimage() -> None:
    inventory = NextHopGroupInventory(
        groups={"leaf1": {"dropper": ()}},
        route_bindings={"leaf1": {"10.10.20.0/24": ("dropper",)}},
        blackhole_groups={"leaf1": frozenset({"dropper"})})
    _, plan = _reconcile(
        _route("drop", "p1", None, discard=True),
        _route("drop", "p2", None, discard=True), groups=inventory)
    entry = _entry(plan)
    assert not any("next-hop-groups group" in line
                   for line in entry["commands"] + entry["rollback_commands"])
    assert entry["commands"] == [
        "set / network-instance default static-routes route 10.10.10.0/24 "
        "next-hop-group dropper admin-state enable",
        "delete / network-instance default static-routes route 10.10.20.0/24",
    ]
    assert entry["rollback_commands"] == [
        "set / network-instance default static-routes route 10.10.20.0/24 "
        "admin-state enable",
        "set / network-instance default static-routes route 10.10.20.0/24 "
        "next-hop-group dropper",
        "delete / network-instance default static-routes route 10.10.10.0/24",
    ]


def test_empty_group_without_blackhole_marker_is_not_a_discard_preimage() -> None:
    inventory = NextHopGroupInventory(
        groups={"leaf1": {"empty": ()}},
        route_bindings={"leaf1": {"10.10.20.0/24": ("empty",)}})
    result, plan = _reconcile(
        _route("drop", "p1", None, discard=True), "", groups=inventory)
    assert plan.mutations == [] and plan.commits == []
    assert "does not prove that group has blackhole semantics" in \
        result.unrepresentable[0].why


def test_inventory_parser_distinguishes_blackhole_from_empty_group() -> None:
    from sut.KG_sparql_full.graph_management.kg2network import prepare as apply_graph
    evidence = {"leaf1": {"running": {"network-instance": [{
        "next-hop-groups": {"group": [
            {"name": "dropper", "blackhole": {}},
            {"name": "incomplete"},
        ]},
    }]}}}
    inventory = apply_graph.existing_next_hop_groups(evidence)
    assert inventory.groups["leaf1"] == {"dropper": (), "incomplete": ()}
    assert inventory.blackhole_groups == {
        "leaf1": frozenset({"dropper"})}


def test_temporary_source_group_is_exact_rollback_preimage_but_not_deleted() -> None:
    inventory = NextHopGroupInventory(
        groups={"leaf1": {
            "ibn-wrt-m1": ("10.10.50.10",),
            "to-leaf1": ("10.255.0.2",),
        }},
        route_bindings={"leaf1": {
            "10.10.20.0/24": ("ibn-wrt-m1",)}})
    _, plan = _reconcile(
        _route("old", "p1", "wrong"), _route("new", "p1", "b"),
        groups=inventory)
    entry = _entry(plan)
    assert entry["commands"][-1].endswith(
        "next-hop-group to-leaf1")
    assert not any("next-hop-groups group" in line
                   for line in entry["commands"] + entry["rollback_commands"])
    assert not any("delete" in line and "ibn-wrt-m1" in line
                   for line in entry["commands"] + entry["rollback_commands"])
    assert any(line.endswith("next-hop-group ibn-wrt-m1")
               for line in entry["rollback_commands"])


def test_two_new_prefixes_share_one_content_addressed_group() -> None:
    inventory = NextHopGroupInventory(groups={}, route_bindings={})
    after = _route("one", "p1", "c") + _route("two", "p2", "c")
    _, plan = _reconcile("", after, groups=inventory)
    entry = _entry(plan)
    group = "kgnet-nhg-a9bc52c006e1fb40"
    group_sets = [line for line in entry["commands"]
                  if f"next-hop-groups group {group} " in line]
    assert len(group_sets) == 1
    assert sum(f"next-hop-group {group}" in line
               for line in entry["commands"]) == 2
    assert entry["rollback_commands"].count(
        f"delete / network-instance default next-hop-groups group {group}") == 1


def test_later_prefix_reuses_existing_content_group_without_rebuilding_it() -> None:
    group = "kgnet-nhg-a9bc52c006e1fb40"
    inventory = NextHopGroupInventory(
        groups={"leaf1": {group: ("10.255.0.3",)}},
        route_bindings={"leaf1": {"10.10.20.0/24": (group,)}})
    before = _route("one", "p1", "c")
    after = before + _route("two", "p2", "c")
    _, plan = _reconcile(before, after, groups=inventory)
    entry = _entry(plan)
    assert not any("next-hop-groups group" in line
                   for line in entry["commands"] + entry["rollback_commands"])
    assert entry["commands"] == [
        "set / network-instance default static-routes route 10.10.10.0/24 "
        f"next-hop-group {group} admin-state enable"]


def test_srlinux_multipath_uses_one_complete_ecmp_group_and_roundtrips() -> None:
    one = _route("a", "p1", "a")
    both = one + _route("b", "p1", "b")
    _, plan = _reconcile(one, both)
    entry = _entry(plan)
    group = "kgnet-nhg-d332143603bdf9f6"
    assert entry["commands"][:2] == [
        "set / network-instance default next-hop-groups group " + group
        + " nexthop 1 ip-address 10.255.0.0 admin-state enable",
        "set / network-instance default next-hop-groups group " + group
        + " nexthop 2 ip-address 10.255.0.2 admin-state enable",
    ]
    state = _SRState(
        groups={"kgnet-nhg-894a480eac2b89c9": {1: "10.255.0.0"}},
        routes={"10.10.20.0/24": "kgnet-nhg-894a480eac2b89c9"})
    before = state.snapshot()
    state.apply(entry["commands"])
    assert state.groups[group] == {1: "10.255.0.0", 2: "10.255.0.2"}
    assert state.routes["10.10.20.0/24"] == group
    assert state.compiler_orphans() == set()
    state.apply(entry["rollback_commands"])
    assert state.snapshot() == before
    assert state.compiler_orphans() == set()


def test_linux_partial_ecmp_change_replaces_the_whole_prefix_both_ways() -> None:
    one = _route("b", "p1", "b")
    both = _route("a", "p1", "a") + one
    _, plan = _reconcile(both, one, kinds={"leaf1": "linux", "leaf2": "linux"})
    entry = _entry(plan)
    assert entry["commands"] == ["ip route replace 10.10.20.0/24 via 10.255.0.2"]
    assert entry["rollback_commands"] == [
        "ip route replace 10.10.20.0/24 "
        "nexthop via 10.255.0.0 nexthop via 10.255.0.2"]


def test_vyos_prefix_leaf_set_is_rebuilt_and_roundtrips_as_one_mutation() -> None:
    one = _route("b", "p1", "b")
    both = _route("a", "p1", "a") + one
    _, plan = _reconcile(
        both, one, kinds={"leaf1": "vyos", "leaf2": "vyos"})
    entry = _entry(plan)
    assert entry["commands"] == [
        "delete protocols static route 10.10.20.0/24",
        "set protocols static route 10.10.20.0/24 next-hop 10.255.0.2",
    ]
    assert entry["rollback_commands"] == [
        "delete protocols static route 10.10.20.0/24",
        "set protocols static route 10.10.20.0/24 next-hop 10.255.0.0",
        "set protocols static route 10.10.20.0/24 next-hop 10.255.0.2",
    ]


def test_route_iri_churn_with_equal_native_state_is_a_noop() -> None:
    result, plan = _reconcile(_route("old", "p1", "a"),
                              _route("new", "p1", "a"))
    assert result.handled == {":Route_old", ":Route_new"}
    assert plan.to_ani()["changes"] == []


def test_multiple_route_individuals_merge_and_discard_hop_conflict_refuses() -> None:
    one = _route("b", "p1", "b")
    both = _route("a", "p1", "a") + one
    _, merged = _reconcile(one, both, kinds={"leaf1": "linux", "leaf2": "linux"})
    assert "nexthop via 10.255.0.0" in _entry(merged)["commands"][0]

    discard = _route("discard", "p1", None, discard=True)
    result, _ = _reconcile(one, one + discard)
    assert result.unrepresentable
    assert "discard" in result.unrepresentable[0].why
    assert "next-hop" in result.unrepresentable[0].why


def test_content_change_prepares_new_hash_then_releases_old_hash() -> None:
    old = _route("repair", "p1", "a")
    new = _route("repair", "p1", "b")
    _, plan = _reconcile(old, new, template="fixed")
    entry = _entry(plan)
    new_group = "kgnet-nhg-0a9738c1ecaf814e"
    assert entry["commands"] == [
        f"set / network-instance default next-hop-groups group {new_group} "
        "nexthop 1 ip-address 10.255.0.2 admin-state enable",
        "set / network-instance default static-routes route 10.10.20.0/24 "
        f"next-hop-group {new_group}",
        "delete / network-instance default next-hop-groups group "
        "kgnet-nhg-894a480eac2b89c9",
    ]
    assert entry["rollback_commands"] == [
        "set / network-instance default next-hop-groups group "
        "kgnet-nhg-894a480eac2b89c9 "
        "nexthop 1 admin-state enable",
        "set / network-instance default next-hop-groups group "
        "kgnet-nhg-894a480eac2b89c9 "
        "nexthop 1 ip-address 10.255.0.0",
        "set / network-instance default static-routes route 10.10.20.0/24 "
        "next-hop-group kgnet-nhg-894a480eac2b89c9",
        f"delete / network-instance default next-hop-groups group {new_group}",
    ]


def test_cross_device_route_installs_target_before_releasing_source() -> None:
    before = _route("stable", "p1", "a", device="leaf1")
    after = _route("stable", "p1", "a", device="leaf2")
    groups = {
        "leaf1": {"10.255.0.0": "to-10-255-0-0"},
        "leaf2": {"10.255.0.0": "to-10-255-0-0"},
    }
    result, plan = _reconcile(before, after, groups=groups)
    assert result.unrepresentable == []
    changes = plan.to_ani()["changes"]
    assert [change["target"] for change in changes] == ["leaf2", "leaf1"]
    assert changes[0]["commands"] == [
        "set / network-instance default static-routes route 10.10.20.0/24 "
        "next-hop-group to-10-255-0-0 admin-state enable"]
    assert changes[1]["commands"] == [
        "delete / network-instance default static-routes route 10.10.20.0/24"]
    # ANI rolls target groups back in reverse: recreate source, then remove target.
    assert changes[1]["rollback_commands"][0].startswith(
        "set / network-instance default static-routes route")
    assert changes[0]["rollback_commands"] == [
        "delete / network-instance default static-routes route 10.10.20.0/24"]


def test_cross_device_linux_move_keeps_one_command_per_target() -> None:
    before = _route("stable", "p1", "a", device="leaf1")
    after = _route("stable", "p1", "a", device="leaf2")
    result, plan = _reconcile(
        before, after, kinds={"leaf1": "linux", "leaf2": "linux"})
    assert result.unrepresentable == []
    changes = plan.to_ani()["changes"]
    assert [change["target"] for change in changes] == ["leaf2", "leaf1"]
    assert all(len(change["commands"]) == 1 for change in changes)
    assert all(len(change["rollback_commands"]) == 1 for change in changes)
    assert changes[0]["commands"] == [
        "ip route replace 10.10.20.0/24 via 10.255.0.0"]
    assert changes[1]["commands"] == ["ip route del 10.10.20.0/24"]


#: The malformed hop is the literal HOPS["bad"]; nothing else has to exist for it.
BAD_ADDRESS = ""


def test_unchanged_malformed_sibling_blocks_a_whole_prefix_mutation() -> None:
    malformed = _route("malformed", "p1", "bad")
    before = BAD_ADDRESS + malformed + _route("repair", "p1", "a")
    after = BAD_ADDRESS + malformed + _route("repair", "p1", "b")
    result, plan = _reconcile(before, after)
    assert plan.mutations == [] and plan.commits == []
    assert {item.iri for item in result.unrepresentable} == {
        ":Route_malformed", ":Route_repair"}
    assert any("is not an IPv4 address" in item.why
               for item in result.unrepresentable)
    assert any("withheld" in item.why for item in result.unrepresentable)


def test_one_bad_route_explains_every_withheld_changed_route() -> None:
    before = (_route("good", "p1", "a")
              + _route("bad", "p2", "a") + BAD_ADDRESS)
    after = (_route("good", "p1", "b")
             + _route("bad", "p2", "bad") + BAD_ADDRESS)
    result, plan = _reconcile(before, after)
    assert plan.mutations == [] and plan.commits == []
    assert {item.iri for item in result.unrepresentable} == {
        ":Route_bad", ":Route_good"}
    assert any(item.iri == ":Route_good" and "withheld" in item.why
               for item in result.unrepresentable)


def test_unchanged_prefixless_route_blocks_other_prefix_on_same_target() -> None:
    prefixless = """
:Route_prefixless a :Route, owl:NamedIndividual ;
    rdfs:label "malformed"@en ; :factKind "configuration" ;
    :routePartOfTable :Table_leaf1 ;
    :routeProtocol "static" ;
    :routeNextHop "10.255.0.0" ;
    :routeDiscard "false" .
"""
    before = prefixless + _route("repair", "p1", "a")
    after = prefixless + _route("repair", "p1", "b")
    result, plan = _reconcile(before, after)
    assert plan.mutations == [] and plan.commits == []
    assert {item.iri for item in result.unrepresentable} == {
        ":Route_prefixless", ":Route_repair"}
    assert any("0 destination subnets" in item.why
               for item in result.unrepresentable)
    assert any(item.iri == ":Route_repair" and "withheld" in item.why
               for item in result.unrepresentable)


def _raw_route(owner: str, *, target: str, hop: str) -> str:
    return f"""
:Route_{owner} a :Route, owl:NamedIndividual ;
    rdfs:label "{owner}"@en ; :factKind "configuration" ;
    :routePartOfTable :Table_leaf1 ;
    :routeTargetSubnet {target} ;
    :routeProtocol "static" ;
    :routeNextHop {hop} ;
    :routeDiscard "false" .
"""


@pytest.mark.parametrize(("definition", "target", "hop"), [
    # An invalid prefix reached through the referenced subnet must not pass a regex.
    (''':Subnet_bad a :Subnet, owl:NamedIndividual ;
    rdfs:label "999.999.999.999/99" ; :subnetPrefix "999.999.999.999/99" ;
    :factKind "configuration" .
''',
     ":Subnet_bad", '"10.255.0.0"'),
    # Literal spellings take the same parser path.
    ("", '"999.999.999.999/99"', '"10.255.0.0"'),
    ("", ":Subnet_p1", '"999.999.999.999"'),
    ("", '"2001:db8::/64"', '"10.255.0.0"'),
    ("", ":Subnet_p1", '"fe80::1%eth0"'),
])
def test_invalid_or_non_ipv4_route_values_never_reach_native_payload(
        definition: str, target: str, hop: str) -> None:
    before = _raw_route("validated", target=":Subnet_p1", hop='"10.255.0.0"')
    after = definition + _raw_route("validated", target=target, hop=hop)
    result, plan = _reconcile(before, after)
    assert result.unrepresentable
    assert result.mutations == [] and result.commits == []
    assert plan.to_ani()["changes"] == []
    assert any("IPv4" in item.why or "not an address" in item.why
               for item in result.unrepresentable)


def test_full_render_reuses_observed_group_without_redefining_its_members() -> None:
    group = "kgnet-nhg-observed-reserved"
    inventory = NextHopGroupInventory(
        groups={"leaf1": {group: ("10.255.0.0",)}},
        route_bindings={"leaf1": {"10.10.20.0/24": (group,)}})
    graph = Graph().parse(
        data=BASE + _route("stable", "p1", "a"), format="turtle")
    plan = render(graph, GraphContext(
        graph, kinds=KINDS, next_hop_groups=inventory))
    lines = [command.command for command in plan.commands if command.command]
    assert lines == [
        "set / network-instance default static-routes route 10.10.20.0/24 "
        f"next-hop-group {group} admin-state enable"]
    assert not any("next-hop-groups group" in line for line in lines)


def test_full_render_reuses_observed_blackhole_without_redefining_it() -> None:
    group = "kgnet-blackhole"
    inventory = NextHopGroupInventory(
        groups={"leaf1": {group: ()}},
        route_bindings={"leaf1": {"10.10.20.0/24": (group,)}},
        blackhole_groups={"leaf1": frozenset({group})})
    graph = Graph().parse(
        data=BASE + _route("drop", "p1", None, discard=True),
        format="turtle")
    plan = render(graph, GraphContext(
        graph, kinds=KINDS, next_hop_groups=inventory))
    lines = [command.command for command in plan.commands if command.command]
    assert lines == [
        "set / network-instance default static-routes route 10.10.20.0/24 "
        f"next-hop-group {group} admin-state enable"]
    assert not any("next-hop-groups group" in line for line in lines)


def test_graph_only_full_render_still_defines_compiler_group() -> None:
    graph = Graph().parse(
        data=BASE + _route("stable", "p1", "a"), format="turtle")
    plan = render(graph, GraphContext(graph, kinds=KINDS))
    lines = [command.command for command in plan.commands if command.command]
    assert any("next-hop-groups group kgnet-nhg-" in line for line in lines)


def _m1_inventory() -> NextHopGroupInventory:
    """wrong_routing_table.m1 as the switch reports it.

    The fault bound 10.10.20.0/24 to a one-leg group of its own; the operator group
    the healthy route used still carries both legs.
    """
    return NextHopGroupInventory(
        groups={"leaf1": {
            "to-leaf2": ("10.255.0.0", "10.255.0.2"),
            "ibn-wrt-m1": ("10.255.0.3",),
        }},
        route_bindings={"leaf1": {"10.10.20.0/24": ("ibn-wrt-m1",)}})


def test_one_leg_of_another_routes_group_compiles_to_a_group_of_its_own() -> None:
    # One of the two legs the operator group carries, on a route the fault bound
    # to a group of its own: a change, not an omitted leg, whatever another
    # route's group holds. Refused until 2026-10-21 by naming that group, which
    # the graph cannot show (E16 wrong_routing_table.m1). It now compiles to a
    # compiler group, and rollback puts the route back on the fault's group.
    result, plan = _reconcile(
        _route("faulty", "p1", "c"), _route("healthy", "p1", "a"),
        groups=_m1_inventory())
    assert result.unrepresentable == []
    entry = _entry(plan)
    group = entry["commands"][0].split()[6]
    assert group.startswith("kgnet-nhg-")
    assert entry["commands"] == [
        f"set / network-instance default next-hop-groups group {group} nexthop 1 "
        "ip-address 10.255.0.0 admin-state enable",
        "set / network-instance default static-routes route 10.10.20.0/24 "
        f"next-hop-group {group}"]
    assert entry["rollback_commands"] == [
        "set / network-instance default static-routes route 10.10.20.0/24 "
        "next-hop-group ibn-wrt-m1",
        f"delete / network-instance default next-hop-groups group {group}"]


def test_complete_ecmp_legs_rebind_the_route_and_leave_both_groups() -> None:
    # The same fault with the healthy graph naming both legs: the repair is the
    # rebinding the hint promises, and neither group is created or deleted.
    _, plan = _reconcile(
        _route("faulty", "p1", "c"),
        _route("a", "p1", "a") + _route("b", "p1", "b"),
        groups=_m1_inventory())
    entry = _entry(plan)
    assert entry["commands"] == [
        "set / network-instance default static-routes route 10.10.20.0/24 "
        "next-hop-group to-leaf2"]
    assert entry["rollback_commands"] == [
        "set / network-instance default static-routes route 10.10.20.0/24 "
        "next-hop-group ibn-wrt-m1"]


BLUE_TABLE = """
:Table_leaf1_blue a :Routing_Table, owl:NamedIndividual ;
    rdfs:label "blue"@en ; :factKind "configuration" ;
    :vrfName "blue" ; :routingConfiguredOn :OS_leaf1 .
"""


def test_two_routing_instances_do_not_share_one_route_seat() -> None:
    """A second VRF's leg must not become an ECMP member of the default route.

    The native destination is (device, instance, prefix). Dropping the instance
    merged both tables' routes to one prefix into a single seat whose next hops
    were the union of both, so editing the default route's hop wrote the blue
    route's hop into `network-instance default` as a second leg while blue
    itself was never touched.
    """
    blue = BLUE_TABLE + _route("blue_leg", "p1", "b", device="leaf1_blue")
    _, plan = _reconcile(
        blue + _route("default_leg", "p1", "a"),
        blue + _route("default_leg", "p1", "c"))
    entry = _entry(plan)
    lines = entry["commands"] + entry["rollback_commands"]
    assert not any("10.255.0.2" in line for line in lines), lines
    group = "kgnet-nhg-a9bc52c006e1fb40"
    assert entry["commands"][:2] == [
        f"set / network-instance default next-hop-groups group {group} "
        "nexthop 1 ip-address 10.255.0.3 admin-state enable",
        "set / network-instance default static-routes route 10.10.20.0/24 "
        f"next-hop-group {group}",
    ]


def test_a_changed_route_in_another_instance_refuses_by_name() -> None:
    """The instance the seat names is one no emitted command can reach."""
    result, plan = _reconcile(
        BLUE_TABLE + _route("blue_leg", "p1", "a", device="leaf1_blue"),
        BLUE_TABLE + _route("blue_leg", "p1", "c", device="leaf1_blue"))
    assert plan.mutations == [] and plan.commits == []
    named = [u for u in result.unrepresentable if "'blue'" in u.why]
    assert named and named[0].iri == ":Route_blue_leg", result.unrepresentable
    assert "routing instance 'blue'" in named[0].why


def _m3_inventory(bound: str = "ibn-wrt-m3") -> NextHopGroupInventory:
    """wrong_routing_table.m3 as the switch reports it.

    The same fault as m1, except the graph builder's routing parser keeps active
    routes only, so the before graph carries no route for the prefix at all. The
    switch still binds it, to a one-leg group of the injector's own, beside the
    operator group the healthy route needs.
    """
    return NextHopGroupInventory(
        groups={"leaf1": {
            "to-leaf2": ("10.255.0.0", "10.255.0.2"),
            "ibn-wrt-m3": ("10.10.50.10",),
        }},
        route_bindings={"leaf1": {"10.10.20.0/24": (bound,)}} if bound else {})


def _occupied_addition(after_extra: str, *, occupant_group: str,
                       inventory: NextHopGroupInventory):
    """An addition onto a seat a complete live SR Linux route already occupies."""
    from sut.KG_sparql_full.graph_management.kg2network.tests.route_evidence_fixture import _srl_group
    before, after = Graph(), Graph()
    before.parse(data=BASE, format="turtle")
    after.parse(data=BASE + after_extra, format="turtle")
    old = GraphContext(before, kinds=KINDS, next_hop_groups=inventory)
    new = GraphContext(after, kinds=KINDS, next_hop_groups=inventory)
    groups = {
        route_reconcile.SRLinuxNextHopGroupSeat("leaf1", name):
            _srl_group(name, entries, blackhole=False)
        for name, entries in inventory.groups["leaf1"].items()}
    group = groups[route_reconcile.SRLinuxNextHopGroupSeat(
        "leaf1", occupant_group)]
    seat = route_reconcile.RouteSeat("leaf1", "10.10.20.0/24")
    occupant = route_reconcile.SRLinuxRouteNativeValue(
        route_reconcile.RouteValue(False, group.addresses),
        ((("admin-state",), "enable"),
         (("next-hop-group",), occupant_group)), group)
    evidence = route_reconcile.RouteNativeEvidence(
        routes={seat: occupant}, srl_groups=groups,
        complete_srl_group_targets=frozenset({"leaf1"}))
    result = reconcile_routes(diff(before, after), old, new, evidence=evidence)
    return result, Plan(
        mutations=list(result.mutations), commits=list(result.commits),
        unrepresentable=list(result.unrepresentable), target_kinds=dict(KINDS))


def test_absent_graph_source_adopts_the_complete_live_occupant_as_preimage() -> None:
    # m3: the graph says nothing about the prefix, but running/state hold the whole
    # occupant and bind it by name. That is the m1 repair with its preimage read off
    # the device instead of the graph, and it is exactly reversible.
    _, plan = _occupied_addition(
        _route("a", "p1", "a") + _route("b", "p1", "b"),
        occupant_group="ibn-wrt-m3", inventory=_m3_inventory())
    entry = _entry(plan)
    assert entry["commands"] == [
        "set / network-instance default static-routes route 10.10.20.0/24 "
        "next-hop-group to-leaf2"]
    assert entry["rollback_commands"] == [
        "set / network-instance default static-routes route 10.10.20.0/24 "
        "next-hop-group ibn-wrt-m3"]


def test_absent_graph_source_still_refuses_an_omitted_ecmp_leg() -> None:
    # The occupant carries every requested leg and one more: a graph that dropped an
    # ECMP member reads exactly this way, and adopting it would silently remove the
    # leg the graph never mentioned.
    result, plan = _occupied_addition(
        _route("a", "p1", "a"), occupant_group="to-leaf2",
        inventory=_m3_inventory(bound="to-leaf2"))
    assert plan.mutations == [] and plan.commits == []
    why = result.unrepresentable[0].why
    assert "already occupied by a different route" in why
    assert "1 more leg(s) ('10.255.0.2',)" in why
    assert "omitted ECMP members" in why


def test_absent_graph_source_still_refuses_an_unbound_live_occupant() -> None:
    # Without a native prefix -> group binding nothing names the preimage rollback
    # would have to restore, so the seat stays refused by name.
    result, plan = _occupied_addition(
        _route("a", "p1", "a") + _route("b", "p1", "b"),
        occupant_group="ibn-wrt-m3", inventory=_m3_inventory(bound=""))
    assert plan.mutations == [] and plan.commits == []
    assert "already occupied by a different route" in \
        result.unrepresentable[0].why


def _added_route_evidence(kinds: dict[str, str], occupant: object):
    before, after = Graph(), Graph()
    before.parse(data=BASE, format="turtle")
    after.parse(data=BASE + _route("new", "p1", "a"), format="turtle")
    old, new = GraphContext(before, kinds=kinds), GraphContext(after, kinds=kinds)
    seat = route_reconcile.RouteSeat("leaf1", "10.10.20.0/24")
    srl_groups, complete = {}, frozenset()
    if isinstance(occupant, route_reconcile.SRLinuxRouteNativeValue):
        srl_groups = {route_reconcile.SRLinuxNextHopGroupSeat(
            "leaf1", occupant.group.name): occupant.group}
        complete = frozenset({"leaf1"})
    evidence = route_reconcile.RouteNativeEvidence(
        routes={seat: occupant}, srl_groups=srl_groups,
        complete_srl_group_targets=complete)
    return reconcile_routes(diff(before, after), old, new, evidence=evidence)


def test_added_route_refusal_names_a_kernel_occupant() -> None:
    occupant = route_reconcile.LinuxRouteNativeValue(
        route_reconcile.RouteValue(False, ("10.255.0.0",)),
        ("10.10.20.0/24", "via", "10.255.0.0", "dev", "eth1", "proto", "dhcp"),
        static_compatible=False)
    result = _added_route_evidence({"leaf1": "linux", "leaf2": "linux"}, occupant)
    assert not result.mutations
    why = result.unrepresentable[0].why
    assert "already occupied by a different route: row " \
           "'ip route 10.10.20.0/24 via 10.255.0.0 dev eth1 proto dhcp' installed " \
           "by protocol dhcp (not a static route)" in why
    assert "more leg" not in why


def test_non_static_linux_occupant_with_extra_legs_gets_no_leg_hint() -> None:
    # Naming every leg of a bgp-installed row does not make it the graph's static
    # route, so the refusal must not suggest it would.
    occupant = route_reconcile.LinuxRouteNativeValue(
        route_reconcile.RouteValue(False, ("10.255.0.0", "10.255.0.2")),
        ("10.10.20.0/24", "proto", "bgp", "nexthop", "via", "10.255.0.0", "dev", "eth1",
         "nexthop", "via", "10.255.0.2", "dev", "eth2"),
        static_compatible=False)
    result = _added_route_evidence({"leaf1": "linux", "leaf2": "linux"}, occupant)
    why = result.unrepresentable[0].why
    assert "installed by protocol bgp (not a static route)" in why
    assert "more leg" not in why


def test_omitted_leg_refusal_names_the_routes_own_next_hops() -> None:
    # The graph rewrites the one leg it states of a route that goes through two:
    # the refusal names the route's next hops on the device and the ones the graph
    # names, never the group that stores them.
    inventory = NextHopGroupInventory(
        groups={"leaf1": {"to-leaf2": ("10.255.0.0", "10.255.0.2")}},
        route_bindings={"leaf1": {"10.10.20.0/24": ("to-leaf2",)}})
    result, plan = _reconcile(
        _route("old", "p1", "a"), _route("new", "p1", "b"), groups=inventory)
    assert plan.mutations == [] and plan.commits == []
    why = result.unrepresentable[0].why
    assert "goes through next hops ('10.255.0.0', '10.255.0.2') on the device" in why
    assert "the graph names only ('10.255.0.2',)" in why
    assert "to-leaf2" not in why


def test_added_route_refusal_names_the_srlinux_next_hops_and_the_extra_leg() -> None:
    from sut.KG_sparql_full.graph_management.kg2network.tests.route_evidence_fixture import _srl_group
    group = _srl_group("to-leaf2", ("10.255.0.0", "10.255.0.2"), blackhole=False)
    occupant = route_reconcile.SRLinuxRouteNativeValue(
        route_reconcile.RouteValue(False, ("10.255.0.0", "10.255.0.2")),
        ((("next-hop-group",), "to-leaf2"),), group)
    result = _added_route_evidence(dict(KINDS), occupant)
    assert not result.mutations
    why = result.unrepresentable[0].why
    assert "route through next hops ('10.255.0.0', '10.255.0.2')" in why
    assert "to-leaf2" not in why
    assert "1 more leg(s) ('10.255.0.2',)" in why
    assert "omitted ECMP members" in why


def _removed_route_evidence(kinds: dict[str, str], occupant: object):
    before, after = Graph(), Graph()
    before.parse(data=BASE + _route("old", "p1", "a"), format="turtle")
    after.parse(data=BASE, format="turtle")
    old, new = GraphContext(before, kinds=kinds), GraphContext(after, kinds=kinds)
    seat = route_reconcile.RouteSeat("leaf1", "10.10.20.0/24")
    srl_groups, complete = {}, frozenset()
    if isinstance(occupant, route_reconcile.SRLinuxRouteNativeValue):
        srl_groups = {route_reconcile.SRLinuxNextHopGroupSeat(
            "leaf1", occupant.group.name): occupant.group}
        complete = frozenset({"leaf1"})
    evidence = route_reconcile.RouteNativeEvidence(
        routes={seat: occupant}, srl_groups=srl_groups,
        complete_srl_group_targets=complete)
    return reconcile_routes(diff(before, after), old, new, evidence=evidence)


def test_stale_preimage_refusal_separates_a_non_static_row_from_a_hop_mismatch() -> None:
    # Same hops, other installer: the text names the installer, not a projection
    # mismatch the side-by-side hop sets would contradict.
    occupant = route_reconcile.LinuxRouteNativeValue(
        route_reconcile.RouteValue(False, ("10.255.0.0",)),
        ("10.10.20.0/24", "via", "10.255.0.0", "dev", "eth1", "proto", "dhcp"),
        static_compatible=False)
    result = _removed_route_evidence({"leaf1": "linux", "leaf2": "linux"}, occupant)
    assert not result.mutations
    why = result.unrepresentable[0].why
    assert "matches the source graph's discard/next-hop projection but is not a static route" in why
    assert "installed by protocol dhcp" in why
    assert "does not match" not in why


def test_stale_preimage_refusal_names_the_srlinux_next_hops_and_the_graph_source() -> None:
    from sut.KG_sparql_full.graph_management.kg2network.tests.route_evidence_fixture import _srl_group
    group = _srl_group("to-leaf2", ("10.255.0.0", "10.255.0.2"), blackhole=False)
    occupant = route_reconcile.SRLinuxRouteNativeValue(
        route_reconcile.RouteValue(False, ("10.255.0.0", "10.255.0.2")),
        ((("next-hop-group",), "to-leaf2"),), group)
    result = _removed_route_evidence(dict(KINDS), occupant)
    assert not result.mutations
    why = result.unrepresentable[0].why
    assert "does not match the source graph's complete discard/next-hop projection" in why
    assert "live: route through next hops ('10.255.0.0', '10.255.0.2')" in why
    assert "to-leaf2" not in why
    assert "graph source: ('10.255.0.0',)" in why


def test_stale_preimage_refusal_for_a_non_static_blackhole_names_no_hops() -> None:
    before, after = Graph(), Graph()
    before.parse(data=BASE + _route("old", "p1", None, discard=True), format="turtle")
    after.parse(data=BASE, format="turtle")
    kinds = {"leaf1": "linux", "leaf2": "linux"}
    old, new = GraphContext(before, kinds=kinds), GraphContext(after, kinds=kinds)
    seat = route_reconcile.RouteSeat("leaf1", "10.10.20.0/24")
    occupant = route_reconcile.LinuxRouteNativeValue(
        route_reconcile.RouteValue(True, ()),
        ("blackhole", "10.10.20.0/24", "proto", "bird"), static_compatible=False)
    evidence = route_reconcile.RouteNativeEvidence(routes={seat: occupant})
    result = reconcile_routes(diff(before, after), old, new, evidence=evidence)
    assert not result.mutations
    why = result.unrepresentable[0].why
    assert "matches the source graph's discard/next-hop projection but is not a static route" in why
    assert "hops" not in why and "installed by protocol bird" in why


# leaf1 on one link: its own 10.255.0.1 and the neighbour's 10.255.0.0 share
# 10.255.0.0/31; 10.255.0.2 is on no subnet leaf1 is connected to.
LEAF1_LINK = """
:L3_leaf1_e1 a :L3Interface, owl:NamedIndividual ;
    rdfs:label "ethernet-1/1.0"@en ; :factKind "configuration" ;
    :l3ManagedBy :OS_leaf1 ; :interfaceAddress "10.255.0.1/31" ;
    :interfaceInSubnet :Subnet_link .
:Subnet_link a :Subnet, owl:NamedIndividual ;
    rdfs:label "10.255.0.0/31"@en ; :subnetPrefix "10.255.0.0/31" ;
    :factKind "configuration" .
"""


def test_a_next_hop_that_is_the_devices_own_address_is_refused() -> None:
    """E16 kg_layer wrong_routing_table.m1: leaf2's own 10.255.0.5, taken for
    spine1's. SR Linux took the route; the graph alone shows the mistake, the same
    way on every platform."""
    result, plan = _reconcile(
        LEAF1_LINK + _route("old", "p1", "c"), LEAF1_LINK + _route("new", "p1", "own"))
    assert plan.mutations == [] and plan.commits == []
    why = result.unrepresentable[0].why
    assert ("next hop 10.255.0.1 of route 10.10.20.0/24 on leaf1 is an address of "
            "leaf1 itself, on ethernet-1/1.0") in why


def test_a_next_hop_on_no_connected_subnet_is_refused() -> None:
    result, plan = _reconcile(
        LEAF1_LINK + _route("old", "p1", "c"), LEAF1_LINK + _route("new", "p1", "b"))
    assert plan.mutations == [] and plan.commits == []
    why = result.unrepresentable[0].why
    assert ("next hop 10.255.0.2 of route 10.10.20.0/24 on leaf1 is on none of the "
            "subnets leaf1 is connected to (10.255.0.0/31)") in why


def test_a_neighbours_address_on_a_connected_subnet_compiles() -> None:
    result, plan = _reconcile(
        LEAF1_LINK + _route("old", "p1", "c"), LEAF1_LINK + _route("new", "p1", "a"))
    assert result.unrepresentable == []
    assert any("static-routes route 10.10.20.0/24" in command
               for command in _entry(plan)["commands"])


def test_a_next_hop_the_route_already_had_is_not_judged() -> None:
    # The route reaches 10.255.0.2, on no connected subnet, before and after; the
    # edit only adds the neighbour's address. Only the added hop is judged.
    result, _plan = _reconcile(
        LEAF1_LINK + _route("one", "p1", "b"),
        LEAF1_LINK + _route("one", "p1", "b") + _route("two", "p1", "a"))
    assert not any("is on none of the subnets" in item.why
                   for item in result.unrepresentable)
