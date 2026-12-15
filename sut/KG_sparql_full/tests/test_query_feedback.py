"""What a refused or misleading text is told: where rdflib's parser really stops and the rule of SPARQL the text
breaks (verifications/syntaxical/parse_errors.py), and of a query that parses, the strings written as prefixed names
and the patterns no variable links (verifications/syntaxical/check.py).

Each form is one the model wrote in the campaign test_full_sparql_kg-20261211T133209Z (qwen3.5-9b), where 416 of its
872 SPARQL texts did not parse."""
from __future__ import annotations

import pytest
from rdflib.plugins.sparql import prepareQuery

from sut.KG_sparql_full import sparql
from sut.KG_sparql_full.verifications.syntaxical import check as check_module


@pytest.fixture(scope="module")
def schema():
    return sparql.schema_for_validation(sparql.read_turtle(sparql.HEALTHY))


def refusal(text, schema, *, update=False):
    checked = (sparql.check_update if update else sparql.check)(text, schema)
    assert checked.refusal, text
    assert "(at char" not in checked.refusal and "col:" not in checked.refusal
    return checked.refusal


# --- the parser's stop, in the model's own lines ------------------------------------------------------------------

def test_a_predicate_without_its_prefix_is_named_where_the_parser_stops(schema):
    message = refusal("SELECT ?d ?f WHERE {\n  ?d a :Device .\n  ?d ipForwarding ?f\n}", schema)
    # The PREFIX lines declared before the text are not the model's: its third line is line 3.
    assert "the parser stops further in, at line 3: `ipForwarding ?f`" in message
    assert "`ipForwarding` is written without a prefix: write `:ipForwarding`" in message


def test_the_lines_count_the_prefixes_the_model_wrote_itself(schema):
    message = refusal(f"PREFIX : <{sparql.NS}>\nSELECT ?d ?f WHERE {{\n  ?d a :Device .\n  ?d ipForwarding ?f\n}}",
                      schema)
    assert "at line 4: `ipForwarding ?f`" in message


def test_a_word_that_is_no_name_of_the_graph_is_said_so(schema):
    message = refusal("SELECT ?d WHERE { ?d frobnicates ?x }", schema)
    assert "`frobnicates` is no name of SPARQL nor of the graph" in message


def test_a_line_left_without_its_dot(schema):
    message = refusal("SELECT ?r ?h WHERE {\n  ?r a :Route\n  ?r :routeNextHop ?h\n}", schema)
    assert "(line 3)" in message and "The line before it ends without `.`" in message


def test_a_node_and_a_predicate_joined_as_a_path(schema):
    message = refusal("SELECT ?f WHERE { ?d a :Device .\n  ?d/ipForwarding ?f }", schema)
    assert "at line 2: `/ipForwarding ?f }`" in message
    assert "`?d/ipForwarding`: a path is made of predicates" in message and "`?d :ipForwarding ?value`" in message


def test_a_function_sparql_has_not(schema):
    message = refusal('SELECT ?r WHERE { ?r a :Route . FILTER(STREND(STR(?r), "x")) }', schema)
    assert "at line 1: `STREND(STR(?r)" in message and "`STREND(` is no function of SPARQL: it has STRENDS" in message


def test_a_name_in_square_brackets(schema):
    message = refusal("SELECT ?r WHERE { ?r a :Route ; :routeNextHop [nextHop] }", schema)
    assert "`[nextHop]` is no IRI: square brackets make a blank node" in message and "`:nextHop`" in message


def test_angle_brackets_used_as_different_from(schema):
    message = refusal('SELECT ?r WHERE { ?r :routeNextHop ?h . FILTER(?h <> "1") }', schema)
    assert "`<>` is an empty IRI, not \"different from\": write `!=`" in message


def test_a_second_where_and_a_filter_after_the_where(schema):
    message = refusal("SELECT ?d WHERE { ?d a :Device } WHERE { ?d :ipForwarding ?f }", schema)
    assert "(line 1)" in message and "A query has one WHERE" in message
    message = refusal("SELECT ?r WHERE { ?r a :Route } FILTER(?r = :x)", schema)
    assert "FILTER goes within the braces of WHERE" in message


def test_two_operations_without_a_semicolon(schema):
    message = refusal("DELETE DATA { :Device_firewall :ipForwarding false }\n"
                      "INSERT DATA { :Device_firewall :ipForwarding true }", schema, update=True)
    assert "found 'INSERT' (line 2)" in message and "no `;` between them" in message


