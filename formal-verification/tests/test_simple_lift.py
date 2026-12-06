"""Lifting a KG written in the simple ontology back to the base ontology (kgfv/simple_lift.py).

``fixtures/simple/campus-*.simple.ttl`` are the three campus KGs of ``reports/``
rewritten into the simple ontology (fixtures/simple/README.md). Lifting one
must give its base KG back: every triple, and no other fact. The one
difference is a label on the reservation-only addresses and MACs, which
containerlab2kg leaves without one. The lifted KG has the base KG's IRIs, so
the theory the rules are decided on is the base KG's, verdicts included.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from rdflib import Graph, Literal, URIRef
from rdflib.namespace import OWL, RDF, RDFS, XSD

from fol_fixtures import requires_ontology
from kgfv.cli import main
from kgfv.simple_lift import BASE_NS, is_simple_kg, lift, load_simple

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = Path(__file__).parent / "fixtures" / "simple"
LABS = ("campus-small", "campus-medium", "campus-large")


def B(local: str) -> URIRef:
    return URIRef(BASE_NS + local)


def base_kg(lab: str) -> Graph:
    kg_dir = ROOT / "reports" / f"{lab}-formal-verification" / "knowledge_graph"
    if not kg_dir.exists():
        pytest.skip(f"{kg_dir} is not present")
    graph = Graph()
    for path in sorted(kg_dir.glob("*.ttl")):
        graph.parse(path, format="turtle")
    return graph


def facts(graph: Graph) -> set:
    """The triples of a KG but its ontology header (owl:Ontology, owl:imports)."""
    header = set(graph.subjects(RDF.type, OWL.Ontology))
    return {triple for triple in graph if triple[0] not in header}


@pytest.mark.parametrize("lab", LABS)
def test_lifting_gives_the_base_kg_back(lab: str):
    base = base_kg(lab)
    lifted = lift(load_simple([FIXTURES / f"{lab}.simple.ttl"]))
    want, got = facts(base), facts(lifted.graph)

    assert want - got == set()
    extra = got - want
    assert extra and all(p == RDFS.label and (s, RDFS.label, None) not in base for s, p, _ in extra)
    assert {str(s)[len(BASE_NS):].split("_", 1)[0] for s, _, _ in extra} == {"L3Address", "MACAddress"}
    assert lifted.warnings == []


def test_lifting_restores_what_the_campus_labs_do_not_hold():
    lifted = lift(load_simple([FIXTURES / "example_valid.simple.ttl"]))
    g = lifted.graph

    def has(subject: str, predicate: str, obj: str | Literal) -> bool:
        return (B(subject), B(predicate), obj if isinstance(obj, Literal) else B(obj)) in g

    # A ruleset applied at a hook: a VyOS input base chain, at the device.
    hook = "HookPolicy_fw1_HookPolicy_fw1_filter_input_1"
    assert has(hook, "policyAppliesAt", "OS_VyOS_fw1") and has(hook, "policyUsesRuleset", "FWRuleset_fw1_INPUT")
    assert has(hook, "hookChain", Literal("input")) and has(hook, "hookTable", Literal("filter"))
    assert has(hook, "hookOrder", Literal(1, datatype=XSD.integer))
    # A zone pair and the rules of its ruleset, in fw_order.
    pair = "ZonePairPolicy_fw1_TRUST_UNTRUST"
    assert has(pair, "policyFromZone", "SecurityZone_fw1_TRUST") and has(pair, "policyToZone", "SecurityZone_fw1_UNTRUST")
    rule = "FWRule_fw1_TRUST-UNTRUST_10"
    assert has(rule, "fw_order", Literal(10, datatype=XSD.integer)) and has(rule, "fwDestinationPort", "PortObject_443")
    assert has(rule, "fwSourceAddress", "AddressObject_fw1_CORP") and has("AddressObject_fw1_CORP", "addr_prefix", Literal("10.0.0.0/24"))
    assert (B("AddressObject_fw1_CORP"), RDF.type, B("NetworkGroup")) in g
    assert has("FWRule_fw1_TRUST-UNTRUST_5", "fw_state", Literal("established"))
    assert has("FWRule_fw1_TRUST-UNTRUST_5", "fwDestinationPort", "PortObject_any")
    # Admin status and MTU written per layer, because the layers differ.
    assert has("L1_fw1_eth2", "interfaceAdminStatus", Literal("up"))
    assert has("L3_fw1_eth2", "interfaceAdminStatus", Literal("down"))
    assert has("L1_fw1_eth2", "interfaceMtu", Literal(9000, datatype=XSD.integer))
    assert has("L3_fw1_eth2", "interfaceMtu", Literal(1500, datatype=XSD.integer))
    # A trunk port: L1 and L2, its MTU on the L2 side (an mtu written once names no layer).
    assert (B("L3_fw1_eth1"), None, None) not in g
    assert has("L2_fw1_eth1", "interfaceMtu", Literal(1500, datatype=XSD.integer))
    assert has("L2_fw1_eth1", "logicallyBoundTo", "L1_fw1_eth1") and has("L1_fw1_eth1", "isWiredTo", "L1_sw1_Ethernet1")
    # The sub-interface on it carries a MAC, which is read off an L2 interface:
    # its L2 side sits on the port, its L3 side on its own L2 side. No L1 of its own.
    assert (B("L1_fw1_eth1_100"), None, None) not in g
    assert has("L2_fw1_eth1_100", "logicallyBoundTo", "L1_fw1_eth1") and has("L3_fw1_eth1_100", "boundToL2", "L2_fw1_eth1_100")
    assert has("L3_fw1_eth1_100", "onVlan", "VLANid_100") and has("L3Address_10_0_0_1", "ipAttachedTo", "L3_fw1_eth1_100")
    assert has("L3Address_10_0_0_1", "ipBelongsToSubnet", "Subnet_10_0_0_0_24")
    # A discard route, a destination NAT rule.
    route = "Route_fw1_default_10_0_0_0_8_N_A"
    assert has(route, "routeDiscard", Literal(True)) and has(route, "routePreference", Literal(254, datatype=XSD.integer))
    nat = "NATRule_fw1_200__DNAT_https_"
    assert has(nat, "natInboundInterface", "L3_fw1_eth2") and has(nat, "natTranslatedPort", "PortObject_8443")
    assert has(nat, "hasNATAction", "NATAction_10_0_0_10")
    # MLAG: the device's settings, and a port channel tagged with an id of its domain.
    assert has("OS_EOS_sw1", "links", "MLAGDomain_MLAG_DOMAIN_1")
    assert has("OS_EOS_sw1", "mlagPeerLink", "L2_sw1_Port-Channel10") and has("OS_EOS_sw1", "mlagLocalInterface", "L3_sw1_Vlan4094")
    assert has("L2_sw1_Port-Channel1", "interfaceTaggedWithMlag", "MlagId_MLAG_DOMAIN_1_1")
    assert has("MlagId_MLAG_DOMAIN_1_1", "mlagBelongsToDomain", "MLAGDomain_MLAG_DOMAIN_1")
    # A port channel sits on its member port.
    assert has("L2_sw1_Port-Channel10", "logicallyBoundTo", "L1_sw1_Ethernet2")
    # The DHCP service, its pool and the DNS service it hands out.
    assert has("NS_fw1_DHCPService", "managesPool", "DHCPPool_fw1_LAN_10_0_0_0_24")
    assert has("NS_fw1_DHCPService", "domainResolutionBy", "NS_DNSService_10_0_0_53")
    assert has("OS_Ubuntu_dns1", "runsNetworkService", "NS_DNSService_10_0_0_53")
    # The learnt tables are observed facts; an address object kept as is.
    assert has("ARPEntry_fw1_10_0_0_150_02_00_0a_00_00_96", "factKind", Literal("observed"))
    assert has("AddressObject_fw1_GUESTS", "addr_prefix", Literal("10.0.4.0/24"))
    # An address object denotes an interface subnet only: CORP's is one, GUESTS' is not.
    assert has("AddressObject_fw1_CORP", "addrDenotesSubnet", "Subnet_10_0_0_0_24")
    assert not has("AddressObject_fw1_GUESTS", "addrDenotesSubnet", "Subnet_10_0_4_0_24")
    assert lifted.warnings == []


@requires_ontology
def test_the_lifting_writes_terms_the_ontology_declares():
    """A misspelt predicate would be a KG_UNDECLARED_TERM, its triples left out
    of the theory. The terms the catalog's (older) ontology lacks are declared by
    the current NetworkManagementOntology, which the simple ontology is written
    from; ``description`` is the example's own key, kept by the converter."""
    from kgfv.logic.ontology import Catalog

    catalog = Catalog.load()
    path = catalog.ontologies[BASE_NS.rstrip("#")]
    ontology = Graph().parse(path, format="turtle")
    declared = {str(s)[len(BASE_NS):] for s in ontology.subjects() if str(s).startswith(BASE_NS)}
    lifted = lift(load_simple([FIXTURES / "example_valid.simple.ttl"])).graph
    used = {str(p)[len(BASE_NS):] for p in lifted.predicates() if str(p).startswith(BASE_NS)}
    used |= {str(o)[len(BASE_NS):] for o in lifted.objects(None, RDF.type) if str(o).startswith(BASE_NS)}
    assert used - declared <= {"interfaceMode", "interfaceInVrf", "vrfType", "description"}


