"""The update examples (examples/network_update_examples.ttl): each one, run as execute_sparql_update runs it on the
simple graph of a faulty network, passes every check of a write, gives back the healthy simple graph, and becomes the
device commands that repair the network.

The faults are those of KG_sparql_full's tests, injected where they happen: in the pipeline's graph, from which the
simple graph is written as in an episode, and in the records of the devices the compiler reads. What is judged is the
simple graph the model would read, and the commands. `RESIDUE` is what an example leaves different from the healthy
graph: what it creates beside it, or what the fault took that it does not put back."""
from __future__ import annotations

import re

import pytest

from sut.KG_sparql_full import index as index_module
from sut.KG_sparql_full import sparql
from sut.KG_sparql_full.graph_management import working_graph as wg
from sut.KG_sparql_full.sparql_llm.loaders.sparql_examples_loader import SparqlExamplesLoader
from sut.KG_sparql_full.tests.test_graph_compile import EXPECTED, RECORD_FAULTS, changes, compile_edit, records
from sut.KG_sparql_full.tests.test_update_examples import FAULTS, faulty
from sut.KG_sparql_full.verifications.structural.gate import StructuralGate
from sut.KG_sparql_simple import rdf
from sut.KG_sparql_simple.graph_management import translate as tr
from sut.KG_sparql_simple.graph_management import write_policy as wp
from sut.KG_sparql_simple.verifications.structural import shacl
from sut.KG_sparql_simple.vocabulary import SIMPLE

#: What an example leaves different from the healthy simple graph: the objects and parts of the triples it differs by.
#: The reservation's MAC address, which no object holds once the fault took the reservation alone: an object of the
#: pipeline's own type in the faulty graph, where a pipeline that read the faulty device would have written nothing.
_MAC = "d:MACAddress_02_00_0a_00_01_96"
RESIDUE = {
    "rule_copy_sibling": {"d:firewall:ruleset:TRUST-DMZ", "d:firewall:ruleset:TRUST-DMZ:rule:25"},
    # The pool's reservation went with it: dhcp_reservation_recreate recreates it.
    "dhcp_pool_recreate": {"d:firewall:dhcp:KG_VLAN_110", "d:firewall:dhcp:KG_VLAN_110:mapping:host-access-2", _MAC},
    "dhcp_reservation_recreate": {_MAC},
    # The IRI of a rule says the order it was read with: the rule that takes 20 again keeps the IRI it had at 70.
    "rule_order": {"d:firewall:ruleset:TRUST-DMZ", "d:firewall:ruleset:TRUST-DMZ:rule:20",
                   "d:firewall:ruleset:TRUST-DMZ:rule:70"},
}


def examples():
    return {doc.metadata["iri"][len(SIMPLE.update_iri):]: doc.metadata
            for doc in SparqlExamplesLoader(sparql.ENDPOINT, str(SIMPLE.update_examples_file),
                                            doc_type=index_module.UPDATES).load()}


@pytest.fixture(scope="module")
def pipeline():
    return sparql.read_turtle(sparql.HEALTHY)


@pytest.fixture(scope="module")
def healthy():
    return sparql.read_turtle(SIMPLE.healthy)


@pytest.fixture(scope="module")
def gate(healthy):
    primed = StructuralGate(validate=shacl.validate)
    primed.prime(healthy, background=False)
    return primed


def shown(nodes):
    return {sparql.compact(str(node), SIMPLE) for node in nodes}


def edit(source: tr.Source, update: str):
    """An update as execute_sparql_update runs it, up to the shapes: the graph it leaves and the rules it breaks."""
    before = source.simple
    checked = sparql.check_update(update, sparql.schema_for_validation(before, SIMPLE), SIMPLE)
    assert checked.refusal is None and checked.warnings == [] and checked.fixed_update is None, checked.refusal
    after = wg.copy_graph(before)
    after.update(checked.prepared)
    delta = wg.delta_between(before, after)
    assert not delta.empty
    return after, wp.check_delta(source, before, after, set(delta.added), set(delta.removed))


def test_every_fault_has_its_example_and_loads_as_an_update():
    loaded = examples()
    assert sorted(loaded) == sorted(FAULTS)
    assert all(meta["doc_type"] == index_module.UPDATES and meta["query_type"] in
               ("Modify", "InsertData", "DeleteData", "DeleteWhere") for meta in loaded.values())


@pytest.mark.parametrize("name", sorted(FAULTS))
def test_the_example_repairs_its_fault_and_passes_every_check(name, pipeline, healthy, gate):
    meta = examples()[name]
    source = tr.Source(faulty(pipeline, name))
    after, problems = edit(source, meta["answer"])
    assert problems == []
    # Every object it names is in the graph or created by it.
    named = set(re.findall(r"(?<![\w<])(d:[^\s;,)]*[^\s;,).])", meta["answer"]))
    assert named - shown(set(source.simple.subjects()) | set(after.subjects())) == set()

    differs = set(after) ^ set(healthy)
    assert shown(subject for subject, _, _ in differs) == RESIDUE.get(name, set())
    if differs:
        verdict = gate.judge(after)
        assert verdict.checked and verdict.new == (), [item.message for item in verdict.new]

    if name == "dhcp_pool_recreate":  # the compiler creates no pool that hands out nothing: its reservation too
        after.update(examples()["dhcp_reservation_recreate"]["answer"])
    translated = tr.translate(source, after)
    assert translated.problems == []
    if name in EXPECTED:
        data = records()
        RECORD_FAULTS[name](data)
        compiled = compile_edit(source.full, translated.full, data)
        assert compiled.plan.unrepresentable == [], [(item.iri, item.why) for item in compiled.plan.unrepresentable]
        assert changes(compiled.plan) == EXPECTED[name]


def test_the_graph_without_an_edit_is_the_pipelines(pipeline, healthy):
    source = tr.Source(pipeline)
    assert set(source.simple) == set(healthy)
    translated = tr.translate(source, healthy)
    assert translated.problems == [] and set(translated.full) == set(pipeline)


def test_the_examples_write_the_simple_ontology_only():
    terms = sparql.ontology_terms(SIMPLE)
    for name, meta in examples().items():
        used = set(re.findall(r"(?<![\w<]):([A-Za-z]\w*)", re.sub(r'"[^"]*"', "", meta["answer"])))
        assert {rdf.SIMPLE_NS + local for local in used} <= terms.classes | terms.properties, name
