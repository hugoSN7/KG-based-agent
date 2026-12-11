"""Live-native route evidence boundaries and exact opaque-field compensation."""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest
from rdflib import Graph

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sut.KG_sparql_full.graph_management.kg2network import GraphContext, diff  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.context import (  # noqa: E402
    NextHopGroupInventory,
    content_next_hop_group_name,
)
from sut.KG_sparql_full.graph_management.kg2network.model import Plan  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.route_evidence import route_native_evidence  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.route_reconcile import (  # noqa: E402
    RouteSeat,
    SRLinuxNextHopGroupSeat,
    reconcile_routes,
)

BASE = """\
@prefix : <http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .

:Chassis_node a :PhysicalChassis, owl:NamedIndividual ;
    rdfs:label "node" ; :factKind "configuration" .
:OS_node a :Device, owl:NamedIndividual ;
    rdfs:label "node_os" ; :factKind "configuration" ; :hostedOn :Chassis_node .
:Table_node a :Routing_Table, owl:NamedIndividual ;
    rdfs:label "default" ; :factKind "configuration" ;
    :routingConfiguredOn :OS_node .
:Subnet_p a :Subnet, owl:NamedIndividual ;
    rdfs:label "10.10.20.0/24" ; :subnetPrefix "10.10.20.0/24" ;
    :factKind "configuration" .
"""

#: baseV2 states a next hop as the address literal.
HOPS = {"a": "10.255.0.1", "b": "10.255.0.2", "c": "10.255.0.3"}


def _route(owner: str, hop: str) -> str:
    return f"""
:Route_{owner} a :Route, owl:NamedIndividual ;
    rdfs:label "{owner}" ; :factKind "configuration" ;
    :routePartOfTable :Table_node ; :routeTargetSubnet :Subnet_p ;
    :routeProtocol "static" ; :routeNextHop "{HOPS[hop]}" ;
    :routeDiscard "false" .
"""


def _discard(owner: str) -> str:
    return f"""
:Route_{owner} a :Route, owl:NamedIndividual ;
    rdfs:label "{owner}" ; :factKind "configuration" ;
    :routePartOfTable :Table_node ; :routeTargetSubnet :Subnet_p ;
    :routeProtocol "static" ; :routeDiscard "true" .
"""


def _contexts(before_extra: str, after_extra: str, kind: str, *,
              groups: NextHopGroupInventory | None = None):
    before = Graph().parse(data=BASE + before_extra, format="turtle")
    after = Graph().parse(data=BASE + after_extra, format="turtle")
    kinds = {"node": kind}
    return (before, after,
            GraphContext(before, kinds=kinds, next_hop_groups=groups),
            GraphContext(after, kinds=kinds, next_hop_groups=groups))


def _plan(before_extra: str, after_extra: str, kind: str, device_data, *,
          groups: NextHopGroupInventory | None = None,
          extract: bool = True) -> Plan:
    before, after, old, new = _contexts(
        before_extra, after_extra, kind, groups=groups)
    evidence = route_native_evidence(device_data, old, new) if extract else None
    result = reconcile_routes(diff(before, after), old, new, evidence=evidence)
    return Plan(
        mutations=list(result.mutations), commits=list(result.commits),
        unrepresentable=list(result.unrepresentable), target_kinds={"node": kind})


def _entry(plan: Plan) -> dict:
    assert plan.unrepresentable == [], plan.unrepresentable
    changes = plan.to_ani()["changes"]
    assert len(changes) == 1, changes
    return changes[0]


def test_graph_only_true_delta_fails_closed() -> None:
    plan = _plan(_route("old", "a"), _route("old", "b"), "linux", None,
                 extract=False)
    assert plan.to_ani()["changes"] == []
    assert "live-native evidence" in plan.unrepresentable[0].why


def test_linux_removal_preserves_dev_metric_scope_src_onlink_in_exact_rollback() -> None:
    device_data = {"node": {"running": {"route":
        "10.10.20.0/24 via 10.255.0.1 dev eth1 proto static scope global "
        "src 192.0.2.9 metric 50 onlink\n"}}}
    entry = _entry(_plan(
        _route("old", "a"), "", "linux", device_data))
    assert entry["commands"] == [
        "ip route del 10.10.20.0/24"]
    assert entry["rollback_commands"] == [
        "ip route replace 10.10.20.0/24 via 10.255.0.1 dev eth1 "
        "proto static scope global src 192.0.2.9 metric 50 onlink"]


