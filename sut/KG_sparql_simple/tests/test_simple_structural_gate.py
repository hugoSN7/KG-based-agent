"""The structural check of a write to the simple graph (verifications/structural): simpleV2's own shapes, on the simple
graph, through KG_sparql_full's gate (tested there, test_structural_gate.py).

pyshacl validates the simple campus_small in some 5 s: the healthy graph's report is computed once for the module."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from rdflib import Literal
from rdflib.namespace import RDF

from sut.KG_sparql_full import sparql
from sut.KG_sparql_full.agent import violation_lines
from sut.KG_sparql_full.graph_management.working_graph import copy_graph
from sut.KG_sparql_full.verifications.structural.gate import StructuralGate
from sut.KG_sparql_simple import rdf
from sut.KG_sparql_simple.rdf import SIMPLE as S
from sut.KG_sparql_simple.verifications.structural import shacl
from sut.KG_sparql_simple.vocabulary import SIMPLE

NMO = Path("/home/hsuzanne/NetworkManagementOntology")
ROUTE, ETH1 = rdf.iri("firewall:route:default:10.1.0.0/24"), rdf.iri("firewall:eth1")
PORT = rdf.iri("switch-access-1:Ethernet3")


@pytest.fixture(scope="module")
def healthy():
    return sparql.read_turtle(SIMPLE.healthy)


@pytest.fixture(scope="module")
def gate(healthy):
    primed = StructuralGate(validate=shacl.validate)
    primed.prime(healthy, background=False)
    return primed


def test_the_healthy_simple_graph_conforms(gate):
    assert gate.baseline().violations == () and gate.state()["error"] is None


@pytest.mark.parametrize("node, key, value, shape, words", [
    (ROUTE, "next_hop", Literal("10.255.254.1/31"), "RouteValueShape", ":next_hop"),
    (ETH1, "admin_status", Literal("enabled"), "AdminStatusValueShape", "'up' or 'down'"),
    (PORT, "vlans", Literal(5000), "VlansValueShape", "between 1 and 4094"),
])
def test_a_value_out_of_its_range_is_blocked_in_the_simple_ontologys_terms(gate, healthy, node, key, value, shape,
                                                                           words):
    after = copy_graph(healthy)
    after.set((node, S[key], value))
    verdict = gate.judge(after)
    assert verdict.blocked and [(item.shape, item.origin) for item in verdict.new] == [(shape, "shapes")]
    [line] = violation_lines(verdict.new, SIMPLE)
    assert line.startswith(f"{sparql.compact(str(node), SIMPLE)} :{key} ") and words in line


def test_an_object_of_two_types_is_blocked_by_the_axioms_shapes(gate, healthy):
    after = copy_graph(healthy)
    after.add((ROUTE, RDF.type, S.Interface))
    assert "axioms" in {item.origin for item in gate.judge(after).new}


def test_the_axioms_shapes_are_those_the_generator_writes():
    assert shacl.in_sync()


def _sources():
    return json.loads((shacl.SHAPES_DIRECTORY / "SOURCES.json").read_text())["files"].items()


def test_the_copied_files_are_those_their_sources_record():
    for name, entry in _sources():
        assert hashlib.sha256((shacl.SHAPES_DIRECTORY / name).read_bytes()).hexdigest() == entry["sha256"], name


@pytest.mark.skipif(not NMO.exists(), reason="NetworkManagementOntology is not checked out beside the repository")
def test_the_copied_files_are_still_those_of_network_management_ontology():
    for _name, entry in _sources():
        assert hashlib.sha256((NMO / entry["source"]).read_bytes()).hexdigest() == entry["sha256"], (
            f"{entry['source']} changed in NetworkManagementOntology: copy it again, update SOURCES.json, and "
            "regenerate the axioms' shapes (python -m sut.KG_sparql_simple.verifications.structural.shacl --write)")
