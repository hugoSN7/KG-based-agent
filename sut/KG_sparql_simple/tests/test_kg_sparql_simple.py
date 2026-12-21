"""KG_sparql_simple: the graph in the simple ontology, loaded in GraphDB and read in SPARQL.

What differs from KG_sparql_full is tested here: the graph written in RDF in the simple ontology, its vocabulary, its
query examples, the graph's message and the repository. Its writes are in test_simple_write_policy.py,
test_simple_update_examples.py, test_simple_structural_gate.py and test_simple_graph_only_episodes.py. The rest is
KG_sparql_full's, tested there. A fake ANI and a
scripted model as KG_sparql_full's tests have them; the pipeline stood in for by the healthy campus_small Turtle,
GraphDB by an rdflib graph, fastembed by a bag of words (conftest)."""
from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
import rdflib
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from rdflib import RDF
from rdflib.compare import isomorphic

from sut.KG_full_context import graph as full_graph
from sut.KG_full_context.agent import superseded
from sut.KG_sparql_full import index as index_module
from sut.KG_sparql_full import sparql
from sut.KG_sparql_full.sparql_llm.loaders.sparql_examples_loader import SparqlExamplesLoader
from sut.KG_sparql_full.tests.test_graph_only_episodes import LabANI, apply
from sut.KG_sparql_full.tests.test_kg_sparql_full import FakeANI, SUBMIT, TASK, answer_of, call, model_replying
from sut.KG_sparql_full.tests.test_kg_sparql_full import checked_within, port_down, rows, sent
from sut.KG_sparql_full.tests.fictional import instantiate, lab_terms_in
from sut.KG_sparql_full.verifications.content import shared_labels

import sut.KG_sparql_simple as subject
from sut.KG_sparql_simple import agent as agent_module
from sut.KG_sparql_simple import rdf, simple
from sut.KG_sparql_simple.verifications.structural import shacl
from sut.KG_sparql_simple.vocabulary import SIMPLE

KGSparqlSimpleAgent, KGSparqlSimpleConfig = subject.KGSparqlSimpleAgent, subject.KGSparqlSimpleConfig
KGSparqlSimpleANIAdapter = agent_module.KGSparqlSimpleANIAdapter
ROOT = Path(__file__).resolve().parents[3]
S = rdflib.Namespace(rdf.SIMPLE_NS)

#: The examples that find nothing on the healthy campus_small: what they look for, an MLAG pair, campus_small has
#: not. Each finds something on the graph `CHANGES` makes of it. Since 2026-12-18 no example looks for a fault.
EMPTY_ON_CAMPUS_SMALL = {"mlag_settings", "mlag_ids"}

PORT_STATUS = "SELECT ?status WHERE { d:firewall:eth1 :admin_status|:admin_status_L1 ?status }"
#: The objects of the healthy campus_small in the simple ontology: 15 devices (5 of them the inventory's user
#: endpoints), 33 interfaces, 29 routes (12 of them connected), 6 zones, 11 rulesets, 2 NAT rules, 4 DHCP pools, 8 QoS
#: rules, and one object of the graph's own type.
OBJECTS = 109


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
    nodes, _triples = full_graph.graph_nodes(rdf.PIPELINE_HEALTHY)
    objects = simple.simplify(nodes).objects
    assert len(objects) == len(set(healthy.subjects(S.id, None))) == OBJECTS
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
    ("firewall:route:default:0.0.0.0/0", "firewall:route:default:0.0.0.0%2F0"),
    ("firewall:nat:100 (KG trust->untrust)", "firewall:nat:100%20%28KG%20trust-%3Euntrust%29"),
    ("-lead", "%2Dlead"), ("end.", "end%2E"), ("café~", "caf%C3%A9%7E"),
])
def test_an_id_keeps_in_its_iri_what_a_prefixed_name_keeps(object_id, local):
    assert rdf.local(object_id) == local


