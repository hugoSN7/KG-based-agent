"""KG_sparql_full: the graph loaded in GraphDB and read in SPARQL, sparql-llm's retrieval before the first turn.

A fake ANI and a scripted model as KG_full_context's tests have them, the pipeline stood in for by the healthy
campus_small Turtle, GraphDB by an rdflib graph behind httpx's MockTransport, fastembed by a bag of words (conftest)."""
from __future__ import annotations

import gzip
import json
import re
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest
import rdflib
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from pydantic import Field

from sut.common.self_execute import _is_read_operation
from sut.KG_full_context.agent import superseded
from sut.KG_full_context import graph as full_graph

import sut.KG_sparql_full as subject
from sut.KG_sparql_full import agent as agent_module
from sut.KG_sparql_full import index as index_module
from sut.KG_sparql_full import sparql
from sut.KG_sparql_full.ontology import verbalize
from sut.KG_sparql_full.tests.fictional import instantiate, lab_terms_in
from sut.KG_sparql_full.verifications.content import shared_labels
from sut.KG_sparql_full.sparql_llm.loaders.sparql_examples_loader import SparqlExamplesLoader

KGSparqlFullAgent, KGSparqlFullConfig = subject.KGSparqlFullAgent, subject.KGSparqlFullConfig
KGSparqlFullANIAdapter = agent_module.KGSparqlFullANIAdapter
ROOT = Path(__file__).resolve().parents[3]
NS = rdflib.Namespace(sparql.NS)

#: The examples that find nothing on the healthy campus_small: what they look for, an MLAG pair, campus_small has
#: not. They were run on graphs that have one when they were written (examples/network_examples.ttl). Since
#: 2026-12-18 no example looks for a fault.
EMPTY_ON_CAMPUS_SMALL = {"mlag_ids", "mlag_peers"}


#: What get_running_config(format=json) answered on campus_small healthy (fixtures/campus_small_devices).
DEVICES = Path(__file__).parent / "fixtures" / "campus_small_devices" / "healthy"


def device_records(directory: Path = DEVICES) -> dict[str, dict]:
    return {path.name.removesuffix(".json.gz"): json.loads(gzip.decompress(path.read_bytes()))
            for path in sorted(directory.glob("*.json.gz"))}


class FakeANI:
    """Two nodes, as KG_full_context's tests have them: writes applied, validations passed, submissions accepted; a
    structured read answers campus_small's healthy records, as an apply reads them."""

    env = SimpleNamespace(config=SimpleNamespace(nodes={}))

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    def node_roles(self, name):
        return ["firewall"]

    def dispatch(self, operation, arguments, *, task=None):
        self.calls.append((operation, arguments))
        if operation == "get_running_config" and arguments.get("format") == "json":
            records = device_records()
            return {"ok": True, "operation": operation, "format": "json",
                    "nodes": [records[name] for name in arguments["nodes"] if name in records]}
        if operation in ("update_config", "update_object", "rollback_config"):
            return {"ok": True, "operation": operation, "transaction_id": "ani_tx_0",
                    "changes": [{"target": "firewall", "commands": ["command"], "result": {"ok": True}}]}
        if operation == "submit_result":
            return {"ok": True, "operation": operation, "submitted": True, **arguments}
        return {"ok": True, "operation": operation, "checks": [{"type": "public_success_criteria", "passed": True}]}


TASK = {"scenario_id": "dhcp_dns.dhcp_provisioning.m1",
        "intent": "Hosts of the guest VLAN get no address from DHCP. Put it back.",
        "execution_budget": {"wall_clock_seconds": 120},
        "success_criteria": {"all_of": [{"type": "lab_connectivity"},
                                        {"type": "observed_icmp_service", "source": "guest1", "destination_ip": "10.0.4.1"}]},
        "tools": ["get_topology", "get_running_config", "update_config", "update_object", "execute_validation",
                  "submit_result"]}


def model_replying(*messages):
    class Model(GenericFakeChatModel):
        seen: list = Field(default_factory=list)

        def bind_tools(self, tools, *, tool_choice=None, **kwargs):
            return self

        def _generate(self, messages, *args, **kwargs):
            self.seen.append(messages)
            return super()._generate(messages, *args, **kwargs)

    return Model(messages=iter(messages))


def call(tool, position, /, **args):
    return AIMessage(content="", tool_calls=[{"name": tool, "args": args, "id": f"c{position}", "type": "tool_call"}])


SUBMIT = call("submit_result", "end", status="failed", summary="x")
WRITE = {"node": "firewall", "kind": "interface", "name": "eth1", "set": {"admin_state": "disable"}}
#: The graph's change that takes firewall's eth1 down, which `apply_graph_to_network` carries to the network: the
#: change the rebuilt graph shows (`port_down`).
PORT_DOWN = ('DELETE { ?port :interfaceAdminStatus ?old } INSERT { ?port :interfaceAdminStatus "down" } '
             "WHERE { VALUES ?port { :L1Interface_firewall_eth1 } ?port :interfaceAdminStatus ?old }")


def take_port_down(position):
    """The write, then the apply: two calls, at `position` and the next."""
    return (call("execute_sparql_update", position, sparql_update=PORT_DOWN),
            call("apply_graph_to_network", position + 1))
PORT_STATUS = """SELECT ?status WHERE {
  ?port a :L1Interface ; rdfs:label "eth1" ; :interfaceAdminStatus ?status ; :belongsTo/^:hostedOn/rdfs:label "firewall" .
}"""


def port_down(graph: rdflib.Graph) -> None:
    """The change the rebuilt graph shows: firewall's eth1 administratively down, in the Turtle file that holds it
    (KG_sparql_simple's tests rewrite the same baseV2 graph in the simple ontology)."""
    port = NS["L1Interface_firewall_eth1"]
    if (port, NS.interfaceAdminStatus, None) in graph:
        graph.set((port, NS.interfaceAdminStatus, rdflib.Literal("down")))


@pytest.fixture
def builds(monkeypatch, turtle_build):
    """The pipeline stood in for: the healthy Turtle before the first turn, then with firewall eth1 down."""
    state = SimpleNamespace(asked=[], fail=None)

    def fake(adapter, directory, source):
        state.asked.append((Path(directory), source))
        if len(state.asked) > 1 and state.fail:
            return None, {"ok": False, "error": state.fail, "directory": str(directory)}
        turtle_build(Path(directory), None if len(state.asked) == 1 else port_down)
        nodes, triples = full_graph.graph_nodes(Path(directory))
        return nodes, {"ok": True, "graph_nodes": len(nodes), "triples": triples, "directory": str(directory),
                       "seconds": 1.5}

    monkeypatch.setattr(KGSparqlFullANIAdapter, "build_turtle", staticmethod(fake))
    return state


