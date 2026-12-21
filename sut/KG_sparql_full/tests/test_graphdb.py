"""KG_sparql_full's GraphDB client: a load empties the repository first, a query runs without inference, a missing
repository is named. Against an rdflib store behind httpx's MockTransport (conftest), and, when one answers at
KG_SPARQL_FULL_TEST_GRAPHDB_URL (default http://localhost:7200) with the repository network-kg-sparql, a real GraphDB."""
from __future__ import annotations

import os
import urllib.parse

import httpx
import pytest
import rdflib

from sut.KG_sparql_full import sparql
from sut.KG_sparql_full.graphdb import GraphDB
from sut.KG_sparql_full.sparql_llm.loaders.sparql_examples_loader import SparqlExamplesLoader
from sut.KG_sparql_full.tests.fictional import instantiate


def test_a_load_empties_the_repository_then_sends_each_turtle_file_and_checks_its_size(store):
    expected = len(sparql.read_turtle(sparql.HEALTHY))
    report = store.client().load(sparql.HEALTHY, expected=expected)
    assert report["ok"] is True and report["triples"] == expected and report["error"] is None
    assert report["files"] == sorted(path.name for path in sparql.HEALTHY.glob("*.ttl"))
    calls = [(request.method, request.url.path.rsplit("/", 1)[-1]) for request in store.requests]
    assert calls[0] == ("DELETE", "statements")
    assert calls[1:-1] == [("POST", "statements")] * len(report["files"]) and calls[-1] == ("GET", "size")
    assert all(request.headers["Content-Type"] == "text/turtle" for request in store.requests[1:-1])


def test_a_load_whose_size_differs_from_the_turtle_fails(store):
    report = store.client().load(sparql.HEALTHY, expected=1)
    assert report["ok"] is False and "statements" in report["error"]


def test_a_load_graphdb_refuses_names_the_file(make_store):
    report = make_store("network-kg-sparql", fail={"POST statements": 400}).client().load(sparql.HEALTHY, expected=1)
    assert report["ok"] is False and "instances_L1.ttl" in report["error"] and "400" in report["error"]


def test_a_query_runs_without_inference_within_graphdbs_timeout(store):
    client = store.client()
    client.load(sparql.HEALTHY)
    answer = client.query("SELECT (COUNT(*) AS ?n) WHERE { ?s ?p ?o }", "SELECT", 7.9)
    assert answer.ok and int(answer.payload["results"]["bindings"][0]["n"]["value"]) > 2000
    request = store.requests[-1]
    form = dict(urllib.parse.parse_qsl(request.content.decode()))
    assert form["infer"] == "false" and form["timeout"] == "7"
    assert request.headers["Accept"] == "application/sparql-results+json"


def test_a_construct_comes_back_as_turtle_and_an_error_with_graphdbs_words(store):
    client = store.client()
    client.load(sparql.HEALTHY)
    graph = client.query("CONSTRUCT { ?s a ?c } WHERE { ?s a ?c } LIMIT 3", "CONSTRUCT", 5)
    assert graph.ok and isinstance(graph.payload, str) and store.requests[-1].headers["Accept"] == "text/turtle"
    broken = client.query("SELECT ?x WHERE { ?x <urn:p> }", "SELECT", 5)
    assert not broken.ok and broken.status == 400 and "MALFORMED QUERY" in broken.error


def test_a_repository_graphdb_does_not_hold_is_named(make_store):
    problem = make_store("other").client().repository_problem()
    assert "no repository 'network-kg-sparql'" in problem and "scripts/graphdb_setup.py" in problem


def test_a_graphdb_that_does_not_answer_is_said():
    def refuse(request):
        raise httpx.ConnectError("Connection refused", request=request)

    client = GraphDB("http://graphdb.test:7200", transport=httpx.MockTransport(refuse))
    assert "does not answer" in client.repository_problem()
    assert client.load(sparql.HEALTHY)["ok"] is False
    assert not client.query("ASK {}", "ASK", 5).ok


