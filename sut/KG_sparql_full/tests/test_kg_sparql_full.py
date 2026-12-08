"""KG_sparql_full: the graph loaded in GraphDB and read in SPARQL, sparql-llm's retrieval before the first turn.

A fake ANI and a scripted model as KG_full_context's tests have them, the pipeline stood in for by the healthy
campus_small Turtle, GraphDB by an rdflib graph behind httpx's MockTransport, fastembed by a bag of words (conftest)."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
import rdflib
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from pydantic import Field

from sut.common.self_execute import _is_read_operation
from sut.KG_full_context.agent import superseded
from sut.KG_full_context import graph as full_graph

import sut.KG_sparql_full as subject
from sut.KG_sparql_full import agent as agent_module
from sut.KG_sparql_full import index as index_module
from sut.KG_sparql_full import sparql
from sut.KG_sparql_full.sparql_llm.loaders.sparql_examples_loader import SparqlExamplesLoader

KGSparqlFullAgent, KGSparqlFullConfig = subject.KGSparqlFullAgent, subject.KGSparqlFullConfig
KGSparqlFullANIAdapter = agent_module.KGSparqlFullANIAdapter
ROOT = Path(__file__).resolve().parents[3]
NS = rdflib.Namespace(sparql.NS)

#: The examples that find nothing on the healthy campus_small (an ASK: answer false): what they look for is a fault
#: (a port down, a blackhole, a drop rule, a detached ruleset) or what campus_small has not (a hook policy, an MLAG
#: pair). They were run on graphs that have it when they were written (examples/network_examples.ttl).
EMPTY_ON_CAMPUS_SMALL = {"interfaces_not_up", "ask_interface_not_up", "discard_routes", "blocking_rules",
                         "detached_rulesets", "hook_policies", "mlag_ids", "mlag_peers"}


class FakeANI:
    """Two nodes, as KG_full_context's tests have them: writes applied, validations passed, submissions accepted."""

    env = SimpleNamespace(config=SimpleNamespace(nodes={}))

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    def node_roles(self, name):
        return ["firewall"]

    def dispatch(self, operation, arguments, *, task=None):
        self.calls.append((operation, arguments))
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
PORT_STATUS = """SELECT ?status WHERE {
  ?port a :L1Interface ; rdfs:label ?name ; :interfaceAdminStatus ?status ; :belongsTo/rdfs:label ?device .
  FILTER(STR(?device) = "firewall" && STR(?name) = "eth1")
}"""


def port_down(graph: rdflib.Graph) -> None:
    """The change the rebuilt graph shows: firewall's eth1 administratively down."""
    port = NS["L1_firewall_eth1"]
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
    checked = sparql.check(example["answer"], sparql.schema_for_validation(healthy))
    assert checked.refusal is None and checked.errors == [] and checked.fixed_query is None
    assert checked.form == sparql.FORMS[example["query_type"]]
    result = healthy.query(checked.sent)
    # An ASK's result is one boolean; a DESCRIBE's iterates its triples. Not len(result): an aggregate that finds
    # nothing has one empty binding, which len counts and iterating skips.
    found = result.askAnswer if result.type == "ASK" else len(list(result))
    name = example["iri"].rsplit(":", 1)[-1]
    assert (not found) == (name in EMPTY_ON_CAMPUS_SMALL)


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
    assert ":fw_order xsd:integer ;" in rule and "rdfs:label [ rdf:langString ]" in rule


def test_an_index_built_from_the_same_documents_is_not_built_again(words_index):
    again = index_module.Index(words_index.directory, "kg-sparql-words", embedder=words_index.embedder)
    assert again.warm()["built"] is False


def test_a_search_finds_the_example_of_its_question(words_index):
    [first, *_] = words_index.search(["The rules of one firewall ruleset in fw_order"], index_module.EXAMPLES, 3)
    assert index_module.document_id(first) == "example:ruleset_rules"


# --- the episode ----------------------------------------------------------------------------

def test_the_tools_are_sparql_llms_three_then_kg_full_contexts_five(tmp_path, store, words_index):
    adapter = KGSparqlFullANIAdapter(FakeANI(), task=TASK, artifact_directory=tmp_path)
    assert [item.name for item in adapter.tools()] == list(agent_module.TOOLS)
    assert not any(name.startswith("get_") for name in agent_module.TOOLS)


def test_the_prompt_reads_the_graph_in_sparql_and_names_no_read_tool():
    prompt = (ROOT / "sut" / "KG_sparql_full" / "prompts" / "default.txt").read_text()
    assert "# Reading the graph" in prompt and sparql.NS in prompt and "# Ontology" in prompt
    assert not any(name in prompt for name in ("get_running_config", "get_state", "get_object", "get_topology"))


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
    assert record["chars"] == len(retrieved) and {doc["type"] for doc in record["documents"]} == {"example", "class"}
    # The repository was emptied before the Turtle went in.
    methods = [(request.method, request.url.path.rsplit("/", 1)[-1]) for request in store.requests]
    assert methods[0] == ("DELETE", "statements") and ("POST", "statements") in methods


