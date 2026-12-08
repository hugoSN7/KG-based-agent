"""KG_sparql_simple: the graph in the simple ontology, loaded in GraphDB and read in SPARQL.

What differs from KG_sparql_full is tested here: the graph written in RDF in the simple ontology, its vocabulary, its
query examples, the graph's message and the repository. The rest is KG_sparql_full's, tested there. A fake ANI and a
scripted model as KG_sparql_full's tests have them; the pipeline stood in for by the healthy campus_small Turtle,
GraphDB by an rdflib graph, fastembed by a bag of words (conftest)."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import rdflib
from rdflib import RDF
from rdflib.compare import isomorphic

from sut.KG_full_context import graph as full_graph
from sut.KG_full_context.agent import superseded
from sut.KG_simple_context import simple
from sut.KG_sparql_full import index as index_module
from sut.KG_sparql_full import sparql
from sut.KG_sparql_full.sparql_llm.loaders.sparql_examples_loader import SparqlExamplesLoader
from sut.KG_sparql_full.tests.test_kg_sparql_full import FakeANI, SUBMIT, TASK, WRITE, answer_of, call, model_replying
from sut.KG_sparql_full.tests.test_kg_sparql_full import port_down, rows, sent

import sut.KG_sparql_simple as subject
from sut.KG_sparql_simple import agent as agent_module
from sut.KG_sparql_simple import rdf
from sut.KG_sparql_simple.vocabulary import SIMPLE

KGSparqlSimpleAgent, KGSparqlSimpleConfig = subject.KGSparqlSimpleAgent, subject.KGSparqlSimpleConfig
KGSparqlSimpleANIAdapter = agent_module.KGSparqlSimpleANIAdapter
ROOT = Path(__file__).resolve().parents[3]
S = rdflib.Namespace(rdf.SIMPLE_NS)

#: The examples that find nothing on the healthy campus_small (an ASK: answer false). Each finds something on the
#: graph `CHANGES` makes of it, and they were run on 325 graphs of past runs when they were written.
EMPTY_ON_CAMPUS_SMALL = {"interfaces_not_up", "ask_interface_not_up", "discard_routes", "blocking_rules",
                         "detached_rulesets", "hook_policies", "mlag_settings", "mlag_ids"}

PORT_STATUS = "SELECT ?status WHERE { d:firewall:eth1 :admin_status|:admin_status_L1 ?status }"


@pytest.fixture(scope="module")
def healthy() -> rdflib.Graph:
    return sparql.read_turtle(rdf.HEALTHY)


@pytest.fixture
def builds(monkeypatch, turtle_build):
    """The pipeline stood in for: the healthy Turtle before the first turn, then with firewall eth1 down."""
    state = SimpleNamespace(asked=[])

    def fake(adapter, directory, source):
        state.asked.append((Path(directory), source))
        turtle_build(Path(directory), None if len(state.asked) == 1 else port_down)
        nodes, triples = full_graph.graph_nodes(Path(directory))
        return nodes, {"ok": True, "graph_nodes": len(nodes), "triples": triples, "directory": str(directory),
                       "seconds": 1.5}

    monkeypatch.setattr(KGSparqlSimpleANIAdapter, "build_turtle", staticmethod(fake))
    return state


def run(tmp_path, store, index, *messages, **config):
    model = model_replying(*messages)
    agent = KGSparqlSimpleAgent(KGSparqlSimpleConfig(artifact_directory=str(tmp_path), **config), ani=FakeANI(),
                                model=model, graphdb=store.client(agent_module.DEFAULT_REPOSITORY), index=index)
    return json.loads(agent.invoke(json.dumps(TASK))), model


# --- the graph in RDF ------------------------------------------------------------------------

def test_the_healthy_graph_is_the_pipelines_written_in_the_simple_ontology(healthy):
    """examples/campus_small_healthy is `python -m sut.KG_sparql_simple.rdf`'s: written again, it is the same."""
    assert isomorphic(healthy, rdf.healthy_graph())


