"""The syntactic check of a graph write (verifications/syntaxical/check_update.py): what an update may be, how the
names it writes are read, and what comes back as a warning. No store: the checks run on the text and the ontology."""
from __future__ import annotations

import pytest

from sut.KG_sparql_full import sparql


@pytest.fixture(scope="module")
def schema():
    return sparql.schema_for_validation(sparql.read_turtle(sparql.HEALTHY))


HOP = ('DELETE { ?r :routeNextHop ?o } INSERT { ?r :routeNextHop "10.0.3.1" } '
       'WHERE { VALUES ?r { :Route_firewall_default_10_1_0_0_24 } ?r :routeNextHop ?o }')


@pytest.mark.parametrize("update, operations", [
    (HOP, ["Modify"]),
    ('DELETE DATA { :L1Interface_firewall_eth1 :interfaceAdminStatus "down" } ; '
     'INSERT DATA { :L1Interface_firewall_eth1 :interfaceAdminStatus "up" }', ["DeleteData", "InsertData"]),
    ("DELETE WHERE { :FirewallRule_firewall_DMZ-INTRA_10 ?p ?o }", ["DeleteWhere"]),
    # A node copied from a sibling: what COPY would do for a graph, done for a node.
    ("INSERT { :FirewallRule_firewall_DMZ-INTRA_99 ?p ?o } "
     "WHERE { :FirewallRule_firewall_DMZ-INTRA_10 ?p ?o FILTER(?p != rdfs:label) }", ["Modify"]),
    ("INSERT { ?i :interfaceMtu ?m } WHERE { VALUES ?i { :L3Interface_firewall_eth1 } BIND(1500 AS ?m) }",
     ["Modify"]),
    ("INSERT DATA { :Route_x a :Route, owl:NamedIndividual }", ["InsertData"]),
])
def test_what_an_update_may_be(update, operations, schema):
    checked = sparql.check_update(update, schema)
    assert checked.refusal is None and checked.kind is None
    assert checked.operations == operations and checked.prepared is not None
    # The prefixes the model did not declare are declared in the text parsed.
    assert checked.fixed_update is not None and checked.sent.startswith("PREFIX")


@pytest.mark.parametrize("update, kind, words", [
    ("SELECT * WHERE { ?s ?p ?o }", "not_an_update", "execute_sparql_query"),
    ("DROP DEFAULT", "graph_operation", "whole graph"),
    ("CLEAR ALL", "graph_operation", "whole graph"),
    ("CREATE GRAPH <http://g>", "graph_operation", "whole graph"),
    ("COPY DEFAULT TO <http://g>", "graph_operation", "whole graph"),
    ("MOVE DEFAULT TO <http://g>", "graph_operation", "whole graph"),
    ("ADD DEFAULT TO <http://g>", "graph_operation", "whole graph"),
    ("LOAD <http://example.invalid/x.ttl>", "graph_operation", "whole graph"),
    ("WITH <http://g> DELETE { ?a :interfaceMtu ?b } WHERE { ?a :interfaceMtu ?b }", "named_graph", "WITH"),
    ("INSERT DATA { GRAPH <http://g> { :a :interfaceMtu 1 } }", "named_graph", "GRAPH"),
    ("INSERT { ?a :interfaceMtu 1 } WHERE { SERVICE <http://e> { ?a a :L3Interface } }", "named_graph", "SERVICE"),
    ("INSERT DATA { [] a :Route }", "blank_node", "blank node"),
    ("INSERT DATA { :a :interfaceMtu ?x }", "syntax", "constants only"),
    ("INSERT { ?r :routeNextHop ?nwe } WHERE { ?r a :Route }", "unbound_variable", "?nwe"),
    ('INSERT DATA { :Route_x :routeNextHops "1.2.3.4" }', "vocabulary", "closest: :routeNextHop"),
    ("INSERT DATA { :Route_x a :Rout }", "vocabulary", "closest: :Route"),
    ('INSERT DATA { :Route rdfs:label "route" }', "vocabulary", "term of the ontology"),
    ("INSERT DATA { <http://other/x> :interfaceMtu 1500 }", "vocabulary", "no node of the graph"),
    ('INSERT DATA { :Route_x rdfs:comment "x" }', "vocabulary", "rdfs:label only"),
    # A named inverse of a relation outside the ontology's namespace has nothing to be read as.
    ("INSERT DATA { :Device_firewall :hasComponent :X }", "vocabulary", "no predicate :hasComponent"),
    ('INSERT DATA { :L3Interface_firewall_eth1 :interfaceMtu "1500" }', "datatype", "without quotes (1500)"),
    ('INSERT DATA { :Route_x rdfs:label "x"@en }', "datatype", "no language tag"),
    ("INSERT DATA { :a :interfaceMtu 1500 ", "syntax", "does not parse"),
    # A path in a template: the parse error says what a template takes.
    ("INSERT { ?d ^:l3ManagedBy ?i } WHERE { ?i a :L3Interface ; :l3ManagedBy ?d }", "syntax", "plain triples"),
    ("", "syntax", "empty"),
])
def test_what_is_refused_and_why(update, kind, words, schema):
    checked = sparql.check_update(update, schema)
    assert checked.kind == kind and words in checked.refusal


