"""KG_sparql_simple_multiagent: KG_sparql_simple's graph read by a reader agent and changed by a writer agent for an
orchestrator agent, as KG_sparql_full_multiagent hands KG_sparql_full's (whose tests cover the requests, their bounds
and the record). What is tested here is what the simple ontology changes: the agents' prompts read and write the simple
graph, and an episode repairs on it with every agent's tokens counted.

The harness is KG_sparql_simple's (test_simple_graph_only_episodes) with KG_sparql_full_multiagent's scripted agents."""
from __future__ import annotations

import json
import sys

from sut.KG_full_context.agent import BUILT_BEFORE_FIRST_TURN
from sut.KG_sparql_full.tests.test_graph_only_episodes import FORWARD, LabANI, apply, submit, validate
from sut.KG_sparql_full.tests.test_kg_sparql_full import TASK, answer_of, call, model_replying
from sut.KG_sparql_full_multiagent import agent as multi
from sut.KG_sparql_full_multiagent.tests.test_full_multiagent import EVERY_TOOL, counted, kept_rules, own, said
from sut.KG_sparql_simple import agent as simple_module
from sut.KG_sparql_simple.tests.test_simple_graph_only_episodes import (  # noqa: F401 - builds is a fixture
    PORT, PORT_DOWN, builds)
from sut.KG_sparql_simple_multiagent import agent as agent_module
from sut.KG_sparql_simple_multiagent.agent import KGSparqlSimpleMultiAgent, KGSparqlSimpleMultiAgentConfig

STATUS = f"SELECT ?status WHERE {{ {PORT} :admin_status|:admin_status_L1 ?status }}"
READ_REQUEST = "Find firewall's interface eth1: its id in the graph and its administrative status."
WRITE_REQUEST = f"Set the admin_status of {PORT} from \"up\" to \"down\"."


def make_agent(tmp_path, store, index, orchestrator, *, reader=None, writer=None, **config):
    config.setdefault("shacl", False)
    return KGSparqlSimpleMultiAgent(
        KGSparqlSimpleMultiAgentConfig(artifact_directory=str(tmp_path), **config), ani=LabANI(), model=orchestrator,
        graphdb=store.client(agent_module.DEFAULT_REPOSITORY), index=index,
        role_models={role: model for role, model in (("reader", reader), ("writer", writer)) if model is not None})


def test_the_agents_prompts_read_and_write_the_simple_graph(tmp_path, store, simple_index):
    agent = make_agent(tmp_path, store, simple_index, model_replying())
    base = multi.prompt_sections(agent.base_prompt().read_text(encoding="utf-8"))
    prompts = {"orchestrator": agent.system_prompt, **agent.agent_prompts}
    assert all("{BASE_SECTION" not in text for text in prompts.values())
    # The ontology is KG_sparql_simple's card of the eight types, not KG_sparql_full's verbalized ontology.
    assert base["Ontology"] in prompts["reader"] and base["Ontology"] in prompts["writer"]
    full = multi.prompt_sections(multi.KGSparqlFullMultiAgent.base_prompt().read_text(encoding="utf-8"))
    assert full["Ontology"] not in prompts["reader"]
    assert base["Configuration compliance"] in prompts["orchestrator"]
    # The simple graph's words, in each agent's prompt.
    assert "d:<device>:<interface>" in prompts["orchestrator"]
    assert ":admin_status" in prompts["writer"] and ":L1Interface" not in prompts["writer"]
    for role, tools in multi.TOOL_SETS.items():
        named = {name for name in EVERY_TOOL if name in prompts[role]}
        assert named <= set(tools), (role, named - set(tools))


def test_the_agents_keep_every_rule_of_kg_sparql_simples_prompt(tmp_path, store, simple_index):
    agent = make_agent(tmp_path, store, simple_index, model_replying())
    reading, changing = kept_rules(agent.base_prompt(), agent.agent_prompts)
    assert [line.split("`")[1] for line in reading] == ["execute_sparql_query(sparql_query)"]
    assert changing == []