def test_every_object_is_a_node_at_its_id_typed_and_keyed(healthy):
    nodes, _triples = full_graph.graph_nodes(sparql.HEALTHY)
    objects = simple.simplify(nodes).objects
    assert len(objects) == len(set(healthy.subjects(S.id, None))) == 92
    for obj in objects:
        node = rdf.iri(obj["id"])
        assert (node, S.id, rdflib.Literal(obj["id"])) in healthy
        # A node no object takes in may have several types of the graph's own (an AddressObject and NetworkGroup).
        for kind in obj["type"] if isinstance(obj["type"], list) else [obj["type"]]:
            assert (node, RDF.type, S[kind] if S[kind] in rdf.tbox().objects else
                    rdflib.URIRef(rdf.NM_NS + kind)) in healthy


def test_an_id_is_written_as_a_prefixed_name_a_query_can_hold(healthy):
    """Every object's IRI is `d:<local>` in a result, and that prefixed name finds the object in a query."""
    for obj_id in {str(value) for value in healthy.objects(None, S.id)}:
        written = sparql.compact(str(rdf.iri(obj_id)), SIMPLE)
        assert written.startswith("d:"), written
        checked = sparql.check(f'ASK {{ {written} :id "{obj_id}" }}', sparql.base_schema(SIMPLE), SIMPLE)
        assert checked.refusal is None and healthy.query(checked.sent).askAnswer, obj_id


@pytest.mark.parametrize("object_id, local", [
    ("firewall:eth1.100", "firewall:eth1.100"),
    ("firewall:route:0.0.0.0/0 via 10.0.3.1", "firewall:route:0.0.0.0%2F0%20via%2010.0.3.1"),
    ("firewall:nat:100 (KG trust->untrust)", "firewall:nat:100%20%28KG%20trust-%3Euntrust%29"),
    ("-lead", "%2Dlead"), ("end.", "end%2E"), ("café~", "caf%C3%A9%7E"),
])
def test_an_id_keeps_in_its_iri_what_a_prefixed_name_keeps(object_id, local):
    assert rdf.local(object_id) == local


def test_a_reference_is_an_iri_and_a_part_a_typed_blank_node(healthy):
    eth = rdf.iri("firewall:eth1.100")
    assert (eth, S.zone, rdf.iri("firewall:zone:TRUST")) in healthy
    assert (eth, S.bound_to, rdf.iri("firewall:eth1")) in healthy
    [rule] = [rule for rule in healthy.objects(rdf.iri("firewall:ruleset:TRUST-DMZ"), S.rules)
              if (rule, S.order, rdflib.Literal(10)) in healthy]
    assert isinstance(rule, rdflib.BNode) and (rule, RDF.type, S.Rule) in healthy


def test_what_the_ontology_does_not_declare_is_kept_in_nm(healthy):
    kept = rdflib.URIRef(rdf.NM_NS + "addr_prefix")
    assert set(healthy.subjects(kept, None)) and all(
        (subject, RDF.type, rdflib.URIRef(rdf.NM_NS + "AddressObject")) in healthy
        or (subject, RDF.type, rdflib.URIRef(rdf.NM_NS + "NetworkGroup")) in healthy
        for subject in healthy.subjects(kept, None))


# --- the vocabulary, the schema and the examples -----------------------------------------------

def test_the_schema_is_the_simple_ontologys_with_its_parts_and_the_comments_are_its():
    schema = sparql.base_schema(SIMPLE)
    for cls in simple.CLASSES:
        assert rdf.SIMPLE_NS + "id" in schema[rdf.SIMPLE_NS + cls], cls
    assert rdf.SIMPLE_NS + "vrf_type" in schema[rdf.SIMPLE_NS + "VRF"]  # the ontology's, campus_small has none
    assert schema[rdf.SIMPLE_NS + "Rule"][rdf.SIMPLE_NS + "order"] == [str(rdflib.XSD.integer)]
    assert schema[rdf.SIMPLE_NS + "Interface"][rdf.SIMPLE_NS + "zone"] == [rdf.SIMPLE_NS + "Zone"]
    assert SIMPLE.class_comments["Device"].startswith("A network device")
    assert set(SIMPLE.class_comments) >= {*simple.CLASSES, "Rule", "Application", "VRF"}


