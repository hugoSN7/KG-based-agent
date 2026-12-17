"""KG_sparql_full_multiagent: KG_sparql_full's graph read by a reader agent and changed by a writer agent for an
orchestrator agent, every agent's model calls counted.

The harness is KG_sparql_full's (test_kg_sparql_full, test_graph_only_episodes): a scripted model for each agent (the
orchestrator's is `model`, the reader's and the writer's are given by `role_models`), the healthy campus_small Turtle
(`builds`), GraphDB as an rdflib graph behind httpx's MockTransport, fastembed by a bag of words (conftest), an ANI that
answers each change it is sent (`LabANI`)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, HumanMessage

from sut.common.prompt_variants import available_variants
from sut.KG_full_context.agent import BUILT_BEFORE_FIRST_TURN
from sut.KG_sparql_full import agent as full_module
from sut.KG_sparql_full.tests.test_graph_only_episodes import FORWARD, LabANI, apply, submit, validate
from sut.KG_sparql_full.tests.test_kg_sparql_full import (  # noqa: F401 - builds is a fixture
    PORT_DOWN, PORT_STATUS, TASK, answer_of, builds, call, model_replying, rows)
from sut.KG_sparql_full_multiagent import agent as agent_module
from sut.common.langchain import delegation
from sut.KG_sparql_full_multiagent.agent import KGSparqlFullMultiAgent, KGSparqlFullMultiAgentConfig

#: The repository, where the two policies are read.
ROOT = Path(__file__).resolve().parents[3]

READ_REQUEST = "Find firewall's interface eth1: its id in the graph and its administrative status."
WRITE_REQUEST = "Set the administrative status of :L1Interface_firewall_eth1 from \"up\" to \"down\"."
#: Every tool a prompt could name: each agent's prompt names its own alone.
EVERY_TOOL = {*agent_module.ORCHESTRATOR_TOOLS, *agent_module.READER_TOOLS, *agent_module.WRITER_TOOLS,
              "search_sparql_update_examples", "get_running_config", "update_config", "get_topology"}


def counted(message: AIMessage, input_tokens: int, output_tokens: int) -> AIMessage:
    """`message` as a provider answers it: the tokens it cost, and the model that answered."""
    return message.model_copy(update={
        "usage_metadata": {"input_tokens": input_tokens, "output_tokens": output_tokens,
                           "total_tokens": input_tokens + output_tokens},
        "response_metadata": {"model_name": "provider/scripted"}})


def said(text: str, input_tokens: int = 0, output_tokens: int = 0) -> AIMessage:
    return counted(AIMessage(content=text), input_tokens, output_tokens)


def read(position: int, request: str = READ_REQUEST) -> AIMessage:
    return call(agent_module.READ_TOOL, position, request=request)


def write(position: int, request: str = WRITE_REQUEST) -> AIMessage:
    return call(agent_module.WRITE_TOOL, position, request=request)


def make_agent(tmp_path, store, index, orchestrator, *, reader=None, writer=None, ani=None, **config):
    config.setdefault("shacl", False)
    return KGSparqlFullMultiAgent(
        KGSparqlFullMultiAgentConfig(artifact_directory=str(tmp_path), **config), ani=ani or LabANI(),
        model=orchestrator, graphdb=store.client(agent_module.DEFAULT_REPOSITORY), index=index,
        role_models={role: model for role, model in (("reader", reader), ("writer", writer)) if model is not None})


def episode(tmp_path, store, index, orchestrator, **kwargs):
    agent = make_agent(tmp_path, store, index, orchestrator, **kwargs)
    return json.loads(agent.invoke(json.dumps(TASK))), agent


def own(report, operation):
    return [row for row in rows(report, operation) if not row.get("source")]


# --- the prompts and the tools ------------------------------------------------------------------

def test_each_agent_has_its_own_prompt_built_on_kg_sparql_fulls_sections(tmp_path, store, words_index):
    agent = make_agent(tmp_path, store, words_index, model_replying())
    base = agent_module.prompt_sections(agent.base_prompt().read_text(encoding="utf-8"))
    prompts = {"orchestrator": agent.system_prompt, **agent.agent_prompts}
    assert all("{BASE_SECTION" not in text for text in prompts.values())
    # The ontology is the reader's and the writer's, the compliance rules the orchestrator's, as KG_sparql_full's
    # prompt has them.
    assert base["Ontology"] in prompts["reader"] and base["Ontology"] in prompts["writer"]
    assert base["Ontology"] not in prompts["orchestrator"]
    assert base["Configuration compliance"] in prompts["orchestrator"]
    assert len(prompts["orchestrator"]) < len(prompts["reader"]) / 2
    # Each prompt names its own agent's tools, and no other agent's.
    for role, tools in agent_module.TOOL_SETS.items():
        named = {name for name in EVERY_TOOL if name in prompts[role]}
        assert named <= set(tools), (role, named - set(tools))
    # The two agents' prompts are no variant of the orchestrator's.
    assert available_variants(agent.subject_dir) == ["default"]


def kept_rules(base_prompt, prompts):
    """The rules of the subject's prompt the reader's and the writer's prompts leave out: a bullet of its
    `# Reading the graph` missing from the reader's, one of its `# Changing the graph` missing from the writer's."""
    base = agent_module.prompt_sections(base_prompt.read_text(encoding="utf-8"))
    bullets = lambda section: [line for line in base[section].splitlines() if line.startswith("- ")]
    return ([line for line in bullets("Reading the graph") if line not in prompts["reader"]],
            [line for line in bullets("Changing the graph") if line not in prompts["writer"]])


def test_the_agents_keep_every_rule_of_kg_sparql_fulls_prompt(tmp_path, store, words_index):
    agent = make_agent(tmp_path, store, words_index, model_replying())
    reading, changing = kept_rules(agent.base_prompt(), agent.agent_prompts)
    # The one rule rewritten: the reader's query tool names no update tool it has not.
    assert [line.split("`")[1] for line in reading] == ["execute_sparql_query(sparql_query)"]
    assert changing == []


def test_each_agent_is_handed_its_own_tools(tmp_path, store, words_index):
    agent = make_agent(tmp_path, store, words_index, model_replying())
    adapter = agent.adapter_class(agent.ani, task=TASK, artifact_directory=tmp_path, max_context_chars=12_000)
    orchestrator = agent._tools(adapter)
    assert [tool.name for tool in orchestrator] == list(agent_module.ORCHESTRATOR_TOOLS)
    assert [tool.name for tool in adapter.reader_tools()] == list(agent_module.READER_TOOLS)
    assert [tool.name for tool in adapter.writer_tools()] == list(agent_module.WRITER_TOOLS)
    assert set(adapter.delegates) == {"reader", "writer"}
    described = {tool.name: tool.description for tool in [*orchestrator, *adapter.reader_tools(),
                                                          *adapter.writer_tools()]}
    assert described["execute_sparql_query"].count("the writer agent changes the graph") == 1
    assert "the orchestrator carries the graph's changes" in described["execute_sparql_update"]
    assert agent_module.READ_TOOL in described[agent_module.APPLY_TOOL]
    assert agent_module.WRITE_TOOL in described[agent_module.APPLY_TOOL]
    assert "does not remember your earlier requests" in described[agent_module.READ_TOOL]


# --- an episode -----------------------------------------------------------------------------------

def test_the_three_agents_repair_and_every_agents_tokens_are_counted(tmp_path, store, words_index, builds):
    orchestrator = model_replying(*(counted(message, 100, 10) for message in (
        validate(0), read(1), write(2), apply(3, dry_run=True), apply(4), validate(5), submit(6))))
    reader = model_replying(counted(call("execute_sparql_query", 0, sparql_query=PORT_STATUS), 50, 5),
                            said("firewall's eth1 is :L1Interface_firewall_eth1, administratively up.", 50, 5))
    writer = model_replying(counted(call("execute_sparql_update", 0, sparql_update=PORT_DOWN), 40, 4),
                            said("Kept: :L1Interface_firewall_eth1 is now down.", 40, 4))
    report, agent = episode(tmp_path, store, words_index, orchestrator, reader=reader, writer=writer)

    assert report["status"] == "completed" and report["verified"] is True
    execution = report["execution"]
    # Every agent's model calls, summed: 7 of the orchestrator's, 2 of the reader's, 2 of the writer's.
    assert execution["llm_calls"] == 11
    assert execution["token_usage"] == {"input_tokens": 880, "output_tokens": 88, "total_tokens": 968}
    agents = execution["agents"]
    assert (agents["orchestrator"]["llm_calls"], agents["orchestrator"]["token_usage"]) == (
        7, {"input_tokens": 700, "output_tokens": 70, "total_tokens": 770})
    assert (agents["reader"]["requests"], agents["reader"]["llm_calls"], agents["reader"]["token_usage"]) == (
        1, 2, {"input_tokens": 100, "output_tokens": 10, "total_tokens": 110})
    assert (agents["writer"]["requests"], agents["writer"]["llm_calls"], agents["writer"]["token_usage"]) == (
        1, 2, {"input_tokens": 80, "output_tokens": 8, "total_tokens": 88})
    assert [turn["request"] for turn in agents["reader"]["model_turns"]] == [1, 1]
    assert agents["writer"]["tools"] == list(agent_module.WRITER_TOOLS)
    assert agents["reader"]["system_prompt_chars"] == len(agent.agent_prompts["reader"])
    # The orchestrator's turns stay its own.
    assert len(execution["model_turns"]) == 7
    assert execution["model_parameters"]["delegate_max_turns"] == agent_module.DELEGATE_MAX_TURNS

    # Each row names the agent that made it: the query the reader's, the write the writer's, the rest the
    # orchestrator's.
    [query] = own(report, "execute_sparql_query")
    [update] = own(report, "execute_sparql_update")
    [reading] = own(report, agent_module.READ_TOOL)
    [writing] = own(report, agent_module.WRITE_TOOL)
    assert (query["agent"], update["agent"], reading["agent"], writing["agent"]) == (
        "reader", "writer", "orchestrator", "orchestrator")
    assert {row["agent"] for row in own(report, "apply_graph_to_network")} == {"orchestrator"}
    assert {row["agent"] for row in own(report, "execute_validation")} == {"orchestrator"}
    assert update["ok"] is True
    operations = report["ani_operations"]
    assert reading["delegation"]["operations"] == [operations.index(query)]
    assert writing["delegation"]["operations"] == [operations.index(update)]
    assert writing["delegation"]["writes"] == {"kept": 1, "refused": 0, "pending": 1}
    assert reading["arguments"] == {"request": READ_REQUEST} and reading["ok"] is True

    # What the orchestrator read: the reader's words, then the writer's with what the system records of its writes.
    assert answer_of(orchestrator, 2, 1) == "firewall's eth1 is :L1Interface_firewall_eth1, administratively up."
    written = answer_of(orchestrator, 3, 2)
    assert written.startswith("Kept: :L1Interface_firewall_eth1 is now down.\n\n[Recorded by the system")
    assert "1 write(s) kept and 0 refused" in written and "1 change(s) not yet applied" in written
    assert ":L1Interface_firewall_eth1" in written.split("[Recorded by the system")[1]
    preview = json.loads(answer_of(orchestrator, 4, 3))
    [change] = preview["payload"]["changes"]
    assert change["commands"] == [FORWARD] and "Nothing was sent" in preview["next"]
    applied = json.loads(answer_of(orchestrator, 5, 4))
    assert applied["applied"] is True
    # Nothing the orchestrator read names a section of a prompt or a tool it has not: neither the build's message nor
    # the rebuild's after the application.
    told = [message.content for turn in orchestrator.seen for message in turn
            if message.type in ("human", "tool") and isinstance(message.content, str)]
    assert not any("# Ontology" in text or "execute_sparql" in text or "prefix `:`" in text for text in told)
    assert any("The reader reads this graph from now on." in text for text in told)

    # The record of each request.
    [first, second] = report["delegations"]
    assert (first["agent"], first["request"], first["ok"], first["request_number"]) == ("reader", READ_REQUEST, True, 1)
    assert first["retrieved"]["ok"] is True and first["retrieved"]["documents"]
    assert (second["agent"], second["writes"]) == ("writer", {"kept": 1, "refused": 0, "pending": 1})
    assert second["index"] == operations.index(writing)
    assert report["graph_tool_access"]["agents"]["writer"] == list(agent_module.WRITER_TOOLS)


def test_each_agent_reads_messages_of_its_own(tmp_path, store, words_index, builds):
    orchestrator = model_replying(read(0), write(1), submit(2))
    reader = model_replying(said("eth1 is up."))
    writer = model_replying(call("execute_sparql_update", 0, sparql_update=PORT_DOWN), said("Done."))
    episode(tmp_path, store, words_index, orchestrator, reader=reader, writer=writer)

    # The orchestrator: its own prompt, the graph's build in its own tools' words, no retrieved document.
    first = orchestrator.seen[0]
    assert first[0].type == "system" and "# Your agents" in first[0].content
    told = "\n".join(message.content for message in first[1:] if isinstance(message.content, str))
    assert agent_module.ORCHESTRATOR_HEADER.format(built=BUILT_BEFORE_FIRST_TURN) in told
    assert "# Ontology" not in told and "prefix `:`" not in told
    assert "execute_sparql_query" not in told and "execute_sparql_update" not in told
    assert "Documents retrieved" not in told and "search_sparql" not in told

    # The reader: its own prompt, the graph the store holds, the documents retrieved for the request, the request.
    system, state, documents, request = reader.seen[0]
    assert system.type == "system" and system.content.startswith("# Role") and "# Ontology" in system.content
    assert "execute_sparql_update" not in system.content
    assert state.type == "human" and "It holds no change not yet applied to the network." in state.content
    # The reader reads the graph's message as KG_sparql_full writes it: its prompt holds the section it names.
    assert state.content.startswith(full_module.graph_header())
    assert documents.content.startswith(agent_module.READER_DOCUMENTS)
    assert request.content == f"{agent_module.REQUEST_LEAD}\n\n{READ_REQUEST}"

    # The writer: the update examples retrieved and the list of every one, the request; its write answers what it
    # does next.
    system, state, documents, request = writer.seen[0]
    assert "execute_sparql_query" not in system.content and "# The graph's terms" in system.content
    assert documents.content.startswith(agent_module.WRITER_DOCUMENTS)
    assert "search_sparql_update_examples" in documents.content
    assert request.content == f"{agent_module.REQUEST_LEAD}\n\n{WRITE_REQUEST}"
    kept = json.loads(next(message.content for message in writer.seen[1] if message.type == "tool"))
    assert kept["ok"] is True and kept["next"] == agent_module.WRITER_NEXT


def test_a_second_request_starts_afresh_and_knows_the_writes_kept(tmp_path, store, words_index, builds):
    orchestrator = model_replying(write(0), write(1, "Undo the last change."), read(2), submit(3))
    writer = model_replying(call("execute_sparql_update", 0, sparql_update=PORT_DOWN), said("Done."), said("Nothing."))
    reader = model_replying(said("eth1 is down."))
    report, _ = episode(tmp_path, store, words_index, orchestrator, reader=reader, writer=writer)
    # The second request is a conversation of its own: its system prompt, its three messages, nothing of the first.
    second = writer.seen[2]
    assert [message.type for message in second] == ["system", "human", "human", "human"]
    state = second[1].content
    assert "with the 1 write(s) the writer kept on it since it was built" in state
    assert "- edit 1: " in state and PORT_DOWN in state and "undone by: " in state
    assert "  undone by: not recorded" not in state
    # The reader is told the change not yet applied.
    assert ":L1Interface_firewall_eth1 " in reader.seen[0][1].content
    assert "not yet applied to the network (pending)" in reader.seen[0][1].content
    [_, undo] = report["delegations"][:2]
    assert undo["writes"] == {"kept": 0, "refused": 0, "pending": 1} and undo["request_number"] == 2


# --- the bounds of a request ------------------------------------------------------------------------

def test_a_request_past_its_turns_is_told_to_answer_then_ends(tmp_path, store, words_index, builds):
    orchestrator = model_replying(read(0), submit(1))
    query = call("execute_sparql_query", 0, sparql_query=PORT_STATUS)
    reader = model_replying(query, query.model_copy(update={"tool_calls": [{**query.tool_calls[0], "id": "c1"}]}),
                            said("never read"))
    report, _ = episode(tmp_path, store, words_index, orchestrator, reader=reader, delegate_max_turns=2)
    # The second call, the last, was told to answer; it called a tool, and no third call was made.
    assert len(reader.seen) == 2
    assert reader.seen[1][-1].content == agent_module.READER_LAST_TURN
    answered = answer_of(orchestrator, 1, 0)
    assert answered == "The reader gave no answer to this request within its 2 turns."
    [reading] = own(report, agent_module.READ_TOOL)
    assert reading["ok"] is False and reading["delegation"]["turn_limit_reached"] is True
    assert len(reading["delegation"]["operations"]) == 2
    assert report["execution"]["agents"]["reader"]["llm_calls"] == 2


def test_a_reply_without_words_is_sent_back_once(tmp_path, store, words_index, builds):
    orchestrator = model_replying(read(0), submit(1))
    reader = model_replying(AIMessage(content=""), said("eth1 is up."))
    report, _ = episode(tmp_path, store, words_index, orchestrator, reader=reader)
    assert reader.seen[1][-1].content == agent_module.EMPTY_ANSWER
    assert answer_of(orchestrator, 1, 0) == "eth1 is up."


class FailingModel(GenericFakeChatModel):
    def bind_tools(self, tools, *, tool_choice=None, **kwargs):
        return self

    def _generate(self, messages, *args, **kwargs):
        raise RuntimeError("the provider did not answer")


def test_an_agent_that_fails_is_said_and_the_episode_goes_on(tmp_path, store, words_index, builds):
    orchestrator = model_replying(read(0), submit(1))
    report, _ = episode(tmp_path, store, words_index, orchestrator, reader=FailingModel(messages=iter([])))
    answered = answer_of(orchestrator, 1, 0)
    assert answered.startswith("The reader gave no answer to this request: RuntimeError: the provider did not answer")
    [reading] = own(report, agent_module.READ_TOOL)
    assert reading["ok"] is False and reading["error"] == answered
    assert report["delegations"][0]["error"].startswith("RuntimeError")
    assert report["execution"]["agents"]["reader"]["requests"] == 1


# --- the configuration and the server -----------------------------------------------------------------

def test_it_reads_its_own_settings(monkeypatch):
    monkeypatch.setenv("KG_SPARQL_FULL_DELEGATE_MAX_TURNS", "3")
    monkeypatch.setenv("KG_SPARQL_FULL_GRAPHDB_REPOSITORY", "not-this-one")
    config = KGSparqlFullMultiAgentConfig.from_env()
    assert config.delegate_max_turns == agent_module.DELEGATE_MAX_TURNS
    assert config.graphdb_repository == "network-kg-sparql-multiagent"
    assert config.index_directory == str(agent_module.INDEX_DIRECTORY)
    monkeypatch.setenv("KG_SPARQL_FULL_MULTIAGENT_DELEGATE_MAX_TURNS", "7")
    monkeypatch.setenv("KG_SPARQL_FULL_MULTIAGENT_MAX_APPLICATIONS", "2")
    config = KGSparqlFullMultiAgentConfig.from_env()
    assert (config.delegate_max_turns, config.max_applications) == (7, 2)


def test_the_server_takes_the_turns_of_a_request(monkeypatch):
    from sut.KG_sparql_full_multiagent import a2a_server, serving

    monkeypatch.setattr(sys, "argv", ["a2a_server.py", "--delegate-max-turns", "4", "--dry-run"])
    args = a2a_server.parse_args()
    assert (args.port, args.delegate_max_turns) == (8023, 4)
    config = serving.build_config(args, KGSparqlFullMultiAgentConfig)
    assert config.delegate_max_turns == 4 and config.graphdb_repository == "network-kg-sparql-multiagent"


def test_the_subject_is_kg_sparql_full_with_a_name_of_its_own():
    assert issubclass(KGSparqlFullMultiAgent, full_module.KGSparqlFullAgent)
    assert KGSparqlFullMultiAgent.identity == "KG_sparql_full_multiagent"
    assert agent_module.KGSparqlFullMultiAgentANIAdapter.artifact_name == "kg_sparql_full_multiagent"
    assert delegation.AGENTS == ("orchestrator", "reader", "writer")


@pytest.mark.parametrize("pending, shown", [(0, 0), (3, 3), (25, 21)])
def test_the_writers_note_lists_the_changes_not_yet_applied(pending, shown):
    items = [{"node": f":Node_{n}", "change": "modified", "predicates": [":status"]} for n in range(pending)]
    note = agent_module.writer_note(1, 2, items)
    assert note.startswith("[Recorded by the system, not written by the writer: 1 write(s) kept and 2 refused")
    assert note.count("\n- ") == shown
    assert ("and 5 more" in note) is (pending == 25)


@pytest.mark.parametrize("policy, refused, back", [
    ("sut/KG_sparql_full/graph_management/write_policy.py",
     ":MACAddress_02_00_0a_00_01_96 is no node of the graph, and the update does not create it (a new node takes its "
     "class); closest: :MACAddress_02_00_0a_00_04_96. Query the node's IRI first",
     "Write no other node in its place: answer that the orchestrator must give the node's IRI, as the reader read it"),
    ("sut/KG_sparql_simple/graph_management/write_policy.py",
     "d:mac_02_00_0a_00_01_96 is no object of the graph, and the update does not create it (a new object takes its "
     "type). Query its IRI first",
     "Write no other object in its place: answer that the orchestrator must give its IRI, as the reader read it"),
])
def test_a_write_refused_for_a_node_the_graph_does_not_hold_sends_the_writer_back_to_the_orchestrator(
        policy, refused, back):
    # The writer has no query tool: the IRI is the orchestrator's to give, as the reader read it. The sentence each
    # subject's policy ends its refusal with is still the one rewritten here.
    ending = refused.rsplit(". ", 1)[1]
    assert ending in (ROOT / policy).read_text(encoding="utf-8")
    worded = agent_module.for_writer(refused)
    assert worded.endswith(back) and "Query" not in worded
    assert "closest: :MACAddress_02_00_0a_00_04_96" in worded or "closest" not in refused
