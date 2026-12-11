"""Live occupancy boundaries for native addresses and zone memberships."""
from __future__ import annotations

from pathlib import Path
import sys

from rdflib import Graph

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sut.KG_sparql_full.graph_management.kg2network import address_reconcile  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.address_reconcile import AddressSeat, reconcile_addresses  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.compile import compile_delta  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.context import GraphContext  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.diff import diff  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.interface_evidence import (  # noqa: E402
    address_native_evidence,
    admin_native_evidence,
    zone_membership_native_evidence,
)
from sut.KG_sparql_full.graph_management.kg2network.interface_reconcile import (  # noqa: E402
    AdminNativeEvidence,
    AdminSeat,
    reconcile_interfaces,
)
from sut.KG_sparql_full.graph_management.kg2network.model import Plan  # noqa: E402
from benchmarks.platforms.containerlab.safety import parse_linux_config_command  # noqa: E402


PREFIXES = """\
@prefix : <http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
"""


def _key(value: str) -> str:
    return "".join(char if char.isalnum() or char == "-" else "_"
                   for char in value)


def _infra(device: str, *interfaces: str) -> str:
    key = _key(device)
    text = f"""
:PhysicalChassis_{key} a :PhysicalChassis, owl:NamedIndividual ;
    rdfs:label "{device}" ; :factKind "configuration" .
:OS_{key} a :Device, owl:NamedIndividual ;
    rdfs:label "{device}_OS" ; :hostedOn :PhysicalChassis_{key} ;
    :factKind "configuration" .
"""
    for interface in interfaces:
        text += f"""
:L3_{key}_{_key(interface)} a :L3Interface, owl:NamedIndividual ;
    rdfs:label "{interface}" ; :l3ManagedBy :OS_{key} ;
    :factKind "configuration" .
"""
    return text


#: Prefix length of each subnet a fixture stated, so an address given without one
#: takes its subnet's (the base ontology split the two; baseV2 states "a/len").
_SUBNET_LENGTHS: dict[str, str] = {}


def _subnet(name: str, prefix: str) -> str:
    _SUBNET_LENGTHS[name] = prefix.rsplit("/", 1)[1]
    return f"""
:Subnet_{name} a :Subnet, owl:NamedIndividual ;
    rdfs:label "{prefix}" ; :factKind "configuration" ;
    :subnetPrefix "{prefix}" .
"""


def _address(name: str, value: str, device: str, interface: str,
             subnet: str) -> str:
    """One address stated on its interface; ``name`` is kept for the call sites."""
    cidr = value if "/" in value else f"{value}/{_SUBNET_LENGTHS[subnet]}"
    return f"""
:L3_{_key(device)}_{_key(interface)} :interfaceAddress "{cidr}" ;
    :interfaceInSubnet :Subnet_{subnet} .
"""


def _zone(device: str, name: str) -> str:
    return f"""
:SecurityZone_{_key(device)}_{name} a :SecurityZone, owl:NamedIndividual ;
    rdfs:label "{name}" ; :zoneOnDevice :OS_{_key(device)} ;
    :factKind "configuration" .
"""


def _membership(device: str, interface: str, zone: str) -> str:
    return f"""
:L3_{_key(device)}_{_key(interface)} :interfacePartOfZone
    :SecurityZone_{_key(device)}_{zone} .
"""


def _contexts(before: str, after: str, *, device: str, kind: str):
    old = Graph().parse(data=PREFIXES + before, format="turtle")
    new = Graph().parse(data=PREFIXES + after, format="turtle")
    kinds = {device: kind}
    return (old, new, GraphContext(old, kinds=kinds),
            GraphContext(new, kinds=kinds))


def _admin_graph(device: str, values: dict[str, str]) -> str:
    text = _infra(device, *values)
    key = _key(device)
    for interface, value in values.items():
        text += (f'\n:L3_{key}_{_key(interface)} '
                 f':interfaceAdminStatus "{value}" .\n')
    return text