def test_linux_compact_hop_change_refuses_to_transfer_opaque_child_options() -> None:
    device_data = {"node": {"running": {"route":
        "10.10.20.0/24 via 10.255.0.1 dev eth1 proto static metric 50 onlink\n"}}}
    plan = _plan(
        _route("old", "a"), _route("old", "b"), "linux", device_data)
    assert plan.to_ani()["changes"] == []
    assert "old-to-new child correspondence" in plan.unrepresentable[0].why

    minimal = {"node": {"running": {"route":
        "10.10.20.0/24 via 10.255.0.1\n"}}}
    assert _entry(_plan(
        _route("old", "a"), _route("old", "b"), "linux", minimal))["commands"] == [
        "ip route replace 10.10.20.0/24 via 10.255.0.2"]


def test_linux_multipath_preserves_only_unchanged_leg_options() -> None:
    before = _route("a", "a") + _route("b", "b")
    after = _route("a", "a") + _route("c", "c")
    device_data = {"node": {"running": {"route":
        "10.10.20.0/24 proto static metric 70 "
        "nexthop via 10.255.0.1 dev eth1 weight 1 onlink "
        "nexthop via 10.255.0.2 dev eth2 weight 2\n"}}}
    entry = _entry(_plan(before, after, "linux", device_data))
    assert entry["commands"] == [
        "ip route replace 10.10.20.0/24 proto static metric 70 "
        "nexthop via 10.255.0.1 dev eth1 weight 1 onlink "
        "nexthop via 10.255.0.3"]
    assert "10.255.0.3 dev eth2" not in entry["commands"][0]
    assert "10.255.0.2 dev eth2 weight 2" in entry["rollback_commands"][0]


def test_linux_minimal_discard_forward_transitions_are_exact_but_opaque_refuses() -> None:
    from_discard = {"node": {"running": {"route":
        "blackhole 10.10.20.0/24\n"}}}
    entry = _entry(_plan(
        _discard("old"), _route("old", "b"), "linux", from_discard))
    assert entry["commands"] == [
        "ip route replace 10.10.20.0/24 via 10.255.0.2"]
    assert entry["rollback_commands"] == [
        "ip route replace blackhole 10.10.20.0/24"]

    to_discard = {"node": {"running": {"route":
        "10.10.20.0/24 via 10.255.0.1\n"}}}
    entry = _entry(_plan(
        _route("old", "a"), _discard("old"), "linux", to_discard))
    assert entry["commands"] == [
        "ip route replace blackhole 10.10.20.0/24"]
    assert entry["rollback_commands"] == [
        "ip route replace 10.10.20.0/24 via 10.255.0.1"]

    opaque = {"node": {"running": {"route":
        "blackhole 10.10.20.0/24 proto static metric 7\n"}}}
    refused = _plan(
        _discard("old"), _route("old", "b"), "linux", opaque)
    assert refused.to_ani()["changes"] == []
    assert "opaque native options" in refused.unrepresentable[0].why


@pytest.mark.parametrize("route_type", ["prohibit", "unreachable"])
def test_linux_plain_reject_rows_turn_into_forwarding_like_blackhole(route_type) -> None:
    """E12/E13/E14 `disable_routing.m3`: web1's default route is `prohibit default`, and
    turning it back into a gateway route took two applies, the first of which left web1
    with no default route."""
    from_reject = {"node": {"running": {"route": f"{route_type} 10.10.20.0/24\n"}}}
    entry = _entry(_plan(
        _discard("old"), _route("old", "b"), "linux", from_reject))
    assert entry["commands"] == [
        "ip route replace 10.10.20.0/24 via 10.255.0.2"]
    assert entry["rollback_commands"] == [
        f"ip route replace {route_type} 10.10.20.0/24"]


def test_linux_throw_row_is_not_a_discard_to_turn_into_forwarding() -> None:
    throw = {"node": {"running": {"route": "throw 10.10.20.0/24\n"}}}
    refused = _plan(_discard("old"), _route("old", "b"), "linux", throw)
    assert refused.to_ani()["changes"] == []
    assert "opaque native options" in refused.unrepresentable[0].why


