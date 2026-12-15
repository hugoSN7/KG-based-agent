"""The structural check of a graph write (verifications/structural): baseV2's shapes, the shapes generated from its
disjointness axioms, the gate that refuses a write for what it breaks and not for what the graph broke before it.

pyshacl validates campus_small in about 5 s: the healthy graph's report is computed once for the module."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
import rdflib
from rdflib import Literal, URIRef
from rdflib.namespace import RDF, RDFS

from sut.KG_sparql_full import sparql
from sut.KG_sparql_full.graph_management.working_graph import copy_graph
from sut.KG_sparql_full.verifications.structural import axioms_to_shapes, shacl
from sut.KG_sparql_full.verifications.structural.gate import StructuralGate

NS = rdflib.Namespace(sparql.NS)
SHAPES = Path(shacl.__file__).resolve().parent / "shapes"
NMO = Path("/home/hsuzanne/NetworkManagementOntology")
ROUTE = NS["Route_firewall_default_10_1_0_0_24"]


@pytest.fixture(scope="module")
def healthy():
    return sparql.read_turtle(sparql.HEALTHY)


@pytest.fixture(scope="module")
def gate(healthy):
    """The gate primed with the healthy graph: its baseline computed once."""
    primed = StructuralGate()
    primed.prime(healthy, background=False)
    return primed


def changed(graph, *, add=(), remove=()):
    after = copy_graph(graph)
    for triple in remove:
        after.remove(triple)
    for triple in add:
        after.add(triple)
    return after


def test_the_healthy_graph_conforms(gate):
    assert gate.baseline().violations == () and gate.state()["baseline_violations"] == 0


def test_a_next_hop_written_with_its_prefix_length_is_blocked(gate, healthy):
    verdict = gate.judge(changed(healthy, remove=[(ROUTE, NS.routeNextHop, Literal("10.255.254.1"))],
                                 add=[(ROUTE, NS.routeNextHop, Literal("10.255.254.1/31"))]))
    assert verdict.blocked and [(item.shape, item.origin) for item in verdict.new] == [
        ("RouteNextHopValueShape", "shapes")]
    assert verdict.new[0].focus == str(ROUTE) and verdict.new[0].value == '"10.255.254.1/31"'


def test_an_admin_status_on_both_layers_of_an_interface_is_blocked(gate, healthy):
    verdict = gate.judge(changed(healthy, add=[(NS.L2Interface_firewall_eth1, NS.interfaceAdminStatus,
                                                Literal("up"))]))
    assert verdict.blocked and "AdminStatusOneLayerShape" in {item.shape for item in verdict.new}


def test_a_node_typed_with_two_disjoint_classes_is_blocked_by_the_axioms_shapes(gate, healthy):
    verdict = gate.judge(changed(healthy, add=[(ROUTE, RDF.type, NS.L3Interface)]))
    assert verdict.blocked
    assert ("Disjoint_Route", "axioms", str(NS.L3Interface)) in {
        (item.shape, item.origin, item.value) for item in verdict.new}


def test_a_string_where_a_number_goes_is_blocked_once(gate, healthy):
    mtu = next(iter(healthy.subject_objects(NS.interfaceMtu)), None)
    node = mtu[0] if mtu else NS.L3Interface_firewall_eth1_100
    verdict = gate.judge(changed(healthy, add=[(node, NS.interfaceMtu, Literal("1500"))]))
    assert verdict.blocked
    # Its datatype, minimum and maximum break with the same message: one violation.
    keys = [item.key() for item in verdict.new if item.value == '"1500"']
    assert len(keys) == len(set(keys)) >= 1


def test_a_pool_the_compiler_cannot_create_is_blocked_by_the_compiler_shapes(gate, healthy):
    """A pool with no reservation, or no subnet id: what kg2network does not create, refused at the write."""
    pool = NS["DHCPPool_firewall_KG_VLAN_110_10_0_1_0_24"]
    mapping = NS["DHCPStaticMapping_firewall_KG_VLAN_110_10_0_1_0_24_host-access-2"]
    verdict = gate.judge(changed(healthy, remove=list(healthy.triples((mapping, None, None)))))
    assert verdict.blocked and [(item.shape, item.origin, item.focus) for item in verdict.new] == [
        ("DHCPPoolShape", "compiler", str(pool))]
    assert "reservation" in verdict.new[0].message
    verdict = gate.judge(changed(healthy, remove=list(healthy.triples((pool, NS.dhcp_subnet_id, None)))))
    assert [(item.shape, item.origin) for item in verdict.new] == [("DHCPPoolShape", "compiler")]
    assert ":dhcp_subnet_id" in verdict.new[0].message


def test_the_violations_the_graph_had_before_do_not_block_and_those_a_write_removes_are_said(healthy):
    faulty = changed(healthy, remove=[(ROUTE, NS.routeNextHop, Literal("10.255.254.1"))],
                     add=[(ROUTE, NS.routeNextHop, Literal("10.255.254.1/31"))])
    gate = StructuralGate()
    gate.prime(faulty, background=False)
    assert len(gate.baseline().violations) == 1
    # A write elsewhere: the fault's violation stays, and does not block it.
    elsewhere = changed(faulty, remove=[(NS.L3Interface_firewall_eth1_100, NS.interfaceAddress,
                                         Literal("10.0.0.1/24"))],
                        add=[(NS.L3Interface_firewall_eth1_100, NS.interfaceAddress, Literal("10.0.0.2/24"))])
    verdict = gate.judge(elsewhere)
    assert not verdict.blocked and verdict.new == () and verdict.fixed == () and verdict.remaining == 1
    # The repair: the violation is removed, and the next baseline is the verdict's.
    verdict = gate.judge(healthy)
    assert not verdict.blocked and [item.shape for item in verdict.fixed] == ["RouteNextHopValueShape"]
    gate.accept(verdict)
    assert gate.baseline().violations == ()


def test_a_gate_off_or_a_validator_that_fails_checks_nothing_and_says_why(healthy):
    off = StructuralGate(enabled=False)
    off.prime(healthy)
    assert off.judge(healthy).checked is False and off.judge(healthy).error is None

    def broken(_graph):
        raise RuntimeError("pyshacl failed")

    failing = StructuralGate(validate=broken)
    failing.prime(healthy, background=False)
    verdict = failing.judge(healthy)
    assert verdict.checked is False and not verdict.blocked and "pyshacl failed" in verdict.error


def test_the_labels_are_checked_in_python_as_the_shape_says():
    """`InstanceLabelShape` is left out of pyshacl (`use_shapes`): on a small graph, the native check finds what the
    shape finds."""
    data = rdflib.Graph()
    data.add((ROUTE, RDF.type, NS.Route))
    data.add((ROUTE, RDFS.label, Literal("route", lang="en")))
    data.add((NS.Route_other, RDF.type, NS.Route))
    data.add((NS.Route_other, RDFS.label, Literal("plain")))
    bundle = shacl.bundle()
    assert shacl.LABEL_SHAPE not in bundle.use_shapes
    native = shacl.native_label_violations(data, bundle)
    [label_shape] = [str(shape) for shape in bundle.origins if str(shape).endswith("#" + shacl.LABEL_SHAPE)]
    by_pyshacl = shacl.validate(data, use_shapes=[label_shape])
    assert [(item.focus, item.value) for item in native] == [(str(ROUTE), '"route"@en')]
    assert {(item.focus, item.value, item.message) for item in by_pyshacl.violations} == {
        (item.focus, item.value, item.message) for item in native}


# --- the shapes' files --------------------------------------------------------------------------

def test_the_axioms_shapes_are_those_the_generator_writes():
    assert axioms_to_shapes.in_sync()
    assert len(set(axioms_to_shapes.generated().subjects(RDF.type, axioms_to_shapes.SH.NodeShape))) == 43


def test_an_axiom_the_generator_has_no_shape_for_is_refused():
    axioms = rdflib.Graph().parse(axioms_to_shapes.AXIOMS, format="turtle")
    axioms.add((NS.Route, rdflib.OWL.equivalentClass, NS.L3Interface))
    with pytest.raises(axioms_to_shapes.UnsupportedAxiom):
        axioms_to_shapes.generate(axioms, rdflib.Graph().parse(axioms_to_shapes.ONTOLOGY, format="turtle"))


def test_the_copied_files_are_those_their_sources_record():
    sources = json.loads((SHAPES / "SOURCES.json").read_text())
    for name, entry in sources["files"].items():
        copy = (SHAPES / name) if (SHAPES / name).exists() else (SHAPES.parents[2] / "ontology" / name)
        assert hashlib.sha256(copy.read_bytes()).hexdigest() == entry["sha256"], name


@pytest.mark.skipif(not NMO.exists(), reason="NetworkManagementOntology is not checked out beside the repository")
def test_the_copied_files_are_still_those_of_network_management_ontology():
    sources = json.loads((SHAPES / "SOURCES.json").read_text())
    for name, entry in sources["files"].items():
        original = NMO / entry["source"]
        assert hashlib.sha256(original.read_bytes()).hexdigest() == entry["sha256"], (
            f"{entry['source']} changed in NetworkManagementOntology: copy it again, update SOURCES.json, and "
            "regenerate the axioms' shapes (axioms_to_shapes --write)")