def _admin_plan(before: str, after: str, data, *, device: str, kind: str):
    old, new, old_ctx, new_ctx = _contexts(
        before, after, device=device, kind=kind)
    evidence = admin_native_evidence(data, old_ctx, new_ctx)
    plan = compile_delta(
        diff(old, new), old_ctx, new_ctx, admin_evidence=evidence)
    return plan, evidence, old_ctx, new_ctx


def test_admin_transition_without_live_preimage_fails_closed() -> None:
    before = _admin_graph("leaf", {"ethernet-1/1": "down"})
    after = _admin_graph("leaf", {"ethernet-1/1": "up"})
    old, new, old_ctx, new_ctx = _contexts(
        before, after, device="leaf", kind="nokia_srlinux")
    plan = compile_delta(diff(old, new), old_ctx, new_ctx)
    assert plan.to_ani()["changes"] == []
    assert len(plan.unrepresentable) == 1
    assert "source graph is not rollback preimage evidence" in \
        plan.unrepresentable[0].why


def test_unparseable_admin_evidence_value_fails_closed() -> None:
    before = _admin_graph("leaf", {"ethernet-1/1": "down"})
    after = _admin_graph("leaf", {"ethernet-1/1": "up"})
    old, new, old_ctx, new_ctx = _contexts(
        before, after, device="leaf", kind="nokia_srlinux")
    seat = AdminSeat("leaf", "ethernet-1/1", None)
    plan = compile_delta(
        diff(old, new), old_ctx, new_ctx,
        admin_evidence=AdminNativeEvidence(states={seat: "disable"}))
    assert plan.to_ani()["changes"] == []
    assert "unparseable" in plan.unrepresentable[0].why


def test_live_target_turns_stale_admin_source_into_native_noop() -> None:
    """Never attach rollback-disable when the device is already enabled."""
    before = _admin_graph("leaf", {"ethernet-1/1": "down"})
    after = _admin_graph("leaf", {"ethernet-1/1": "up"})
    live = {"leaf": {
        "ok": True,
        "kind": "nokia_srlinux",
        "running": {"interface": [{
            "name": "ethernet-1/1", "admin-state": "enable",
        }]},
        # A contradictory operational echo must not affect configured evidence.
        "state": {"interface": {"interface": [{
            "name": "ethernet-1/1", "admin-state": "disable",
        }]}},
    }}
    plan, evidence, _old, _new = _admin_plan(
        before, after, live, device="leaf", kind="nokia_srlinux")
    assert evidence.states == {
        AdminSeat("leaf", "ethernet-1/1", None): True}
    assert plan.unrepresentable == []
    assert plan.to_ani()["changes"] == []
    assert not any("disable" in command.rollback
                   for command in plan.commands)


def test_live_source_admin_transition_has_exact_observed_rollback() -> None:
    before = _admin_graph("leaf", {"ethernet-1/1": "down"})
    after = _admin_graph("leaf", {"ethernet-1/1": "up"})
    live = {"leaf": {
        "ok": True,
        "kind": "nokia_srlinux",
        "running": {"interface": [{
            "name": "ethernet-1/1", "admin-state": "disable",
        }]},
    }}
    plan, _evidence, _old, _new = _admin_plan(
        before, after, live, device="leaf", kind="nokia_srlinux")
    assert plan.unrepresentable == []
    assert plan.to_ani()["changes"] == [{
        "target": "leaf",
        "commands": ["set / interface ethernet-1/1 admin-state enable"],
        "rollback_commands": [
            "set / interface ethernet-1/1 admin-state disable"],
        "reason": (
            "ethernet-1/1 is administratively up in the target graph"),
    }]


