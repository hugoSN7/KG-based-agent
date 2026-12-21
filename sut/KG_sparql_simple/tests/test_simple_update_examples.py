"""The update examples (examples/network_update_examples.ttl): each one, its made-up names and values replaced by the
campus_small ones they stand for (`fictional.instantiate`) and run as execute_sparql_update runs it on the simple graph
of a faulty network, passes every check of a write, gives back the healthy simple graph, and becomes the device
commands that repair the network. As written, it passes the check of an update and names nothing of a lab.

The faults are those of KG_sparql_full's tests, the one each example repairs given by its `INSTANCES`, injected where
they happen: in the pipeline's graph, from which the simple graph is written as in an episode, and in the records of
the devices the compiler reads. What is judged is the simple graph the model would read, and the commands. `RESIDUE`
is what an example leaves different from the healthy graph: what it creates beside it."""
from __future__ import annotations

import re

import pytest

from sut.KG_sparql_full import index as index_module
from sut.KG_sparql_full import sparql
from sut.KG_sparql_full.graph_management import working_graph as wg
from sut.KG_sparql_full.sparql_llm.loaders.sparql_examples_loader import SparqlExamplesLoader
from sut.KG_sparql_full.tests.test_graph_compile import EXPECTED, RECORD_FAULTS, changes, compile_edit, records
from sut.KG_sparql_full.tests.fictional import instantiate, lab_terms_in
from sut.KG_sparql_full.tests.test_update_examples import INSTANCES, faulty
from sut.KG_sparql_full.verifications.structural.gate import StructuralGate
from sut.KG_sparql_simple import rdf
from sut.KG_sparql_simple.graph_management import translate as tr
from sut.KG_sparql_simple.graph_management import write_policy as wp
from sut.KG_sparql_simple.verifications.structural import shacl
from sut.KG_sparql_simple.vocabulary import SIMPLE

#: What an example leaves different from the healthy simple graph, by the fault it repairs: the objects and parts of
#: the triples it differs by.
RESIDUE = {
    "rule_copy_sibling": {"d:firewall:ruleset:TRUST-DMZ", "d:firewall:ruleset:TRUST-DMZ:rule:25"},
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


def test_every_example_has_its_fault_and_loads_as_an_update():
    loaded = examples()
    assert sorted(loaded) == sorted(INSTANCES)
    assert all(meta["doc_type"] == index_module.UPDATES and meta["query_type"] in
               ("Modify", "InsertData", "DeleteData", "DeleteWhere") for meta in loaded.values())


@pytest.mark.parametrize("name", sorted(INSTANCES))
def test_the_example_as_written_passes_the_check_and_names_no_lab(name, healthy):
    """What the model reads: a valid update, in the simple ontology's terms, with no node, address or zone of a lab."""
    meta = examples()[name]
    checked = sparql.check_update(meta["answer"], sparql.schema_for_validation(healthy, SIMPLE), SIMPLE)
    assert checked.refusal is None and checked.warnings == [], (checked.refusal, checked.warnings)
    assert lab_terms_in(meta["answer"] + " " + meta["question"]) == set()


@pytest.mark.parametrize("name", sorted(INSTANCES))
def test_the_example_repairs_its_fault_and_passes_every_check(name, pipeline, healthy, gate):
    update = instantiate(examples()[name]["answer"])
    fault = INSTANCES[name]
    source = tr.Source(faulty(pipeline, fault))
    after, problems = edit(source, update)
    assert problems == []
    # Every object it names is in the graph or created by it.
    named = set(re.findall(r"(?<![\w<])(d:[^\s;,)]*[^\s;,).])", update))
    assert named - shown(set(source.simple.subjects()) | set(after.subjects())) == set()

    differs = set(after) ^ set(healthy)
    assert shown(subject for subject, _, _ in differs) == RESIDUE.get(fault, set())
    if differs:
        verdict = gate.judge(after)
        assert verdict.checked and verdict.new == (), [item.message for item in verdict.new]

    translated = tr.translate(source, after)
    assert translated.problems == []
    if fault in EXPECTED:
        data = records()
        RECORD_FAULTS[fault](data)
        compiled = compile_edit(source.full, translated.full, data)
        assert compiled.plan.unrepresentable == [], [(item.iri, item.why) for item in compiled.plan.unrepresentable]
        assert changes(compiled.plan) == EXPECTED[fault]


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
