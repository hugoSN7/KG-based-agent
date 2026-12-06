from __future__ import annotations

from collections import Counter
from pathlib import Path

import pytest

import z3

from fol_fixtures import fol, requires_ontology
from kgfv.extractor import extract_facts
from kgfv.rdfutil import load_ttl_dir
from kgfv.validators import run_all_validations
from kgfv.vocab import VocabularyDiscoveryError


ROOT = Path(__file__).resolve().parents[2]
CURRENT_KG = ROOT / "submodule" / "containerlab2kg" / "data" / "knowledge_graph"
NEW = "http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#"
OLD = "http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management-ontology#"


def load_current():
    if not CURRENT_KG.exists():
        pytest.skip("shared KG directory is not present")
    graph, files = load_ttl_dir(CURRENT_KG)
    facts = extract_facts(graph, CURRENT_KG, files)
    return facts, run_all_validations(facts)


def write_fixture(tmp_path: Path, body: str, namespace: str = NEW):
    kg_dir = tmp_path / "kg"
    kg_dir.mkdir(parents=True)
    path = kg_dir / "fixture.ttl"
    path.write_text(
        f"@prefix : <{namespace}> .\n"
        "@prefix owl: <http://www.w3.org/2002/07/owl#> .\n"
        "@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .\n"
        + body,
        encoding="utf-8",
    )
    graph, files = load_ttl_dir(kg_dir)
    return extract_facts(graph, kg_dir, files)


def test_current_kg_extracts_expected_model_counts():
    facts, _ = load_current()
    assert facts.vocabulary_namespace == NEW
    assert facts.triples_count == 3568
    assert len(facts.physical_chassis) == 12
    assert len(facts.l1_interfaces) == 53
    assert len(facts.l2_interfaces) == 44
    assert len(facts.l3_interfaces) == 44
    assert len(facts.l3_addresses) == 38
    assert len(facts.firewall_rules) == 37
    assert len(facts.nat_rules) == 2
    assert len(facts.qos_rules) == 5
    assert len(facts.routes) == 16
    assert len(facts.dhcp_pools) == 5
    # Zones come from the policy applying each rule's ruleset (no fromZone/toZone).
    assert all(data["from_zone"] and data["to_zone"] for data in facts.firewall_rules.values())
    assert {data["default_action"][0] for data in facts.security_zones.values()} == {"drop"}


def test_current_kg_uses_only_fifteen_explicit_links():
    facts, _ = load_current()
    wired = {tuple(sorted((l1, peer))) for l1, data in facts.l1_interfaces.items() for peer in data.get("wired_to") or []}
    assert len(wired) == 15


def test_current_kg_recognizes_four_mlag_shared_addresses():
    # No duplicate either: IP_DUPLICATE_ASSIGNMENT is a first-order rule, pinned
    # with the other verdicts on this KG (test_hld_compliance.REAL_KG_VERDICTS).
    _, result = load_current()
    shared = [f for f in result.findings if f.rule_id == "IP_MLAG_SHARED_ADDRESS"]
    assert len(shared) == 4
    assert {"10.0.0.121", "10.0.1.121", "10.0.2.121", "10.0.4.121"} == {
        next(item["subject"] for item in finding.evidence if item["predicate"] == "ipAttachedTo")
        for finding in shared
    }


def test_duplicate_ip_is_left_to_the_first_order_rule(tmp_path: Path):
    """The structural checks no longer judge a duplicate address: Z3 decides
    IP_DUPLICATE_ASSIGNMENT (kgfv/rules/addressing.py, tests in test_dataplane.py)."""
    facts = write_fixture(
        tmp_path,
        """
        :ch1 a :PhysicalChassis . :ch2 a :PhysicalChassis .
        :os1 a :VirtualMachine ; :hostedOn :ch1 .
        :os2 a :VirtualMachine ; :hostedOn :ch2 .
        :i1 a :L3Interface ; :l3ManagedBy :os1 .
        :i2 a :L3Interface ; :l3ManagedBy :os2 .
        :sn a :Subnet ; rdfs:label "10.9.0.0/24" .
        :ip a :L3Address ; rdfs:label "10.9.0.1" ;
            :ipAttachedTo :i1, :i2 ; :ipBelongsToSubnet :sn .
        """,
    )
    result = run_all_validations(facts)
    assert not any(f.rule_id in {"IP_DUPLICATE_ASSIGNMENT", "IP_MLAG_SHARED_ADDRESS"} for f in result.findings)


FIREWALL = """
:ch a :PhysicalChassis . :os a :VirtualMachine ; :hostedOn :ch ; :runsNetworkProcess :tf .
:tf a :TrafficFiltering .
:zt a :SecurityZone ; rdfs:label "trust" ; :zoneOnDevice :os .
:zu a :SecurityZone ; rdfs:label "untrust" ; :zoneOnDevice :os .
:it a :L3Interface ; :l3ManagedBy :os ; :interfacePartOfZone :zt .
:iu a :L3Interface ; :l3ManagedBy :os ; :interfacePartOfZone :zu .
:any a :AddressObject ; :addr_prefix "0.0.0.0/0" .
:p80 a :PortObject ; :port_spec "80" .
:pHigh a :PortObject ; :port_spec "8000-8080" .
:pAny a :PortObject ; :port_spec "0-65535" .
:pol a :ZonePairPolicy ; :policyFromZone :zt ; :policyToZone :zu ; :policyUsesRuleset :rs .
:rs a :FirewallRuleset ; :rulesetDefaultAction "drop" .
"""