# --- a real GraphDB, when one answers ---------------------------------------------------------

REAL = GraphDB(os.getenv("KG_SPARQL_FULL_TEST_GRAPHDB_URL", "http://localhost:7200"),
               os.getenv("KG_SPARQL_FULL_TEST_GRAPHDB_REPOSITORY", "network-kg-sparql"))


@pytest.mark.skipif(REAL.repository_problem(timeout=2.0) is not None,
                    reason="no GraphDB repository answers (docker compose -f deploy/graphdb/compose.yml up -d, "
                           "then scripts/graphdb_setup.py)")
def test_every_example_finds_on_graphdb_what_it_finds_in_rdflib():
    healthy = sparql.read_turtle(sparql.HEALTHY)
    report = REAL.load(sparql.HEALTHY, expected=len(healthy))
    assert report["ok"] is True, report
    for example in SparqlExamplesLoader(sparql.ENDPOINT, str(sparql.EXAMPLES_FILE)).load():
        # With campus_small's names and values in place of the made-up ones, so that it finds something there.
        checked = sparql.check(instantiate(example.metadata["answer"]), sparql.base_schema())
        answer = REAL.query(checked.sent, checked.form, 30)
        assert answer.ok, (example.metadata["iri"], answer.error)
        assert found_on_graphdb(checked.form, answer.payload) == found_in_rdflib(healthy, checked), \
            example.metadata["iri"]


@pytest.mark.skipif(REAL.repository_problem(timeout=2.0) is not None,
                    reason="no GraphDB repository answers (docker compose -f deploy/graphdb/compose.yml up -d, "
                           "then scripts/graphdb_setup.py)")
def test_a_named_inverse_read_backwards_finds_on_graphdb_what_the_stored_relation_finds():
    healthy = sparql.read_turtle(sparql.HEALTHY)
    assert REAL.load(sparql.HEALTHY, expected=len(healthy))["ok"] is True
    for named, stored in (
            ("SELECT ?t ?d WHERE { ?t :macTableOf ?d }", "SELECT ?t ?d WHERE { ?d :hasMACTable ?t }"),
            ("SELECT ?c ?d WHERE { ?c ^:hosts ?d }", "SELECT ?c ?d WHERE { ?c :hostedOn ?d }"),
            (f"SELECT ?p ?d WHERE {{ ?p :belongsTo/<{sparql.NS}hosts> ?d }}",
             "SELECT ?p ?d WHERE { ?p :belongsTo ?c . ?d :hostedOn ?c }")):
        checked = sparql.check(named, sparql.base_schema())
        assert checked.inverted and checked.errors == [], named
        answer = REAL.query(checked.sent, checked.form, 30)
        assert answer.ok, (named, answer.error)
        found = found_on_graphdb(checked.form, answer.payload)
        assert found == len(list(healthy.query(sparql.check(stored, sparql.base_schema()).sent))) > 0, named


def found_on_graphdb(form: str | None, payload) -> bool | int:
    """An ASK's boolean, the triples of a CONSTRUCT's or DESCRIBE's Turtle, the rows of a SELECT."""
    if form == "ASK":
        return payload["boolean"]
    if form in ("CONSTRUCT", "DESCRIBE"):
        return len(rdflib.Graph().parse(data=payload, format="turtle"))
    return len(payload["results"]["bindings"])


def found_in_rdflib(graph: rdflib.Graph, checked) -> bool | int:
    """What GraphDB finds, found in rdflib. rdflib's DESCRIBE gives the triples where a node it describes is the
    subject; GraphDB's adds those where it is the object."""
    result = graph.query(checked.sent)
    if checked.form == "ASK":
        return result.askAnswer
    if checked.form == "DESCRIBE":
        nodes = set(result.graph.subjects())
        return len({triple for node in nodes for triple in graph.triples((node, None, None))}
                   | {triple for node in nodes for triple in graph.triples((None, None, node))})
    return len(list(result))  # not len(result), which counts the empty binding of an aggregate that finds nothing
