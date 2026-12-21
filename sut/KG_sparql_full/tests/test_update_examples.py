"""The update examples (examples/network_update_examples.ttl): each one, its made-up names and values replaced by the
campus_small ones they stand for (`fictional.instantiate`) and run as execute_sparql_update runs it on the graph with
the fault it then repairs (`INSTANCES`), passes every check of a write and gives back the healthy graph. As written,
it passes the check of an update and names nothing of a lab.

A fault is an update run on the healthy campus_small graph without any check, as the network's state would show it
in the graph built before the first turn. `FAULTS` are also what the compiler is tested on (test_graph_compile.py),
most of them repaired by no example since the examples show the forms of a change, not the repairs of the bench's
faults (2026-12-18). What an example leaves different from the healthy graph is its fault's `RESIDUE`: what it
creates beside it (a copy of a sibling) or what the fault took that it does not put back (a subnet a deleted route
alone pointed at)."""
from __future__ import annotations

import re

import pytest
import rdflib

from sut.KG_sparql_full import index as index_module
from sut.KG_sparql_full import sparql
from sut.KG_sparql_full.graph_management import working_graph as wg
from sut.KG_sparql_full.graph_management import write_compiler
from sut.KG_sparql_full.graph_management import write_policy as wp
from sut.KG_sparql_full.tests.fictional import instantiate, lab_terms_in
from sut.KG_sparql_full.sparql_llm.loaders.sparql_examples_loader import SparqlExamplesLoader
from sut.KG_sparql_full.verifications.structural.gate import StructuralGate

PREFIXES = """PREFIX : <http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#>
PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>
PREFIX owl: <http://www.w3.org/2002/07/owl#>
"""


def replace(node, predicate, old, new):
    return f"DELETE DATA {{ {node} {predicate} {old} }} ; INSERT DATA {{ {node} {predicate} {new} }}"