def run(tmp_path, store, index, *messages, **config):
    # The structural gate validates the graph in a thread as soon as it is loaded: only the tests of the writes
    # (test_graph_writes.py) need it.
    config.setdefault("shacl", False)
    model = model_replying(*messages)
    agent = KGSparqlFullAgent(KGSparqlFullConfig(artifact_directory=str(tmp_path), **config), ani=FakeANI(), model=model,
                          graphdb=store.client(), index=index)
    return json.loads(agent.invoke(json.dumps(TASK))), model


def sent(model, turn):
    return [(m.type, m.content, m.id) for m in model.seen[turn] if m.type != "system"]


def rows(report, operation="execute_sparql_query"):
    return [row for row in report["ani_operations"] if row["operation"] == operation]


def answer_of(model, turn, position):
    """The answer of the tool call made at `position`, as the model read it at `turn`."""
    return next(m.content for m in model.seen[turn] if m.type == "tool" and m.tool_call_id == f"c{position}")


# --- the examples, the schema and the check ------------------------------------------------------

@pytest.fixture(scope="module")
def healthy() -> rdflib.Graph:
    return sparql.read_turtle(sparql.HEALTHY)


def examples() -> list[dict]:
    return [doc.metadata for doc in SparqlExamplesLoader(sparql.ENDPOINT, str(sparql.EXAMPLES_FILE)).load()]


def test_the_examples_load_as_sparql_llm_loads_them():
    loaded = examples()
    assert len(loaded) >= 25
    assert {item["query_type"] for item in loaded} == {"SelectQuery", "AskQuery", "DescribeQuery"}
    assert all(item["iri"].startswith(index_module.EXAMPLE_IRI) and item["question"] for item in loaded)
    assert EMPTY_ON_CAMPUS_SMALL <= {item["iri"][len(index_module.EXAMPLE_IRI):] for item in loaded}


@pytest.mark.parametrize("example", examples(), ids=lambda item: item["iri"].rsplit(":", 1)[-1])
def test_every_example_passes_the_check_and_runs_on_the_healthy_graph(example, healthy):
    """As written, with its made-up names and values, the example passes the check and names nothing of any lab of
    the bench; with campus_small's in their place (tests/fictional.py), it finds what it looks for there."""
    schema = sparql.schema_for_validation(healthy)
    for text in (example["answer"], instantiate(example["answer"])):
        checked = sparql.check(text, schema)
        assert checked.refusal is None and checked.errors == [] and checked.fixed_query is None
        assert checked.unbound == [] and checked.form == sparql.FORMS[example["query_type"]]
    assert lab_terms_in(example["answer"]) == set() and lab_terms_in(example["question"]) == set()
    result = healthy.query(checked.sent)
    # An ASK's result is one boolean; a DESCRIBE's iterates its triples. Not len(result): an aggregate that finds
    # nothing has one empty binding, which len counts and iterating skips.
    found = result.askAnswer if result.type == "ASK" else len(list(result))
    name = example["iri"].rsplit(":", 1)[-1]
    assert (not found) == (name in EMPTY_ON_CAMPUS_SMALL)


def test_a_step_walked_backwards_is_checked_as_the_triple_it_stands_for(healthy):
    """baseV2 stores one direction of each relation, and the prompt asks for `^:hostedOn`: the check reads
    `?x ^:p ?y` as `?y :p ?x`, where sparql-llm read a predicate named `~p` that no class carries."""
    schema = sparql.schema_for_validation(healthy)
    right = sparql.check('SELECT ?port WHERE { ?d a :Device ; rdfs:label "firewall" . ?port :belongsTo/^:hostedOn ?d }',
                         schema)
    assert right.refusal is None and right.errors == []
    [wrong] = sparql.check("SELECT ?x WHERE { ?d a :Device . ?x ^:belongsTo ?d }", schema).errors
    assert "type `:Device`" in wrong and "does not support the predicate `:belongsTo`" in wrong


def test_a_name_of_another_prefix_written_after_the_empty_one_is_read_with_its_own(healthy):
    """`:rdfs:label` is valid SPARQL for a predicate no graph holds: it is read as `rdfs:label`, and said
    (ontology_correction.md, point 4). Not in a string, an IRI or a comment, and not `ex:a:rdfs:b`."""
    query = ('SELECT ?name WHERE { ?d a :Device ; :rdfs:label ?name ; :rdf:type ?t . OPTIONAL { ?d ^:rdfs:label ?q } '
             'FILTER(?name != ":rdfs:label" && ?d != <urn:x:rdfs:label>) } # :rdfs:label')
    checked = sparql.check(query, sparql.schema_for_validation(healthy))
    assert checked.refusal is None and checked.errors == []
    assert checked.rewritten == [(":rdfs:label", "rdfs:label"), (":rdf:type", "rdf:type")]
    assert "rdfs:label ?name ; rdf:type ?t" in checked.sent and "?d ^rdfs:label ?q" in checked.sent
    assert '":rdfs:label"' in checked.sent and "<urn:x:rdfs:label>" in checked.sent and "# :rdfs:label" in checked.sent
    assert checked.sent.startswith("PREFIX : <") and f"PREFIX rdfs: <{rdflib.RDFS}>" in checked.sent
    assert checked.fixed_query == checked.sent
    found = {str(row[0]) for row in healthy.query(checked.sent)}
    assert "firewall" in found
    untouched = sparql.check("SELECT ?x WHERE { ?x rdfs:label ?l ; :rdfsx:label ?y }",
                             sparql.schema_for_validation(healthy))
    assert untouched.rewritten == [] and ":rdfsx:label" in untouched.sent


def test_a_named_inverse_used_as_a_step_is_read_as_the_stored_relation_walked_backwards(healthy):
    """baseV2 names an inverse of each composition relation and never stores it (ontology_correction.md, point 6):
    `:macTableOf` is read as `^:hasMACTable`, `^:hosts` as `:hostedOn`, within a path too, and said."""
    schema = sparql.schema_for_validation(healthy)
    stored = sparql.check("SELECT ?t ?d WHERE { ?d :hasMACTable ?t }", schema)
    named = sparql.check("SELECT ?t ?d WHERE { ?t a :MACTable ; :macTableOf ?d }", schema)
    assert named.errors == [] and named.inverted == [(":macTableOf", "^:hasMACTable")]
    assert "?t a :MACTable ; ^:hasMACTable ?d" in named.sent and named.fixed_query == named.sent
    assert set(healthy.query(named.sent)) == set(healthy.query(stored.sent)) != set()
    backwards = sparql.check("SELECT ?d WHERE { ?c ^:hosts ?d }", schema)
    assert backwards.inverted == [("^:hosts", ":hostedOn")] and "?c :hostedOn ?d" in backwards.sent
    path = sparql.check(PORT_STATUS.replace("^:hostedOn", ":hosts"), schema)
    assert path.errors == [] and path.inverted == [(":hosts", "^:hostedOn")]
    assert [str(row[0]) for row in healthy.query(path.sent)] == ["up"]
    full = sparql.check(f"SELECT ?d WHERE {{ ?c <{sparql.NS}hosts> ?d }}", schema)
    assert full.inverted == [(f"<{sparql.NS}hosts>", f"^<{sparql.NS}hostedOn>")]