def _linux_with_addresses(route: str, addr: str | None) -> dict:
    running: dict = {"route": route, "_command_ok": {"route": True}}
    if addr is not None:
        running["addr"] = addr
        running["_command_ok"]["addr"] = True
    return {"node": {"running": running}}


_ETH1 = ("3: eth1    inet {cidr} scope global eth1\\       valid_lft forever "
         "preferred_lft forever\n")


def test_linux_dev_only_hop_change_keeps_dev_when_the_gateway_is_on_its_link() -> None:
    """E12/E14 `wrong_routing_table.m5`: `default via 10.10.40.254 dev eth1` is the row
    the kernel lists for a plain gateway route; its next hop now changes in one apply."""
    device_data = _linux_with_addresses(
        "10.10.20.0/24 via 10.255.0.1 dev eth1\n", _ETH1.format(cidr="10.255.0.9/24"))
    entry = _entry(_plan(_route("old", "a"), _route("old", "b"), "linux", device_data))
    assert entry["commands"] == [
        "ip route replace 10.10.20.0/24 via 10.255.0.2 dev eth1"]
    assert entry["rollback_commands"] == [
        "ip route replace 10.10.20.0/24 via 10.255.0.1 dev eth1"]


def test_linux_dev_only_hop_change_refuses_a_gateway_off_that_link() -> None:
    device_data = _linux_with_addresses(
        "10.10.20.0/24 via 10.255.0.1 dev eth1\n", _ETH1.format(cidr="192.0.2.9/24"))
    plan = _plan(_route("old", "a"), _route("old", "b"), "linux", device_data)
    assert plan.to_ani()["changes"] == []
    assert ("gateway 10.255.0.2 is not on the link of dev eth1, which holds "
            "192.0.2.9/24") in plan.unrepresentable[0].why


@pytest.mark.parametrize("addr", [None, "not an address row\n"])
def test_linux_dev_only_hop_change_without_the_link_addresses_still_refuses(addr) -> None:
    device_data = _linux_with_addresses("10.10.20.0/24 via 10.255.0.1 dev eth1\n", addr)
    plan = _plan(_route("old", "a"), _route("old", "b"), "linux", device_data)
    assert plan.to_ani()["changes"] == []
    assert "old-to-new child correspondence" in plan.unrepresentable[0].why


def test_linux_addition_requires_vacancy_and_adopts_identical_occupant_as_noop() -> None:
    occupied = {"node": {"running": {"route":
        "10.10.20.0/24 via 10.255.0.1 dev eth1 metric 9\n"}}}
    identical = _plan("", _route("new", "a"), "linux", occupied)
    assert identical.unrepresentable == []
    assert identical.to_ani()["changes"] == []

    conflict = _plan("", _route("new", "b"), "linux", occupied)
    assert conflict.to_ani()["changes"] == []
    assert "already occupied" in conflict.unrepresentable[0].why

    vacant = {"node": {"running": {"route":
        "192.0.2.0/24 dev eth9 proto kernel scope link\n"}}}
    assert _entry(_plan("", _route("new", "b"), "linux", vacant))["commands"] == [
        "ip route replace 10.10.20.0/24 via 10.255.0.2"]


def test_linux_output_only_row_proves_occupancy_but_is_not_a_rollback_preimage() -> None:
    output_only = {"node": {"running": {"route":
        "10.10.20.0/24 via 10.255.0.1 dev eth1 proto static linkdown\n"}}}
    adopted = _plan("", _route("new", "a"), "linux", output_only)
    assert adopted.unrepresentable == []
    assert adopted.to_ani()["changes"] == []

    removal = _plan(_route("old", "a"), "", "linux", output_only)
    assert removal.to_ani()["changes"] == []
    assert "not exactly replayable" in removal.unrepresentable[0].why


def test_empty_or_malformed_linux_collection_is_unknown_not_vacant() -> None:
    for text in ("", "not-a-prefix via ???\n"):
        plan = _plan("", _route("new", "a"), "linux",
                     {"node": {"running": {"route": text}}})
        assert plan.to_ani()["changes"] == []
        assert "unknown" in plan.unrepresentable[0].why