def test_admin_parser_covers_srlinux_port_and_subinterface() -> None:
    values = {"ethernet-1/1": "down", "ethernet-1/1.0": "up"}
    graph = _admin_graph("leaf", values)
    data = {"leaf": {
        "kind": "nokia_srlinux",
        "running": {"data": {"interface": [{
            "name": "ethernet-1/1",
            "admin-state": "disable",
            "subinterface": [{"index": 0, "admin-state": "enable"}],
        }]}},
        "state": {"interface": {"interface": [{
            "name": "ethernet-1/1", "admin-state": "enable",
        }]}},
    }}
    _plan, evidence, _old, _new = _admin_plan(
        graph, graph, data, device="leaf", kind="nokia_srlinux")
    assert evidence.states == {
        AdminSeat("leaf", "ethernet-1/1", None): False,
        AdminSeat("leaf", "ethernet-1/1", "0"): True,
    }


def test_admin_parser_covers_vyos_port_and_vif_presence_leaf() -> None:
    values = {"eth1": "up", "eth1.30": "down"}
    graph = _admin_graph("fw", values)
    data = {"fw": {
        "kind": "vyos",
        "running": {"interfaces": {"ethernet": {"eth1": {
            "vif": {"30": {"disable": None}},
        }}}},
    }}
    _plan, evidence, _old, _new = _admin_plan(
        graph, graph, data, device="fw", kind="vyos")
    assert evidence.states == {
        AdminSeat("fw", "eth1", None): True,
        AdminSeat("fw", "eth1", "30"): False,
    }


def test_admin_parser_reads_a_bonding_bundle_and_its_vifs() -> None:
    """firewall-interne of the campus labs holds its LAN VLANs on bond0, configured
    under `interfaces bonding`; a vif fault there must find its live state."""
    values = {"bond0": "up", "bond0.110": "down", "eth4": "up"}
    graph = _admin_graph("fw", values)
    data = {"fw": {
        "kind": "vyos",
        "running": {"interfaces": {
            "bonding": {"bond0": {"member": {"interface": ["eth2", "eth3"]},
                                  "vif": {"110": {"disable": None}, "120": {}}}},
            "ethernet": {"eth4": {"address": ["10.255.254.0/31"]}},
        }},
    }}
    _plan, evidence, _old, _new = _admin_plan(
        graph, graph, data, device="fw", kind="vyos")
    assert evidence.states == {
        AdminSeat("fw", "bond0", None): True,
        AdminSeat("fw", "bond0", "110"): False,
        AdminSeat("fw", "eth4", None): True,
    }


def test_admin_parser_covers_linux_port_and_dotted_interface_flags() -> None:
    values = {"eth1": "up", "eth1.30": "down"}
    graph = _admin_graph("host", values)
    data = {"host": {
        "kind": "linux",
        "running": {
            "link": (
                "2: eth1@if9: <BROADCAST,MULTICAST,UP> state DOWN\n"
                "3: eth1.30@eth1: <BROADCAST,MULTICAST> state UP\n"),
            "_command_ok": {"link": True},
        },
        "state": {"eth1": "down", "eth1.30": "up"},
    }}
    _plan, evidence, _old, _new = _admin_plan(
        graph, graph, data, device="host", kind="linux")
    assert evidence.states == {
        AdminSeat("host", "eth1", None): True,
        AdminSeat("host", "eth1", "30"): False,
    }


def test_malformed_admin_snapshots_never_become_live_preimages() -> None:
    cases = [
        ("leaf", "nokia_srlinux", "ethernet-1/1", {
            "running": {"interface": [{
                "name": "ethernet-1/1", "admin-state": {"value": "disable"},
            }]},
            "state": {"interface": {"interface": [{
                "name": "ethernet-1/1", "admin-state": "disable",
            }]}},
        }),
        ("fw", "vyos", "eth1", {
            "running": {"interfaces": {"ethernet": {
                "eth1": {"disable": "false"},
            }}},
        }),
        ("host", "linux", "eth1", {
            "running": {
                "link": "not an ip link row",
                "_command_ok": {"link": True},
            },
            "state": {"eth1": "down"},
        }),
    ]
    for device, kind, interface, record in cases:
        graph = _admin_graph(device, {interface: "down"})
        _plan, evidence, _old, _new = _admin_plan(
            graph, graph, {device: {"kind": kind, **record}},
            device=device, kind=kind)
        assert evidence.states == {}, (kind, evidence.states)