@pytest.mark.parametrize("query", [
    "SELECT ?s ?o WHERE { VALUES ?p { :hosts } ?s ?p ?o }",  # a term, where `^` cannot stand
    "SELECT ?s WHERE { ?s ?p ?o FILTER(?p = :hosts) }",
    "SELECT ?s WHERE { ?s !(:hosts|:belongsTo) ?o }",  # `!^:hostedOn` would leave out another set of steps
    "SELECT ?s WHERE { ?s !:hosts ?o }",
    'SELECT ?s WHERE { ?s rdfs:label ":hosts" } # :hosts',
    'SELECT ?s WHERE { ?s rdfs:label "x"^^:hosts }',
    "SELECT ?s WHERE { ?s rdfs:label ?l ; :hostsX ?y }",
])
def test_a_named_inverse_is_left_as_written_where_it_is_no_step(query):
    checked = sparql.check(query, sparql.base_schema())
    assert checked.refusal is None and checked.inverted == [] and checked.sent.endswith(query)


def test_a_construct_reads_backwards_in_its_pattern_and_writes_its_template_as_written():
    checked = sparql.check("CONSTRUCT { ?c :hosts ?d } WHERE { ?c :hosts ?d }", sparql.base_schema())
    assert checked.sent.endswith("CONSTRUCT { ?c :hosts ?d } WHERE { ?c ^:hostedOn ?d }")


def test_the_named_inverses_are_those_the_ontology_declares_on_the_graphs_relations():
    inverses = {sparql.local_name(name): sparql.local_name(stored) for name, stored in sparql.inverses().items()}
    assert len(inverses) == 17 and inverses["macTableOf"] == "hasMACTable" and inverses["hosts"] == "hostedOn"
    assert "hasComponent" not in inverses  # gUFO's whole-to-part relation: no node carries it either way


def test_a_selected_variable_no_pattern_binds_is_a_warning(healthy):
    """Valid SPARQL, and an empty column: `?interface` selected where the pattern binds `?iface`."""
    schema = sparql.schema_for_validation(healthy)
    checked = sparql.check("SELECT ?interface ?addr ?d WHERE { ?iface a :L3Interface ; :interfaceAddress ?addr . "
                           "FILTER(?d != 1) }", schema)
    assert checked.errors == [] and checked.unbound == ["interface", "d"] and checked.bound == ["addr", "iface"]
    for query in ("SELECT ?d (COUNT(?i) AS ?n) WHERE { ?i :l3ManagedBy ?d } GROUP BY ?d",
                  "SELECT ?x ?y ?z WHERE { OPTIONAL { ?x rdfs:label ?y } BIND(1 AS ?z) }",
                  "SELECT ?x ?v WHERE { ?x rdfs:label ?l } VALUES ?v { 1 2 }",
                  "SELECT * WHERE { ?x rdfs:label ?l }",
                  "SELECT ?x WHERE { { SELECT ?x WHERE { ?x rdfs:label ?l } } }",
                  "ASK { ?x rdfs:label ?l }"):
        assert sparql.check(query, schema).unbound == [], query
    # What a subquery does not project, a FILTER EXISTS or a MINUS does not bind.
    hidden = sparql.check("SELECT ?x ?l ?w ?o WHERE { { SELECT ?x WHERE { ?x rdfs:label ?l } } "
                          "FILTER EXISTS { ?x :factKind ?w } MINUS { ?x :belongsTo ?o } }", schema)
    assert hidden.unbound == ["l", "w", "o"]


def test_a_class_whose_nodes_carry_no_label_is_not_said_to_carry_one(healthy):
    """The pipeline gives no ZonePairPolicy and no MACTableEntry a label: a query asking for one is warned, where it
    found nothing without a word. A class the healthy graph has no node of keeps the label every node gets."""
    schema = sparql.schema_for_validation(healthy)
    label = str(rdflib.RDFS.label)
    assert label not in schema[sparql.NS + "ZonePairPolicy"] and label not in schema[sparql.NS + "MACTableEntry"]
    assert sparql.NS + "factKind" in schema[sparql.NS + "ZonePairPolicy"]
    assert label in schema[sparql.NS + "Device"] and label in schema[sparql.NS + "MLAGDomain"]
    [warning] = sparql.check("SELECT ?name WHERE { ?p a :ZonePairPolicy ; rdfs:label ?name }", schema).errors
    assert "`:ZonePairPolicy`" in warning and "does not support the predicate `rdfs:label`" in warning


ADDRESSES_OF_ETH1 = ('SELECT ?address WHERE { ?l3 a :L3Interface ; rdfs:label "eth1" . '
                     'OPTIONAL { ?l3 :interfaceAddress ?address } } ORDER BY ?address')


def shared(query, graph):
    return shared_labels.shared_labels(sparql.check(query, sparql.base_schema()).sent, graph, sparql.FULL.device_class)


def test_a_label_several_nodes_the_query_matches_carry_is_found_with_the_path_to_their_device(healthy):
    """An interface's label is unique within its device only: the 7 addresses of the eth1s came without their
    devices (reports/manual/connectivity-remove_ip-m1-seed446564138)."""
    [found] = shared(ADDRESSES_OF_ETH1, healthy)
    assert (found.variable, found.label, len(found.nodes)) == ("l3", "eth1", 7)
    assert found.nodes[0] == sparql.NS + "L3Interface_dns-access-4_eth1"
    assert found.path == ((sparql.NS + "l3ManagedBy", False),) and found.device == "dns-access-4"
    [port] = shared('SELECT ?status WHERE { ?port a :L1Interface ; rdfs:label "eth2" ; :interfaceAdminStatus ?status }',
                    healthy)
    assert port.path == ((sparql.NS + "belongsTo", False), (sparql.NS + "hostedOn", True))
    # Under an aggregation and its HAVING, the WHERE's nodes.
    [counted] = shared('SELECT (COUNT(?a) AS ?n) WHERE { ?l3 rdfs:label "eth1" ; :interfaceAddress ?a } '
                       "HAVING (COUNT(?a) > 0)", healthy)
    assert len(counted.nodes) == 7
    # No path to one device each: the nodes are named all the same.
    [mixed] = shared('SELECT ?k WHERE { ?x rdfs:label "host-access-1" ; :factKind ?k }', healthy)
    assert len(mixed.nodes) == 2 and mixed.path == () and mixed.device is None


