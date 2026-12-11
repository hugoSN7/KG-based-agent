"""DHCP pools compile to their VyOS subnet node, judged on fresh evidence.

Graph shapes as the generator writes them for sme01-dns: the firewall runs the
service, the service manages the pools, a pool manages its subnet and hands out a
gateway and resolvers, a reservation sits in its pool. Each of the four faults of
dhcp_provisioning is one transition here, with its exact rollback.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sut.KG_sparql_full.graph_management.kg2network import GraphContext, compile_delta, diff, load  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.dhcp_reconcile import (  # noqa: E402
    DHCPNativeEvidence, PoolNativeValue, PoolSeat, PoolValue, Reservation,
    dhcp_native_evidence)
from sut.KG_sparql_full.graph_management.kg2network.order import SERVICES  # noqa: E402

KINDS = {"firewall": "vyos", "leaf1": "nokia_srlinux"}
HEADER = """\
@prefix : <http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
:PhysicalChassis_firewall a :PhysicalChassis, owl:NamedIndividual ;
    rdfs:label "firewall"@en ; :factKind "configuration" .
:OS_VyOS_firewall a :Device, owl:NamedIndividual ;
    rdfs:label "firewall_VyOS"@en ; :factKind "configuration" ;
    :hostedOn :PhysicalChassis_firewall ;
    :runsNetworkService :NS_firewall_DHCPService .
:Subnet_10_10_20_0_24 a :Subnet, owl:NamedIndividual ;
    rdfs:label "10.10.20.0/24"@en ; :factKind "configuration" .
:NS_DNSService_10_10_60_10 a :DNSService, :NetworkService, owl:NamedIndividual ;
    rdfs:label "DNSService_10.10.60.10"@en ; :factKind "configuration" .
"""


def service(*, pools: tuple[str, ...] = ("GUEST1",), resolvers: tuple[str, ...] = ("10_10_60_10",)) -> str:
    lines = [":NS_firewall_DHCPService a :DHCPService, :NetworkService, owl:NamedIndividual ;",
             '    rdfs:label "DHCPService_firewall"@en ; :factKind "configuration"']
    for pool in pools:
        lines.append(f"    ; :managesPool :DHCPPool_firewall_{pool}")
    for resolver in resolvers:
        lines.append(f"    ; :domainResolutionBy :NS_DNSService_{resolver}")
    return "\n".join(lines) + " .\n"


def pool(*, gateway: str = "10_10_20_1", resolvers: tuple[str, ...] = ("10.10.60.10",),
         subnet_id: str | None = "20", lease: str | None = "3600",
         search: tuple[str, ...] = ("sme01.internal", "sme01.example"),
         domain: str | None = "sme01.internal", reservation: bool = True) -> str:
    text = f"""
:DHCPPool_firewall_GUEST1 a :DHCPPool, owl:NamedIndividual ;
    rdfs:label "GUEST1"@en ; :factKind "configuration" ;
    :managesSubnet :Subnet_10_10_20_0_24 ;
    :assignsDefaultGateway "{gateway.replace('_', '.')}\""""
    for resolver in resolvers:
        text += f' ;\n    :dhcp_dns_server "{resolver}"'
    if domain:
        text += f' ;\n    :dhcp_domain_name "{domain}"'
    if subnet_id:
        text += f' ;\n    :dhcp_subnet_id "{subnet_id}"^^xsd:integer'
    if lease:
        text += f' ;\n    :dhcp_lease_seconds "{lease}"^^xsd:integer'
    for item in search:
        text += f' ;\n    :dhcp_domain_search "{item}"'
    text += " .\n"
    if reservation:
        text += """
:MACAddress_02_c1_ab_0a_14_0a a :MACAddress, owl:NamedIndividual ;
    rdfs:label "02:c1:ab:0a:14:0a"@en ; :factKind "configuration" ; :hasMacValue "02:c1:ab:0a:14:0a" .
:DHCPStaticMapping_firewall_GUEST1_guest1 a :DHCPStaticMapping, owl:NamedIndividual ;
    rdfs:label "guest1"@en ; :factKind "configuration" ;
    :mappingInPool :DHCPPool_firewall_GUEST1 ;
    :reservesAddress "10.10.20.10" ;
    :reservesForMac :MACAddress_02_c1_ab_0a_14_0a .
"""
    return text


def dns_service(address: str) -> str:
    san = address.replace(".", "_").replace("/", "_")
    return f"""
:NS_DNSService_{san} a :DNSService, :NetworkService, owl:NamedIndividual ;
    rdfs:label "DNSService_{address}"@en ; :factKind "configuration" .
"""


SUBNET = "service dhcp-server shared-network-name GUEST1 subnet 10.10.20.0/24"


def native(*, gateway: str | None = "10.10.20.1", resolvers: list[str] | None = None,
           search: list[str] | None = None, subnet_id: str = "20", lease: str = "3600",
           domain: str | None = "sme01.internal", reservation: bool = True,
           extra_subnets: dict | None = None, network_leaves: dict | None = None) -> dict:
    option: dict = {}
    if gateway:
        option["default-router"] = gateway
    if resolvers is not None:
        option["name-server"] = resolvers if len(resolvers) != 1 else resolvers[0]
    if domain:
        option["domain-name"] = domain
    option["domain-search"] = search if search is not None else ["sme01.internal", "sme01.example"]
    subnet: dict = {"subnet-id": subnet_id, "lease": lease, "option": option}
    if reservation:
        subnet["static-mapping"] = {"guest1": {"mac": "02:c1:ab:0a:14:0a", "ip-address": "10.10.20.10"}}
    subnets = {"10.10.20.0/24": subnet, **(extra_subnets or {})}
    network = {"subnet": subnets, **(network_leaves or {})}
    return {"firewall": {"kind": "vyos", "running": {"service": {"dhcp-server": {
        "listen-address": ["10.255.0.0"], "shared-network-name": {"GUEST1": network}}}}}}


def _plan(before_ttl: str, after_ttl: str, device_data: dict | None, *, evidence=None):
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "b.ttl").write_text(before_ttl, encoding="utf-8")
        (base / "a.ttl").write_text(after_ttl, encoding="utf-8")
        before, after = load(base / "b.ttl"), load(base / "a.ttl")
        ctx_before, ctx_after = GraphContext(before, kinds=KINDS), GraphContext(after, kinds=KINDS)
        if evidence is None:
            evidence = dhcp_native_evidence(device_data, ctx_before, ctx_after)
        return compile_delta(diff(before, after), ctx_before, ctx_after, dhcp_evidence=evidence)


def _lines(plan, key: str) -> list[str]:
    return [line for change in plan.to_ani()["changes"] for line in change[key]]


def test_evidence_reads_the_subnet_node_and_its_siblings() -> None:
    graph = HEADER + service() + pool()
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "g.ttl"
        path.write_text(graph, encoding="utf-8")
        loaded = load(path)
    ctx = GraphContext(loaded, kinds=KINDS)
    data = native(resolvers=["10.10.60.10", "10.10.60.11"],
                  extra_subnets={"10.10.21.0/24": {"subnet-id": "21"}})
    evidence = dhcp_native_evidence(data, ctx, ctx)
    observed = evidence.pools[PoolSeat("firewall", "GUEST1", "10.10.20.0/24")]
    # The ordered option nodes are read in the order the device lists them, not
    # sorted: name-server order is resolver preference, domain-search order is the
    # option-119 search order, and only a rollback that replays them can be exact.
    assert observed.value == PoolValue(
        gateway="10.10.20.1", name_servers=("10.10.60.10", "10.10.60.11"),
        domain_name="sme01.internal", subnet_id="20", lease="3600",
        domain_search=("sme01.internal", "sme01.example"),
        reservations=(Reservation("guest1", "02:c1:ab:0a:14:0a", "10.10.20.10"),))
    assert observed.sibling_subnets == ("10.10.21.0/24",)
    assert (("subnet-id",), "20") in observed.leaves
    assert observed.network_leaves == ()
    assert evidence.networks == frozenset({("firewall", "GUEST1")})
    vacant = dhcp_native_evidence(
        {"firewall": {"kind": "vyos", "running": {"service": {"dhcp-server": {"shared-network-name": {}}}}}}, ctx, ctx)
    assert vacant.pools[PoolSeat("firewall", "GUEST1", "10.10.20.0/24")] is None