def test_a_reference_is_an_iri_and_a_part_a_typed_node_named_after_its_object(healthy):
    eth = rdf.iri("firewall:eth1.100")
    assert (eth, S.zone, rdf.iri("firewall:zone:TRUST")) in healthy
    assert (eth, S.bound_to, rdf.iri("firewall:eth1")) in healthy
    [rule] = [rule for rule in healthy.objects(rdf.iri("firewall:ruleset:TRUST-DMZ"), S.rules)
              if (rule, S.order, rdflib.Literal(10)) in healthy]
    assert rule == rdf.iri("firewall:ruleset:TRUST-DMZ:rule:10") and (rule, RDF.type, S.Rule) in healthy
    # A part has no id: it is no object. And a write can name every node, since none is blank.
    parts = {part for key in rdf.tbox().records for part in healthy.objects(None, key)}
    assert parts and not any((part, S.id, None) in healthy for part in parts)
    assert not any(isinstance(term, rdflib.BNode) for triple in healthy for term in triple)
    for holder, key, part in ((h, k, p) for k in rdf.tbox().records for h, p in healthy.subject_objects(k)):
        assert str(part).startswith(f"{holder}:"), (holder, key, part)


def test_the_pools_of_one_shared_network_are_each_linked_to_their_service():
    """A shared network with two subnets is two pools of one name on the device: the DHCP service names each."""
    base = rdflib.Namespace(rdf.NM_NS)
    pipeline = sparql.read_turtle(rdf.PIPELINE_HEALTHY)
    pipeline.set((base.DHCPPool_firewall_KG_VLAN_110_10_0_1_0_24, rdflib.RDFS.label, rdflib.Literal("KG_VLAN_100")))
    _simplified, graph = rdf.simple_graph(full_graph.rdf_nodes(pipeline))
    pools = set(graph.objects(rdf.iri("firewall:service:DHCP"), S.pools))
    assert pools == set(graph.subjects(RDF.type, S.DHCPPool)) and len(pools) == 4
    assert rdf.iri("firewall:dhcp:KG_VLAN_100 #2") in pools


def test_what_the_ontology_does_not_declare_is_kept_in_nm(healthy):
    kept = rdflib.URIRef(rdf.NM_NS + "addr_prefix")
    assert set(healthy.subjects(kept, None)) and all(
        (subject, RDF.type, rdflib.URIRef(rdf.NM_NS + "AddressObject")) in healthy
        or (subject, RDF.type, rdflib.URIRef(rdf.NM_NS + "NetworkGroup")) in healthy
        for subject in healthy.subjects(kept, None))


# --- simpleV2 ----------------------------------------------------------------------------------

def test_the_user_endpoints_are_inventory_devices_with_their_cabled_interfaces(healthy):
    """The lab's declared topology gives each user endpoint a Device with :fact_kind "inventory", no OS, and its
    cabled interfaces; the devices whose configuration was read have no :fact_kind."""
    inventory = {str(node) for node in healthy.subjects(S.fact_kind, rdflib.Literal("inventory"))}
    assert inventory == {str(rdf.iri(name)) for name in
                         ("external1", "host-access-1", "host-access-2", "host-access-3", "host-access-4")}
    assert all((rdflib.URIRef(node), S.os, None) not in healthy for node in inventory)
    assert (rdf.iri("host-access-1:eth1"), S.cabled_to, rdf.iri("switch-access-1:Ethernet3")) in healthy
    assert (rdf.iri("switch-access-1:Ethernet3"), S.cabled_to, rdf.iri("host-access-1:eth1")) in healthy
    assert simple.device_names(simple.simplify(full_graph.graph_nodes(rdf.PIPELINE_HEALTHY)[0]).objects) == [
        "dns-access-4", "dns-dmz", "firewall", "router-wan", "sftp-dmz", "srv-site", "switch-access-1",
        "switch-access-2", "wan-edge", "web-dmz"]


def test_a_route_is_named_by_its_vrf_and_destination_and_a_connected_one_by_its_exit():
    """A route's id is <device>:route:<vrf>:<destination>, never its next hop; a connected route names its exit
    interface and has no next hop."""
    healthy = sparql.read_turtle(rdf.HEALTHY)
    ids = [str(value) for route in healthy.subjects(RDF.type, S.Route) for value in healthy.objects(route, S.id)]
    assert len(ids) == 29 and not any(" via " in value for value in ids)
    connected = rdf.iri("firewall:route:default:10.0.0.0/24")
    assert (connected, S.protocol, rdflib.Literal("connected")) in healthy
    assert (connected, S.interface, rdf.iri("firewall:eth1.100")) in healthy
    assert (connected, S.next_hop, None) not in healthy
    default = rdf.iri("firewall:route:default:0.0.0.0/0")
    assert (default, S.next_hop, rdflib.Literal("192.168.122.1")) in healthy