def test_success_bit_distinguishes_empty_linux_table_from_failed_collection() -> None:
    vacant = {"node": {"running": {
        "route": "", "_command_ok": {"route": True}}}}
    assert _entry(_plan("", _route("new", "a"), "linux", vacant))["commands"] == [
        "ip route replace 10.10.20.0/24 via 10.255.0.1"]

    failed = {"node": {"running": {
        "route": "", "_command_ok": {"route": False}}}}
    plan = _plan("", _route("new", "a"), "linux", failed)
    assert plan.to_ani()["changes"] == []
    assert "unknown" in plan.unrepresentable[0].why


def test_vyos_replacement_preserves_distance_description_and_full_rollback() -> None:
    device_data = {"node": {"running": {"protocols": {"static": {"route": {
        "10.10.20.0/24": {
            "next-hop": {"10.255.0.1": {}},
            "distance": "17", "description": "ops route",
        },
    }}}}}}
    entry = _entry(_plan(
        _route("old", "a"), _route("old", "b"), "vyos", device_data))
    assert entry["commands"] == [
        "delete protocols static route 10.10.20.0/24",
        "set protocols static route 10.10.20.0/24 description 'ops route'",
        "set protocols static route 10.10.20.0/24 distance 17",
        "set protocols static route 10.10.20.0/24 next-hop 10.255.0.2",
    ]
    assert entry["rollback_commands"] == [
        "delete protocols static route 10.10.20.0/24",
        "set protocols static route 10.10.20.0/24 description 'ops route'",
        "set protocols static route 10.10.20.0/24 distance 17",
        "set protocols static route 10.10.20.0/24 next-hop 10.255.0.1",
    ]


def _srl_data(*, route_hop: str = "a"):
    addresses = {"a": "10.255.0.1", "b": "10.255.0.2"}
    return {"node": {"running": {"network-instance": [{
        "name": "default",
        "next-hop-groups": {"group": [
            {"name": "g-old", "description": "operator old", "nexthop": [{
                "index": 7, "ip-address": addresses[route_hop],
                "admin-state": "disable", "resolve": True,
            }]},
            {"name": "g-new", "nexthop": [{
                "index": 3, "ip-address": "10.255.0.2",
                "admin-state": "enable",
            }]},
        ]},
        "static-routes": {"route": [{
            "prefix": "10.10.20.0/24", "next-hop-group": "g-old",
            "admin-state": "disable", "description": "keep me", "preference": 42,
        }]},
    }]}}}


def _srl_inventory() -> NextHopGroupInventory:
    return NextHopGroupInventory(
        groups={"node": {
            "g-old": ("10.255.0.1",), "g-new": ("10.255.0.2",)}},
        route_bindings={"node": {"10.10.20.0/24": ("g-old",)}})


def test_srlinux_replacement_patches_binding_and_restores_disabled_extra_leaves() -> None:
    entry = _entry(_plan(
        _route("old", "a"), _route("old", "b"), "nokia_srlinux",
        _srl_data(), groups=_srl_inventory()))
    assert entry["commands"] == [
        "set / network-instance default static-routes route 10.10.20.0/24 "
        "next-hop-group g-new"]
    assert entry["rollback_commands"] == [
        "set / network-instance default static-routes route 10.10.20.0/24 "
        "next-hop-group g-old"]
    # Both directions patch only the modelled binding leaf.  The disabled admin-state,
    # description and preference stay in place rather than being destroyed/recreated.
    assert not any("admin-state" in line or "description" in line
                   or "preference" in line
                   for line in entry["commands"] + entry["rollback_commands"])


def test_srlinux_evidence_only_identical_occupant_is_native_noop() -> None:
    plan = _plan(
        "", _route("new", "a"), "nokia_srlinux", _srl_data(),
        groups=_srl_inventory())
    assert plan.unrepresentable == []
    assert plan.to_ani()["changes"] == []