def test_m2_wrong_gateway_is_one_option_set_with_its_rollback() -> None:
    before = HEADER + service() + pool(gateway="10_10_20_2")
    after = HEADER + service() + pool()
    plan = _plan(before, after, native(gateway="10.10.20.2", resolvers=["10.10.60.10"]))
    assert plan.unrepresentable == [], plan.unrepresentable
    assert _lines(plan, "commands") == [f"set {SUBNET} option default-router 10.10.20.1"]
    assert _lines(plan, "rollback_commands") == [f"set {SUBNET} option default-router 10.10.20.2"]
    (mutation,) = plan.mutations
    assert mutation.order == SERVICES and mutation.seat.kind == "dhcp-pool-option"
    assert mutation.provenance >= {":DHCPPool_firewall_GUEST1"}


def test_m3_dropped_resolver_is_set_back_and_the_ghost_service_is_a_consequence() -> None:
    before = HEADER + service(resolvers=("N_A",)) + pool(resolvers=()) + dns_service("N/A")
    after = HEADER + service() + pool()
    plan = _plan(before, after, native(resolvers=None))
    assert plan.unrepresentable == [], plan.unrepresentable
    assert _lines(plan, "commands") == [f"set {SUBNET} option name-server 10.10.60.10"]
    assert _lines(plan, "rollback_commands") == [f"delete {SUBNET} option name-server"]


def test_m4_wrong_resolver_is_replaced_and_its_service_individual_claimed() -> None:
    before = HEADER + service(resolvers=("10_10_60_2",)) + pool(resolvers=("10.10.60.2",)) + dns_service("10.10.60.2")
    after = HEADER + service() + pool()
    plan = _plan(before, after, native(resolvers=["10.10.60.2"]))
    assert plan.unrepresentable == [], plan.unrepresentable
    assert _lines(plan, "commands") == [
        f"delete {SUBNET} option name-server",
        f"set {SUBNET} option name-server 10.10.60.10",
    ]
    assert _lines(plan, "rollback_commands") == [
        f"delete {SUBNET} option name-server",
        f"set {SUBNET} option name-server 10.10.60.2",
    ]


def test_m1_removed_pool_is_recreated_whole_from_the_graph() -> None:
    before = HEADER + service(pools=())
    after = HEADER + service() + pool()
    plan = _plan(before, after, {"firewall": {"kind": "vyos", "running": {"service": {"dhcp-server": {"shared-network-name": {}}}}}})
    assert plan.unrepresentable == [], plan.unrepresentable
    assert _lines(plan, "commands") == [
        f"set {SUBNET} subnet-id 20",
        f"set {SUBNET} option default-router 10.10.20.1",
        f"set {SUBNET} option name-server 10.10.60.10",
        f"set {SUBNET} option domain-name sme01.internal",
        f"set {SUBNET} option domain-search sme01.example",
        f"set {SUBNET} option domain-search sme01.internal",
        f"set {SUBNET} lease 3600",
        f"set {SUBNET} static-mapping guest1 mac 02:c1:ab:0a:14:0a",
        f"set {SUBNET} static-mapping guest1 ip-address 10.10.20.10",
    ]
    assert _lines(plan, "rollback_commands") == ["delete service dhcp-server shared-network-name GUEST1"]


def test_a_pool_without_subnet_id_or_reservation_is_refused_by_name() -> None:
    before = HEADER + service(pools=())
    vacant = {"firewall": {"kind": "vyos", "running": {"service": {"dhcp-server": {"shared-network-name": {}}}}}}
    plan = _plan(before, HEADER + service() + pool(subnet_id=None), vacant)
    assert plan.mutations == [] and any("subnet-id" in u.why for u in plan.unrepresentable), plan.unrepresentable
    plan = _plan(before, HEADER + service() + pool(reservation=False), vacant)
    assert plan.mutations == [] and any("hands out nothing" in u.why for u in plan.unrepresentable), plan.unrepresentable


def test_removing_a_pool_restores_it_from_the_device_leaves() -> None:
    before = HEADER + service() + pool()
    after = HEADER + service(pools=())
    plan = _plan(before, after, native(resolvers=["10.10.60.10"]))
    assert plan.unrepresentable == [], plan.unrepresentable
    assert _lines(plan, "commands") == ["delete service dhcp-server shared-network-name GUEST1"]
    rollback = _lines(plan, "rollback_commands")
    assert f"set {SUBNET} subnet-id 20" in rollback
    assert f"set {SUBNET} option name-server 10.10.60.10" in rollback
    assert f"set {SUBNET} static-mapping guest1 mac 02:c1:ab:0a:14:0a" in rollback
    # With another subnet under the same shared network, only this subnet goes.
    plan = _plan(before, after, native(resolvers=["10.10.60.10"], extra_subnets={"10.10.21.0/24": {"subnet-id": "21"}}))
    assert _lines(plan, "commands") == ["delete service dhcp-server shared-network-name GUEST1 subnet 10.10.20.0/24"]


def test_missing_or_contradicting_evidence_refuses() -> None:
    before = HEADER + service() + pool(gateway="10_10_20_2")
    after = HEADER + service() + pool()
    plan = _plan(before, after, None)
    assert plan.mutations == [] and any("no fresh configured evidence" in u.why for u in plan.unrepresentable), plan.unrepresentable
    plan = _plan(before, after, native(gateway="10.10.20.9", resolvers=["10.10.60.10"]))
    assert plan.mutations == [] and any("device differs from the source graph on gateway" in u.why
                                        for u in plan.unrepresentable), plan.unrepresentable


def test_an_unchanged_pool_beside_a_changed_one_emits_nothing_for_itself() -> None:
    before = HEADER + service() + pool(gateway="10_10_20_2")
    after = HEADER + service() + pool()
    plan = _plan(before, after, native(gateway="10.10.20.2", resolvers=["10.10.60.10"]))
    assert len(plan.mutations) == 1 and plan.commits == []


def test_a_platform_without_a_dhcp_dialect_is_refused_by_name() -> None:
    header = HEADER.replace("firewall", "leaf1").replace("VyOS", "SRLinux")
    before = header + service().replace("firewall", "leaf1") + pool(gateway="10_10_20_2").replace("firewall", "leaf1")
    after = header + service().replace("firewall", "leaf1") + pool().replace("firewall", "leaf1")
    plan = _plan(before, after, None, evidence=DHCPNativeEvidence())
    assert plan.mutations == [] and any("no DHCP dialect" in u.why for u in plan.unrepresentable), plan.unrepresentable


def test_two_changed_fields_on_one_pool_are_dispatched_once() -> None:
    """A device with two pool mutations gets one commit, not a commit and its twin."""
    before = (HEADER + service(resolvers=("10_10_60_2",))
              + pool(gateway="10_10_20_2", resolvers=("10.10.60.2",)) + dns_service("10.10.60.2"))
    after = HEADER + service() + pool()
    plan = _plan(before, after, native(gateway="10.10.20.2", resolvers=["10.10.60.2"]))
    assert plan.unrepresentable == [], plan.unrepresentable
    assert plan.mutations == [] and len(plan.commits) == 1
    commands = _lines(plan, "commands")
    assert commands == [
        f"set {SUBNET} option default-router 10.10.20.1",
        f"delete {SUBNET} option name-server",
        f"set {SUBNET} option name-server 10.10.60.10",
    ], commands
    rollback = _lines(plan, "rollback_commands")
    assert sorted(rollback) == sorted({
        f"set {SUBNET} option default-router 10.10.20.2",
        f"delete {SUBNET} option name-server",
        f"set {SUBNET} option name-server 10.10.60.2",
    }), rollback


