from __future__ import annotations

from pathlib import Path

from fol_fixtures import CURRENT_KG, fol, requires_kg, requires_ontology
from kgfv.cli import main
from kgfv.extractor import extract_facts
from kgfv.rdfutil import load_ttl_dir
from kgfv.validators import run_all_validations


PREFIX = """
@prefix : <http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management-ontology#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
"""


def verify_fixture(tmp_path: Path, body: str):
    kg_dir = tmp_path / "kg"
    kg_dir.mkdir()
    (kg_dir / "fixture.ttl").write_text(PREFIX + body, encoding="utf-8")
    graph, files = load_ttl_dir(kg_dir)
    facts = extract_facts(graph, kg_dir, files)
    return run_all_validations(facts)


def rule_ids(result, severity: str | None = None) -> set[str]:
    return {
        finding.rule_id
        for finding in result.findings
        if severity is None or finding.severity == severity
    }


def test_valid_two_node_l1_topology_passes_without_failures(tmp_path: Path):
    result = verify_fixture(
        tmp_path,
        """
        :chassis_a a :PhysicalChassis, owl:NamedIndividual ; rdfs:label "A" .
        :chassis_b a :PhysicalChassis, owl:NamedIndividual ; rdfs:label "B" .
        :a_eth1 a :L1Interface, owl:NamedIndividual ;
          rdfs:label "eth1" ;
          :belongsTo :chassis_a ;
          :isWiredTo :b_eth1 .
        :b_eth1 a :L1Interface, owl:NamedIndividual ;
          rdfs:label "eth1" ;
          :belongsTo :chassis_b ;
          :isWiredTo :a_eth1 .
        """,
    )

    assert "TOPO_ASYMMETRIC_LINK" not in rule_ids(result)
    assert not rule_ids(result, "fail")


def test_asymmetric_is_wired_to_emits_warning(tmp_path: Path):
    result = verify_fixture(
        tmp_path,
        """
        :chassis_a a :PhysicalChassis, owl:NamedIndividual ; rdfs:label "A" .
        :chassis_b a :PhysicalChassis, owl:NamedIndividual ; rdfs:label "B" .
        :a_eth1 a :L1Interface, owl:NamedIndividual ;
          :belongsTo :chassis_a ;
          :isWiredTo :b_eth1 .
        :b_eth1 a :L1Interface, owl:NamedIndividual ;
          :belongsTo :chassis_b .
        """,
    )

    assert "TOPO_ASYMMETRIC_LINK" in rule_ids(result, "warn")
    assert not rule_ids(result, "fail")


def test_one_l1_port_wired_to_two_peers_emits_fail(tmp_path: Path):
    result = verify_fixture(
        tmp_path,
        """
        :chassis_a a :PhysicalChassis, owl:NamedIndividual ; rdfs:label "A" .
        :chassis_b a :PhysicalChassis, owl:NamedIndividual ; rdfs:label "B" .
        :chassis_c a :PhysicalChassis, owl:NamedIndividual ; rdfs:label "C" .
        :a_eth1 a :L1Interface, owl:NamedIndividual ;
          :belongsTo :chassis_a ;
          :isWiredTo :b_eth1, :c_eth1 .
        :b_eth1 a :L1Interface, owl:NamedIndividual ;
          :belongsTo :chassis_b ;
          :isWiredTo :a_eth1 .
        :c_eth1 a :L1Interface, owl:NamedIndividual ;
          :belongsTo :chassis_c ;
          :isWiredTo :a_eth1 .
        """,
    )

    assert "TOPO_MULTI_ATTACHMENT" in rule_ids(result, "fail")
    assert any(cx.rule_id == "TOPO_MULTI_ATTACHMENT" for cx in result.counterexamples)


def test_ip_outside_declared_subnet_emits_fail(tmp_path: Path):
    result = verify_fixture(
        tmp_path,
        """
        :os1 a :VirtualMachine, owl:NamedIndividual ; rdfs:label "os1" .
        :l3_eth0 a :L3Interface, owl:NamedIndividual ;
          rdfs:label "eth0" ;
          :l3ManagedBy :os1 .
        :ip1 a :L3Address, owl:NamedIndividual ;
          rdfs:label "10.0.1.10" ;
          :ipAttachedTo :l3_eth0 ;
          :ipBelongsToSubnet :subnet_10 .
        :subnet_10 a :Subnet, owl:NamedIndividual ;
          rdfs:label "10.0.0.0/24" .
        """,
    )

    assert "IP_SUBNET_MISMATCH" in rule_ids(result, "fail")