def test_each_agent_is_handed_its_own_tools_described_for_the_simple_graph(tmp_path, store, simple_index):
    agent = make_agent(tmp_path, store, simple_index, model_replying())
    adapter = agent.adapter_class(agent.ani, task=TASK, artifact_directory=tmp_path, max_context_chars=12_000)
    assert isinstance(adapter, simple_module.KGSparqlSimpleANIAdapter)
    assert [tool.name for tool in agent._tools(adapter)] == list(multi.ORCHESTRATOR_TOOLS)
    assert [tool.name for tool in adapter.reader_tools()] == list(multi.READER_TOOLS)
    writer = {tool.name: tool.description for tool in adapter.writer_tools()}
    assert list(writer) == list(multi.WRITER_TOOLS)
    assert writer["execute_sparql_update"] != multi.KGSparqlFullMultiAgentANIAdapter.descriptions[
        "execute_sparql_update"]


def test_the_three_agents_repair_the_simple_graph_and_every_agents_tokens_are_counted(
        tmp_path, store, simple_index, builds):
    orchestrator = model_replying(*(counted(message, 100, 10) for message in (
        call(multi.READ_TOOL, 0, request=READ_REQUEST), call(multi.WRITE_TOOL, 1, request=WRITE_REQUEST),
        apply(2), validate(3), submit(4))))
    reader = model_replying(counted(call("execute_sparql_query", 0, sparql_query=STATUS), 30, 3),
                            said(f"firewall's eth1 is {PORT}, admin_status up.", 30, 3))
    writer = model_replying(counted(call("execute_sparql_update", 0, sparql_update=PORT_DOWN), 20, 2),
                            said(f"Kept: {PORT} is down.", 20, 2))
    agent = make_agent(tmp_path, store, simple_index, orchestrator, reader=reader, writer=writer)
    report = json.loads(agent.invoke(json.dumps(TASK)))

    assert report["status"] == "completed" and report["verified"] is True
    execution = report["execution"]
    assert execution["llm_calls"] == 9
    assert execution["token_usage"] == {"input_tokens": 600, "output_tokens": 60, "total_tokens": 660}
    assert {role: item["llm_calls"] for role, item in execution["agents"].items()} == {
        "orchestrator": 5, "reader": 2, "writer": 2}
    # The writer changed the simple graph, and the application sent the change it holds.
    [update] = own(report, "execute_sparql_update")
    assert update["agent"] == "writer" and update["ok"] is True
    [query] = own(report, "execute_sparql_query")
    assert query["agent"] == "reader"
    applied = json.loads(answer_of(orchestrator, 3, 2))
    assert applied["applied"] is True and applied["changes"][0]["commands"] == [FORWARD]
    written = answer_of(orchestrator, 2, 1)
    assert f"{PORT} modified" in written.split("[Recorded by the system")[1]
    # The orchestrator reads the graph's messages in its own words; the reader reads the simple graph's header.
    told = [message.content for turn in orchestrator.seen for message in turn
            if message.type in ("human", "tool") and isinstance(message.content, str)]
    assert any(text.startswith(multi.ORCHESTRATOR_HEADER.format(built=BUILT_BEFORE_FIRST_TURN)) for text in told)
    assert not any("# Ontology" in text or "execute_sparql" in text or "prefix `d:`" in text for text in told)
    assert reader.seen[0][1].content.startswith(simple_module.graph_header())
    # The reader was given the simple graph's documents.
    assert reader.seen[0][2].content.startswith(multi.READER_DOCUMENTS)
    assert ":admin_status" in reader.seen[0][2].content
    assert report["graph_tool_access"]["agents"]["reader"] == list(multi.READER_TOOLS)


def read(position, request=READ_REQUEST):
    return call(multi.READ_TOOL, position, request=request)


def write(position, request=WRITE_REQUEST):
    return call(multi.WRITE_TOOL, position, request=request)