def test_two_removed_pools_on_one_device_are_dispatched_once() -> None:
    before = HEADER + service() + pool()
    after = HEADER + service(pools=())
    data = native(resolvers=["10.10.60.10"])
    # A second pool on the same firewall, removed by the same delta.
    before += """
:Subnet_10_10_30_0_24 a :Subnet, owl:NamedIndividual ;
    rdfs:label "10.10.30.0/24"@en ; :factKind "configuration" .
:MACAddress_02_c1_ab_0a_1e_0a a :MACAddress, owl:NamedIndividual ;
    rdfs:label "02:c1:ab:0a:1e:0a"@en ; :factKind "configuration" ; :hasMacValue "02:c1:ab:0a:1e:0a" .
:DHCPPool_firewall_USER1 a :DHCPPool, owl:NamedIndividual ;
    rdfs:label "USER1"@en ; :factKind "configuration" ;
    :managesSubnet :Subnet_10_10_30_0_24 ;
    :assignsDefaultGateway "10.10.30.1" ;
    :dhcp_subnet_id "30"^^xsd:integer .
:DHCPStaticMapping_firewall_USER1_user1 a :DHCPStaticMapping, owl:NamedIndividual ;
    rdfs:label "user1"@en ; :factKind "configuration" ;
    :mappingInPool :DHCPPool_firewall_USER1 ;
    :reservesAddress "10.10.30.10" ;
    :reservesForMac :MACAddress_02_c1_ab_0a_1e_0a .
"""
    before = before.replace(':managesPool :DHCPPool_firewall_GUEST1',
                            ':managesPool :DHCPPool_firewall_GUEST1\n    ; :managesPool :DHCPPool_firewall_USER1')
    data["firewall"]["running"]["service"]["dhcp-server"]["shared-network-name"]["USER1"] = {
        "subnet": {"10.10.30.0/24": {
            "subnet-id": "30", "option": {"default-router": "10.10.30.1"},
            "static-mapping": {"user1": {"mac": "02:c1:ab:0a:1e:0a", "ip-address": "10.10.30.10"}}}}}
    plan = _plan(before, after, data)
    assert plan.unrepresentable == [], plan.unrepresentable
    commands = _lines(plan, "commands")
    assert commands == [
        "delete service dhcp-server shared-network-name GUEST1",
        "delete service dhcp-server shared-network-name USER1",
    ], commands


def test_creating_a_subnet_under_an_existing_network_rolls_back_the_subnet_alone() -> None:
    before = HEADER + service(pools=())
    after = HEADER + service() + pool()
    sibling = {"subnet-id": "21", "option": {"default-router": "10.10.21.1"},
               "static-mapping": {"other1": {"mac": "02:c1:ab:0a:15:0a",
                                             "ip-address": "10.10.21.10"}}}
    device = {"firewall": {"kind": "vyos", "running": {"service": {"dhcp-server": {
        "shared-network-name": {"GUEST1": {"subnet": {"10.10.21.0/24": sibling}}}}}}}}
    plan = _plan(before, after, device)
    assert plan.unrepresentable == [], plan.unrepresentable
    assert _lines(plan, "rollback_commands") == [f"delete {SUBNET}"]


def test_removing_the_last_subnet_restores_the_networks_own_leaves() -> None:
    before = HEADER + service() + pool()
    after = HEADER + service(pools=())
    plan = _plan(before, after, native(
        resolvers=["10.10.60.10"],
        network_leaves={"authoritative": {}, "description": "guest-network"}))
    assert plan.unrepresentable == [], plan.unrepresentable
    assert _lines(plan, "commands") == ["delete service dhcp-server shared-network-name GUEST1"]
    rollback = _lines(plan, "rollback_commands")
    assert "set service dhcp-server shared-network-name GUEST1 authoritative" in rollback, rollback
    assert ("set service dhcp-server shared-network-name GUEST1 description guest-network"
            in rollback), rollback
    assert f"set {SUBNET} subnet-id 20" in rollback, rollback


def test_a_range_backed_pool_label_is_refused_by_name() -> None:
    before = (HEADER + service() + pool(gateway="10_10_20_2")).replace('"GUEST1"@en', '"GUEST1/POOL0"@en')
    after = (HEADER + service() + pool()).replace('"GUEST1"@en', '"GUEST1/POOL0"@en')
    plan = _plan(before, after, native(gateway="10.10.20.2", resolvers=["10.10.60.10"]))
    assert plan.mutations == [] and plan.commits == []
    assert any("is not a VyOS shared-network-name" in u.why
               for u in plan.unrepresentable), plan.unrepresentable
    assert not any("vacant" in u.why for u in plan.unrepresentable), plan.unrepresentable


def test_a_removal_restores_the_devices_own_option_order() -> None:
    resolvers = ("10_10_60_9", "10_10_60_10")
    before = (HEADER + service(resolvers=resolvers) + pool(resolvers=("10.10.60.9", "10.10.60.10"))
              + dns_service("10.10.60.9"))
    after = HEADER + service(pools=(), resolvers=resolvers) + dns_service("10.10.60.9")
    plan = _plan(before, after, native(resolvers=["10.10.60.9", "10.10.60.10"],
                                       search=["sme01.internal", "sme01.example"]))
    assert plan.unrepresentable == [], plan.unrepresentable
    rollback = _lines(plan, "rollback_commands")
    assert (rollback.index(f"set {SUBNET} option name-server 10.10.60.9")
            < rollback.index(f"set {SUBNET} option name-server 10.10.60.10")), rollback
    assert (rollback.index(f"set {SUBNET} option domain-search sme01.internal")
            < rollback.index(f"set {SUBNET} option domain-search sme01.example")), rollback


def test_a_modified_option_rolls_back_in_the_devices_own_order() -> None:
    resolvers = ("10_10_60_9", "10_10_60_10")
    before = (HEADER + service(resolvers=resolvers) + pool(resolvers=("10.10.60.9", "10.10.60.10"))
              + dns_service("10.10.60.9"))
    after = HEADER + service() + pool()
    plan = _plan(before, after, native(resolvers=["10.10.60.9", "10.10.60.10"]))
    assert plan.unrepresentable == [], plan.unrepresentable
    assert _lines(plan, "rollback_commands") == [
        f"delete {SUBNET} option name-server",
        f"set {SUBNET} option name-server 10.10.60.9",
        f"set {SUBNET} option name-server 10.10.60.10",
    ], _lines(plan, "rollback_commands")


def test_a_graph_literal_that_is_not_a_cli_token_is_refused_by_name() -> None:
    before = HEADER + service() + pool()
    after = HEADER + service() + pool(domain="sme01.internal ; delete firewall zone INTERNAL")
    plan = _plan(before, after, native(resolvers=["10.10.60.10"]))
    assert plan.mutations == [] and plan.commits == []
    assert any("not a VyOS configuration token" in u.why
               for u in plan.unrepresentable), plan.unrepresentable


def test_a_malformed_reservation_is_refused_by_name_not_raised_from_the_evidence() -> None:
    ghost = """
:DHCPStaticMapping_firewall_GUEST1_ghost a :DHCPStaticMapping, owl:NamedIndividual ;
    rdfs:label "ghost"@en ; :factKind "configuration" ;
    :mappingInPool :DHCPPool_firewall_GUEST1 .
"""
    before = HEADER + service() + pool()
    plan = _plan(before, before + ghost, native(resolvers=["10.10.60.10"]))
    assert plan.mutations == [] and plan.commits == []
    assert any("without a host, a MAC or an address" in u.why
               for u in plan.unrepresentable), plan.unrepresentable