def test_an_update_too_long_is_refused_before_it_is_parsed(schema):
    from sut.KG_sparql_full.verifications.syntaxical import check_update as module
    checked = sparql.check_update("INSERT DATA { " + " ".join(
        f':Route_x :routeMetric {n} .' for n in range(module.MAX_CHARS // 20)) + " }", schema)
    assert checked.kind == "syntax" and checked.prepared is None


def test_a_named_inverse_is_written_as_the_relation_it_is_the_inverse_of(schema):
    checked = sparql.check_update("INSERT DATA { :Device_firewall :hasL3Interface :L3Interface_firewall_eth9 }", schema)
    assert checked.refusal is None and checked.inverted == [
        (":Device_firewall :hasL3Interface :L3Interface_firewall_eth9",
         ":L3Interface_firewall_eth9 :l3ManagedBy :Device_firewall")]
    [operation] = checked.prepared.algebra
    [(subject, predicate, obj)] = operation.triples
    assert (str(subject).rsplit("#", 1)[1], str(predicate).rsplit("#", 1)[1], str(obj).rsplit("#", 1)[1]) == (
        "L3Interface_firewall_eth9", "l3ManagedBy", "Device_firewall")


def test_a_named_inverse_in_a_where_is_walked_backwards(schema):
    checked = sparql.check_update(
        'DELETE { ?i :interfaceAdminStatus "down" } INSERT { ?i :interfaceAdminStatus "up" } WHERE { '
        ':Device_firewall :hasL3Interface ?i . ?i rdfs:label "eth1" ; :interfaceAdminStatus "down" }', schema)
    assert checked.refusal is None and checked.inverted == [
        (":Device_firewall :hasL3Interface ?i", "?i :l3ManagedBy :Device_firewall")]


def test_a_name_of_another_prefix_written_after_the_empty_one_is_read_with_its_own(schema):
    checked = sparql.check_update('INSERT DATA { :Route_x :rdfs:label "x" }', schema)
    assert checked.refusal is None and checked.rewritten == [(":rdfs:label", "rdfs:label")]
    assert "rdfs:label" in checked.sent and ":rdfs:label" not in checked.sent


def test_a_where_pattern_the_schema_does_not_allow_is_a_warning(schema):
    checked = sparql.check_update('DELETE { ?r :routeNextHop ?o } INSERT { ?r :routeNextHop "10.0.3.1" } '
                                  "WHERE { ?r a :Route ; :interfaceMtu ?o }", schema)
    assert checked.refusal is None
    [warning] = checked.warnings
    assert ":interfaceMtu" in warning and ":routeNextHop" in warning
