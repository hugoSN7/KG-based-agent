"""Compiler integration for address seats and dependent route commits."""
from __future__ import annotations

from pathlib import Path
import sys

import pytest
from rdflib import Graph

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sut.KG_sparql_full.graph_management.kg2network import GraphContext, diff  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.compile import compile_delta  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.context import content_next_hop_group_name  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.tests.interface_evidence_fixture import (  # noqa: E402
    fixture_address_evidence,
)
from sut.KG_sparql_full.graph_management.kg2network.tests.route_evidence_fixture import (  # noqa: E402
    fixture_route_evidence,
)
from sut.KG_sparql_full.graph_management.kg2network.tests.native_state_reducer import (  # noqa: E402
    apply_changes, apply_line, state_bytes,
)

PREFIXES = """\
@prefix : <http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
"""


def _key(text: str) -> str:
    return "".join(character if character.isalnum() or character == "-" else "_"
                   for character in text)


def _device(name: str, *interfaces: str) -> str:
    key = _key(name)
    text = f"""
:PhysicalChassis_{key} a :PhysicalChassis, owl:NamedIndividual ;
    rdfs:label "{name}" ; :factKind "configuration" .
:OS_{key} a :Device, owl:NamedIndividual ;
    rdfs:label "{name}_OS" ; :hostedOn :PhysicalChassis_{key} ;
    :factKind "configuration" .
:Table_{key} a :Routing_Table, owl:NamedIndividual ;
    rdfs:label "default" ; :routingConfiguredOn :OS_{key} ;
    :factKind "configuration" .
"""
    for interface in interfaces:
        text += f"""
:L3_{key}_{_key(interface)} a :L3Interface, owl:NamedIndividual ;
    rdfs:label "{interface}" ; :l3ManagedBy :OS_{key} ;
    :factKind "configuration" .
"""
    return text


def _interface(device: str, interface: str) -> str:
    return f":L3_{_key(device)}_{_key(interface)}"


def _subnet(name: str, prefix: str) -> str:
    return f"""
:Subnet_{name} a :Subnet, owl:NamedIndividual ;
    rdfs:label "{prefix}" ; :factKind "configuration" ;
    :subnetPrefix "{prefix}" .
"""


#: Address values by fixture name. baseV2 states a next hop as a literal on the
#: route, so ``_route`` looks the hop's value up here instead of naming an individual.
_VALUES: dict[str, str] = {}


def _address(name: str, value: str, device: str | None = None,
             interface: str | None = None) -> str:
    """The address stated on its interface, in :Subnet_local (a /24)."""
    _VALUES[name] = value
    if not (device and interface):
        return ""
    cidr = value if "/" in value else f"{value}/24"
    return f"""
{_interface(device, interface)} :interfaceAddress "{cidr}" ;
    :interfaceInSubnet :Subnet_local .
"""


def _referent(name: str, value: str) -> str:
    """A next-hop value; baseV2 has no address individual to state for it."""
    _VALUES[name] = value
    return ""


def _route(name: str, device: str, hop: str,
           prefix: str = "destination") -> str:
    return f"""
:Route_{name} a :Route, owl:NamedIndividual ;
    rdfs:label "{name}" ; :routePartOfTable :Table_{_key(device)} ;
    :routeTargetSubnet :Subnet_{prefix} ; :routeNextHop "{_VALUES[hop]}" ;
    :routeProtocol "static" ; :routeDiscard "false" ;
    :factKind "configuration" .
"""


def _graph(body: str) -> Graph:
    return Graph().parse(data=PREFIXES + body, format="turtle")


def _compile(before: str, after: str, kinds: dict[str, str]):
    old, new = _graph(before), _graph(after)
    old_ctx, new_ctx = GraphContext(old, kinds=kinds), GraphContext(new, kinds=kinds)
    return compile_delta(
        diff(old, new), old_ctx, new_ctx,
        address_evidence=fixture_address_evidence(old_ctx, new_ctx),
        route_evidence=fixture_route_evidence(old_ctx, new_ctx))