def test_a_reservation_named_outside_host_name_rules_is_refused_by_the_graph() -> None:
    """E16 kg_layer dhcp_provisioning.m1: a reservation created as `GUEST1_Guest1` went
    out as five commands, and VyOS refused them ("Invalid static mapping hostname"). The
    graph says why before anything is sent; a host name with a hyphen or a dot passes."""
    before = HEADER + service(pools=())
    vacant = {"firewall": {"kind": "vyos", "running": {"service": {"dhcp-server": {"shared-network-name": {}}}}}}
    for refused in ("GUEST1_Guest1", "-guest1", "guest 1"):
        after = HEADER + service() + pool().replace('rdfs:label "guest1"@en', f'rdfs:label "{refused}"@en')
        plan = _plan(before, after, vacant)
        assert plan.mutations == [] and plan.commits == []
        assert any(f"is named {refused!r}, which is not a host name" in u.why
                   for u in plan.unrepresentable), plan.unrepresentable
    for accepted in ("guest-1", "guest1.sme01.internal"):
        after = HEADER + service() + pool().replace('rdfs:label "guest1"@en', f'rdfs:label "{accepted}"@en')
        plan = _plan(before, after, vacant)
        assert plan.unrepresentable == [], plan.unrepresentable
        assert f"set {SUBNET} static-mapping {accepted} mac 02:c1:ab:0a:14:0a" in _lines(plan, "commands")


_DHCP2_VACANT = {"firewall": {"kind": "vyos", "running": {"service": {"dhcp-server": {
    "shared-network-name": {}}}}}}


_DHCP2_USER1_POOL = """
:Subnet_10_10_30_0_24 a :Subnet, owl:NamedIndividual ;
    rdfs:label "10.10.30.0/24"@en ; :factKind "configuration" .
:DHCPPool_firewall_USER1 a :DHCPPool, owl:NamedIndividual ;
    rdfs:label "USER1"@en ; :factKind "configuration" ;
    :managesSubnet :Subnet_10_10_30_0_24 ;
    :assignsDefaultGateway "10.10.30.1" ;
    :dhcp_dns_server "10.10.60.10" .
"""


def _dhcp_2_reservation(host: str, mac: str, address: str) -> str:
    """One :DHCPStaticMapping in GUEST1 with its address and MAC individuals."""
    ip_san, mac_san = address.replace(".", "_"), mac.replace(":", "_")
    return f"""
:MACAddress_{mac_san} a :MACAddress, owl:NamedIndividual ;
    rdfs:label "{mac}"@en ; :factKind "configuration" ; :hasMacValue "{mac}" .
:DHCPStaticMapping_firewall_GUEST1_{host} a :DHCPStaticMapping, owl:NamedIndividual ;
    rdfs:label "{host}"@en ; :factKind "configuration" ;
    :mappingInPool :DHCPPool_firewall_GUEST1 ;
    :reservesAddress "{address}" ;
    :reservesForMac :MACAddress_{mac_san} .
"""


def _dhcp_2_native_two_reservations() -> dict:
    """The GUEST1 subnet as the device holds it with guest1 and guest2 configured."""
    data = native(resolvers=["10.10.60.10"], reservation=False)
    subnet = data["firewall"]["running"]["service"]["dhcp-server"][
        "shared-network-name"]["GUEST1"]["subnet"]["10.10.20.0/24"]
    subnet["static-mapping"] = {
        "guest1": {"mac": "02:c1:ab:0a:14:0a", "ip-address": "10.10.20.10"},
        "guest2": {"mac": "02:c1:ab:0a:14:0b", "ip-address": "10.10.20.11"},
    }
    return data


def _dhcp_3_ctx(ttl: str) -> GraphContext:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "g.ttl"
        path.write_text(ttl, encoding="utf-8")
        return GraphContext(load(path), kinds=KINDS)


_DHCP_3_SEAT = PoolSeat("firewall", "GUEST1", "10.10.20.0/24")


_DHCP_3_VACANT = {"firewall": {"kind": "vyos", "running": {
    "service": {"dhcp-server": {"shared-network-name": {}}}}}}


def test_dhcp_1_creating_a_pool_the_device_already_holds_is_refused() -> None:
    """An addition needs a proven vacancy: a seat the device already holds outside
    the source graph refuses instead of being recreated (commit ba6a564)."""
    before = HEADER + service(pools=())
    after = HEADER + service() + pool()
    plan = _plan(before, after, native(resolvers=["10.10.60.10"]))
    assert plan.mutations == [], _lines(plan, "commands")
    assert any("is already configured on firewall outside the source graph" in u.why
               for u in plan.unrepresentable), plan.unrepresentable
    assert _lines(plan, "commands") == [] and _lines(plan, "rollback_commands") == []


def test_dhcp_1_removal_rollback_restores_the_device_only_leaves() -> None:
    """A removal restores the device's own complete leaves, not what the graph
    states: leaves the graph never models still come back (commit ba6a564)."""
    data = native(resolvers=["10.10.60.10"])
    subnet = data["firewall"]["running"]["service"]["dhcp-server"][
        "shared-network-name"]["GUEST1"]["subnet"]["10.10.20.0/24"]
    subnet["range"] = {"0": {"start": "10.10.20.100", "stop": "10.10.20.200"}}
    subnet["option"]["ntp-server"] = "10.10.60.5"
    plan = _plan(HEADER + service() + pool(), HEADER + service(pools=()), data)
    assert plan.unrepresentable == [], plan.unrepresentable
    assert _lines(plan, "commands") == ["delete service dhcp-server shared-network-name GUEST1"]
    rollback = _lines(plan, "rollback_commands")
    # The graph models none of these three; only the device's own leaves carry them.
    assert f"set {SUBNET} range 0 start 10.10.20.100" in rollback, rollback
    assert f"set {SUBNET} range 0 stop 10.10.20.200" in rollback, rollback
    assert f"set {SUBNET} option ntp-server 10.10.60.5" in rollback, rollback


def test_dhcp_2_a_modification_on_a_seat_the_evidence_proves_vacant_refuses() -> None:
    """Commit ba6a564: a modification refuses when the evidence proves the seat
    vacant but the source graph states it -- it does not compile against nothing."""
    before = HEADER + service() + pool(gateway="10_10_20_2")
    after = HEADER + service() + pool()
    plan = _plan(before, after, _DHCP2_VACANT)
    assert plan.mutations == [] and plan.commits == []
    assert any("is vacant, but the source graph states it" in u.why
               for u in plan.unrepresentable), plan.unrepresentable
    assert ":DHCPPool_firewall_GUEST1" in {u.iri for u in plan.unrepresentable}
    assert _lines(plan, "commands") == []


def test_dhcp_2_a_removal_of_a_seat_the_evidence_proves_vacant_refuses() -> None:
    """Commit ba6a564: a removal of a seat the evidence proves vacant refuses --
    nothing to remove and nothing to restore, so there is no rollback to write."""
    before = HEADER + service() + pool()
    after = HEADER + service(pools=())
    plan = _plan(before, after, _DHCP2_VACANT)
    assert plan.mutations == [] and plan.commits == []
    assert any("is vacant; nothing to remove and nothing to restore" in u.why
               for u in plan.unrepresentable), plan.unrepresentable
    assert _lines(plan, "commands") == []


def test_dhcp_2_one_refused_pool_withholds_the_whole_dhcp_transaction() -> None:
    """Commit ba6a564: one failed seat withholds the whole DHCP transaction; a
    half-repaired service is not a state either graph describes.  Here USER1 is
    added without a subnet-id and so refuses, and GUEST1's repairable gateway
    change must not be emitted beside it."""
    before = HEADER + service() + pool(gateway="10_10_20_2")
    after = HEADER + service(pools=("GUEST1", "USER1")) + pool() + _DHCP2_USER1_POOL
    plan = _plan(before, after, native(gateway="10.10.20.2", resolvers=["10.10.60.10"]))
    assert any("USER1" in u.why and "subnet-id" in u.why
               for u in plan.unrepresentable), plan.unrepresentable
    assert plan.mutations == [] and plan.commits == []
    commands = _lines(plan, "commands")
    assert commands == [], commands
    assert not any("default-router" in line for line in commands)