def test_a_key_a_type_does_not_carry_is_a_warning_and_the_prefixes_are_declared():
    checked = sparql.check("SELECT ?i WHERE { ?i a :Interface ; :device d:firewall ; :fw_order ?o }",
                           sparql.base_schema(SIMPLE), SIMPLE)
    assert checked.sent.startswith(f"PREFIX : <{rdf.SIMPLE_NS}>\nPREFIX d: <{rdf.DATA_NS}>")
    [warning] = checked.errors
    assert "`:Interface`" in warning and "`:fw_order`" in warning


def test_results_write_objects_in_d_keys_in_the_colon_and_parts_as_blank_nodes(healthy):
    checked = sparql.check("SELECT ?route ?interface ?rule WHERE { ?route a :Route ; :device d:firewall ; "
                           ':destination "0.0.0.0/0" ; :interface ?interface . '
                           "OPTIONAL { d:firewall:ruleset:TRUST-DMZ :rules ?rule } } LIMIT 1",
                           sparql.base_schema(SIMPLE), SIMPLE)
    answer = json.loads(healthy.query(checked.sent).serialize(format="json"))
    [[route, interface, rule]] = json.loads(sparql.format_results("SELECT", answer, None, vocabulary=SIMPLE).text)["rows"]
    assert route == "d:firewall:route:0.0.0.0%2F0%20via%20192.168.122.1" and interface == "d:firewall:eth6"
    assert rule.startswith("_:")


def examples() -> list[dict]:
    return [doc.metadata for doc in SparqlExamplesLoader(sparql.ENDPOINT, str(SIMPLE.examples_file)).load()]


def test_the_examples_load_as_sparql_llm_loads_them():
    loaded = examples()
    assert len(loaded) >= 30
    assert {item["query_type"] for item in loaded} == {"SelectQuery", "AskQuery", "DescribeQuery"}
    assert all(item["iri"].startswith(SIMPLE.example_iri) and item["question"] for item in loaded)
    assert EMPTY_ON_CAMPUS_SMALL <= {item["iri"][len(SIMPLE.example_iri):] for item in loaded}


def found(graph: rdflib.Graph, query: str) -> bool | int:
    result = graph.query(query)
    # An ASK's result is one boolean; a DESCRIBE's iterates its triples. Not len(result): an aggregate that finds
    # nothing has one empty binding, which len counts and iterating skips.
    return result.askAnswer if result.type == "ASK" else len(list(result))


@pytest.mark.parametrize("example", examples(), ids=lambda item: item["iri"].rsplit(":", 1)[-1])
def test_every_example_passes_the_check_and_runs_on_the_healthy_graph(example, healthy):
    checked = sparql.check(example["answer"], sparql.schema_for_validation(healthy, SIMPLE), SIMPLE)
    assert checked.refusal is None and checked.errors == [] and checked.fixed_query is None
    assert checked.form == sparql.FORMS[example["query_type"]]
    name = example["iri"].rsplit(":", 1)[-1]
    assert (not found(healthy, checked.sent)) == (name in EMPTY_ON_CAMPUS_SMALL)


def _down(graph):
    graph.set((rdf.iri("firewall:eth1"), S.admin_status, rdflib.Literal("down")))


def _discard(graph):
    graph.set((rdf.iri("wan-edge:route:10.1.0.0/24 via N/A"), S.discard, rdflib.Literal(True)))


def _drop(graph):
    rule = next(iter(graph.objects(rdf.iri("firewall:ruleset:TRUST-DMZ"), S.rules)))
    graph.set((rule, S.action, rdflib.Literal("drop")))


def _detached(graph):
    graph.remove((rdf.iri("firewall:ruleset:TRUST-DMZ"), S.applied, None))