@pytest.mark.parametrize("query", [
    ADDRESSES_OF_ETH1.replace("SELECT ?address", "SELECT ?l3 ?address"),  # the node selected
    ADDRESSES_OF_ETH1.replace('"eth1" .', '"eth1" ; :l3ManagedBy/rdfs:label "router-wan" .'),  # one node matched
    PORT_STATUS,
    'SELECT ?k WHERE { ?x rdfs:label "firewall" ; :factKind ?k }',  # one node carries it
    'SELECT ?k WHERE { ?x a :Device ; rdfs:label "host-access-1" ; :factKind ?k }',
    'ASK { ?l3 rdfs:label "eth1" }',
])
def test_a_label_the_query_ties_to_one_node_or_selects_is_not_said(query, healthy):
    assert shared(query, healthy) == []


def test_a_predicate_a_class_does_not_carry_is_a_warning_and_a_missing_prefix_is_declared(healthy):
    checked = sparql.check("SELECT ?p WHERE { ?p a :L1Interface ; :vlanNumber ?v }", sparql.schema_for_validation(healthy))
    assert checked.refusal is None and checked.form == "SELECT"
    assert checked.sent.startswith(f"PREFIX : <{sparql.NS}>") and checked.fixed_query == checked.sent
    [warning] = checked.errors
    assert "`:L1Interface`" in warning and "`:vlanNumber`" in warning and "`:isWiredTo`" in warning


def test_a_type_left_to_a_variable_is_no_warning():
    """Upstream reported every predicate of `?x a ?class` as unsupported by `?class`."""
    checked = sparql.check("SELECT ?x ?class WHERE { ?x a ?class ; rdfs:label ?l }", sparql.base_schema())
    assert checked.errors == []


def checked_within(query: str, schema, vocabulary: sparql.Vocabulary = sparql.FULL, seconds: float = 20.0):
    """The check of a query, which must end within `seconds`: a check that never ends fails here, and does not hold
    the tests."""
    done: list[sparql.Checked] = []
    worker = threading.Thread(target=lambda: done.append(sparql.check(query, schema, vocabulary)), daemon=True)
    worker.start()
    worker.join(seconds)
    assert done, f"the check did not end within {seconds:g} s"
    return done[0]


def test_a_pattern_that_leads_back_to_its_subject_by_two_ways_is_checked_at_once():
    """Upstream walked every way down to its recursion limit again: two types and one step back to the subject are
    2**500 calls, and the check never came back (sparql02, 2026-12-17, KG_sparql_simple_multiagent on
    disable_interface.m1: the reader's query held the graph's lock until the episode ended, 300 s past its budget).
    The warnings are those of a pattern that leads back by one way, the recursion limit's included."""
    schema = sparql.base_schema()
    one_way = sparql.check("SELECT ?x WHERE { ?x a :L1Interface ; :isWiredTo ?x }", schema)
    two_ways = checked_within("SELECT ?x WHERE { ?x a :L1Interface , :L2Interface ; :isWiredTo ?x }", schema)
    limit = "Recursion limit reached for subject ?x in endpoint network-kg"
    assert one_way.refusal is None and two_ways.refusal is None
    assert limit in one_way.errors and limit in two_ways.errors
    assert set(one_way.errors) <= set(two_ways.errors)


@pytest.mark.parametrize("query, reason", [
    ("PREFIX : <urn:x#>\nINSERT DATA { :a :b :c }", "update"),
    ("# a comment\nDELETE WHERE { ?s ?p ?o }", "update"),
    ("SELECT * WHERE { SERVICE <http://example.invalid/sparql> { ?s ?p ?o } }", "federated"),
    ("SELECT ?x WHERE { ?x a :L1Interface ", "does not parse"),
    ("   ", "empty"),
])
def test_what_is_refused_before_graphdb(query, reason):
    assert reason in sparql.check(query, sparql.base_schema()).refusal


def test_a_named_graph_is_checked_against_the_schema_and_nothing_is_fetched(monkeypatch):
    """sparql-llm fetched the VoID description of any endpoint a pattern names: a GRAPH <iri> was an HTTP request."""
    import httpx
    monkeypatch.setattr(httpx.Client, "send", lambda *args, **kwargs: pytest.fail("a request was sent"))
    checked = sparql.check("SELECT ?x WHERE { GRAPH <http://example.invalid/g> { ?x a :L1Interface ; :nope ?y } "
                           "FILTER NOT EXISTS { ?x :isWiredTo ?z } }", sparql.base_schema())
    assert any("`:nope`" in error for error in checked.errors)


def test_the_schema_holds_the_ontology_and_what_a_build_adds():
    schema = sparql.base_schema()
    assert sparql.NS + "vrfType" in schema[sparql.NS + "Routing_Table"]  # the ontology's, campus_small has none
    assert sparql.NS + "addr_prefix" in schema[sparql.NS + "AddressGroup"]  # an AddressObject's
    extra = rdflib.Graph()
    extra.add((NS.x, rdflib.RDF.type, NS.L1Interface))
    extra.add((NS.x, NS.newPredicate, rdflib.Literal("v")))
    assert sparql.NS + "newPredicate" in sparql.schema_for_validation(extra)[sparql.NS + "L1Interface"]


def test_results_are_compacted_bounded_and_cut_by_rows():
    answer = {"head": {"vars": ["port", "mtu"]}, "results": {"bindings": [
        {"port": {"type": "uri", "value": sparql.NS + f"L3_fw_eth{n}"},
         "mtu": {"type": "literal", "value": "1500", "datatype": "http://www.w3.org/2001/XMLSchema#integer"}}
        for n in range(300)]}}
    results = sparql.format_results("SELECT", answer, max_chars=None)
    body = json.loads(results.text)
    assert body["rows"][0] == [":L3_fw_eth0", 1500] and body["row_count"] == 300
    assert (results.rows, results.shown, results.truncated) == (300, sparql.MAX_ROWS, True)
    small = sparql.format_results("SELECT", answer, max_chars=1000)
    assert len(small.text) <= 1000 and 0 < small.shown < sparql.MAX_ROWS and "narrow the query" in small.text
    assert sparql.format_results("ASK", {"boolean": True}, None).text == '{"boolean": true}'


def test_the_retrieval_searches_with_the_intent_and_each_criterion():
    assert sparql.retrieval_queries(TASK) == [
        TASK["intent"], "lab connectivity", "observed icmp service: source guest1, destination ip 10.0.4.1"]


# --- the index ---------------------------------------------------------------------------