def test_the_new_device_keys_are_typed_as_the_ontology_ranges_them(healthy):
    """:arp_observed_at and :mac_observed_at are xsd:dateTime, :ip_forwarding a boolean; ForwardingL3 is no
    process any more."""
    firewall, switch = rdf.iri("firewall"), rdf.iri("switch-access-1")
    [read_at] = healthy.objects(firewall, S.arp_observed_at)
    assert read_at.datatype == rdflib.XSD.dateTime and read_at == next(healthy.objects(firewall, S.mac_observed_at))
    assert (firewall, S.ip_forwarding, rdflib.Literal(True)) in healthy
    assert (switch, S.ip_forwarding, rdflib.Literal(False)) in healthy
    assert (None, S.processes, rdflib.Literal("ForwardingL3")) not in healthy
    schema = sparql.base_schema(SIMPLE)[rdf.SIMPLE_NS + "Device"]
    assert schema[rdf.SIMPLE_NS + "arp_observed_at"] == [str(rdflib.XSD.dateTime)]
    assert {rdf.SIMPLE_NS + key for key in ("fact_kind", "ip_forwarding", "mac_observed_at")} <= set(schema)


def test_simplev2_names_no_inverse():
    assert sparql.inverses(SIMPLE) == {}


def test_the_readers_query_that_never_came_back_is_checked_at_once():
    """The reader's query of sparql02 (2026-12-17, KG_sparql_simple_multiagent on disable_interface.m1) whose check
    never ended: `?pool` has two types and is its own :id, two ways back to itself at each step of the validation.
    It is warned as any query is: the type the graph has not, the keys a DHCPPool does not carry."""
    query = """SELECT DISTINCT ?pool ?name ?subnet ?gw ?dns_servers ?range_low ?range_high WHERE {
  ?pool a nm:NetworkGroup .
  ?pool :id ?pool ;
    :name ?name .
  OPTIONAL { ?pool nm:addr_prefix ?subnet }
  ?pool a :DHCPPool .
  OPTIONAL { ?pool :gateway ?gw }
  OPTIONAL { ?pool :dns_servers ?dns_servers }
  OPTIONAL { ?pool :range_low ?range_low }
  OPTIONAL { ?pool :range_high ?range_high }
}
ORDER BY ?name"""
    checked = checked_within(query, sparql.base_schema(SIMPLE), SIMPLE)
    assert checked.refusal is None and checked.form == "SELECT"
    assert "Recursion limit reached for subject ?pool in endpoint network-kg" in checked.errors
    assert any("`:DHCPPool`" in warning and "`nm:addr_prefix`" in warning for warning in checked.errors)


SHARED_ETH1 = "SELECT ?address WHERE { ?i a :Interface ; :name \"eth1\" ; :addresses ?address }"


@pytest.mark.parametrize("query, shared", [
    (SHARED_ETH1, 7),
    # Its device named: one interface matches.
    ("SELECT ?address WHERE { ?i :name \"eth1\" ; :device d:firewall ; :addresses ?address }", 0),
    # The interface selected: each row says which.
    ("SELECT ?i ?address WHERE { ?i :name \"eth1\" ; :addresses ?address }", 0),
    # A name one object carries.
    ("SELECT ?d WHERE { ?z a :Zone ; :name \"TRUST\" ; :device ?d }", 0),
])
def test_a_name_several_objects_share_is_said_with_the_device_that_keeps_one(healthy, query, shared):
    """KG_sparql_full's shared-label note, on the simple ontology's :name, the device kept by its :id."""
    checked = sparql.check(query, sparql.base_schema(SIMPLE), SIMPLE)
    found = shared_labels.shared_labels(checked.sent, healthy, SIMPLE.device_class, SIMPLE.names, SIMPLE.device_name)
    assert sum(len(item.nodes) for item in found) == shared
    if shared:
        note = agent_module._full.shared_label_note(found[0], SIMPLE)
        assert note.startswith('"eth1" is the name of 7 nodes this query matches (d:dns-access-4:eth1, ')
        assert note.endswith('Select ?i, or keep one of them (?i :device/:id "dns-access-4").')