def test_each_agent_reads_messages_of_its_own_on_the_simple_graph(tmp_path, store, simple_index, builds):
    orchestrator = model_replying(read(0), write(1), submit(2))
    reader = model_replying(said("eth1 is up."))
    writer = model_replying(call("execute_sparql_update", 0, sparql_update=PORT_DOWN), said("Done."))
    make_agent(tmp_path, store, simple_index, orchestrator, reader=reader, writer=writer).invoke(json.dumps(TASK))
    # The orchestrator: its own prompt, the simple graph's build in its own words, no retrieved document.
    first = orchestrator.seen[0]
    assert first[0].type == "system" and "# Your agents" in first[0].content
    told = "\n".join(message.content for message in first[1:] if isinstance(message.content, str))
    assert multi.ORCHESTRATOR_HEADER.format(built=BUILT_BEFORE_FIRST_TURN) in told
    assert "Documents retrieved" not in told and "search_sparql" not in told
    # The reader: the simple graph's message, the documents retrieved for the request, the request.
    system, state, documents, request = reader.seen[0]
    assert system.content.startswith("# Role") and "d:<device>:<interface>" in system.content
    assert state.content.startswith(simple_module.graph_header())
    assert "It holds no change not yet applied to the network." in state.content
    assert documents.content.startswith(multi.READER_DOCUMENTS) and "d:" in documents.content
    assert request.content == f"{multi.REQUEST_LEAD}\n\n{READ_REQUEST}"
    # The writer: the simple graph's message, the update examples written on its objects, the request; its write
    # answers what it does next.
    system, state, documents, request = writer.seen[0]
    assert "execute_sparql_query" not in system.content and ":admin_status" in system.content
    assert state.content.startswith(simple_module.graph_header())
    assert documents.content.startswith(multi.WRITER_DOCUMENTS) and "d:firewall:" in documents.content
    assert request.content == f"{multi.REQUEST_LEAD}\n\n{WRITE_REQUEST}"
    kept = json.loads(next(message.content for message in writer.seen[1] if message.type == "tool"))
    assert kept["ok"] is True and kept["next"] == multi.WRITER_NEXT


def test_a_second_request_knows_the_writes_kept_on_the_simple_graph(tmp_path, store, simple_index, builds):
    orchestrator = model_replying(write(0), write(1, "Undo the last change."), read(2), submit(3))
    writer = model_replying(call("execute_sparql_update", 0, sparql_update=PORT_DOWN), said("Done."), said("Nothing."))
    reader = model_replying(said("eth1 is down."))
    report = json.loads(make_agent(tmp_path, store, simple_index, orchestrator, reader=reader,
                                   writer=writer).invoke(json.dumps(TASK)))
    second = writer.seen[2]
    assert [message.type for message in second] == ["system", "human", "human", "human"]
    state = second[1].content
    assert "with the 1 write(s) the writer kept on it since it was built" in state
    assert "- edit 1: " in state and PORT_DOWN in state and "undone by: " in state
    assert "  undone by: not recorded" not in state
    # The reader is told the change not yet applied, on the simple graph's object.
    assert f"- {PORT} modified: :admin_status" in reader.seen[0][1].content
    [_, undo] = report["delegations"][:2]
    assert undo["writes"] == {"kept": 0, "refused": 0, "pending": 1} and undo["request_number"] == 2


def test_it_reads_its_own_settings_and_serves_on_its_own_port(monkeypatch):
    from sut.KG_sparql_simple_multiagent import a2a_server
    from sut.KG_sparql_full_multiagent import serving

    monkeypatch.setenv("KG_SPARQL_FULL_MULTIAGENT_DELEGATE_MAX_TURNS", "3")
    monkeypatch.setenv("KG_SPARQL_SIMPLE_GRAPHDB_REPOSITORY", "not-this-one")
    config = KGSparqlSimpleMultiAgentConfig.from_env()
    assert config.delegate_max_turns == multi.DELEGATE_MAX_TURNS
    assert config.graphdb_repository == "network-kg-sparql-simple-multiagent"
    assert config.index_directory == str(agent_module.INDEX_DIRECTORY)
    monkeypatch.setenv("KG_SPARQL_SIMPLE_MULTIAGENT_DELEGATE_MAX_TURNS", "6")
    assert KGSparqlSimpleMultiAgentConfig.from_env().delegate_max_turns == 6
    monkeypatch.setattr(sys, "argv", ["a2a_server.py", "--dry-run"])
    args = a2a_server.parse_args()
    assert args.port == 8024
    assert serving.build_config(args, KGSparqlSimpleMultiAgentConfig).delegate_max_turns == 6
    assert KGSparqlSimpleMultiAgent.identity == "KG_sparql_simple_multiagent"
    assert issubclass(KGSparqlSimpleMultiAgent, simple_module.KGSparqlSimpleAgent)