def _base(device: str = "fw", *interfaces: str) -> str:
    return (_device(device, *(interfaces or ("eth1",)))
            + _subnet("local", "10.0.0.0/24")
            + _subnet("destination", "192.0.2.0/24"))


def test_two_context_compile_uses_address_seat_and_skips_legacy_emitter() -> None:
    base = _base("fw", "eth1")
    plan = _compile(
        base, base + _address("local", "10.0.0.1", "fw", "eth1"),
        {"fw": "vyos"})
    assert plan.commands == []
    assert [mutation.seat.kind for mutation in plan.mutations] == [
        "interface-address"]
    assert plan.unrepresentable == []
    assert plan.to_ani()["changes"][0]["commands"] == [
        "set interfaces ethernet eth1 address 10.0.0.1/24"]


@pytest.mark.parametrize("malformed", [
    # An address outside the subnet the interface states it in.
    _address("local", "10.0.1.1", "fw", "eth1"),
    _address("local", "999.999.999.999", "fw", "eth1"),
])
def test_malformed_address_has_diagnostics_and_zero_payload(
        malformed: str) -> None:
    base = _base("fw", "eth1")
    plan = _compile(base, base + malformed, {"fw": "vyos"})
    assert plan.unrepresentable
    assert plan.commands == [] and plan.mutations == [] and plan.commits == []
    assert plan.to_ani()["changes"] == []


def test_value_edit_onto_a_sibling_address_blocks_both_owners() -> None:
    base = _base("fw", "eth1", "eth2")
    first = _address("one", "10.0.0.1", "fw", "eth1")
    second = _address("ten", "10.0.0.2", "fw", "eth2")
    before = base + first + second
    # An edit that moves eth1 onto the host eth2 already holds.
    after = base + first.replace("10.0.0.1", "10.0.0.2") + second
    plan = _compile(before, after, {"fw": "vyos"})
    diagnostics = {item.iri: item.why for item in plan.unrepresentable}
    assert {":L3_fw_eth1", ":L3_fw_eth2"} <= set(diagnostics), diagnostics
    assert "duplicate-IP" in diagnostics[":L3_fw_eth1"]
    assert "duplicate-IP" in diagnostics[":L3_fw_eth2"]
    assert plan.to_ani()["changes"] == []


@pytest.mark.parametrize("kind", ["vyos", "vyosnetworks_vyos"])
def test_same_target_vyos_address_and_route_are_one_sealed_commit(
        kind: str) -> None:
    base = (_base("fw", "eth1") + _referent("gateway", "10.0.0.254"))
    after = (base + _address("local", "10.0.0.1", "fw", "eth1")
             + _route("fw_default", "fw", "gateway"))
    plan = _compile(base, after, {"fw": kind})
    assert plan.mutations == [] and len(plan.commits) == 1
    commit = plan.commits[0]
    assert [mutation.seat.kind for mutation in commit.mutations] == [
        "interface-address", "static-route"]
    assert len(set(mutation.seat for mutation in commit.mutations)) == 2
    assert plan.to_ani()["changes"] == [{
        "target": "fw",
        "commands": [
            "set interfaces ethernet eth1 address 10.0.0.1/24",
            "set protocols static route 192.0.2.0/24 next-hop 10.0.0.254",
        ],
        "rollback_commands": [
            "delete protocols static route 192.0.2.0/24",
            "delete interfaces ethernet eth1 address 10.0.0.1/24",
        ],
        "reason": ("atomically reconcile dependent addresses and static routes; "
                   "install native address member 10.0.0.1/24 on eth1; "
                   "reconcile the complete static route to 192.0.2.0/24"),
    }]