def _hook(graph):
    use = rdflib.BNode()
    graph.add((rdf.iri("firewall:ruleset:LOCAL-OUT"), S.applied, use))
    graph.add((use, RDF.type, S.Application))
    graph.add((use, S.table, rdflib.Literal("filter")))
    graph.add((use, S.at, rdf.iri("firewall")))


def _mlag(graph):
    mlag = rdflib.BNode()
    graph.add((rdf.iri("switch-access-1"), S.mlag, mlag))
    graph.add((mlag, RDF.type, S.MLAG))
    graph.add((mlag, S.domain, rdflib.Literal("campus")))
    graph.add((rdf.iri("switch-access-1:Ethernet1"), S.mlag_id, rdflib.Literal("10")))


CHANGES = {"interfaces_not_up": _down, "ask_interface_not_up": _down, "discard_routes": _discard,
           "blocking_rules": _drop, "detached_rulesets": _detached, "hook_policies": _hook,
           "mlag_settings": _mlag, "mlag_ids": _mlag}


@pytest.mark.parametrize("name", sorted(EMPTY_ON_CAMPUS_SMALL))
def test_an_example_that_finds_nothing_on_campus_small_finds_what_it_looks_for(name, healthy):
    [example] = [item for item in examples() if item["iri"].endswith(f":{name}")]
    changed = rdflib.Graph()
    for triple in healthy:
        changed.add(triple)
    CHANGES[name](changed)
    assert found(changed, sparql.check(example["answer"], sparql.base_schema(SIMPLE), SIMPLE).sent)


# --- the index ----------------------------------------------------------------------------

def test_the_index_holds_every_example_and_a_shape_for_every_type(simple_index):
    assert simple_index.state["examples"] == len(examples())
    shapes = [doc for doc in simple_index.documents() if doc.metadata["doc_type"] == index_module.CLASSES]
    assert {doc.metadata["iri"] for doc in shapes} == set(sparql.base_schema(SIMPLE))
    rule = next(doc.metadata["answer"] for doc in shapes if doc.metadata["iri"] == rdf.SIMPLE_NS + "Rule")
    assert ":order xsd:integer" in rule and "rdfs:label" not in rule


def test_a_search_finds_the_example_of_its_question(simple_index):
    [first, *_] = simple_index.search(["The rules of one firewall ruleset in fw_order"], index_module.EXAMPLES, 3)
    assert index_module.document_id(first, SIMPLE) == "example:ruleset_rules"


# --- the episode ----------------------------------------------------------------------------

def test_the_tools_are_kg_sparql_fulls_with_the_simple_ontologys_words(tmp_path):
    adapter = KGSparqlSimpleANIAdapter(FakeANI(), task=TASK, artifact_directory=tmp_path)
    tools = {item.name: item for item in adapter.tools()}
    assert list(tools) == list(agent_module.TOOLS)
    assert "(:, d, nm, rdf, rdfs, owl, xsd)" in tools["execute_sparql_query"].description
    assert ":id of a :Device" in json.dumps(tools["update_object"].args_schema.model_json_schema())


def test_the_prompt_reads_the_graph_in_sparql_in_the_simple_ontology():
    prompt = (ROOT / "sut" / "KG_sparql_simple" / "prompts" / "default.txt").read_text()
    assert "# Reading the graph" in prompt and "# Ontology" in prompt
    assert all(namespace in prompt for namespace in (rdf.SIMPLE_NS, rdf.DATA_NS, rdf.NM_NS))
    assert all(f"- {cls}:" in prompt for cls in simple.CLASSES)
    assert not any(name in prompt for name in ("get_running_config", "get_state", "get_object", "get_topology"))