@requires_ontology
def test_ordered_rules_of_opposite_actions_give_a_z3_packet_witness(tmp_path: Path):
    body = FIREWALL + """
:allow a :FirewallRule ; :ruleInRuleset :rs ; :fwSourceAddress :any ; :fwDestinationAddress :any ;
    :fw_action "accept" ; :fw_flow "tcp" ; :fwDestinationPort :p80 ; :fw_order 10 .
:deny a :FirewallRule ; :ruleInRuleset :rs ; :fwSourceAddress :any ; :fwDestinationAddress :any ;
    :fw_action "deny" ; :fw_flow "tcp" ; :fw_order 20 .
"""
    result, run = fol(tmp_path, body, only={"FW_FIRST_MATCH_CONFLICT"})
    assert run.records["FW_FIRST_MATCH_CONFLICT"].status == "warn"
    packet = next(cx.model["witness_packet"] for cx in result.counterexamples if cx.rule_id == "FW_FIRST_MATCH_CONFLICT")
    assert packet["protocol"] == "tcp" and packet["port"] == 80
    assert "source_ip" in packet and "destination_ip" in packet


@requires_ontology
def test_rule_zones_and_port_objects_follow_the_ontology(tmp_path: Path):
    # The rule owns no zones: they are read through its ruleset's ZonePairPolicy,
    # and its ports through PortObject.port_spec (a range, or "0-65535" for any).
    body = FIREWALL + """
:web a :FirewallRule ; :ruleInRuleset :rs ; :fwSourceAddress :any ; :fwDestinationAddress :any ;
    :fw_action "accept" ; :fw_flow "tcp" ; :fwDestinationPort :pHigh ; :fw_order 10 .
:all a :FirewallRule ; :ruleInRuleset :rs ; :fwSourceAddress :any ; :fwDestinationAddress :any ;
    :fw_action "accept" ; :fw_flow "udp" ; :fwDestinationPort :pAny ; :fw_order 20 .
"""
    facts = write_fixture(tmp_path / "facts", body)
    assert facts.firewall_rules["web"]["from_zone"] == ["zt"] and facts.firewall_rules["web"]["to_zone"] == ["zu"]
    _, run = fol(tmp_path / "fol", body, only=set())
    N, P, T = run.network, run.prover, run.theory
    web, rule_all = T.const["web"], T.const["all"]
    h = N.packet()
    assert P.satisfiable(z3.And(N.dom(h), N.match(web, h), h.proto == 6, h.port == 8042))
    assert not P.satisfiable(z3.And(N.dom(h), N.match(web, h), h.port == 8081))
    assert not P.satisfiable(z3.And(N.dom(h), N.match(web, h), h.proto == 17))
    assert P.satisfiable(z3.And(N.dom(h), N.match(rule_all, h), h.proto == 17, h.port == 65535))
    result = run_all_validations(facts)
    assert not {"FW_MISSING_FROM_ZONE", "FW_MISSING_TO_ZONE", "FW_INVALID_PORT"} & {f.rule_id for f in result.findings}


@requires_ontology
def test_zone_pairs_without_policy_are_refused_unless_the_destination_zone_accepts(tmp_path: Path):
    body = """
:ch a :PhysicalChassis . :os a :VirtualMachine ; :hostedOn :ch .
:zt a :SecurityZone ; rdfs:label "trust" ; :zoneOnDevice :os ; :zoneDefaultAction "drop" .
:zu a :SecurityZone ; rdfs:label "untrust" ; :zoneOnDevice :os .
:zo a :SecurityZone ; rdfs:label "open" ; :zoneOnDevice :os ; :zoneDefaultAction "accept" .
:it a :L3Interface ; :l3ManagedBy :os ; :interfacePartOfZone :zt .
:iu a :L3Interface ; :l3ManagedBy :os ; :interfacePartOfZone :zu .
:io a :L3Interface ; :l3ManagedBy :os ; :interfacePartOfZone :zo .
"""
    _, run = fol(tmp_path, body, only=set())
    N, P, T = run.network, run.prover, run.theory
    h = N.packet()

    def accepted(z1: str, z2: str) -> bool:
        return P.satisfiable(z3.And(N.dom(h), N.pair_accepts(T.const[z1], T.const[z2], h)))

    assert not accepted("zu", "zt")  # the destination zone drops
    assert not accepted("zt", "zu")  # no default stated: closed world, refused
    assert not accepted("zo", "zo")  # inside a zone without policy: refused
    assert accepted("zt", "zo")      # the destination zone accepts traffic from another zone