def test_address_only_same_host_move_uses_one_candidate_commit() -> None:
    base = _base("fw", "eth1", "eth2")
    before = base + _address("local", "10.0.0.1", "fw", "eth1")
    after = base + _address("local", "10.0.0.1", "fw", "eth2")
    plan = _compile(before, after, {"fw": "vyos"})
    assert plan.mutations == [] and len(plan.commits) == 1
    change = plan.to_ani()["changes"][0]
    assert change["commands"] == [
        "set interfaces ethernet eth2 address 10.0.0.1/24",
        "delete interfaces ethernet eth1 address 10.0.0.1/24",
    ]
    assert change["rollback_commands"] == [
        "set interfaces ethernet eth1 address 10.0.0.1/24",
        "delete interfaces ethernet eth2 address 10.0.0.1/24",
    ]


def test_independent_address_hosts_remain_loose_install_and_release() -> None:
    base = _base("fw", "eth1", "eth2")
    before = base + _address("old", "10.0.0.1", "fw", "eth1")
    after = base + _address("new", "10.0.0.2", "fw", "eth2")
    plan = _compile(before, after, {"fw": "vyos"})
    assert plan.commits == [] and len(plan.mutations) == 2
    assert [mutation.order for mutation in plan.mutations] == [20, 32]
    changes = plan.to_ani()["changes"]
    assert [change["commands"] for change in changes] == [[
        "set interfaces ethernet eth2 address 10.0.0.2/24",
        "delete interfaces ethernet eth1 address 10.0.0.1/24",
    ]]


def test_srl_address_group_route_sequence_and_rollback_are_exact() -> None:
    base = (_base("leaf", "ethernet-1/1.0", "ethernet-1/2.0")
            + _referent("old_gateway", "10.0.0.254")
            + _referent("new_gateway", "10.0.0.253"))
    before = (base
              + _address("local", "10.0.0.1", "leaf", "ethernet-1/1.0")
              + _route("stable", "leaf", "old_gateway"))
    after = (base
             + _address("local", "10.0.0.1", "leaf", "ethernet-1/2.0")
             + _route("stable", "leaf", "new_gateway"))
    plan = _compile(before, after, {"leaf": "nokia_srlinux"})
    assert plan.mutations == [] and len(plan.commits) == 1
    change = plan.to_ani()["changes"][0]
    old_group = content_next_hop_group_name(("10.0.0.254",))
    new_group = content_next_hop_group_name(("10.0.0.253",))
    assert change["commands"] == [
        "set / interface ethernet-1/2 subinterface 0 ipv4 address 10.0.0.1/24",
        f"set / network-instance default next-hop-groups group {new_group} "
        "nexthop 1 ip-address 10.0.0.253 admin-state enable",
        "set / network-instance default static-routes route 192.0.2.0/24 "
        f"next-hop-group {new_group}",
        f"delete / network-instance default next-hop-groups group {old_group}",
        "delete / interface ethernet-1/1 subinterface 0 ipv4 address 10.0.0.1/24",
    ]
    assert change["rollback_commands"] == [
        "set / interface ethernet-1/1 subinterface 0 ipv4 address 10.0.0.1/24",
        f"set / network-instance default next-hop-groups group {old_group} "
        "nexthop 1 admin-state enable",
        f"set / network-instance default next-hop-groups group {old_group} "
        "nexthop 1 ip-address 10.0.0.254",
        "set / network-instance default static-routes route 192.0.2.0/24 "
        f"next-hop-group {old_group}",
        f"delete / network-instance default next-hop-groups group {new_group}",
        "delete / interface ethernet-1/2 subinterface 0 ipv4 address 10.0.0.1/24",
    ]


def test_linux_address_and_route_stay_independent_one_by_one() -> None:
    base = (_base("host", "eth1") + _referent("gateway", "10.0.0.254"))
    after = (base + _address("local", "10.0.0.1", "host", "eth1")
             + _route("host_default", "host", "gateway"))
    plan = _compile(base, after, {"host": "linux"})
    assert plan.commits == []
    changes = plan.to_ani()["changes"]
    assert [change["commands"] for change in changes] == [
        ["ip address replace 10.0.0.1/24 dev eth1"],
        ["ip route replace 192.0.2.0/24 via 10.0.0.254"],
    ]
    assert all(len(change["commands"]) == 1
               and len(change["rollback_commands"]) == 1
               for change in changes)