#: Faults of campus_small, each an update on the healthy graph, keyed by the repair of each (None: an example that
#: repairs no fault, a copy). The compiler is tested on every one (test_graph_compile.py).
FAULTS = {
    "route_next_hop": replace(":Route_firewall_default_10_1_0_0_24", ":routeNextHop", '"10.255.254.1"',
                              '"10.255.254.7"'),
    "route_exit_interface": replace(":Route_firewall_default_10_1_0_0_24", ":routeExitInterface",
                                    ":L3Interface_firewall_eth7", ":L3Interface_firewall_eth1_100")
    + " ; " + replace(":Route_firewall_default_10_1_0_0_24", ":routeNextHop", '"10.255.254.1"', '"10.0.0.9"'),
    "route_delete": """INSERT DATA {
      :Subnet_10_0_3_53_32 a :Subnet, owl:NamedIndividual ; :subnetPrefix "10.0.3.53/32" ; rdfs:label "10.0.3.53/32" .
      :Route_firewall_default_10_0_3_53_32 a :Route, owl:NamedIndividual ; :factKind "configuration" ;
        rdfs:label "firewall default 10.0.3.53/32" ; :routePartOfTable :Routing_Table_firewall_default ;
        :routeTargetSubnet :Subnet_10_0_3_53_32 ; :routeProtocol "static" ; :routeDiscard true }""",
    "route_recreate_default": "DELETE WHERE { :Route_dns-dmz_default_0_0_0_0_0 ?p ?o }",
    "host_default_gateway": replace(":Route_dns-dmz_default_0_0_0_0_0", ":routeNextHop", '"172.16.3.254"',
                                    '"172.16.3.9"'),
    "port_admin_up": replace(":L1Interface_firewall_eth1", ":interfaceAdminStatus", '"up"', '"down"'),
    "vif_admin_up": replace(":L3Interface_firewall_eth1_100", ":interfaceAdminStatus", '"up"', '"down"'),
    "interface_address_restore": "DELETE WHERE { :L3Interface_dns-dmz_eth1 :interfaceAddress ?a ; "
                                 ":interfaceInSubnet ?s }",
    "interface_address_change": replace(":L3Interface_dns-dmz_eth1", ":interfaceAddress", '"172.16.3.53/24"',
                                        '"172.16.3.99/24"'),
    "interface_mtu": replace(":L3Interface_dns-dmz_eth1", ":interfaceMtu", "1500", "576"),
    "vyos_forwarding": replace(":Device_firewall", ":ipForwarding", "true", "false") + " ; "
    + replace(":Routing_Table_firewall_default", ":routingAdminStatus", '"up"', '"down"'),
    "access_vlan": replace(":L2Interface_switch-access-1_Ethernet3", ":accessVlan", ":VLANid_100", ":VLANid_110"),
    "trunk_vlan": "DELETE DATA { :L2Interface_switch-access-1_Ethernet1 :trunkAllowedVlan :VLANid_110 }",
    # A pair the device no longer holds is no node at all in the graph built from it.
    "zone_pair_ruleset": "DELETE WHERE { :ZonePairPolicy_firewall_TRUST_DMZ ?p ?o }",
    "interface_zone": "DELETE DATA { :L3Interface_firewall_eth1_100 :interfacePartOfZone :SecurityZone_firewall_TRUST }",
    "rule_delete": """INSERT DATA { :FirewallRule_firewall_TRUST-DMZ_5 a :FirewallRule, owl:NamedIndividual ;
      :factKind "configuration" ; rdfs:label "TRUST-DMZ-5 (DENY-CORP)" ; :ruleInRuleset :FirewallRuleset_firewall_TRUST-DMZ ;
      :fw_order 5 ; :fw_action "drop" ; :fw_flow "any" ; :fwSourceAddress :NetworkGroup_firewall_CORP ;
      :fwDestinationAddress :AddressObject_any ; :fwDestinationPort :PortObject_any }""",
    "rule_action": replace(":FirewallRule_firewall_TRUST-DMZ_10", ":fw_action", '"accept"', '"drop"'),
    "rule_order": replace(":FirewallRule_firewall_TRUST-DMZ_20", ":fw_order", "20", "70"),
    "ruleset_default_action": replace(":FirewallRuleset_firewall_TRUST-DMZ", ":rulesetDefaultAction", '"drop"',
                                      '"accept"'),
    "rule_recreate": "DELETE WHERE { :FirewallRule_firewall_TRUST-DMZ_20 ?p ?o }",
    "rule_copy_sibling": None,
    "dhcp_gateway": replace(":DHCPPool_firewall_KG_VLAN_100_10_0_0_0_24", ":assignsDefaultGateway", '"10.0.0.1"',
                            '"10.0.0.254"'),
    "dhcp_dns_server": "DELETE DATA { :DHCPPool_firewall_KG_VLAN_100_10_0_0_0_24 :dhcp_dns_server \"10.0.3.53\" }",
    "dhcp_pool_recreate": "DELETE WHERE { :DHCPPool_firewall_KG_VLAN_110_10_0_1_0_24 ?p ?o } ; "
                          "DELETE WHERE { ?s :managesPool :DHCPPool_firewall_KG_VLAN_110_10_0_1_0_24 } ; "
                          "DELETE WHERE { :DHCPStaticMapping_firewall_KG_VLAN_110_10_0_1_0_24_host-access-2 ?p ?o }",
    "dhcp_reservation_recreate": "DELETE WHERE { :DHCPStaticMapping_firewall_KG_VLAN_110_10_0_1_0_24_host-access-2 "
                                 "?p ?o }",
    "qos_class_rate": replace(":TransmitRate_wan-edge_eth2_1_10", ":rateValue", '"8Mbit"', '"1Mbit"'),
}

#: What an example leaves different from the healthy graph: the nodes of the triples it differs by.
RESIDUE = {
    "route_delete": {":Subnet_10_0_3_53_32"},
    "rule_copy_sibling": {":FirewallRule_firewall_TRUST-DMZ_25"},
}