def test_the_answer_says_when_rows_come_from_several_objects_of_one_name(tmp_path, store, simple_index, builds):
    report, model = run(tmp_path, store, simple_index, call("execute_sparql_query", 0, sparql_query=SHARED_ETH1),
                        SUBMIT)
    answer = json.loads(answer_of(model, 1, 0))
    assert answer["ok"] is True and answer["shared_label"].startswith('"eth1" is the name of 7 nodes')
    [row] = rows(report)
    assert row["sparql"]["shared_labels"] == [{"variable": "i", "label": "eth1", "nodes": 7}]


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


def test_results_write_objects_and_parts_in_d_and_keys_in_the_colon(healthy):
    checked = sparql.check("SELECT ?route ?interface ?rule WHERE { ?route a :Route ; :device d:firewall ; "
                           ':destination "0.0.0.0/0" ; :interface ?interface . '
                           "OPTIONAL { d:firewall:ruleset:TRUST-DMZ :rules ?rule } } LIMIT 1",
                           sparql.base_schema(SIMPLE), SIMPLE)
    answer = json.loads(healthy.query(checked.sent).serialize(format="json"))
    [[route, interface, rule]] = json.loads(sparql.format_results("SELECT", answer, None, vocabulary=SIMPLE).text)["rows"]
    assert route == "d:firewall:route:default:0.0.0.0%2F0" and interface == "d:firewall:eth6"
    assert rule.startswith("d:firewall:ruleset:TRUST-DMZ:rule:")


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
    """As written, with its made-up names and values, the example passes the check and names nothing of any lab of
    the bench; with campus_small's in their place (sut/KG_sparql_full/tests/fictional.py), it finds what it looks for
    there."""
    schema = sparql.schema_for_validation(healthy, SIMPLE)
    for text in (example["answer"], instantiate(example["answer"])):
        checked = sparql.check(text, schema, SIMPLE)
        assert checked.refusal is None and checked.errors == [] and checked.fixed_query is None
        assert checked.form == sparql.FORMS[example["query_type"]]
    assert lab_terms_in(example["answer"]) == set() and lab_terms_in(example["question"]) == set()
    name = example["iri"].rsplit(":", 1)[-1]
    assert (not found(healthy, checked.sent)) == (name in EMPTY_ON_CAMPUS_SMALL)


def _mlag(graph):
    mlag = rdflib.BNode()
    graph.add((rdf.iri("switch-access-1"), S.mlag, mlag))
    graph.add((mlag, RDF.type, S.MLAG))
    graph.add((mlag, S.domain, rdflib.Literal("campus")))
    graph.add((rdf.iri("switch-access-1:Ethernet1"), S.mlag_id, rdflib.Literal("10")))


CHANGES = {"mlag_settings": _mlag, "mlag_ids": _mlag}


@pytest.mark.parametrize("name", sorted(EMPTY_ON_CAMPUS_SMALL))
def test_an_example_that_finds_nothing_on_campus_small_finds_what_it_looks_for(name, healthy):
    [example] = [item for item in examples() if item["iri"].endswith(f":{name}")]
    changed = rdflib.Graph()
    for triple in healthy:
        changed.add(triple)
    CHANGES[name](changed)
    assert found(changed, sparql.check(instantiate(example["answer"]), sparql.base_schema(SIMPLE), SIMPLE).sent)


# --- the index ----------------------------------------------------------------------------

def test_the_index_holds_every_example_and_a_shape_for_every_type(simple_index):
    assert simple_index.state["examples"] == len(examples())
    shapes = [doc for doc in simple_index.documents() if doc.metadata["doc_type"] == index_module.CLASSES]
    assert {doc.metadata["iri"] for doc in shapes} == set(sparql.base_schema(SIMPLE))
    rule = next(doc.metadata["answer"] for doc in shapes if doc.metadata["iri"] == rdf.SIMPLE_NS + "Rule")
    assert ":order xsd:integer" in rule and "rdfs:label" not in rule


