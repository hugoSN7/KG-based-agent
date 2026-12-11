"""The rules a graph write's delta keeps (graph_management/write_policy.py): what the compiler of the network can read
from it. One case for each kind of refusal, and the forms of the writes a repair makes."""
from __future__ import annotations

import pytest

from sut.KG_sparql_full import sparql
from sut.KG_sparql_full.graph_management import working_graph as wg
from sut.KG_sparql_full.graph_management import write_policy as wp


@pytest.fixture(scope="module")
def healthy():
    return sparql.read_turtle(sparql.HEALTHY)


@pytest.fixture(scope="module")
def schema(healthy):
    return sparql.schema_for_validation(healthy)


@pytest.fixture(scope="module")
def policy():
    return wp.policy_terms(sparql.ONTOLOGY, sparql.ontology_terms())


def problems(update, healthy, schema, policy, **limits):
    checked = sparql.check_update(update, schema)
    assert checked.refusal is None, checked.refusal
    after = wg.copy_graph(healthy)
    after.update(checked.prepared)
    delta = wg.delta_between(healthy, after)
    assert not delta.empty
    return wp.check_delta(healthy, after, set(delta.added), set(delta.removed), policy, **limits)


ROUTE = ":Route_firewall_default_10_1_0_0_24"
RULE = ":FirewallRule_firewall_DMZ-INTRA_10"
NEW_ROUTE = '''INSERT DATA { :Route_firewall_default_10_9_0_0_24 a :Route, owl:NamedIndividual ;
  :factKind "configuration" ; rdfs:label "firewall default 10.9.0.0/24" ;
  :routePartOfTable :Routing_Table_firewall_default ; :routeTargetSubnet :Subnet_10_1_0_0_24 ;
  :routeNextHop "10.255.254.1" ; :routeExitInterface :L3Interface_firewall_eth7 ; :routeProtocol "static" ;
  :routeDiscard false }'''


@pytest.mark.parametrize("update", [
    f'DELETE DATA {{ {ROUTE} :routeNextHop "10.255.254.1" }} ; INSERT DATA {{ {ROUTE} :routeNextHop "10.255.254.9" }}',
    NEW_ROUTE,
    # A node deleted with the links to it.
    f"DELETE WHERE {{ {RULE} ?p ?o }}",
    # An address moved within its subnet.
    'DELETE DATA { :L3Interface_firewall_eth1_100 :interfaceAddress "10.0.0.1/24" } ; '
    'INSERT DATA { :L3Interface_firewall_eth1_100 :interfaceAddress "10.0.0.2/24" }',
    # A node recreated as its sibling is, from a copy of it.
    "INSERT { :FirewallRule_firewall_DMZ-INTRA_99 ?p ?o } WHERE { "
    f'{RULE} ?p ?o FILTER(?p NOT IN (rdfs:label, :fw_order)) }} ; '
    'INSERT DATA { :FirewallRule_firewall_DMZ-INTRA_99 rdfs:label "DMZ-INTRA-99" ; :fw_order 99 }',
])
def test_the_writes_a_repair_makes_break_no_rule(update, healthy, schema, policy):
    assert problems(update, healthy, schema, policy) == []


@pytest.mark.parametrize("update, kind, words", [
    ('DELETE { ?i :interfaceAdminStatus ?s } INSERT { ?i :interfaceAdminStatus "down" } '
     "WHERE { ?i :interfaceAdminStatus ?s }", "too_broad", "VALUES ?node"),
    ("DELETE WHERE { :NetworkOS_VyOS :factKind ?k }", "not_configuration", '"deployment-default"'),
    (f"DELETE DATA {{ {ROUTE} a :Route }} ; INSERT DATA {{ {ROUTE} a :L3Interface }}", "type_change", ":Route"),
    (f'DELETE DATA {{ {ROUTE} :routeProtocol "static" }} ; INSERT DATA {{ {ROUTE} :routeProtocol "ospf" }}',
     "fixed_fact", "configurable false"),
    (f'DELETE DATA {{ {ROUTE} rdfs:label "firewall default 10.1.0.0/24" }} ; '
     f'INSERT DATA {{ {ROUTE} rdfs:label "x" }}', "fixed_fact", "delete the node and create the new one"),
    ('DELETE DATA { :Device_firewall :factKind "configuration" } ; '
     'INSERT DATA { :Device_firewall :factKind "inventory" }', "fixed_fact", ":factKind"),
    ("INSERT DATA { :L3Interface_firewall_eth1_10 :interfaceMtu 1500 }", "unknown_node",
     "closest: :L3Interface_firewall_eth1_110"),
    (f"INSERT DATA {{ {ROUTE} :routeExitInterface :L3Interface_firewall_eth99 }}", "unknown_node",
     ":L3Interface_firewall_eth99"),
    ('INSERT DATA { :Rte_x a :Route ; :routeProtocol "ospf" }', "new_node", ':factKind "configuration"'),
    ("DELETE WHERE { :Subnet_10_0_0_0_24 ?p ?o }", "dangling", ":L3Interface_firewall_eth1_100"),
    ('DELETE DATA { :L3Interface_firewall_eth1_100 :interfaceAddress "10.0.0.1/24" } ; '
     'INSERT DATA { :L3Interface_firewall_eth1_100 :interfaceAddress "10.0.9.1/24" }', "derived_mismatch",
     "10.0.9.0/24"),
])
def test_what_is_refused_and_why(update, kind, words, healthy, schema, policy):
    found = problems(update, healthy, schema, policy)
    assert found and found[0].kind == kind, [(problem.kind, problem.message) for problem in found]
    assert words in " ".join(problem.message for problem in found)


def test_a_new_node_names_every_part_it_lacks(healthy, schema, policy):
    [problem] = problems('INSERT DATA { :Rte_x a :Route ; :routeProtocol "ospf" }', healthy, schema, policy)
    assert problem.kind == "new_node"
    for words in (':factKind "configuration"', "rdfs:label", ":Route_<device>_<name>", '"static"'):
        assert words in problem.message


def test_an_observed_node_is_not_edited(healthy, schema, policy):
    entry = next(str(node) for node in healthy.subjects(predicate=None, object=None)
                 if str(node).startswith(sparql.NS + "ARPEntry_"))
    found = problems(f"DELETE WHERE {{ <{entry}> ?p ?o }}", healthy, schema, policy)
    assert [problem.kind for problem in found][:1] == ["not_configuration"] and '"observed"' in found[0].message


def test_the_limits_of_one_write_are_settings(healthy, schema, policy):
    update = (f'DELETE DATA {{ {ROUTE} :routeNextHop "10.255.254.1" }} ; '
              f'INSERT DATA {{ {ROUTE} :routeNextHop "10.255.254.9" }}')
    assert [problem.kind for problem in problems(update, healthy, schema, policy, max_triples=1)] == ["too_broad"]
    assert problems(update, healthy, schema, policy, max_triples=2) == []