def _address_result(before: str, after: str, data, *, device="fw", kind="vyos"):
    old, new, old_ctx, new_ctx = _contexts(
        before, after, device=device, kind=kind)
    evidence = address_native_evidence(data, old_ctx, new_ctx)
    return (reconcile_addresses(
        diff(old, new), old_ctx, new_ctx, evidence=evidence), evidence)


def _zone_result(before: str, after: str, data):
    old, new, old_ctx, new_ctx = _contexts(
        before, after, device="fw", kind="vyos")
    evidence = zone_membership_native_evidence(data, old_ctx, new_ctx)
    return (reconcile_interfaces(
        diff(old, new), old_ctx, new_ctx,
        membership_evidence=evidence), evidence)


V4_BASE = (_infra("fw", "eth1", "eth2")
           + _subnet("v4", "10.0.0.0/24"))
V4 = _address("v4", "10.0.0.1", "fw", "eth1", "v4")


def _vyos(*addresses: str):
    return {"fw": {
        "ok": True,
        "kind": "vyos",
        "running": {"interfaces": {"ethernet": {
            "eth1": {"address": list(addresses)},
            "eth2": {},
        }}},
    }}


def test_true_delta_without_address_evidence_fails_closed() -> None:
    result, _evidence = _address_result(V4_BASE, V4_BASE + V4, None)
    assert result.mutations == []
    assert len(result.unrepresentable) == 1
    assert "graph absence is not vacancy evidence" in result.unrepresentable[0].why


def test_vyos_vacancy_emits_add_with_exact_delete_rollback() -> None:
    result, _evidence = _address_result(V4_BASE, V4_BASE + V4, _vyos())
    assert result.unrepresentable == []
    assert len(result.mutations) == 1
    assert result.mutations[0].forward == (
        "set interfaces ethernet eth1 address 10.0.0.1/24",)
    assert result.mutations[0].rollback == (
        "delete interfaces ethernet eth1 address 10.0.0.1/24",)


def test_preexisting_vyos_member_absent_from_graph_is_native_noop() -> None:
    result, _evidence = _address_result(
        V4_BASE, V4_BASE + V4, _vyos("10.0.0.1/24"))
    assert result.unrepresentable == []
    assert result.mutations == [] and result.commits == []


def test_vyos_occupied_address_identity_is_not_overwritten() -> None:
    result, evidence = _address_result(
        V4_BASE, V4_BASE + V4, _vyos("10.0.0.1/25"))
    assert next(iter(evidence.members.values())).cidr == "10.0.0.1/25"
    assert result.mutations == []
    assert "occupied by 10.0.0.1/25" in result.unrepresentable[0].why


def test_srl_preexisting_member_is_noop_and_opaque_row_restores_exactly() -> None:
    base = (_infra("leaf", "ethernet-1/1.0")
            + _subnet("v4", "10.0.0.0/24"))
    address = _address(
        "v4", "10.0.0.1", "leaf", "ethernet-1/1.0", "v4")
    data = {"leaf": {
        "ok": True,
        "kind": "nokia_srlinux",
        "running": {"interface": [{
            "name": "ethernet-1/1",
            "subinterface": [{
                "index": 0,
                "ipv4": {"address": [{
                    "ip-prefix": "10.0.0.1/24",
                    "description": "operator-owned",
                }]},
            }],
        }]},
    }}
    addition, _ = _address_result(
        base, base + address, data, device="leaf", kind="nokia_srlinux")
    assert addition.unrepresentable == [] and addition.mutations == []

    removal, _ = _address_result(
        base + address, base, data, device="leaf", kind="nokia_srlinux")
    assert removal.unrepresentable == []
    assert removal.mutations[0].rollback == (
        "set / interface ethernet-1/1 subinterface 0 ipv4 address 10.0.0.1/24",
        "set / interface ethernet-1/1 subinterface 0 ipv4 address 10.0.0.1/24 "
        "description operator-owned",
    )