def test_srlinux_group_removal_rollback_restores_exact_indexes_and_options() -> None:
    group = content_next_hop_group_name(("10.255.0.1",))
    device_data = _srl_data()
    instance = device_data["node"]["running"]["network-instance"][0]
    instance["next-hop-groups"]["group"] = [
        instance["next-hop-groups"]["group"][0]]
    instance["next-hop-groups"]["group"][0]["name"] = group
    instance["static-routes"]["route"][0]["next-hop-group"] = group

    entry = _entry(_plan(
        _route("old", "a"), "", "nokia_srlinux", device_data))
    assert entry["commands"] == [
        "delete / network-instance default static-routes route 10.10.20.0/24",
        f"delete / network-instance default next-hop-groups group {group}",
    ]
    rollback = entry["rollback_commands"]
    assert rollback[:4] == [
        f"set / network-instance default next-hop-groups group {group} "
        "description 'operator old'",
        f"set / network-instance default next-hop-groups group {group} "
        "nexthop 7 admin-state disable",
        f"set / network-instance default next-hop-groups group {group} "
        "nexthop 7 ip-address 10.255.0.1",
        f"set / network-instance default next-hop-groups group {group} "
        "nexthop 7 resolve true",
    ]
    assert any(line.endswith("admin-state disable") for line in rollback[4:])
    assert any(line.endswith("description 'keep me'") for line in rollback[4:])


def test_srlinux_missing_member_or_group_snapshot_fails_closed() -> None:
    malformed = _srl_data()
    member = malformed["node"]["running"]["network-instance"][0][
        "next-hop-groups"]["group"][0]["nexthop"][0]
    del member["ip-address"]
    plan = _plan(
        _route("old", "a"), _route("old", "b"), "nokia_srlinux",
        malformed, groups=_srl_inventory())
    assert plan.to_ani()["changes"] == []
    assert "unknown" in plan.unrepresentable[0].why


def _srl_data_with_blackhole(rendering: object):
    """One unrelated blackhole group beside the seat the graph repairs."""
    data = _srl_data()
    instance = data["node"]["running"]["network-instance"][0]
    instance["next-hop-groups"]["group"].append(
        {"name": "kgnet-blackhole", "blackhole": rendering})
    instance["static-routes"]["route"].append(
        {"prefix": "10.10.10.10/32", "next-hop-group": "kgnet-blackhole"})
    return data


@pytest.mark.parametrize(
    "rendering", [{}, None, {"admin-state": "enable"}, True])
def test_blackhole_renderings_agree_between_both_readers(rendering) -> None:
    """One field, two readers: a disagreement blinds a whole device.

    ``blackhole`` is a presence container, and collectors spell it as ``{}``, as
    null, with its own children, or as a bare boolean. apply_graph reads it by
    presence; route_evidence read only two of those spellings and returned
    unknown for the rest, which propagates out of _srl_snapshot and drops every
    route and group on the device -- over a group no seat under repair names.
    """
    from sut.KG_sparql_full.graph_management.kg2network import prepare as apply_graph
    device_data = _srl_data_with_blackhole(rendering)
    observed = apply_graph.existing_next_hop_groups(device_data)
    assert observed.blackhole_groups == {"node": frozenset({"kgnet-blackhole"})}
    inventory = NextHopGroupInventory(
        groups=observed.groups, route_bindings=observed.route_bindings,
        ambiguous_groups=observed.ambiguous_groups,
        blackhole_groups=observed.blackhole_groups)

    _before, _after, old, new = _contexts(
        _route("old", "a"), _route("old", "b"), "nokia_srlinux",
        groups=inventory)
    evidence = route_native_evidence(device_data, old, new)
    assert evidence.complete_srl_group_targets == frozenset({"node"})
    assert set(evidence.routes) == {RouteSeat("node", "10.10.20.0/24")}
    group = evidence.srl_groups[
        SRLinuxNextHopGroupSeat("node", "kgnet-blackhole")]
    assert group.blackhole is True and group.next_hops == ()
    # A presence container has no value to restore; the rollback preimage spells
    # it the way the platform does.
    assert group.leaves in (
        ((("blackhole",), None),),
        ((("blackhole", "admin-state"), "enable"),))

    entry = _entry(_plan(
        _route("old", "a"), _route("old", "b"), "nokia_srlinux",
        device_data, groups=inventory))
    assert entry["commands"] == [
        "set / network-instance default static-routes route 10.10.20.0/24 "
        "next-hop-group g-new"]


def test_route_evidence_sources_are_byte_identical_between_kg_variants() -> None:
    primary = Path(__file__).resolve().parents[1]
    scripted = Path(str(primary).replace(
        "/sut/archive/kg_based_agentic_ai/", "/sut/kg_constraint_agentic_ai/"))
    for relative in ("route_evidence.py", "route_reconcile.py"):
        assert (primary / relative).read_bytes() == (scripted / relative).read_bytes()
