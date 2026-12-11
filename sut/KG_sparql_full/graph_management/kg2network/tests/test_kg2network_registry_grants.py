"""Registry grants tested against what the projector actually does with the fact.

Each case here is one predicate whose per-(class, predicate) grant did not match
its projector. A seat-input declaration discharges PRESENCE on an added or
removed individual; it says nothing about a VALUE change on a surviving one, and
a METADATA grant promises that no change to the fact can leave the device in a
state neither graph describes. Both promises were being made for facts that
carry a seat. These live apart from the subsystem suites because the subject is
the registry, not any one projector.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sut.KG_sparql_full.graph_management.kg2network import GraphContext, compile_delta, diff, load  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.dhcp_reconcile import dhcp_native_evidence  # noqa: E402

KINDS = {"firewall": "vyos"}

PREFIXES = """\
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
:Subnet_10_10_21_0_24 a :Subnet, owl:NamedIndividual ;
    rdfs:label "10.10.21.0/24"@en ; :factKind "configuration" .
:NS_DNSService_10_10_60_10 a :DNSService, :NetworkService, owl:NamedIndividual ;
    rdfs:label "DNSService_10.10.60.10"@en ; :factKind "configuration" .
"""

SERVICE = ":NS_firewall_DHCPService"


def _service(*pools: str) -> str:
    lines = [f"{SERVICE} a :DHCPService, :NetworkService, owl:NamedIndividual ;",
             '    rdfs:label "DHCPService_firewall"@en ; :factKind "configuration" ;',
             "    :domainResolutionBy :NS_DNSService_10_10_60_10"]
    for pool in pools:
        lines.append(f"    ; :managesPool {pool}")
    return "\n".join(lines) + " .\n"


def _pool(iri: str, subnet: str) -> str:
    return f"""
{iri} a :DHCPPool, owl:NamedIndividual ;
    rdfs:label "GUEST1"@en ; :factKind "configuration" ;
    :managesSubnet :Subnet_{subnet} ;
    :assignsDefaultGateway "10.10.20.1" ;
    :dhcp_dns_server "10.10.60.10" ;
    :dhcp_domain_name "sme01.internal" ;
    :dhcp_subnet_id "20"^^xsd:integer ;
    :dhcp_lease_seconds "3600"^^xsd:integer .

:MACAddress_02_c1_ab_0a_14_0a a :MACAddress, owl:NamedIndividual ;
    rdfs:label "02:c1:ab:0a:14:0a"@en ; :factKind "configuration" ;
    :hasMacValue "02:c1:ab:0a:14:0a" .
:DHCPStaticMapping_firewall_GUEST1_guest1 a :DHCPStaticMapping, owl:NamedIndividual ;
    rdfs:label "guest1"@en ; :factKind "configuration" ;
    :mappingInPool {iri} ;
    :reservesAddress "10.10.20.10" ;
    :reservesForMac :MACAddress_02_c1_ab_0a_14_0a .
"""


def _native(subnet: str) -> dict:
    node = {"subnet-id": "20", "lease": "3600",
            "option": {"default-router": "10.10.20.1",
                       "name-server": "10.10.60.10",
                       "domain-name": "sme01.internal"},
            "static-mapping": {"guest1": {"mac": "02:c1:ab:0a:14:0a",
                                          "ip-address": "10.10.20.10"}}}
    return {"firewall": {"kind": "vyos", "running": {"service": {"dhcp-server": {
        "shared-network-name": {"GUEST1": {"subnet": {subnet: node}}}}}}}}


def _plan(before_ttl: str, after_ttl: str, device_data: dict):
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "b.ttl").write_text(before_ttl, encoding="utf-8")
        (base / "a.ttl").write_text(after_ttl, encoding="utf-8")
        before, after = load(base / "b.ttl"), load(base / "a.ttl")
        ctx_before = GraphContext(before, kinds=KINDS)
        ctx_after = GraphContext(after, kinds=KINDS)
        evidence = dhcp_native_evidence(device_data, ctx_before, ctx_after)
        return compile_delta(diff(before, after), ctx_before, ctx_after,
                             dhcp_evidence=evidence)


def _lines(plan, key: str) -> list[str]:
    return [line for change in plan.to_ani()["changes"] for line in change[key]]


GENERATOR_POOL = ":DHCPPool_firewall_GUEST1"
AGENT_POOL = ":MyPool"


def test_a_pool_repointed_at_another_subnet_is_not_refused_by_name() -> None:
    """:managesSubnet IS half the pool seat; moving it is a seat move, not an owed fact."""
    base = PREFIXES + _service(GENERATOR_POOL)
    before = base + _pool(GENERATOR_POOL, "10_10_20_0_24")
    after = base + _pool(GENERATOR_POOL, "10_10_21_0_24")
    plan = _plan(before, after, _native("10.10.20.0/24"))
    assert plan.unrepresentable == [], plan.unrepresentable
    forward = _lines(plan, "commands")
    assert "delete service dhcp-server shared-network-name GUEST1" in forward
    assert any(line.startswith(
        "set service dhcp-server shared-network-name GUEST1 subnet "
        "10.10.21.0/24") for line in forward)
    rollback = _lines(plan, "rollback_commands")
    assert any(line.startswith(
        "set service dhcp-server shared-network-name GUEST1 subnet "
        "10.10.20.0/24") for line in rollback)


def test_cutting_a_pools_ownership_link_is_refused_by_name() -> None:
    """:managesPool is the hop that names a pool's device, not provenance.

    The pool individual itself does not change, so the diff never reaches it and
    no projector runs. Silence here would drop a pool's device binding while
    reporting success.
    """
    pool = _pool(AGENT_POOL, "10_10_20_0_24")
    before = PREFIXES + _service(AGENT_POOL) + pool
    after = PREFIXES + _service() + pool
    plan = _plan(before, after, _native("10.10.20.0/24"))
    assert plan.to_ani()["changes"] == []
    assert [entry.iri for entry in plan.unrepresentable] == [SERVICE]
    assert ":managesPool" in plan.unrepresentable[0].why


def test_a_pool_added_beside_its_service_link_still_compiles() -> None:
    """The same link moving BECAUSE the pool appeared stays discharged."""
    before = PREFIXES + _service()
    after = PREFIXES + _service(GENERATOR_POOL) + _pool(GENERATOR_POOL, "10_10_20_0_24")
    vacant = {"firewall": {"kind": "vyos", "running": {"service": {
        "dhcp-server": {"shared-network-name": {}}}}}}
    plan = _plan(before, after, vacant)
    assert plan.unrepresentable == [], plan.unrepresentable
    assert any(line.startswith("set service dhcp-server shared-network-name GUEST1")
               for line in _lines(plan, "commands"))