def _linux(*, addr: str = "", addr6: str = "", addr_ok: bool = True,
           addr6_ok: bool = True):
    return {"host": {
        "ok": True,
        "kind": "linux",
        "running": {
            "addr": addr,
            "addr6": addr6,
            "_command_ok": {"addr": addr_ok, "addr6": addr6_ok},
        },
    }}


def test_linux_complete_address_row_is_restored_with_all_observed_extras() -> None:
    base = (_infra("host", "eth1") + _subnet("v4", "10.0.0.0/24"))
    address = _address("v4", "10.0.0.1", "host", "eth1", "v4")
    row = ("2: eth1 inet 10.0.0.1/24 peer 10.0.0.2/32 "
           "brd 10.0.0.255 scope global secondary eth1:svc "
           "valid_lft 300 preferred_lft 200\n")
    result, _ = _address_result(
        base + address, base, _linux(addr=row), device="host", kind="linux")
    assert result.unrepresentable == []
    assert result.mutations[0].forward == (
        "ip address del 10.0.0.1/24 dev eth1",)
    assert result.mutations[0].rollback == (
        "ip address replace 10.0.0.1/24 peer 10.0.0.2/32 "
        "broadcast 10.0.0.255 dev eth1 label eth1:svc scope global "
        "valid_lft 300 preferred_lft 200 secondary",)


def test_nonreplayable_linux_row_allows_noop_but_refuses_removal() -> None:
    base = (_infra("host", "eth1") + _subnet("v4", "10.0.0.0/24"))
    address = _address("v4", "10.0.0.1", "host", "eth1", "v4")
    live = _linux(addr=(
        "2: eth1 inet 10.0.0.1/24 scope global dynamic eth1 "
        "valid_lft 300 preferred_lft 200\n"))
    addition, evidence = _address_result(
        base, base + address, live, device="host", kind="linux")
    value = next(iter(evidence.members.values()))
    assert value is not None and value.exact is False
    assert addition.unrepresentable == [] and addition.mutations == []

    removal, _ = _address_result(
        base + address, base, live, device="host", kind="linux")
    assert removal.mutations == []
    assert "not replayable" in removal.unrepresentable[0].why


def test_nonreplayable_linux_row_does_not_poison_unrelated_vacancy() -> None:
    base = (_infra("host", "eth1") + _subnet("v4", "10.0.0.0/24"))
    existing = _address("one", "10.0.0.1", "host", "eth1", "v4")
    added = _address("two", "10.0.0.2", "host", "eth1", "v4")
    live = _linux(addr=(
        "2: eth1 inet 10.0.0.1/24 scope global permanent eth1\n"))
    result, evidence = _address_result(
        base + existing, base + existing + added, live,
        device="host", kind="linux")
    vacant = AddressSeat("host", "ipv4", "eth1", "", "10.0.0.2/24")
    assert evidence.members[vacant] is None
    assert result.unrepresentable == []
    assert result.mutations[0].forward == (
        "ip address replace 10.0.0.2/24 dev eth1",)