def test_only_a_simple_kg_is_lifted():
    assert is_simple_kg(load_simple([FIXTURES / "campus-small.simple.ttl"]))
    graph = Graph()
    graph.add((B("PhysicalChassis_x"), RDF.type, B("PhysicalChassis")))
    with pytest.raises(ValueError, match="simple ontology"):
        lift(graph)


def test_cli_lifts_a_simple_kg(tmp_path: Path, capsys):
    out = tmp_path / "kg"
    assert main(["lift-simple", str(FIXTURES / "campus-small.simple.ttl"), "--out", str(out)]) == 0
    lifted = Graph().parse(out / "instances_lifted.ttl", format="turtle")
    assert (None, OWL.imports, URIRef(BASE_NS.rstrip("#"))) in lifted
    report = json.loads((out / "lift_report.json").read_text(encoding="utf-8"))
    assert report["warnings"] == [] and report["individuals_by_class"]["PhysicalChassis"] == 10
    assert report["conventions"]["layers"]["facts"] == 70  # 23 L1 + 23 L2 + 24 L3 interfaces
    assert report["provenance"]["FWRule_firewall_DMZ-INTRA_10"] == "firewall:ruleset:DMZ-INTRA#rules[10]"
    assert "kgfv verify --kg-dir" in capsys.readouterr().out