def test_a_where_after_delete_where_or_after_data(schema):
    message = refusal("DELETE WHERE { :Device_firewall :ipForwarding ?f } WHERE { ?x ?y ?z }", schema, update=True)
    assert "DELETE WHERE { ... } is itself the WHERE of the deletion" in message
    message = refusal("INSERT DATA { :Device_firewall :ipForwarding true } WHERE { :Device_firewall a :Device }",
                      schema, update=True)
    assert "INSERT DATA and DELETE DATA take constants and no WHERE" in message


def test_a_limit_and_a_path_in_an_update(schema):
    message = refusal("DELETE { ?r :routeNextHop ?h } WHERE { ?r :routeNextHop ?h } LIMIT 1", schema, update=True)
    assert "An update takes no LIMIT, OFFSET or ORDER BY" in message
    message = refusal("DELETE { ?r :routePartOfTable/:x ?h } WHERE { ?r :routeNextHop ?h }", schema, update=True)
    assert "A template (the braces after INSERT or DELETE) takes plain triples, not paths" in message


# --- what a query that parses is told ------------------------------------------------------------------------------

def test_a_string_written_as_a_prefixed_name(schema):
    checked = sparql.check('SELECT ?r WHERE { ?r :routePartOfTable ?t . '
                           'FILTER(STR(?t) = ":Routing_Table_firewall_default") }', schema)
    assert checked.refusal is None and checked.iri_strings == ['":Routing_Table_firewall_default"']
    checked = sparql.check('SELECT ?d WHERE { ?d rdfs:label "firewall" }', schema)
    assert checked.iri_strings == []


def groups(query):
    return check_module.disjoint_groups(prepareQuery(sparql.declare_prefixes(query)).algebra)


def test_patterns_no_variable_links_are_said():
    assert groups("SELECT ?r ?p WHERE { ?r a :Route . ?p a :DHCPPool }") == [["p"], ["r"]]
    # Two nodes of one class are not one node.
    assert groups("SELECT ?a ?b WHERE { ?a a :Route . ?b a :Route }") == [["a"], ["b"]]
    # An OPTIONAL about another node: the campaign's port status read as every interface's.
    assert groups("SELECT ?i ?s WHERE { ?l3 a :L3Interface ; rdfs:label ?i . "
                  "OPTIONAL { ?port :interfaceAdminStatus ?s } }") == [["i", "l3"], ["port", "s"]]
    # A label is no link: two nodes may carry it.
    assert groups('SELECT ?d ?n WHERE { ?d rdfs:label "firewall" . ?x rdfs:label "firewall" ; :n ?n }') == [
        ["d"], ["n", "x"]]


def test_patterns_linked_by_a_variable_a_node_a_filter_or_one_row_are_not():
    assert groups("SELECT ?r ?h WHERE { ?r a :Route . OPTIONAL { ?r :routeNextHop ?h } }") == []
    assert groups("SELECT ?d ?k WHERE { :host-access-1 rdfs:label ?d . :host-access-1 :factKind ?k }") == []
    assert groups("SELECT ?e ?o WHERE { :ARPTable_x :hasARPEntry ?e . ?o :hasARPTable :ARPTable_x }") == []
    assert groups("SELECT ?r ?x WHERE { ?r a :Route . ?x a :Device . FILTER(CONTAINS(STR(?r), STR(?x))) }") == []
    # A total pairs with every row on purpose; a count by group does not.
    assert groups("SELECT ?d ?n WHERE { ?d a :Device . { SELECT (COUNT(?r) AS ?n) WHERE { ?r a :Route } } }") == []
    assert groups("SELECT ?d ?t ?n WHERE { ?d a :Device . { SELECT ?t (COUNT(?r) AS ?n) WHERE { "
                  "?r :routePartOfTable ?t } GROUP BY ?t } }") == [["d"], ["n", "t"]]
    assert groups("SELECT ?r WHERE { ?r a :Route . BIND(1 AS ?one) }") == []
    assert groups("ASK { ?r a :Route . ?p a :DHCPPool }") == []


def test_no_curated_example_is_told_anything(schema):
    from sut.KG_sparql_full.sparql_llm.loaders.sparql_examples_loader import SparqlExamplesLoader
    told = []
    for doc in SparqlExamplesLoader(sparql.ENDPOINT, str(sparql.EXAMPLES_FILE)).load():
        checked = sparql.check(doc.metadata["answer"], schema)
        if checked.refusal or checked.iri_strings or checked.disjoint:
            told.append(doc.metadata["iri"])
    assert told == []