def test_linux_family_completeness_never_fabricates_ipv6_vacancy() -> None:
    base = (_infra("host", "eth1")
            + _subnet("v4", "10.0.0.0/24")
            + _subnet("v6", "2001:db8::/64"))
    v4 = _address("v4", "10.0.0.1", "host", "eth1", "v4")
    v6 = _address("v6", "2001:db8::1", "host", "eth1", "v6")
    old, new, old_ctx, new_ctx = _contexts(
        base, base + v4 + v6, device="host", kind="linux")
    evidence = address_native_evidence(
        _linux(addr_ok=True, addr6_ok=False), old_ctx, new_ctx)
    v4_seat = AddressSeat("host", "ipv4", "eth1", "", "10.0.0.1/24")
    v6_seat = AddressSeat("host", "ipv6", "eth1", "", "2001:db8::1/64")
    assert evidence.members[v4_seat] is None
    assert v6_seat not in evidence.members

    result = reconcile_addresses(
        diff(old, new), old_ctx, new_ctx, evidence=evidence)
    assert result.mutations == []
    assert any("2001:db8::1/64" in item.why for item in result.unrepresentable)


def test_linux_ipv6_vacancy_presence_and_exact_removal_are_supported() -> None:
    base = (_infra("host", "eth1") + _subnet("v6", "2001:db8::/64"))
    address = _address("v6", "2001:db8::1", "host", "eth1", "v6")
    vacant, _ = _address_result(
        base, base + address, _linux(), device="host", kind="linux")
    assert vacant.unrepresentable == []
    assert vacant.mutations[0].forward == (
        "ip address replace 2001:db8::1/64 dev eth1",)

    row = ("2: eth1 inet6 2001:db8::1/64 scope global "
           "valid_lft forever preferred_lft forever\n")
    present, _ = _address_result(
        base, base + address, _linux(addr6=row), device="host", kind="linux")
    assert present.unrepresentable == [] and present.mutations == []

    removal, _ = _address_result(
        base + address, base, _linux(addr6=row),
        device="host", kind="linux")
    assert removal.unrepresentable == []
    assert removal.mutations[0].rollback == (
        "ip address replace 2001:db8::1/64 dev eth1 scope global "
        "valid_lft forever preferred_lft forever",)


def test_malformed_address_snapshot_is_unknown_not_vacant() -> None:
    malformed = {"fw": {"ok": True, "kind": "vyos",
                        "running": {"interfaces": {"ethernet": "truncated"}}}}
    result, evidence = _address_result(V4_BASE, V4_BASE + V4, malformed)
    assert evidence.members == {}
    assert result.mutations == [] and result.unrepresentable


def _prefix_graph(device: str, interface: str, prefix: int) -> str:
    return (_infra(device, interface)
            + _subnet("local", f"10.0.0.0/{prefix}")
            + _address("local", f"10.0.0.1/{prefix}", device, interface,
                       "local"))


def _address_payload(result, kind: str):
    assert result.unrepresentable == [], result.unrepresentable
    return Plan(
        mutations=list(result.mutations), commits=list(result.commits),
        target_kinds={result.mutations[0].target: kind}
        if result.mutations else {},
    ).to_ani()["changes"]


def test_vyos_prefix_edit_is_one_candidate_with_exact_reverse_order() -> None:
    result, _ = _address_result(
        _prefix_graph("fw", "eth1", 24),
        _prefix_graph("fw", "eth1", 25),
        _vyos("10.0.0.1/24"),
    )
    assert result.mutations == [] and len(result.commits) == 1
    change = _address_payload(result, "vyos")[0]
    assert change["commands"] == [
        "delete interfaces ethernet eth1 address 10.0.0.1/24",
        "set interfaces ethernet eth1 address 10.0.0.1/25",
    ]
    assert change["rollback_commands"] == [
        "delete interfaces ethernet eth1 address 10.0.0.1/25",
        "set interfaces ethernet eth1 address 10.0.0.1/24",
    ]