def test_the_index_holds_every_example_and_a_shape_for_every_class(words_index):
    assert words_index.state["examples"] == len(examples())
    shapes = [doc for doc in words_index.documents() if doc.metadata["doc_type"] == index_module.CLASSES]
    assert {doc.metadata["iri"] for doc in shapes} == set(sparql.base_schema())
    rule = next(doc.metadata["answer"] for doc in shapes if doc.metadata["iri"] == sparql.NS + "FirewallRule")
    assert ":fw_order xsd:integer ;" in rule and "rdfs:label xsd:string" in rule


def test_an_index_built_from_the_same_documents_is_not_built_again(words_index):
    again = index_module.Index(words_index.directory, "kg-sparql-words", embedder=words_index.embedder)
    assert again.warm()["built"] is False


def test_a_search_finds_the_example_of_its_question(words_index):
    [first, *_] = words_index.search(["The rules of one ruleset in the order they apply"], index_module.EXAMPLES, 3)
    assert index_module.document_id(first) == "example:ruleset_rules"


def test_the_form_of_every_example_is_the_one_rdflib_parses():
    parsed = {"SelectQuery": "SELECT", "AskQuery": "ASK", "DescribeQuery": "DESCRIBE"}
    assert [index_module.query_form(example["answer"]) for example in examples()] == [
        parsed[example["query_type"]] for example in examples()]
    assert index_module.query_form("# a comment\nBASE <http://e/>\nprefix : <http://e#>\nask { ?s ?p ?o }") == "ASK"
    assert index_module.query_form("PREFIX : <http://e#>\nINSERT DATA { :a :b 1 }") is None


def test_a_search_of_some_forms_ranks_them_alone(words_index):
    """The forms left out take no place: the limit is filled with the others."""
    question = ["Yes or no: is one device cabled to another?"]
    every = words_index.search(question, index_module.EXAMPLES, 5)
    selects = words_index.search(question, index_module.EXAMPLES, 5, ("SELECT",))
    assert "example:ask_devices_cabled" in [index_module.document_id(doc) for doc in every]
    assert len(selects) == 5 and {index_module.query_form(doc["answer"]) for doc in selects} == {"SELECT"}


# --- the episode ----------------------------------------------------------------------------

def test_the_tools_are_the_graphs_alone_and_the_one_application(tmp_path, store, words_index):
    """Graph only (3.0.0): sparql-llm's three, the graph's writes, the apply, the validation and the submission; no
    ANI write, so every change to the network goes through the graph."""
    adapter = KGSparqlFullANIAdapter(FakeANI(), task=TASK, artifact_directory=tmp_path)
    names = [item.name for item in adapter.tools()]
    assert names == list(agent_module.GRAPH_TOOLS) == [
        *agent_module.SPARQL_TOOLS, *agent_module.WRITE_TOOLS, "apply_graph_to_network", "execute_validation",
        "submit_result"]
    assert not {"update_config", "update_object", "rollback_config"} & set(names)
    assert not any(name.startswith("get_") for name in agent_module.TOOLS)


def test_the_prompt_reads_the_graph_in_sparql_and_names_no_read_tool():
    prompt = (ROOT / "sut" / "KG_sparql_full" / "prompts" / "default.txt").read_text()
    assert "# Reading the graph" in prompt and sparql.NS in prompt and "# Ontology" in prompt
    assert not any(name in prompt for name in ("get_running_config", "get_state", "get_object", "get_topology"))


def test_the_prompt_validates_before_the_first_query_and_again_after_the_apply():
    """`lab_connectivity` names no endpoint: the pairs that fail come from execute_validation alone, so the prompt asks
    for it first (3.2.0), and again once the graph is applied; it applies only once the repair is believed done, and
    again only when that validation shows the fault is still there (4.0.0)."""
    prompt = (ROOT / "sut" / "KG_sparql_full" / "prompts" / "default.txt").read_text()
    changing = prompt.split("\n# Changing the graph\n")[1].split("\n# Ontology\n")[0]
    steps = re.findall(r"^\d\. (.+)$", changing, re.M)
    assert [line[:1] for line in re.findall(r"^\d\. .+$", changing, re.M)] == list("1234567")
    assert "before your first query, call `execute_validation`" in steps[0]
    assert "public_success_criteria" in steps[0] and "`lab_connectivity`" in steps[0]
    assert steps[1].startswith("Find the fault with queries, starting from what failed")
    assert "only once your graph holds every change you believe the repair needs, not after each write" in steps[4]
    assert "again with `execute_validation`" in steps[5]
    assert steps[6].startswith("Only if the validation shows the fault is still there") and "apply again" in steps[6]
    assert "once" not in changing.split("\n1. ", 1)[0]


def test_every_past_turn_goes_back_with_its_reasoning(tmp_path, store, words_index):
    """3.2.0: what a thinking model concluded is in its reasoning alone, and its older reads are stubs."""
    config = KGSparqlFullConfig(model="openrouter/qwen/qwen3.5-9b", api_base="http://127.0.0.1:9/v1", api_key="k",
                                artifact_directory=str(tmp_path))
    agent = KGSparqlFullAgent(config, ani=FakeANI(), graphdb=store.client(), index=words_index)
    history = [HumanMessage("repair")]
    for number in range(8):
        history += [AIMessage("", additional_kwargs={"reasoning_content": f"think {number}"},
                              tool_calls=[{"name": "execute_sparql_query", "args": {}, "id": f"c{number}"}]),
                    ToolMessage("{}", tool_call_id=f"c{number}")]
    dicts, _params = agent._model()._create_message_dicts(history, None)
    assert [item.get("reasoning") for item in dicts if item["role"] == "assistant"] == [
        f"think {number}" for number in range(8)]


def test_the_prompts_ontology_section_is_the_ontology_verbalized():
    """The # Ontology section is verbalize's output, word for word: a change to the ontology changes the prompt."""
    prompt = (ROOT / "sut" / "KG_sparql_full" / "prompts" / "default.txt").read_text()
    section = verbalize.section()
    assert f"\n\n{section}\n\n# Configuration compliance\n" in prompt
    # baseV2's terms, its inverses never stored and its annotation of what a configuration sets.
    assert "A Device can be linked to a PhysicalChassis by the relation hostedOn." in section
    assert "The relation hosts is the inverse of hostedOn: the graph never stores it." in section
    assert "The relation routeProtocol has one value per object and is not configurable." in section
    assert "An ARPTable is a kind of ObservedState." in section
    assert not any(term in section for term in ("VirtualMachine", "L3Address", "taggedWith", "ForwardingL3"))
    assert "relation hosts." not in section and "relation hasL3Interface." not in section