def test_the_simple_graph_is_loaded_before_the_first_turn(tmp_path, store, simple_index, builds):
    report, model = run(tmp_path, store, simple_index, call("execute_sparql_query", 0, sparql_query=PORT_STATUS),
                        SUBMIT)
    first = sent(model, 0)
    assert [(kind, message_id) for kind, _content, message_id in first[1:]] == [
        ("human", "knowledge_graph_0"), ("human", agent_module.RETRIEVED_ID)]
    graph_message = first[1][1]
    record = report["execution"]["knowledge_graph_before_first_turn"]
    loaded = record["graphdb"]
    assert loaded["ok"] is True and loaded["triples"] == len(sparql.read_turtle(rdf.HEALTHY)) == record["ontology"]["triples"]
    assert record["ontology"]["objects"] == 92 and record["ontology"]["objects_by_type"]["Device"] == 10
    assert graph_message.startswith(agent_module.GRAPH_HEADER)
    assert f": 92 objects, {loaded['triples']} triples." in graph_message
    assert f"{agent_module.DEVICES_LEAD}dns-access-4, dns-dmz, firewall," in graph_message
    # The repository holds the simple graph, not the pipeline's.
    assert isomorphic(store.graphs[agent_module.DEFAULT_REPOSITORY], sparql.read_turtle(rdf.HEALTHY))
    built = Path(record["directory"]) / rdf.BUILT_FOLDER / rdf.HEALTHY_FILE
    assert built.is_file() and "kg_sparql_simple" in str(built)
    answer = json.loads(answer_of(model, 1, 0))
    assert answer["ok"] is True and answer["results"]["rows"] == [["up"]]
    [row] = rows(report)
    assert row["sparql"]["repository"] == agent_module.DEFAULT_REPOSITORY and row["sparql"]["graph_version"] == 0


def test_a_change_reloads_the_rebuilt_graph_in_the_simple_ontology(tmp_path, store, simple_index, builds):
    report, model = run(tmp_path, store, simple_index, call("update_object", 0, **WRITE),
                        call("execute_sparql_query", 1, sparql_query=PORT_STATUS), SUBMIT)
    assert json.loads(answer_of(model, 2, 1))["results"]["rows"] == [["down"]]
    later = {message_id: content for _kind, content, message_id in sent(model, 2)}
    assert later["knowledge_graph_0"] == superseded(agent_module.BUILT_BEFORE_FIRST_TURN, ["update_object"])
    assert "92 objects" in later["knowledge_graph_1"] and "Every query reads this graph from now on." in later[
        "knowledge_graph_1"]
    [rebuild] = report["execution"]["knowledge_graph_after_changes"]
    assert rebuild["graphdb"]["ok"] is True and rebuild["ontology"]["objects"] == 92


def test_a_graph_that_cannot_be_written_in_the_simple_ontology_is_said(tmp_path, store, simple_index, builds,
                                                                      monkeypatch):
    monkeypatch.setattr(rdf, "simple_graph", lambda nodes: (_ for _ in ()).throw(ValueError("no Device")))
    report, model = run(tmp_path, store, simple_index, call("execute_sparql_query", 0, sparql_query=PORT_STATUS),
                        SUBMIT)
    assert "could not be written in the simple ontology: ValueError: no Device" in sent(model, 0)[1][1]
    answer = json.loads(answer_of(model, 1, 0))
    assert answer["ok"] is False and "not loaded" in answer["error"] and store.queries() == []


def test_it_reads_its_own_settings_and_defaults_to_its_own_repository(monkeypatch):
    assert KGSparqlSimpleConfig().graphdb_repository == "network-kg-sparql-simple"
    assert Path(KGSparqlSimpleConfig().index_directory) == agent_module.INDEX_DIRECTORY
    monkeypatch.setenv("KG_SPARQL_SIMPLE_GRAPHDB_REPOSITORY", "elsewhere")
    monkeypatch.setenv("KG_SPARQL_SIMPLE_QUERY_SECONDS", "5")
    monkeypatch.setenv("KG_SPARQL_FULL_GRAPHDB_REPOSITORY", "not-this-one")
    config = KGSparqlSimpleConfig.from_env()
    assert (config.graphdb_repository, config.query_seconds) == ("elsewhere", 5.0)
    assert KGSparqlSimpleAgent.identity == "KG_sparql_simple"