def test_route_next_hop_outside_connected_subnet_emits_fail(tmp_path: Path):
    result = verify_fixture(
        tmp_path,
        """
        :chassis a :PhysicalChassis, owl:NamedIndividual ; rdfs:label "box" .
        :os1 a :VirtualMachine, owl:NamedIndividual ;
          rdfs:label "os1" ;
          :hostedOn :chassis .
        :l3_eth0 a :L3Interface, owl:NamedIndividual ;
          rdfs:label "eth0" ;
          :l3ManagedBy :os1 .
        :ip_connected a :L3Address, owl:NamedIndividual ;
          rdfs:label "10.0.0.1" ;
          :ipAttachedTo :l3_eth0 ;
          :ipBelongsToSubnet :subnet_connected .
        :next_hop a :L3Address, owl:NamedIndividual ;
          rdfs:label "172.16.0.1" ;
          :ipBelongsToSubnet :subnet_next_hop .
        :subnet_connected a :Subnet, owl:NamedIndividual ;
          rdfs:label "10.0.0.0/24" .
        :subnet_next_hop a :Subnet, owl:NamedIndividual ;
          rdfs:label "172.16.0.0/24" .
        :subnet_target a :Subnet, owl:NamedIndividual ;
          rdfs:label "192.168.0.0/24" .
        :rt a :Routing_Table, owl:NamedIndividual ;
          :routingConfiguredOn :os1 .
        :route1 a :Route, owl:NamedIndividual ;
          rdfs:label "192.168.0.0/24 via 172.16.0.1" ;
          :routePartOfTable :rt ;
          :routeTargetSubnet :subnet_target ;
          :routeNextHop :next_hop .
        """,
    )

    assert "ROUTE_NEXT_HOP_UNREACHABLE" in rule_ids(result, "fail")


@requires_ontology
def test_identical_rules_with_opposite_actions_are_a_policy_conflict(tmp_path: Path):
    body = """
:fw a :PhysicalChassis ; rdfs:label "fw" .
:os a :VirtualMachine ; :hostedOn :fw ; :runsNetworkProcess :tf .
:tf a :TrafficFiltering .
:zone_trust a :SecurityZone ; rdfs:label "trust" ; :zoneOnDevice :os .
:zone_untrust a :SecurityZone ; rdfs:label "untrust" ; :zoneOnDevice :os .
:any a :AddressObject ; :addr_prefix "0.0.0.0/0" .
:http a :PortObject ; :port_spec "80" .
:pol a :ZonePairPolicy ; :policyFromZone :zone_trust ; :policyToZone :zone_untrust ; :policyUsesRuleset :rs .
:rs a :FirewallRuleset ; :rulesetDefaultAction "drop" .
:fw_permit a :FirewallRule ; :ruleInRuleset :rs ; :fw_action "permit" ; :fw_flow "tcp" ; :fwDestinationPort :http ;
    :fwSourceAddress :any ; :fwDestinationAddress :any .
:fw_deny a :FirewallRule ; :ruleInRuleset :rs ; :fw_action "deny" ; :fw_flow "tcp" ; :fwDestinationPort :http ;
    :fwSourceAddress :any ; :fwDestinationAddress :any .
"""
    result, run = fol(tmp_path, body, only={"FW_POLICY_CONFLICT"})
    assert run.records["FW_POLICY_CONFLICT"].status == "fail"
    assert any(cx.rule_id == "FW_POLICY_CONFLICT" for cx in result.counterexamples)


@requires_ontology
@requires_kg
def test_integration_on_kb_ontology_produces_reports(tmp_path: Path):
    out_dir = tmp_path / "kb_verification"
    exit_code = main(["verify", "--kg-dir", str(CURRENT_KG), "--out", str(out_dir),
                      "--only", "HLD_P1_DEFAULT_DENY,FW_RULE_SHADOWED", "--no-explain"])
    assert exit_code == 0
    for name in ("summary.md", "findings.json", "facts.json", "counterexamples.json", "checks.json", "REPORT.md",
                 "REPORT_KO.md", "fol_results.json", "hld_compliance.json", "translation.json", "owl/kg.owl",
                 "fol/theory.smt2", "fol/formulas.md"):
        assert (out_dir / name).exists(), name
    assert list((out_dir / "fol" / "queries").glob("HLD_P1_DEFAULT_DENY__*.smt2"))