def test_the_devices_named_are_those_whose_configuration_the_graph_holds(healthy):
    nodes = full_graph.rdf_nodes(healthy)
    names = agent_module.device_names(nodes)
    assert names[:3] == ["dns-access-4", "dns-dmz", "firewall"] and "switch-access-1" in names
    # The user endpoints are in the graph from the declared topology only: the lab's nodes outside it.
    assert not any(name.startswith(("host-access", "external")) for name in names)
    inventory = sorted(str(label) for device in healthy.subjects(rdflib.RDF.type, NS.Device)
                       if (device, NS.factKind, rdflib.Literal("inventory")) in healthy
                       for label in healthy.objects(device, rdflib.RDFS.label))
    assert inventory == ["external1", "host-access-1", "host-access-2", "host-access-3", "host-access-4"]
    assert agent_module.outside_block(["host-access-1 eth1 | switch-access-1 eth3"]).startswith(
        agent_module.OUTSIDE_LEAD)


def test_the_graph_is_loaded_before_the_first_turn_and_the_retrieval_follows_it(tmp_path, store, words_index, builds):
    report, model = run(tmp_path, store, words_index, call("execute_sparql_query", 0, sparql_query=PORT_STATUS), SUBMIT)
    first = sent(model, 0)
    assert [(kind, message_id) for kind, _content, message_id in first[1:]] == [
        ("human", "knowledge_graph_0"), ("human", agent_module.RETRIEVED_ID)]
    graph_message, retrieved = first[1][1], first[2][1]
    loaded = report["execution"]["knowledge_graph_before_first_turn"]["graphdb"]
    assert loaded["ok"] is True and loaded["triples"] == len(sparql.read_turtle(sparql.HEALTHY))
    assert graph_message.startswith(agent_module.GRAPH_HEADER) and f"{loaded['triples']} triples" in graph_message
    assert "firewall, router-wan" in graph_message
    assert "```sparql" in retrieved and "```shex" in retrieved
    record = report["execution"]["retrieval_before_first_turn"]
    assert record["ok"] is True and record["queries"] == sparql.retrieval_queries(TASK)
    assert record["chars"] == len(retrieved)
    assert {doc["type"] for doc in record["documents"]} == {"example", "class"}
    # Every update example by the change it makes, and none in full: the intent does not say which one the fault
    # calls for, and the model took the closest for its repair.
    catalog = retrieved[retrieved.index("Every update example, by the change it makes"):]
    assert "- update:value_replaced: " in catalog and "- update:linked_node_deleted: " in catalog
    assert "```" not in catalog and "INSERT" not in retrieved and "DELETE" not in retrieved
    # The repository was emptied before the Turtle went in.
    methods = [(request.method, request.url.path.rsplit("/", 1)[-1]) for request in store.requests]
    assert methods[0] == ("DELETE", "statements") and ("POST", "statements") in methods


def test_a_query_is_answered_from_graphdb_and_filed_as_the_models_call(tmp_path, store, words_index, builds):
    report, model = run(tmp_path, store, words_index, call("execute_sparql_query", 0, sparql_query=PORT_STATUS), SUBMIT)
    answer = json.loads(answer_of(model, 1, 0))
    assert answer["ok"] is True and answer["results"]["rows"] == [["up"]]
    assert "PREFIX : <" in answer["query_run"] and "shared_label" not in answer
    [sent_query] = store.queries()
    assert sent_query["infer"] == "false" and sent_query["timeout"] == "60"
    [row] = rows(report)
    assert row["category"] == "tool" and "source" not in row and row["ok"] is True
    assert row["sparql"]["rows"] == 1 and row["sparql"]["graph_version"] == 0
    assert row["sparql"]["query"] == PORT_STATUS and row["sparql"]["repository"] == "network-kg-sparql"
    index = report["ani_operations"].index(row) + 1
    assert any(index in turn["operations"] for turn in report["execution"]["model_turns"])
    assert report["execution"]["sparql"]["queries_ok"] == 1


def test_the_answer_says_which_names_were_read_with_their_own_prefix(tmp_path, store, words_index, builds):
    written = PORT_STATUS.replace("rdfs:label", ":rdfs:label")
    report, model = run(tmp_path, store, words_index, call("execute_sparql_query", 0, sparql_query=written), SUBMIT)
    answer = json.loads(answer_of(model, 1, 0))
    assert answer["ok"] is True and answer["results"]["rows"] == [["up"]]
    assert answer["rewritten"].startswith("read :rdfs:label as rdfs:label:")
    assert ":rdfs:label" not in answer["query_run"]
    [row] = rows(report)
    assert row["sparql"]["rewritten"] == [[":rdfs:label", "rdfs:label"]] and row["sparql"]["query"] == written


def test_the_answer_says_which_inverses_were_read_backwards_and_which_columns_nothing_binds(
        tmp_path, store, words_index, builds):
    written = PORT_STATUS.replace("SELECT ?status", "SELECT ?status ?interface").replace("^:hostedOn", ":hosts")
    report, model = run(tmp_path, store, words_index, call("execute_sparql_query", 0, sparql_query=written), SUBMIT)
    answer = json.loads(answer_of(model, 1, 0))
    assert answer["ok"] is True and answer["results"]["rows"] == [["up", None]]
    assert answer["inverted"].startswith("read :hosts as ^:hostedOn: the graph never stores a named inverse")
    assert answer["unbound"] == ("?interface is selected but no pattern of the query binds it: its column is empty "
                                 "in every row, which says nothing of the graph. The query binds ?port, ?status.")
    assert "^:hostedOn" in answer["query_run"] and "schema_warnings" not in answer
    [row] = rows(report)
    assert row["sparql"]["inverted"] == [[":hosts", "^:hostedOn"]] and row["sparql"]["unbound"] == ["interface"]
    record = report["execution"]["sparql"]
    assert record["queries_inverted"] == 1 and record["queries_with_unbound"] == 1 and record["queries_rewritten"] == 0


def test_the_answer_says_which_strings_are_written_as_names_and_which_patterns_nothing_links(
        tmp_path, store, words_index, builds):
    written = PORT_STATUS.replace("SELECT ?status", "SELECT ?status ?pool").replace(
        "\n}", '\n  ?pool a :DHCPPool . FILTER(STR(?pool) != ":DHCPPool_firewall_KG_VLAN_110_10_0_1_0_24")\n}')
    report, model = run(tmp_path, store, words_index, call("execute_sparql_query", 0, sparql_query=written), SUBMIT)
    answer = json.loads(answer_of(model, 1, 0))
    assert answer["ok"] is True and answer["results"]["rows"]
    assert answer["iri_strings"].startswith('":DHCPPool_firewall_KG_VLAN_110_10_0_1_0_24" is a string written as a '
                                            "prefixed name, which no value of the graph equals or starts with")
    assert answer["disjoint_patterns"].startswith("the patterns fall into 2 groups that share no variable "
                                                  "(?pool; ?port ?status)")
    [row] = rows(report)
    assert row["sparql"]["iri_strings"] == ['":DHCPPool_firewall_KG_VLAN_110_10_0_1_0_24"']
    assert row["sparql"]["disjoint"] == [["pool"], ["port", "status"]]
    record = report["execution"]["sparql"]
    assert record["queries_with_iri_string"] == 1 and record["queries_with_disjoint_patterns"] == 1
    # A query that links its patterns is told nothing of them.
    report, model = run(tmp_path, store, words_index, call("execute_sparql_query", 0, sparql_query=PORT_STATUS), SUBMIT)
    answer = json.loads(answer_of(model, 1, 0))
    assert "iri_strings" not in answer and "disjoint_patterns" not in answer
    assert report["execution"]["sparql"]["queries_with_disjoint_patterns"] == 0