def test_dhcp_2_two_pool_fields_on_one_device_are_wrapped_in_one_commit() -> None:
    """Commit ba6a564: several pool mutations on one device are wrapped in one
    NativeCommit so the fields land atomically, not as loose mutations.

    Commit eaba4a1 moved them wholly into that commit rather than listing them in
    both places: a mutation a commit already carries and `plan.mutations` repeats is
    dispatched twice on the same seat.  Same wrapping, pinned on the commit that now
    owns the two fields, with nothing left loose beside it.
    """
    before = HEADER + service() + pool(gateway="10_10_20_2", lease="7200")
    after = HEADER + service() + pool()
    plan = _plan(before, after, native(gateway="10.10.20.2", lease="7200",
                                       resolvers=["10.10.60.10"]))
    assert plan.unrepresentable == [], plan.unrepresentable
    assert len(plan.commits) == 1, plan.commits
    (commit,) = plan.commits
    assert len(commit.mutations) == 2, commit.mutations
    assert [m.seat.key[-1] for m in commit.mutations] == ["gateway", "lease"]
    assert {m.seat.kind for m in commit.mutations} == {"dhcp-pool-option"}, commit.mutations
    assert commit.target == "firewall" and commit.order == SERVICES
    assert commit.reason == "atomically reconcile the DHCP pools on firewall"
    assert plan.mutations == [], plan.mutations
    # Wrapped once, not wrapped and repeated: each field is dispatched exactly once.
    assert _lines(plan, "commands") == [
        f"set {SUBNET} option default-router 10.10.20.1",
        f"set {SUBNET} lease 3600",
    ], _lines(plan, "commands")


def test_dhcp_2_deleting_a_pool_leaf_addresses_the_shared_network_name_node() -> None:
    """Commit ba6a564: the backend renders one valid native command per DHCP leaf
    delete.  VyOS spells the node `shared-network-name <P> subnet <S>`, so both a
    reservation delete and a lease delete are byte-matched here."""
    kept = HEADER + service() + pool()
    plan = _plan(kept, HEADER + service() + pool(reservation=False),
                 native(resolvers=["10.10.60.10"]))
    assert plan.unrepresentable == [], plan.unrepresentable
    assert _lines(plan, "commands") == [
        "delete service dhcp-server shared-network-name GUEST1 subnet "
        "10.10.20.0/24 static-mapping guest1"]
    plan = _plan(kept, HEADER + service() + pool(lease=None),
                 native(resolvers=["10.10.60.10"]))
    assert plan.unrepresentable == [], plan.unrepresentable
    assert _lines(plan, "commands") == [
        "delete service dhcp-server shared-network-name GUEST1 subnet 10.10.20.0/24 lease"]


def test_dhcp_2_a_reservation_absent_from_the_target_graph_is_deleted() -> None:
    """Commit ba6a564: a :DHCPStaticMapping absent from the target graph is deleted
    from the subnet node, with its mac and ip-address leaves as the rollback."""
    before = HEADER + service() + pool()
    after = HEADER + service() + pool(reservation=False)
    plan = _plan(before, after, native(resolvers=["10.10.60.10"]))
    assert plan.unrepresentable == [], plan.unrepresentable
    assert len(plan.mutations) == 1, plan.mutations
    assert _lines(plan, "commands") == [f"delete {SUBNET} static-mapping guest1"]
    assert _lines(plan, "rollback_commands") == [
        f"set {SUBNET} static-mapping guest1 mac 02:c1:ab:0a:14:0a",
        f"set {SUBNET} static-mapping guest1 ip-address 10.10.20.10",
    ]


def test_dhcp_2_a_changed_reservation_writes_its_new_mac_not_its_address() -> None:
    """Commit ba6a564: a reservation's MAC and address compile to
    `static-mapping <host> mac|ip-address` leaves on the modification path too."""
    base = HEADER + service() + pool(reservation=False) \
        + _dhcp_2_reservation("guest1", "02:c1:ab:0a:14:0a", "10.10.20.10")
    before = base + _dhcp_2_reservation("guest2", "02:c1:ab:0a:14:0b", "10.10.20.11")
    after = base + _dhcp_2_reservation("guest2", "02:c1:ab:0a:14:0c", "10.10.20.11")
    plan = _plan(before, after, _dhcp_2_native_two_reservations())
    assert plan.unrepresentable == [], plan.unrepresentable
    assert _lines(plan, "commands") == [
        f"set {SUBNET} static-mapping guest2 mac 02:c1:ab:0a:14:0c",
        f"set {SUBNET} static-mapping guest2 ip-address 10.10.20.11",
    ]
    assert _lines(plan, "rollback_commands") == [
        f"set {SUBNET} static-mapping guest2 mac 02:c1:ab:0a:14:0b",
        f"set {SUBNET} static-mapping guest2 ip-address 10.10.20.11",
    ]


def test_dhcp_2_an_unchanged_reservation_is_not_restated() -> None:
    """Commit ba6a564: only what differs from the target graph is written on the
    subnet node, so guest1 is untouched while guest2 changes."""
    base = HEADER + service() + pool(reservation=False) \
        + _dhcp_2_reservation("guest1", "02:c1:ab:0a:14:0a", "10.10.20.10")
    before = base + _dhcp_2_reservation("guest2", "02:c1:ab:0a:14:0b", "10.10.20.11")
    after = base + _dhcp_2_reservation("guest2", "02:c1:ab:0a:14:0c", "10.10.20.11")
    plan = _plan(before, after, _dhcp_2_native_two_reservations())
    assert plan.unrepresentable == [], plan.unrepresentable
    assert len(_lines(plan, "commands")) == 2
    assert not any("guest1" in line for line in _lines(plan, "commands"))
    assert not any("guest1" in line for line in _lines(plan, "rollback_commands"))


def test_dhcp_1_a_pool_whose_iri_omits_the_device_reaches_it_through_the_service() -> None:
    """A DHCP pool reaches its device through the service that manages it and the VM
    that runs the service, not from its IRI spelling the device (commit ba6a564)."""
    def anonymous(text: str) -> str:
        return (text.replace(":DHCPPool_firewall_", ":DHCPPool_")
                    .replace(":DHCPStaticMapping_firewall_", ":DHCPStaticMapping_"))

    before = anonymous(HEADER + service() + pool(gateway="10_10_20_2"))
    after = anonymous(HEADER + service() + pool())
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "a.ttl"
        path.write_text(after, encoding="utf-8")
        ctx = GraphContext(load(path), kinds=KINDS)
    # The graph asserts the device; the name pattern cannot answer for this IRI.
    assert ctx.device_of(":DHCPPool_GUEST1") == "firewall"
    assert ":DHCPPool_GUEST1" not in ctx.inferred_devices
    plan = _plan(before, after, native(gateway="10.10.20.2", resolvers=["10.10.60.10"]))
    assert plan.unrepresentable == [], plan.unrepresentable
    assert _lines(plan, "commands") == [f"set {SUBNET} option default-router 10.10.20.1"]


def test_dhcp_1_dropping_the_subnet_id_on_an_existing_pool_is_refused_by_name() -> None:
    """VyOS refuses a subnet without a subnet-id, so a graph that drops
    :dhcp_subnet_id on an existing pool refuses by name (commit ba6a564)."""
    before = HEADER + service() + pool()
    after = HEADER + service() + pool(subnet_id=None)
    plan = _plan(before, after, native(resolvers=["10.10.60.10"]))
    assert plan.mutations == [], _lines(plan, "commands")
    assert any("drops its subnet-id" in u.why for u in plan.unrepresentable), plan.unrepresentable
    assert _lines(plan, "commands") == [] and _lines(plan, "rollback_commands") == []