def test_cross_device_saga_orders_target_before_source_and_every_prefix_rolls_back(
        ) -> None:
    base = (_device("fw-a", "eth1") + _device("fw-z", "eth1")
            + _subnet("local", "10.0.0.0/24")
            + _subnet("destination", "192.0.2.0/24")
            + _referent("gateway", "10.0.0.254"))
    before = (base + _address("local", "10.0.0.1", "fw-a", "eth1")
              + _route("stable", "fw-a", "gateway"))
    after = (base + _address("local", "10.0.0.1", "fw-z", "eth1")
             + _route("stable", "fw-z", "gateway"))
    kinds = {"fw-a": "vyos", "fw-z": "vyos"}
    plan = _compile(before, after, kinds)
    changes = plan.to_ani()["changes"]
    assert [change["target"] for change in changes] == ["fw-z", "fw-a"]
    assert changes[0]["commands"][0].startswith("set interfaces")
    assert changes[1]["commands"] == [
        "delete protocols static route 192.0.2.0/24",
        "delete interfaces ethernet eth1 address 10.0.0.1/24",
    ]
    initial = {}
    apply_line(initial, "fw-a",
               "set interfaces ethernet eth1 address 10.0.0.1/24")
    apply_line(initial, "fw-a",
               "set protocols static route 192.0.2.0/24 next-hop 10.0.0.254")
    for length in range(len(changes) + 1):
        prefix = changes[:length]
        advanced = apply_changes(initial, prefix)
        restored = apply_changes(advanced, prefix, rollback=True)
        assert state_bytes(restored) == state_bytes(initial)


def test_route_only_add_needs_no_address_seat() -> None:
    base = _base("fw", "eth1")
    after = (base + _referent("gateway", "10.0.0.254")
             + _route("fw_default", "fw", "gateway"))
    plan = _compile(base, after, {"fw": "vyos"})
    assert len(plan.mutations) == 1 and plan.commits == []
    assert plan.mutations[0].seat.kind == "static-route"
    assert plan.to_ani()["changes"][0]["commands"] == [
        "set protocols static route 192.0.2.0/24 next-hop 10.0.0.254"]


def _address_in(value: str, device: str, interface: str, subnet: str) -> str:
    return f"""
{_interface(device, interface)} :interfaceAddress "{value}" ;
    :interfaceInSubnet :Subnet_{subnet} .
"""


def test_prefix_length_repair_moves_the_subnet_link_and_is_not_refused() -> None:
    """The mask is part of the literal; the subnet link moves with it."""
    base = (_device("fw", "eth1")
            + _subnet("wide", "10.0.0.0/16")
            + _subnet("narrow", "10.0.0.0/24"))
    before = base + _address_in("10.0.0.1/16", "fw", "eth1", "wide")
    after = base + _address_in("10.0.0.1/24", "fw", "eth1", "narrow")
    plan = _compile(before, after, {"fw": "vyos"})
    assert plan.unrepresentable == [], plan.unrepresentable
    (change,) = plan.to_ani()["changes"]
    assert change["commands"] == [
        "delete interfaces ethernet eth1 address 10.0.0.1/16",
        "set interfaces ethernet eth1 address 10.0.0.1/24",
    ]
    assert change["rollback_commands"] == [
        "delete interfaces ethernet eth1 address 10.0.0.1/24",
        "set interfaces ethernet eth1 address 10.0.0.1/16",
    ]


def test_address_compile_sources_are_byte_identical_in_both_mirrors() -> None:
    primary = Path(__file__).resolve()
    mirror = Path(str(primary).replace(
        "/sut/archive/kg_based_agentic_ai/", "/sut/kg_constraint_agentic_ai/"))
    assert primary.read_bytes() == mirror.read_bytes()