def test_a_search_finds_the_example_of_its_question(simple_index):
    [first, *_] = simple_index.search(["The rules of one ruleset in their order"], index_module.EXAMPLES, 3)
    assert index_module.document_id(first, SIMPLE) == "example:ruleset_rules"


# --- the episode ----------------------------------------------------------------------------

def test_the_tools_are_kg_sparql_fulls_with_the_simple_ontologys_words(tmp_path):
    adapter = KGSparqlSimpleANIAdapter(FakeANI(), task=TASK, artifact_directory=tmp_path)
    tools = {item.name: item for item in adapter.tools()}
    assert list(tools) == list(agent_module.TOOLS)
    assert "(:, d, nm, rdf, rdfs, owl, xsd)" in tools["execute_sparql_query"].description
    assert not {"update_config", "update_object", "rollback_config"} & set(tools)
    assert adapter.graph_writes is True and adapter.validate_shapes is shacl.validate
    # What a write must give is said in the simple ontology's keys.
    assert ":device and the IRI of its id" in tools["execute_sparql_update"].description
    assert not any(name in item.description for item in tools.values() for name in ("factKind", "rdfs:label\"", ":fw_"))


def test_the_retrieval_before_the_first_turn_searches_every_form(tmp_path, simple_index):
    """KG_sparql_full keeps the SELECT examples only since its 3.1.0."""
    adapter = KGSparqlSimpleANIAdapter(FakeANI(), task={
        **TASK, "intent": "Yes or no: is one device cabled to another?"}, artifact_directory=tmp_path)
    adapter.index = simple_index
    adapter.retrieved_message()
    assert adapter.retrieval["ok"] is True
    assert "example:ask_devices_cabled" in [doc["id"] for doc in adapter.retrieval["documents"]]


def test_the_prompt_reads_the_graph_in_sparql_in_the_simple_ontology():
    prompt = (ROOT / "sut" / "KG_sparql_simple" / "prompts" / "default.txt").read_text()
    assert "# Reading the graph" in prompt and "# Ontology" in prompt
    assert all(namespace in prompt for namespace in (rdf.SIMPLE_NS, rdf.DATA_NS, rdf.NM_NS))
    assert all(f"- {cls}:" in prompt for cls in simple.CLASSES)
    assert not any(name in prompt for name in ("get_running_config", "get_state", "get_object", "get_topology"))


def test_the_prompt_changes_the_graph_then_applies_it():
    """KG_sparql_full's steps, word for word; the rules of an update are the simple ontology's."""
    prompt = (ROOT / "sut" / "KG_sparql_simple" / "prompts" / "default.txt").read_text()
    full = (ROOT / "sut" / "KG_sparql_full" / "prompts" / "default.txt").read_text()
    [section, theirs] = [text.split("\n# Changing the graph\n", 1)[1].split("\n# ", 1)[0] for text in (prompt, full)]

    def steps(text):
        return [line for line in text.splitlines() if re.match(r"\d\. ", line)]

    assert len(steps(section)) == 7 and steps(section) == steps(theirs)
    rules = section.split("\nAn update:\n", 1)[1]
    assert all(key in rules for key in ("`:id`", "`:device`", ":rules", "`:ip_forwarding`", "`:admin_status`"))
    # Nothing of the pipeline's ontology, nor of the device tools it had before 3.0.0.
    assert not any(name in prompt for name in (":factKind", ":ipForwarding", ":routingAdminStatus", "update_config",
                                               "update_object", "rollback_config", "blank nodes", "`_:id`"))
    assert "never applied to the network is sent back once" in prompt.split("\n# Finish\n", 1)[1]