def test_dhcp_1_a_changed_lease_compiles_to_one_set_with_its_rollback() -> None:
    """The pool's lease is a reconciled field: changing it on an existing pool
    compiles to that subnet node's lease, with its rollback (commit ba6a564)."""
    before = HEADER + service() + pool()
    after = HEADER + service() + pool(lease="7200")
    plan = _plan(before, after, native(resolvers=["10.10.60.10"]))
    assert plan.unrepresentable == [], plan.unrepresentable
    assert _lines(plan, "commands") == [f"set {SUBNET} lease 7200"]
    assert _lines(plan, "rollback_commands") == [f"set {SUBNET} lease 3600"]
    (mutation,) = plan.mutations
    assert mutation.seat.key == ("GUEST1", "10.10.20.0/24", "lease")


def test_dhcp_3_a_reservations_mac_and_address_individuals_are_claimed_by_the_seat() -> None:
    """Commit ba6a564: a reservation's address and MAC individuals are claimed as
    consequences of the pool seat, so the generic audit does not refuse them and the
    mutation's provenance names them (dhcp_reconcile.py:173)."""
    before = HEADER + service(pools=())
    after = HEADER + service() + pool()
    plan = _plan(before, after, _DHCP_3_VACANT)
    assert plan.unrepresentable == [], plan.unrepresentable
    (mutation,) = plan.mutations
    assert mutation.provenance >= {
        ":DHCPPool_firewall_GUEST1",
        ":DHCPStaticMapping_firewall_GUEST1_guest1",
        ":MACAddress_02_c1_ab_0a_14_0a",
    }, sorted(mutation.provenance)
    # Claimed here means no other arm of the compiler reports them.
    leftover = set(plan.structural) | set(plan.ignored) | {u.iri for u in plan.unrepresentable}
    assert leftover & {":MACAddress_02_c1_ab_0a_14_0a"} == set(), (
        sorted(leftover))


def test_dhcp_3_a_changed_domain_writes_the_domain_name_option() -> None:
    """Commit ba6a564: the pool's domain compiles to `option domain-name` on the
    subnet node, forward and rollback (dhcp_reconcile.py:429)."""
    before = HEADER + service() + pool(domain="sme01.internal")
    after = HEADER + service() + pool(domain="corp.internal")
    plan = _plan(before, after, native(resolvers=["10.10.60.10"], domain="sme01.internal"))
    assert plan.unrepresentable == [], plan.unrepresentable
    assert _lines(plan, "commands") == [f"set {SUBNET} option domain-name corp.internal"]
    assert _lines(plan, "rollback_commands") == [f"set {SUBNET} option domain-name sme01.internal"]


def test_dhcp_3_a_shrunken_domain_search_is_replaced_not_extended() -> None:
    """Commit ba6a564 / _option_transition docstring: domain-search is a multi-value
    node replaced by deleting the node first, so a dropped entry really goes away
    (dhcp_reconcile.py:435).

    Commit eaba4a1 kept the replacement and changed only which order the restored
    entries are written in: option 119 is an ordered search list, so the rollback
    replays the device's own order, not the graph's lexicographic one.  The device
    lists internal before example, which sorting would invert, so the exact rollback
    below still fails if either the leading delete or the replay of `seen` goes.
    """
    before = HEADER + service() + pool(search=("sme01.internal", "sme01.example"))
    after = HEADER + service() + pool(search=("sme01.internal",))
    plan = _plan(before, after,
                 native(resolvers=["10.10.60.10"], search=["sme01.internal", "sme01.example"]))
    assert plan.unrepresentable == [], plan.unrepresentable
    assert _lines(plan, "commands") == [
        f"delete {SUBNET} option domain-search",
        f"set {SUBNET} option domain-search sme01.internal",
    ]
    assert _lines(plan, "rollback_commands") == [
        f"delete {SUBNET} option domain-search",
        f"set {SUBNET} option domain-search sme01.internal",
        f"set {SUBNET} option domain-search sme01.example",
    ], _lines(plan, "rollback_commands")


def test_dhcp_3_evidence_skips_a_seat_whose_device_is_not_vyos() -> None:
    """Commit ba6a564: dhcp_native_evidence reads VyOS seats only, so an SR Linux
    device yields no DHCP evidence even when its record parses (dhcp_reconcile.py:308)."""
    header = HEADER.replace("firewall", "leaf1").replace("VyOS", "SRLinux")
    graph = header + service().replace("firewall", "leaf1") + pool().replace("firewall", "leaf1")
    ctx = _dhcp_3_ctx(graph)
    data = {"leaf1": native(resolvers=["10.10.60.10"])["firewall"]}
    assert dhcp_native_evidence(data, ctx, ctx).pools == {}


def test_dhcp_3_evidence_yields_nothing_for_a_failed_read() -> None:
    """Commit ba6a564: a record marked ok=False is not evidence; the seat stays
    unknown and the reconciler refuses rather than trusting it (dhcp_reconcile.py:311)."""
    ctx = _dhcp_3_ctx(HEADER + service() + pool())
    record = native(resolvers=["10.10.60.10"])["firewall"]
    assert dhcp_native_evidence({"firewall": {**record, "ok": False}}, ctx, ctx).pools == {}
    # The same record read successfully is evidence, so only `ok` decides here.
    assert list(dhcp_native_evidence({"firewall": {**record, "ok": True}}, ctx, ctx).pools) == [
        _DHCP_3_SEAT]


def test_dhcp_3_evidence_yields_nothing_for_a_record_of_another_platform_kind() -> None:
    """Commit ba6a564: a record whose own kind is not VyOS is not read as a VyOS
    subnet node, whatever the inventory says (dhcp_reconcile.py:312)."""
    ctx = _dhcp_3_ctx(HEADER + service() + pool())
    record = native(resolvers=["10.10.60.10"])["firewall"]
    foreign = {"firewall": {**record, "kind": "nokia_srlinux"}}
    assert dhcp_native_evidence(foreign, ctx, ctx).pools == {}


def test_dhcp_3_a_reservation_without_a_mac_is_refused_by_name() -> None:
    """Commit ba6a564: a reservation missing its host, MAC or address refuses by name
    instead of compiling a half-written static-mapping (dhcp_reconcile.py:166)."""
    evidence = DHCPNativeEvidence(pools={_DHCP_3_SEAT: None})
    broken = pool().replace(
        ':reservesAddress "10.10.20.10" ;\n    :reservesForMac :MACAddress_02_c1_ab_0a_14_0a .',
        ':reservesAddress "10.10.20.10" .')
    assert ":reservesForMac" not in broken
    plan = _plan(HEADER + service(pools=()), HEADER + service() + broken, None, evidence=evidence)
    assert plan.mutations == []
    assert any("is a reservation without a host, a MAC or an address" in u.why
               for u in plan.unrepresentable), plan.unrepresentable


def test_dhcp_3_two_domain_names_on_one_pool_are_refused_by_name() -> None:
    """Commit ba6a564: a pool stating two values for a scalar predicate refuses by
    name rather than silently picking one (dhcp_reconcile.py:131)."""
    evidence = DHCPNativeEvidence(pools={_DHCP_3_SEAT: None})
    two = pool() + '\n:DHCPPool_firewall_GUEST1 :dhcp_domain_name "other.internal" .\n'
    plan = _plan(HEADER + service(pools=()), HEADER + service() + two, None, evidence=evidence)
    assert plan.mutations == []
    assert any("states 2 :dhcp_domain_name values" in u.why for u in plan.unrepresentable), \
        plan.unrepresentable
    assert not any("domain-name" in line for line in _lines(plan, "commands"))