def test_the_retrieval_before_the_first_turn_keeps_the_selects_and_the_tool_finds_every_form(
        tmp_path, store, words_index, builds, monkeypatch):
    question = "Yes or no: is one device cabled to another?"
    monkeypatch.setitem(TASK, "intent", question)
    report, _model = run(tmp_path, store, words_index, call("search_sparql_examples", 0, question=question), SUBMIT)
    forms = {f"example:{example['iri'].removeprefix(sparql.EXAMPLE_IRI)}": index_module.query_form(example["answer"])
             for example in examples()}
    found = [doc["id"] for doc in report["execution"]["retrieval_before_first_turn"]["documents"]
             if doc["type"] == "example"]
    assert len(found) >= agent_module.RETRIEVED_EXAMPLES and {forms[name] for name in found} == {"SELECT"}
    [searched] = [row for row in report["ani_operations"] if row["operation"] == "search_sparql_examples"]
    assert "example:ask_devices_cabled" in [doc["id"] for doc in searched["sparql"]["documents"]]


def test_a_change_reloads_the_rebuilt_graph_and_keeps_the_retrieval(tmp_path, store, words_index, builds):
    report, model = run(tmp_path, store, words_index, *take_port_down(0),
                        call("execute_sparql_query", 2, sparql_query=PORT_STATUS), SUBMIT)
    assert json.loads(answer_of(model, 3, 2))["results"]["rows"] == [["down"]]
    [row] = rows(report)
    assert row["sparql"]["graph_version"] == 1
    later = {message_id: content for _kind, content, message_id in sent(model, 3)}
    assert later[agent_module.RETRIEVED_ID] == sent(model, 0)[2][1]
    assert later["knowledge_graph_0"] == superseded(agent_module.BUILT_BEFORE_FIRST_TURN, ["apply_graph_to_network"])
    assert "Every query reads this graph from now on." in later["knowledge_graph_1"]
    [rebuild] = report["execution"]["knowledge_graph_after_changes"]
    assert rebuild["graphdb"]["ok"] is True and rebuild["graphdb"]["graph_version"] == 1
    # Loaded three times: before the first turn, with the write, rebuilt after the application.
    assert sum(request.method == "DELETE" for request in store.requests) == 3


def test_a_graph_graphdb_could_not_load_is_said_and_no_query_is_sent(tmp_path, make_store, words_index, builds):
    store = make_store("network-kg-sparql", fail={"POST statements": 500})
    report, model = run(tmp_path, store, words_index, call("execute_sparql_query", 0, sparql_query=PORT_STATUS), SUBMIT)
    assert "could not be loaded into the SPARQL store" in sent(model, 0)[1][1]
    answer = json.loads(answer_of(model, 1, 0))
    assert answer["ok"] is False and "not loaded" in answer["error"] and "500" in answer["error"]
    assert report["execution"]["knowledge_graph_before_first_turn"]["graphdb"]["ok"] is False
    [row] = rows(report)
    assert row["dispatched"] is False and store.queries() == []


def test_an_update_is_refused_and_never_reaches_graphdb(tmp_path, store, words_index, builds):
    report, model = run(tmp_path, store, words_index,
                        call("execute_sparql_query", 0, sparql_query="DELETE WHERE { ?s ?p ?o }"), SUBMIT)
    assert "refused: an update is refused" in json.loads(answer_of(model, 1, 0))["error"]
    [row] = rows(report)
    assert row["dispatched"] is False and row["sparql"]["refusal"] and store.queries() == []
    assert report["execution"]["sparql"]["queries_refused"] == 1


def test_the_graph_call_limit_refuses_the_calls_past_it(tmp_path, store, words_index, builds):
    report, _model = run(tmp_path, store, words_index, call("execute_sparql_query", 0, sparql_query=PORT_STATUS),
                         call("search_sparql_classes", 1, classes=["VLAN"]), SUBMIT, graph_call_limit=1)
    first, second = report["ani_operations"][-3:-1]
    assert first["ok"] is True and second["dispatched"] is False and "graph call limit" in second["error"]
    assert report["execution"]["interaction_limits"]["graph"] == {"limit": 1, "used": 1, "refused": 1, "reached": True}


def test_a_search_answers_in_sparql_llms_form_and_names_what_it_found(tmp_path, store, words_index, builds):
    report, model = run(tmp_path, store, words_index,
                        call("search_sparql_examples", 0, question="ruleset rules in fw_order", steps=["zone pair"]),
                        SUBMIT)
    assert "```sparql" in answer_of(model, 1, 0)
    [row] = rows(report, "search_sparql_examples")
    assert row["sparql"]["queries"] == ["ruleset rules in fw_order", "zone pair"]
    assert all(doc["id"].startswith("example:") for doc in row["sparql"]["documents"])


@pytest.mark.parametrize("criteria, examples", [(3, 10), (4, 5)])
def test_past_three_criteria_each_search_finds_half_the_examples_as_sparql_llm_does(
        tmp_path, store, words_index, builds, monkeypatch, criteria, examples):
    searched = []
    search = index_module.Index.search
    monkeypatch.setattr(index_module.Index, "search", lambda self, queries, doc_type, limit, forms=None: (
        searched.append((doc_type, len(queries), limit)) or search(self, queries, doc_type, limit, forms)))
    monkeypatch.setitem(TASK, "success_criteria", {"all_of": [
        {"type": "observed_icmp_service", "source": f"guest{number}", "destination_ip": "10.0.4.1"}
        for number in range(criteria)]})
    run(tmp_path, store, words_index, SUBMIT)
    # The update examples are listed, not searched.
    assert searched == [(index_module.EXAMPLES, 1 + criteria, examples),
                        (index_module.CLASSES, 1 + criteria, agent_module.RETRIEVED_CLASSES)]


