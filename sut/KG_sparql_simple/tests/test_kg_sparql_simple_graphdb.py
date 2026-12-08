"""KG_sparql_simple on a real GraphDB, when one answers at KG_SPARQL_SIMPLE_TEST_GRAPHDB_URL (default
http://localhost:7200) with the repository KG_SPARQL_SIMPLE_TEST_GRAPHDB_REPOSITORY (default network-kg-sparql-simple):
the healthy graph in the simple ontology loads whole, and every query example finds there what it finds in rdflib,
the prefixed names of percent-encoded ids included."""
from __future__ import annotations

import os

import pytest
import rdflib

from sut.KG_sparql_full import sparql
from sut.KG_sparql_full.sparql_llm.loaders.sparql_examples_loader import SparqlExamplesLoader
from sut.KG_sparql_full.tests.test_graphdb import found_on_graphdb
from sut.KG_sparql_simple import rdf
from sut.KG_sparql_simple.graphdb import DEFAULT_REPOSITORY, DEFAULT_URL, GraphDB
from sut.KG_sparql_simple.vocabulary import SIMPLE

REAL = GraphDB(os.getenv("KG_SPARQL_SIMPLE_TEST_GRAPHDB_URL", DEFAULT_URL),
               os.getenv("KG_SPARQL_SIMPLE_TEST_GRAPHDB_REPOSITORY", DEFAULT_REPOSITORY))


@pytest.mark.skipif(REAL.repository_problem(timeout=2.0) is not None,
                    reason="no GraphDB repository answers (docker compose -f deploy/graphdb/compose.yml up -d, "
                           "then scripts/graphdb_setup.py)")
def test_every_example_finds_on_graphdb_what_it_finds_in_rdflib():
    healthy = sparql.read_turtle(rdf.HEALTHY)
    report = REAL.load(rdf.HEALTHY, expected=len(healthy))
    assert report["ok"] is True, report
    for example in SparqlExamplesLoader(sparql.ENDPOINT, str(SIMPLE.examples_file)).load():
        checked = sparql.check(example.metadata["answer"], sparql.base_schema(SIMPLE), SIMPLE)
        answer = REAL.query(checked.sent, checked.form, 30)
        assert answer.ok, (example.metadata["iri"], answer.error)
        assert found_on_graphdb(checked.form, answer.payload) == found_in_rdflib(healthy, checked), \
            example.metadata["iri"]


def found_in_rdflib(graph: rdflib.Graph, checked) -> bool | int:
    """What GraphDB finds, found in rdflib. GraphDB's DESCRIBE gives the triples where a node it describes is the
    subject and those where it is the object, and goes on through a blank node at either end: a part written in place
    comes with its keys, and an entry of a device's table that names the interface with the triple that holds it."""
    result = graph.query(checked.sent)
    if checked.form == "ASK":
        return result.askAnswer
    if checked.form == "DESCRIBE":
        return len(described(graph, set(result.graph.subjects())))
    return len(list(result))  # not len(result), which counts the empty binding of an aggregate that finds nothing


def described(graph: rdflib.Graph, nodes: set) -> set:
    triples: set = set()
    forward, backward = list(nodes), list(nodes)
    while forward:
        for triple in graph.triples((forward.pop(), None, None)):
            if triple not in triples and isinstance(triple[2], rdflib.BNode):
                forward.append(triple[2])
            triples.add(triple)
    while backward:
        for triple in graph.triples((None, None, backward.pop())):
            if triple not in triples and isinstance(triple[0], rdflib.BNode):
                backward.append(triple[0])
            triples.add(triple)
    return triples