def test_every_past_turn_goes_back_with_its_reasoning(tmp_path):
    """KG_sparql_full 3.2.0's, inherited: a thinking model's conclusions are in its reasoning alone."""
    config = KGSparqlSimpleConfig(model="openrouter/qwen/qwen3.5-9b", api_base="http://127.0.0.1:9/v1", api_key="k",
                                  artifact_directory=str(tmp_path), index_directory=str(tmp_path / "index"))
    agent = KGSparqlSimpleAgent(config, ani=FakeANI(), index=object())
    history = [HumanMessage("repair")]
    for number in range(8):
        history += [AIMessage("", additional_kwargs={"reasoning_content": f"think {number}"},
                              tool_calls=[{"name": "execute_sparql_query", "args": {}, "id": f"c{number}"}]),
                    ToolMessage("{}", tool_call_id=f"c{number}")]
    dicts, _params = agent._model()._create_message_dicts(history, None)
    assert [item.get("reasoning") for item in dicts if item["role"] == "assistant"] == [
        f"think {number}" for number in range(8)]


def test_the_prompt_names_every_key_the_ontology_declares():
    """The # Ontology section is written by hand: each key of simpleV2 is in it, or, spelled otherwise there, in
    # Reading the graph (`:vrf_type`, `:arp_type`, the per-layer keys)."""
    prompt = (ROOT / "sut" / "KG_sparql_simple" / "prompts" / "default.txt").read_text()
    ontology = prompt.split("\n# Ontology\n", 1)[1].split("\n# ", 1)[0]
    reading = prompt.split("\n# Reading the graph\n", 1)[1].split("\n# ", 1)[0]
    written = set(re.findall(r"`:?([A-Za-z0-9_]+)`", ontology)) | set(re.findall(r"`:([A-Za-z0-9_]+)`", reading))
    keys = {str(prop)[len(rdf.SIMPLE_NS):] for props in rdf.tbox().keys.values() for prop in props}
    assert keys - written == set()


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
    assert record["ontology"]["objects"] == OBJECTS and record["ontology"]["objects_by_type"]["Device"] == 15
    assert graph_message.startswith(agent_module.GRAPH_HEADER)
    assert f": {OBJECTS} objects, {loaded['triples']} triples." in graph_message
    # The devices whose configuration was read; the user endpoints, inventory Devices, are said apart.
    assert f"{agent_module.DEVICES_LEAD}dns-access-4, dns-dmz, firewall, router-wan, sftp-dmz, srv-site, " \
           "switch-access-1, switch-access-2, wan-edge, web-dmz." in graph_message
    # The repository holds the simple graph, not the pipeline's.
    assert isomorphic(store.graphs[agent_module.DEFAULT_REPOSITORY], sparql.read_turtle(rdf.HEALTHY))
    built = Path(record["directory"]) / rdf.BUILT_FOLDER / rdf.HEALTHY_FILE
    assert built.is_file() and "kg_sparql_simple" in str(built)
    answer = json.loads(answer_of(model, 1, 0))
    assert answer["ok"] is True and answer["results"]["rows"] == [["up"]]
    [row] = rows(report)
    assert row["sparql"]["repository"] == agent_module.DEFAULT_REPOSITORY and row["sparql"]["graph_version"] == 0


def test_an_application_reloads_the_rebuilt_graph_in_the_simple_ontology(tmp_path, store, simple_index, builds):
    down = ('DELETE DATA { d:firewall:eth1 :admin_status "up" } ; INSERT DATA { d:firewall:eth1 :admin_status "down" }')
    model = model_replying(call("execute_sparql_update", 0, sparql_update=down), apply(1),
                           call("execute_sparql_query", 2, sparql_query=PORT_STATUS), SUBMIT)
    agent = KGSparqlSimpleAgent(KGSparqlSimpleConfig(artifact_directory=str(tmp_path), shacl=False), ani=LabANI(),
                                model=model, graphdb=store.client(agent_module.DEFAULT_REPOSITORY),
                                index=simple_index)
    report = json.loads(agent.invoke(json.dumps(TASK)))
    assert json.loads(answer_of(model, 3, 2))["results"]["rows"] == [["down"]]
    later = {message_id: content for _kind, content, message_id in sent(model, 3)}
    assert later["knowledge_graph_0"] == superseded(agent_module.BUILT_BEFORE_FIRST_TURN, ["apply_graph_to_network"])
    assert f"{OBJECTS} objects" in later["knowledge_graph_1"]
    [rebuild] = report["execution"]["knowledge_graph_after_changes"]
    assert rebuild["graphdb"]["ok"] is True and rebuild["ontology"]["objects"] == OBJECTS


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