#: The fault of `FAULTS` each example repairs once instantiated on campus_small.
INSTANCES = {
    "value_replaced": "route_next_hop",
    "two_values_replaced": "route_exit_interface",
    "value_added": "trunk_vlan",
    "link_added": "interface_zone",
    "node_created": "route_recreate_default",
    "node_deleted": "route_delete",
    "linked_node_created": "rule_recreate",
    "node_copied": "rule_copy_sibling",
    "linked_node_deleted": "rule_delete",
}


def examples():
    return {doc.metadata["iri"][len(sparql.UPDATE_IRI):]: doc.metadata
            for doc in SparqlExamplesLoader(sparql.ENDPOINT, str(sparql.UPDATE_EXAMPLES_FILE),
                                            doc_type=index_module.UPDATES).load()}


@pytest.fixture(scope="module")
def healthy():
    return sparql.read_turtle(sparql.HEALTHY)


@pytest.fixture(scope="module")
def policy():
    return wp.policy_terms(sparql.ONTOLOGY, sparql.ontology_terms())


@pytest.fixture(scope="module")
def gate(healthy):
    primed = StructuralGate()
    primed.prime(healthy, background=False)
    return primed


def faulty(healthy, name):
    graph = wg.copy_graph(healthy)
    if FAULTS[name]:
        graph.update(PREFIXES + FAULTS[name])
    return graph


def nodes(triples):
    return {sparql.compact(str(subject)) for subject, _, _ in triples}


def test_every_example_has_its_fault_and_loads_as_an_update():
    loaded = examples()
    assert sorted(loaded) == sorted(INSTANCES) and set(INSTANCES.values()) <= set(FAULTS)
    assert all(meta["doc_type"] == index_module.UPDATES and meta["query_type"] in
               ("Modify", "InsertData", "DeleteData", "DeleteWhere") for meta in loaded.values())


@pytest.mark.parametrize("name", sorted(INSTANCES))
def test_the_example_as_written_passes_the_check_and_names_no_lab(name, healthy):
    """What the model reads: a valid update, in the ontology's terms, with no node, address or zone of a lab."""
    meta = examples()[name]
    checked = sparql.check_update(meta["answer"], sparql.schema_for_validation(healthy))
    assert checked.refusal is None and checked.warnings == [], (checked.refusal, checked.warnings)
    assert lab_terms_in(meta["answer"] + " " + meta["question"]) == set()


@pytest.mark.parametrize("name", sorted(INSTANCES))
def test_the_example_repairs_its_fault_and_passes_every_check(name, healthy, policy, gate):
    update = instantiate(examples()[name]["answer"])
    fault = INSTANCES[name]
    before = faulty(healthy, fault)
    schema = sparql.schema_for_validation(before)
    checked = sparql.check_update(update, schema)
    assert checked.refusal is None and checked.warnings == [] and checked.fixed_update is None, checked.refusal
    after = wg.copy_graph(before)
    after.update(checked.prepared)
    delta = wg.delta_between(before, after)
    assert not delta.empty
    # Every node it names is in the graph or created by it.
    named = {match for match in re.findall(r"(?<![\w<]):([A-Za-z][\w.\-]*)", update)}
    terms = sparql.ontology_terms()
    known = {sparql.local_name(str(node)) for node in set(before.subjects()) | set(after.subjects())}
    unknown = {name for name in named if name not in known
               and sparql.NS + name not in terms.classes | terms.properties}
    assert unknown == set()
    assert wp.check_delta(before, after, set(delta.added), set(delta.removed), policy) == []
    # The compiler of the network would write it: the faulty graph is the one built before the first turn.
    assert write_compiler.audit(before, after).refused == ()
    compiler = write_compiler.WriteCompiler(before)
    assert compiler.problems(before, after) == [] and compiler.error is None, compiler.error
    differs = set(after) ^ set(healthy)
    assert nodes(differs) == RESIDUE.get(fault, set())
    if differs:
        verdict = gate.judge(after)
        assert verdict.checked and verdict.new == (), [item.message for item in verdict.new]