def test_dhcp_3_two_gateways_on_one_pool_are_refused_by_name() -> None:
    """Commit ba6a564: a pool stating two :assignsDefaultGateway values refuses by
    name rather than resolving on set iteration order (dhcp_reconcile.py:138)."""
    evidence = DHCPNativeEvidence(pools={_DHCP_3_SEAT: None})
    two = pool() + '\n:DHCPPool_firewall_GUEST1 :assignsDefaultGateway "10.10.20.2" .\n'
    plan = _plan(HEADER + service(pools=()), HEADER + service() + two, None, evidence=evidence)
    assert plan.mutations == []
    assert any("states 2 :assignsDefaultGateway values" in u.why for u in plan.unrepresentable), \
        plan.unrepresentable


def test_dhcp_3_a_reservation_reaches_its_device_through_its_pool() -> None:
    """Commit ba6a564 (context.py:71): a reservation reaches its device one hop
    further in than its pool, so an agent-named mapping whose IRI spells no device
    still resolves to the device that runs the service."""
    unbranded = HEADER + service() + pool().replace(
        ":DHCPStaticMapping_firewall_GUEST1_guest1", ":DHCPStaticMapping_GUEST1_guest1")
    ctx = _dhcp_3_ctx(unbranded)
    assert ctx.device_of(":DHCPPool_firewall_GUEST1") == "firewall"
    assert ctx.device_of(":DHCPStaticMapping_GUEST1_guest1") == "firewall"


def test_dhcp_1_lease_is_a_subnet_leaf_not_an_option_child() -> None:
    """`lease` hangs off the subnet node itself; `... subnet <S> option lease` is not
    a VyOS path, so no rendered lease line carries `option` (commit ba6a564)."""
    before = HEADER + service() + pool()
    after = HEADER + service() + pool(lease="7200")
    plan = _plan(before, after, native(resolvers=["10.10.60.10"]))
    assert plan.unrepresentable == [], plan.unrepresentable
    rendered = _lines(plan, "commands") + _lines(plan, "rollback_commands")
    assert rendered and all("lease" in line for line in rendered), rendered
    assert not any(" option lease" in line for line in rendered), rendered
    assert rendered == [f"set {SUBNET} lease 7200", f"set {SUBNET} lease 3600"]


def test_dhcp_1_a_dhcp_service_appearing_as_a_whole_is_refused_by_name() -> None:
    """The derived :DHCPService is claimed only as a consequence of pool changes; the
    service individual itself appearing or disappearing refuses (commit ba6a564)."""
    vacant = {"firewall": {"kind": "vyos", "running": {"service": {"dhcp-server": {
        "shared-network-name": {}}}}}}
    plan = _plan(HEADER, HEADER + service() + pool(), vacant)
    assert plan.mutations == [], _lines(plan, "commands")
    assert any("appears or disappears as a whole" in u.why for u in plan.unrepresentable), \
        plan.unrepresentable
    assert _lines(plan, "commands") == []


def test_dhcp_1_removing_a_pool_the_device_disagrees_with_is_refused() -> None:
    """A removal refuses to remove what the graph did not state: the device holding a
    different gateway than the source graph refuses the delete (commit ba6a564)."""
    before = HEADER + service() + pool()
    after = HEADER + service(pools=())
    plan = _plan(before, after, native(gateway="10.10.20.9", resolvers=["10.10.60.10"]))
    assert plan.mutations == [], _lines(plan, "commands")
    assert any("device differs from the source graph on DHCP pool GUEST1" in u.why
               and "refusing to remove" in u.why for u in plan.unrepresentable), plan.unrepresentable
    assert _lines(plan, "commands") == [] and _lines(plan, "rollback_commands") == []


# --- listen addresses ---------------------------------------------------------------
# `service dhcp-server listen-address <ip>` sits above the shared networks: the
# server's own listening addresses. The delete form and the ownership rule below were
# measured on the lab, not inferred: `delete ... listen-address 10.255.0.2` is
# accepted, and `set ... listen-address 10.9.9.9` -- an address on none of that
# device's interfaces -- discards the whole candidate with "[[service dhcp-server]]
# failed", which would take every pool repair in the same batch with it.

_FIREWALL_OWN_INTERFACE = """
:L1_firewall_eth1 a :L1Interface, owl:NamedIndividual ;
    rdfs:label "eth1"@en ; :factKind "configuration" ; :interfaceOf :OS_VyOS_firewall .
:L3_firewall_eth1 a :L3Interface, owl:NamedIndividual ;
    rdfs:label "eth1"@en ; :factKind "configuration" ; :l3ManagedBy :OS_VyOS_firewall .
"""

_FIREWALL_OWN_ADDRESS = """
:L1_firewall_eth1 a :L1Interface, owl:NamedIndividual ;
    rdfs:label "eth1"@en ; :factKind "configuration" ; :interfaceOf :OS_VyOS_firewall .
:L3_firewall_eth1 a :L3Interface, owl:NamedIndividual ;
    rdfs:label "eth1"@en ; :factKind "configuration" ; :l3ManagedBy :OS_VyOS_firewall ;
    :interfaceAddress "10.255.0.2/31" .
"""


def _listen_service(*addresses: str) -> str:
    lines = [":NS_firewall_DHCPService a :DHCPService, :NetworkService, owl:NamedIndividual ;",
             '    rdfs:label "DHCPService_firewall"@en ; :factKind "configuration"',
             "    ; :managesPool :DHCPPool_firewall_GUEST1",
             "    ; :domainResolutionBy :NS_DNSService_10_10_60_10"]
    for address in addresses:
        lines.append(f'    ; :listensOn "{address}"')
    return "\n".join(lines) + " .\n"


def test_a_listen_address_the_graph_adds_is_written_with_its_delete_rollback():
    before = HEADER + _FIREWALL_OWN_ADDRESS + _listen_service() + pool()
    after = HEADER + _FIREWALL_OWN_ADDRESS + _listen_service("10.255.0.2") + pool()

    plan = _plan(before, after, native())

    assert plan.unrepresentable == [], [(u.iri, u.why) for u in plan.unrepresentable]
    (mutation,) = plan.mutations
    assert mutation.target == "firewall"
    assert mutation.forward == ("set service dhcp-server listen-address 10.255.0.2",)
    assert mutation.rollback == ("delete service dhcp-server listen-address 10.255.0.2",)


def test_a_listen_address_the_graph_drops_is_deleted_with_its_set_rollback():
    # The dropped address is the one native() reports the device holding, and it is
    # declared here as the firewall's own so the read resolves it.
    own = _FIREWALL_OWN_ADDRESS.replace("10.255.0.2", "10.255.0.0").replace(
        "10_255_0_2", "10_255_0_0")
    before = HEADER + own + _listen_service("10.255.0.0") + pool()
    after = HEADER + own + _listen_service() + pool()

    plan = _plan(before, after, native())

    assert plan.unrepresentable == [], [(u.iri, u.why) for u in plan.unrepresentable]
    (mutation,) = plan.mutations
    assert mutation.forward == ("delete service dhcp-server listen-address 10.255.0.0",)
    assert mutation.rollback == ("set service dhcp-server listen-address 10.255.0.0",)


def test_an_address_no_interface_of_that_device_carries_is_refused_by_name():
    """The lab discards the whole dhcp-server subtree for such an address."""
    foreign = """
"""
    before = HEADER + foreign + _listen_service() + pool()
    after = HEADER + foreign + _listen_service("10.9.9.9") + pool()

    plan = _plan(before, after, native())

    assert plan.mutations == []
    why = " ".join(u.why for u in plan.unrepresentable)
    assert "does not place on any interface of firewall" in why, why


def test_an_address_the_device_already_holds_is_not_written_again():
    """Its rollback would delete an address this compiler did not create."""
    own = _FIREWALL_OWN_ADDRESS.replace("10.255.0.2", "10.255.0.0").replace("10_255_0_2", "10_255_0_0")
    before = HEADER + own + _listen_service() + pool()
    after = HEADER + own + _listen_service("10.255.0.0") + pool()

    # native() already reports listen-address 10.255.0.0 on the device.
    plan = _plan(before, after, native())

    assert plan.unrepresentable == [], [(u.iri, u.why) for u in plan.unrepresentable]
    assert plan.mutations == []