def test_srl_prefix_edit_carries_opaque_children_forward_and_back() -> None:
    data = {"leaf": {
        "ok": True,
        "kind": "nokia_srlinux",
        "running": {"interface": [{
            "name": "ethernet-1/1",
            "subinterface": [{"index": 0, "ipv4": {"address": [{
                "ip-prefix": "10.0.0.1/24",
                "description": "operator-owned",
            }]}}],
        }]},
    }}
    result, _ = _address_result(
        _prefix_graph("leaf", "ethernet-1/1.0", 24),
        _prefix_graph("leaf", "ethernet-1/1.0", 25),
        data, device="leaf", kind="nokia_srlinux",
    )
    assert result.mutations == [] and len(result.commits) == 1
    change = _address_payload(result, "nokia_srlinux")[0]
    old = ("interface ethernet-1/1 subinterface 0 ipv4 address "
           "10.0.0.1/24")
    new = old.replace("/24", "/25")
    assert change["commands"] == [
        f"delete / {old}", f"set / {new}",
        f"set / {new} description operator-owned",
    ]
    assert change["rollback_commands"] == [
        f"delete / {new}", f"set / {old}",
        f"set / {old} description operator-owned",
    ]


def test_linux_prefix_edit_installs_the_new_row_then_releases_the_old_one() -> None:
    """`ip address replace` with another prefix adds a second address beside the
    first: E16 remove_ip.m4 left app1 with its /32 and the /24. The new row goes in
    with every option the old one carried, and the old one leaves after the routes,
    each with its own compensation: deleting first would flush the routes through the
    local IP, which the install does not bring back."""
    row = ("2: eth1 inet 10.0.0.1/24 peer 10.0.0.2/32 "
           "brd 10.0.0.255 scope global secondary eth1:svc "
           "valid_lft 300 preferred_lft 200\n")
    result, _ = _address_result(
        _prefix_graph("host", "eth1", 24),
        _prefix_graph("host", "eth1", 25),
        _linux(addr=row), device="host", kind="linux",
    )
    assert result.commits == [] and len(result.mutations) == 2
    install, release = _address_payload(result, "linux")
    expected_old = (
        "ip address replace 10.0.0.1/24 peer 10.0.0.2/32 "
        "broadcast 10.0.0.255 dev eth1 label eth1:svc scope global "
        "valid_lft 300 preferred_lft 200 secondary")
    expected_new = expected_old.replace("10.0.0.1/24", "10.0.0.1/25", 1)
    assert install["commands"] == [expected_new]
    assert install["rollback_commands"] == ["ip address del 10.0.0.1/25 dev eth1"]
    assert release["commands"] == ["ip address del 10.0.0.1/24 dev eth1"]
    assert release["rollback_commands"] == [expected_old]
    # After the routes, so a route the same apply adds is installed while both exist.
    assert [mutation.order for mutation in result.mutations] == [
        address_reconcile.ADDRESSING, address_reconcile.ADDRESS_RELEASE]
    for command in (expected_new, expected_old, *release["commands"], *install["rollback_commands"]):
        assert parse_linux_config_command(command)


def test_nonreplayable_prefix_edit_is_refused_not_minimally_replaced() -> None:
    row = ("2: eth1 inet 10.0.0.1/24 scope global dynamic eth1 "
           "valid_lft 300 preferred_lft 200\n")
    result, _ = _address_result(
        _prefix_graph("host", "eth1", 24),
        _prefix_graph("host", "eth1", 25),
        _linux(addr=row), device="host", kind="linux",
    )
    assert result.mutations == [] and result.commits == []
    assert "not replayable" in result.unrepresentable[0].why


def test_host_change_still_installs_before_releasing_old_identity() -> None:
    before = (_infra("host", "eth1") + _subnet("local", "10.0.0.0/24")
              + _address("old", "10.0.0.1", "host", "eth1", "local"))
    after = (_infra("host", "eth1") + _subnet("local", "10.0.0.0/24")
             + _address("old", "10.0.0.2", "host", "eth1", "local"))
    row = "2: eth1 inet 10.0.0.1/24 scope global eth1\n"
    result, _ = _address_result(
        before, after, _linux(addr=row), device="host", kind="linux")
    assert result.unrepresentable == []
    assert [mutation.forward for mutation in result.mutations] == [
        ("ip address replace 10.0.0.2/24 dev eth1",),
        ("ip address del 10.0.0.1/24 dev eth1",),
    ]