def test_qos_101_percent_is_conditional_warning_with_counterexample():
    _, result = load_current()
    finding = next(f for f in result.findings if f.rule_id == "QOS_PERCENT_SUM_EXCEEDS_100")
    assert finding.severity == "warn"
    cx = next(cx for cx in result.counterexamples if cx.rule_id == "QOS_PERCENT_SUM_EXCEEDS_100")
    assert cx.model["sum_percent"] == 101.0


def test_empty_core_model_is_rejected(tmp_path: Path):
    kg_dir = tmp_path / "kg"
    kg_dir.mkdir()
    (kg_dir / "empty.ttl").write_text(
        f"@prefix : <{NEW}> .\n:rule a :FirewallRule .\n", encoding="utf-8"
    )
    graph, files = load_ttl_dir(kg_dir)
    with pytest.raises(ValueError, match="no core network entities"):
        extract_facts(graph, kg_dir, files)


def test_namespace_collision_is_rejected(tmp_path: Path):
    kg_dir = tmp_path / "kg"
    kg_dir.mkdir()
    (kg_dir / "mixed.ttl").write_text(
        f"@prefix n: <{NEW}> .\n"
        f"@prefix o: <{OLD}> .\n"
        "@prefix : <urn:test:> .\n"
        "@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .\n"
        ":a rdf:type n:PhysicalChassis .\n"
        ":b rdf:type o:PhysicalChassis .\n"
        "n:i rdf:type n:L1Interface ; n:belongsTo :a .\n"
        "o:j rdf:type o:L1Interface ; o:belongsTo :b .\n",
        encoding="utf-8",
    )
    graph, files = load_ttl_dir(kg_dir)
    with pytest.raises(VocabularyDiscoveryError):
        extract_facts(graph, kg_dir, files)


def test_reversed_dhcp_range_is_rejected(tmp_path: Path):
    facts = write_fixture(
        tmp_path,
        """
        :ch a :PhysicalChassis .
        :sn a :Subnet ; rdfs:label "10.20.0.0/24" .
        :gwif a :L3Interface .
        :gw a :L3Address ; rdfs:label "10.20.0.1" ;
            :ipAttachedTo :gwif ; :ipBelongsToSubnet :sn .
        :pool a :DHCPPool ; :managesSubnet :sn ; :assignsDefaultGateway :gw ;
            :dhcp_range_low "10.20.0.200" ; :dhcp_range_high "10.20.0.100" ;
            :dhcp_dns_server "10.20.0.1" .
        :service a :DHCPService ; :managesPool :pool .
        """,
    )
    result = run_all_validations(facts)
    assert any(f.rule_id == "DHCP_RANGE_REVERSED" and f.severity == "fail" for f in result.findings)


def test_graph_serialization_order_does_not_change_semantic_results(tmp_path: Path):
    original_facts, original_result = load_current()
    graph, _ = load_ttl_dir(CURRENT_KG)
    shuffled_dir = tmp_path / "kg"
    shuffled_dir.mkdir()
    graph.serialize(destination=shuffled_dir / "all.ttl", format="turtle")
    shuffled_graph, shuffled_files = load_ttl_dir(shuffled_dir)
    shuffled_facts = extract_facts(shuffled_graph, shuffled_dir, shuffled_files)
    shuffled_result = run_all_validations(shuffled_facts)

    assert original_facts.triples_count == shuffled_facts.triples_count
    original_rules = Counter((f.severity, f.rule_id) for f in original_result.findings)
    shuffled_rules = Counter((f.severity, f.rule_id) for f in shuffled_result.findings)
    assert original_rules == shuffled_rules


NAT_BODY = """
:ch a :PhysicalChassis . :os a :VirtualMachine ; :hostedOn :ch .
:wan a :L3Interface ; :l3ManagedBy :os .
:users a :AddressObject ; :addr_prefix "10.0.0.0/8" .
:any a :AddressObject ; :addr_prefix "0.0.0.0/0" .
:masq a :NATAction .
:nat a :NATRule ; :nat_type "source" ; :hasNATAction :masq ;
    :natSourceAddress :users ; :natDestinationAddress :any ; :natOutboundInterface :wan .
"""


def test_nat_references_resolving_to_typed_entities_pass(tmp_path: Path):
    result = run_all_validations(write_fixture(tmp_path, NAT_BODY))
    assert not any(f.rule_id.startswith("NAT_") for f in result.findings)


def test_dangling_nat_references_fail(tmp_path: Path):
    body = NAT_BODY.replace(":natSourceAddress :users", ":natSourceAddress :ghostObject").replace(
        ":natOutboundInterface :wan", ":natOutboundInterface :ghostIface"
    )
    result = run_all_validations(write_fixture(tmp_path, body))
    dangling = {f.evidence[0]["object"] for f in result.findings if f.rule_id == "NAT_UNKNOWN_REFERENCE" and f.severity == "fail"}
    assert dangling == {"ghostObject", "ghostIface"}
    assert any(f.rule_id == "NAT_EFFECTIVE_PATH_UNKNOWN" for f in result.findings)