def test_a_query_is_answered_from_graphdb_and_filed_as_the_models_call(tmp_path, store, words_index, builds):
    report, model = run(tmp_path, store, words_index, call("execute_sparql_query", 0, sparql_query=PORT_STATUS), SUBMIT)
    answer = json.loads(answer_of(model, 1, 0))
    assert answer["ok"] is True and answer["results"]["rows"] == [["up"]]
    assert "PREFIX : <" in answer["query_run"]
    [sent_query] = store.queries()
    assert sent_query["infer"] == "false" and sent_query["timeout"] == "60"
    [row] = rows(report)
    assert row["category"] == "tool" and "source" not in row and row["ok"] is True
    assert row["sparql"]["rows"] == 1 and row["sparql"]["graph_version"] == 0
    assert row["sparql"]["query"] == PORT_STATUS and row["sparql"]["repository"] == "network-kg-sparql"
    index = report["ani_operations"].index(row) + 1
    assert any(index in turn["operations"] for turn in report["execution"]["model_turns"])
    assert report["execution"]["sparql"]["queries_ok"] == 1


def test_a_change_reloads_the_rebuilt_graph_and_keeps_the_retrieval(tmp_path, store, words_index, builds):
    report, model = run(tmp_path, store, words_index, call("update_object", 0, **WRITE),
                        call("execute_sparql_query", 1, sparql_query=PORT_STATUS), SUBMIT)
    assert json.loads(answer_of(model, 2, 1))["results"]["rows"] == [["down"]]
    [row] = rows(report)
    assert row["sparql"]["graph_version"] == 1
    later = {message_id: content for _kind, content, message_id in sent(model, 2)}
    assert later[agent_module.RETRIEVED_ID] == sent(model, 0)[2][1]
    assert later["knowledge_graph_0"] == superseded(agent_module.BUILT_BEFORE_FIRST_TURN, ["update_object"])
    assert "Every query reads this graph from now on." in later["knowledge_graph_1"]
    [rebuild] = report["execution"]["knowledge_graph_after_changes"]
    assert rebuild["graphdb"]["ok"] is True and rebuild["graphdb"]["graph_version"] == 1
    assert sum(request.method == "DELETE" for request in store.requests) == 2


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
    monkeypatch.setattr(index_module.Index, "search", lambda self, queries, doc_type, limit: (
        searched.append((doc_type, len(queries), limit)) or search(self, queries, doc_type, limit)))
    monkeypatch.setitem(TASK, "success_criteria", {"all_of": [
        {"type": "observed_icmp_service", "source": f"guest{number}", "destination_ip": "10.0.4.1"}
        for number in range(criteria)]})
    run(tmp_path, store, words_index, SUBMIT)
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
                         call("update_object", 1, **WRITE),
                         call("execute_sparql_query", 2, sparql_query="SELECT ?s WHERE { ?s a :VLAN } LIMIT 1"),
                         SUBMIT)
    execution = report["execution"]
    first, retrieval = execution["knowledge_graph_before_first_turn"], execution["retrieval_before_first_turn"]
    assert first["seconds"] == round(first["build_seconds"] + first["graphdb"]["seconds"], 3)
    assert before_first_turn_seconds(execution, []) == round(first["seconds"] + retrieval["seconds"], 3)
    payload = {"schema_version": "test", "scenario_id": TASK["scenario_id"], "sut_result": report}
    document = report_document(payload, tmp_path / "result.json", json.dumps(payload).encode(), trace={})
    [query] = document["sparql"]["queries"]
    assert query["graph_version"] == 1 and query["fixed_query"].startswith("PREFIX : <")
    assert [load["role"] for load in document["sparql"]["loads"]] == ["before turn 1", "after change 1 (update_object)"]
    html = render_html(document)
    for section in ("Retrieved before the first turn", "SPARQL queries", "GraphDB loads"):
        assert f"<h2>{section}</h2>" in html
    # The query in clear, not as escaped JSON, in the section, the timeline and the list of calls.
    assert html.count('<pre class="sparql">SELECT ?s WHERE { ?s a :VLAN } LIMIT 1</pre>') == 3
    assert "found: example:" in html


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
    config = KGSparqlFullConfig.from_env()
    assert (config.graphdb_url, config.graphdb_repository, config.query_seconds, config.max_context_chars) == (
        "http://graphdb:7200", "elsewhere", 5.0, 4096)