ZONE_BASE = (_infra("fw", "eth1", "eth9")
             + _zone("fw", "TRUST") + _zone("fw", "OTHER")
             + _membership("fw", "eth9", "TRUST"))
TRUST_ETH1 = _membership("fw", "eth1", "TRUST")


def _vyos_zones(*, trust=("eth9",), other=()):
    return {"fw": {
        "ok": True,
        "kind": "vyos",
        "running": {"firewall": {"zone": {
            "TRUST": {"interface": list(trust)},
            "OTHER": {"interface": list(other)},
        }}},
    }}


def test_zone_add_requires_live_vacancy_and_existing_membership_is_noop() -> None:
    unknown, _ = _zone_result(ZONE_BASE, ZONE_BASE + TRUST_ETH1, None)
    assert unknown.commits == []
    assert "graph absence is not vacancy evidence" in unknown.unrepresentable[0].why

    vacant, _ = _zone_result(
        ZONE_BASE, ZONE_BASE + TRUST_ETH1, _vyos_zones())
    assert vacant.unrepresentable == [] and len(vacant.commits) == 1
    mutation = vacant.commits[0].mutations[0]
    assert mutation.forward == ("set firewall zone TRUST interface eth1",)
    assert mutation.rollback == ("delete firewall zone TRUST interface eth1",)

    present, _ = _zone_result(
        ZONE_BASE, ZONE_BASE + TRUST_ETH1,
        _vyos_zones(trust=("eth9", "eth1")))
    assert present.unrepresentable == []
    assert present.mutations == [] and present.commits == []


def test_zone_mismatch_refuses_add_and_exact_presence_allows_removal() -> None:
    mismatch, _ = _zone_result(
        ZONE_BASE, ZONE_BASE + TRUST_ETH1,
        _vyos_zones(other=("eth1",)))
    assert mismatch.commits == []
    assert "OTHER" in mismatch.unrepresentable[0].why

    before = ZONE_BASE + TRUST_ETH1
    removal, _ = _zone_result(
        before, ZONE_BASE, _vyos_zones(trust=("eth9", "eth1")))
    assert removal.unrepresentable == [] and len(removal.commits) == 1
    mutation = removal.commits[0].mutations[0]
    assert mutation.forward == ("delete firewall zone TRUST interface eth1",)
    assert mutation.rollback == ("set firewall zone TRUST interface eth1",)


def test_zone_removal_without_presence_and_malformed_snapshot_fail_closed() -> None:
    before = ZONE_BASE + TRUST_ETH1
    absent, _ = _zone_result(before, ZONE_BASE, _vyos_zones())
    assert absent.commits == []
    assert "removal requires observed presence" in absent.unrepresentable[0].why

    malformed = {"fw": {
        "ok": True, "kind": "vyos",
        "running": {"firewall": {"zone": {"TRUST": {"interface": [{}]}}}},
    }}
    unknown, evidence = _zone_result(before, ZONE_BASE, malformed)
    assert evidence.memberships == {}
    assert unknown.commits == [] and unknown.unrepresentable


def test_compile_threads_both_interface_evidence_boundaries() -> None:
    before = ZONE_BASE
    after = ZONE_BASE + TRUST_ETH1
    old, new, old_ctx, new_ctx = _contexts(
        before, after, device="fw", kind="vyos")
    plan = compile_delta(
        diff(old, new), old_ctx, new_ctx,
        zone_membership_evidence=zone_membership_native_evidence(
            _vyos_zones(), old_ctx, new_ctx))
    assert plan.unrepresentable == []
    assert plan.to_ani()["changes"][0]["commands"] == [
        "set firewall zone TRUST interface eth1"]