def test_a_retrieval_that_fails_is_said_and_the_episode_goes_on(tmp_path, store, words_index, builds, monkeypatch):
    monkeypatch.setattr(index_module.Index, "search", lambda *args, **kwargs: (_ for _ in ()).throw(OSError("gone")))
    report, model = run(tmp_path, store, words_index, SUBMIT)
    assert "could be retrieved" in sent(model, 0)[2][1]
    assert report["execution"]["retrieval_before_first_turn"]["ok"] is False


def test_the_report_shows_the_retrieval_the_queries_in_clear_and_every_load(tmp_path, store, words_index, builds):
    from scripts.generate_report import before_first_turn_seconds, render_html, report_document

    report, _model = run(tmp_path, store, words_index,
                         call("search_sparql_examples", 0, question="port status", steps=[]),
                         *take_port_down(1),
                         call("execute_sparql_query", 3, sparql_query="SELECT ?s WHERE { ?s a :VLAN } LIMIT 1"),
                         SUBMIT)
    execution = report["execution"]
    first, retrieval = execution["knowledge_graph_before_first_turn"], execution["retrieval_before_first_turn"]
    assert first["seconds"] == round(first["build_seconds"] + first["graphdb"]["seconds"], 3)
    assert before_first_turn_seconds(execution, []) == round(first["seconds"] + retrieval["seconds"], 3)
    payload = {"schema_version": "test", "scenario_id": TASK["scenario_id"], "sut_result": report}
    document = report_document(payload, tmp_path / "result.json", json.dumps(payload).encode(), trace={})
    [query] = document["sparql"]["queries"]
    assert query["graph_version"] == 1 and query["fixed_query"].startswith("PREFIX : <")
    assert [load["role"] for load in document["sparql"]["loads"]] == [
        "before turn 1", "after change 1 (apply_graph_to_network)"]
    html = render_html(document)
    for section in ("Retrieved before the first turn", "SPARQL queries", "GraphDB loads"):
        assert f"<h2>{section}</h2>" in html
    # The query in clear, not as escaped JSON, in the section, the timeline and the list of calls.
    assert html.count('<pre class="sparql">SELECT ?s WHERE { ?s a :VLAN } LIMIT 1</pre>') == 3
    assert "found: example:" in html


def test_the_report_names_the_inverses_read_backwards_and_the_columns_nothing_binds(
        tmp_path, store, words_index, builds):
    from scripts.generate_report import render_html, report_document

    written = "SELECT ?d ?name WHERE { ?c :hosts ?device }"
    report, _model = run(tmp_path, store, words_index, call("execute_sparql_query", 0, sparql_query=written), SUBMIT)
    payload = {"schema_version": "test", "scenario_id": TASK["scenario_id"], "sut_result": report}
    html = render_html(report_document(payload, tmp_path / "result.json", json.dumps(payload).encode(), trace={}))
    assert ":hosts read as ^:hostedOn" in html
    # In the SPARQL section, the timeline and the list of calls, as the query.
    assert html.count('<div class="warn">⚠ ?d is selected and bound by no pattern</div>') == 3
    assert html.count('<div class="warn">⚠ ?name is selected and bound by no pattern</div>') == 3


def test_the_answer_says_when_rows_come_from_several_nodes_of_one_label(tmp_path, store, words_index, builds):
    report, model = run(tmp_path, store, words_index, call("execute_sparql_query", 0, sparql_query=ADDRESSES_OF_ETH1),
                        SUBMIT)
    answer = json.loads(answer_of(model, 1, 0))
    assert answer["ok"] is True and len(answer["results"]["rows"]) == 7
    assert answer["shared_label"] == (
        '"eth1" is the label of 7 nodes this query matches (:L3Interface_dns-access-4_eth1, :L3Interface_dns-dmz_eth1, '
        ":L3Interface_router-wan_eth1, :L3Interface_sftp-dmz_eth1, :L3Interface_srv-site_eth1, :L3Interface_wan-edge_eth1, "
        "...), and ?l3 is not selected: a row does not say which of them it comes from, unless another column does. "
        'Select ?l3, or keep one of them (?l3 :l3ManagedBy/rdfs:label "dns-access-4").')
    [row] = rows(report)
    assert row["sparql"]["shared_labels"] == [{"variable": "l3", "label": "eth1", "nodes": 7}]
    assert report["execution"]["sparql"]["queries_with_shared_label"] == 1
    from scripts.generate_report import sparql_warnings
    assert sparql_warnings(row["sparql"]) == ['"eth1" matches 7 nodes and ?l3 is not selected']


def test_the_report_names_a_query_refused_before_it_ran(tmp_path, store, words_index, builds):
    from scripts.generate_report import sparql_digest

    report, _model = run(tmp_path, store, words_index, call("execute_sparql_query", 0, sparql_query=PORT_STATUS),
                         call("execute_sparql_query", 1, sparql_query="ASK { ?s ?p ?o }"), SUBMIT,
                         graph_call_limit=1)
    first, refused = sparql_digest({"sut_result": report})["queries"]
    assert first["ok"] is True and first["query"] == PORT_STATUS
    assert refused["ok"] is False and refused["query"] == "ASK { ?s ?p ?o }" and "graph call limit" in refused["error"]


def test_a_subject_without_sparql_has_no_sparql_section():
    from scripts.generate_report import sparql_digest, sparql_html

    record = {"sut_result": {"ani_operations": [{"operation": "get_topology", "ok": True}],
                             "execution": {"knowledge_graph_before_first_turn": {"seconds": 3.0}}}}
    assert sparql_digest(record) is None and sparql_html(None) == ""


def test_a_sparql_query_is_an_older_read_the_window_may_elide():
    assert _is_read_operation("execute_sparql_query") and _is_read_operation("search_sparql_examples")


def test_it_reads_its_own_settings(monkeypatch):
    monkeypatch.setenv("KG_SPARQL_FULL_GRAPHDB_URL", "http://graphdb:7200")
    monkeypatch.setenv("KG_SPARQL_FULL_GRAPHDB_REPOSITORY", "elsewhere")
    monkeypatch.setenv("KG_SPARQL_FULL_QUERY_SECONDS", "5")
    monkeypatch.setenv("KG_SPARQL_FULL_MAX_CONTEXT_CHARS", "4096")
    monkeypatch.setenv("KG_SPARQL_FULL_SHACL", "off")
    monkeypatch.setenv("KG_SPARQL_FULL_MAX_WRITE_TRIPLES", "20")
    config = KGSparqlFullConfig.from_env()
    assert (config.graphdb_url, config.graphdb_repository, config.query_seconds, config.max_context_chars) == (
        "http://graphdb:7200", "elsewhere", 5.0, 4096)
    assert (config.shacl, config.max_write_triples, config.max_write_subjects) == (False, 20, 12)