def test_listen_addresses_are_refused_when_the_device_was_not_read():
    before = HEADER + _FIREWALL_OWN_ADDRESS + _listen_service() + pool()
    after = HEADER + _FIREWALL_OWN_ADDRESS + _listen_service("10.255.0.2") + pool()

    plan = _plan(before, after, None)

    assert plan.mutations == []
    why = " ".join(u.why for u in plan.unrepresentable)
    assert "are unknown" in why, why


def test_a_service_no_single_device_owns_is_refused_rather_than_raised():
    """device_of raises on an ambiguous owner; resolving it outside the loop's own
    guard let that exception leave reconcile_dhcp. No graph gets that far today --
    an ambiguous service means an ambiguous pool, and the projection refuses first --
    so this pins the refusal path rather than a reproduced crash.
    """
    second_vm = """
:PhysicalChassis_leaf1 a :PhysicalChassis, owl:NamedIndividual ;
    rdfs:label "leaf1"@en ; :factKind "configuration" .
:OS_VyOS_leaf1 a :Device, owl:NamedIndividual ;
    rdfs:label "leaf1_VyOS"@en ; :factKind "configuration" ;
    :hostedOn :PhysicalChassis_leaf1 ;
    :runsNetworkService :NS_firewall_DHCPService .
"""
    before = HEADER + second_vm + _FIREWALL_OWN_ADDRESS + _listen_service() + pool()
    after = HEADER + second_vm + _FIREWALL_OWN_ADDRESS + _listen_service("10.255.0.2") + pool()

    plan = _plan(before, after, native())

    assert plan.mutations == []
    why = " ".join(item.why for item in plan.unrepresentable)
    assert "more than one inventory device" in why, why


def test_a_listen_address_moved_with_its_interface_address_is_reconciled():
    """The interface's address and the service's listen address move together.

    baseV2 states the listen address as a literal on the service, so moving it is a
    `:listensOn` edit; the address it names must move on the interface in the same
    edit for the ownership guard to place it. The seat must compile the move or
    refuse it by name, never stay silent.
    """
    def interface(value: str) -> str:
        return _FIREWALL_OWN_INTERFACE.replace(
            ':l3ManagedBy :OS_VyOS_firewall .',
            f':l3ManagedBy :OS_VyOS_firewall ;\n    :interfaceAddress "{value}/31" .')

    def listens(value: str) -> str:
        return _listen_service().replace(" .\n", f'    ; :listensOn "{value}" .\n')

    plan = _plan(HEADER + interface("10.255.0.0") + listens("10.255.0.0") + pool(),
                 HEADER + interface("10.255.0.2") + listens("10.255.0.2") + pool(),
                 native())

    listen_lines = [line for m in _every_mutation(plan) for line in m.forward
                    if "listen-address" in line]
    named = [u for u in plan.unrepresentable if u.iri == ":NS_firewall_DHCPService"]
    assert listen_lines or named, \
        "the seat compiled nothing and refused nobody for a listen address that moved"
    assert not listen_lines or (
        "set service dhcp-server listen-address 10.255.0.2" in listen_lines
        and "delete service dhcp-server listen-address 10.255.0.0" in listen_lines), listen_lines


def _every_mutation(plan):
    yield from plan.mutations
    for commit in plan.commits:
        yield from commit.mutations


def test_a_listen_release_sorts_ahead_of_addressing_and_the_install_does_not():
    """The seat depends on an interface of the device carrying the address.

    So the release must vacate the listener before the address leaves the interface,
    and the reversed rollback must restore the address before the listener returns.
    At SERVICES both directions issued the order VyOS refuses.
    """
    from ..order import ADDRESSING, DHCP_LISTEN_RELEASE, SERVICES

    assert DHCP_LISTEN_RELEASE < ADDRESSING < SERVICES

    own = _FIREWALL_OWN_ADDRESS.replace("10.255.0.2", "10.255.0.0").replace(
        "10_255_0_2", "10_255_0_0")
    dropped = _plan(HEADER + own + _listen_service("10.255.0.0") + pool(),
                    HEADER + own + _listen_service() + pool(), native())
    (release,) = dropped.mutations
    assert release.order == DHCP_LISTEN_RELEASE

    added = _plan(HEADER + _FIREWALL_OWN_ADDRESS + _listen_service() + pool(),
                  HEADER + _FIREWALL_OWN_ADDRESS + _listen_service("10.255.0.2") + pool(),
                  native())
    (install,) = added.mutations
    assert install.order == SERVICES, "the install still follows ADDRESSING"


# --- a pool the projection cannot seat ----------------------------------------------
#
# E10 2026-10-03, dhcp_provisioning.high.m1: the agent recreated the deleted pool as
# :DHCPPool_GUEST with its subnet, gateway, resolvers, subnet-id and lease, and no DHCP
# service managing it. The projection skips a pool without a device, and the generic
# audit then answered "no emitter registered for this class": the agent concluded the
# compiler cannot create pools and gave up. The refusal now says what the pool lacks.

VACANT = {"firewall": {"kind": "vyos", "running": {"service": {"dhcp-server": {"shared-network-name": {}}}}}}


def _agent_pool(text: str) -> str:
    """Pools as an agent mints them: an IRI that names no device. The generator's
    spells the firewall, which the IRI fallback reads, so only the graph's own
    relations can place an agent's pool."""
    return text.replace(":DHCPPool_firewall_GUEST1", ":DHCPPool_GUEST")


def test_a_created_pool_no_service_manages_is_refused_with_the_service_to_link() -> None:
    before = HEADER + service(pools=())
    plan = _plan(before, before + _agent_pool(pool()), VACANT)

    assert plan.mutations == [] and plan.commits == []
    reasons = {u.iri: u.why for u in plan.unrepresentable}
    pool_why = reasons[":DHCPPool_GUEST"]
    assert "reaches no device" in pool_why
    assert ":NS_firewall_DHCPService (firewall)" in pool_why, "the service to link is named"
    assert "<service> :managesPool :DHCPPool_GUEST" in pool_why
    # The reservation inside it is refused for its pool, not left to the generic audit.
    mapping_why = reasons[":DHCPStaticMapping_firewall_GUEST1_guest1"]
    assert "sits in pool :DHCPPool_GUEST" in mapping_why
    for iri in (":DHCPPool_GUEST", ":DHCPStaticMapping_firewall_GUEST1_guest1"):
        assert "no emitter registered" not in reasons[iri]


def test_linking_the_created_pool_to_its_service_creates_it() -> None:
    plan = _plan(HEADER + service(pools=()), _agent_pool(HEADER + service() + pool()), VACANT)

    assert plan.unrepresentable == [], plan.unrepresentable
    commands = _lines(plan, "commands")
    assert commands[0] == f"set {SUBNET} subnet-id 20"
    assert f"set {SUBNET} static-mapping guest1 ip-address 10.10.20.10" in commands


def test_a_pool_without_a_subnet_is_refused_by_what_it_lacks() -> None:
    no_subnet = pool().replace("    :managesSubnet :Subnet_10_10_20_0_24 ;\n", "")
    plan = _plan(HEADER + service(pools=()), _agent_pool(HEADER + service() + no_subnet), VACANT)

    why = {u.iri: u.why for u in plan.unrepresentable}[":DHCPPool_GUEST"]
    assert "states no :managesSubnet" in why
    assert "reaches no device" not in why, "the service link is there"


def test_a_removed_pool_that_was_never_seated_is_refused_by_name() -> None:
    stray = _agent_pool(pool(reservation=False))
    plan = _plan(HEADER + service(pools=()) + stray, HEADER + service(pools=()), VACANT)

    why = {u.iri: u.why for u in plan.unrepresentable}[":DHCPPool_GUEST"]
    assert "reaches no device" in why
