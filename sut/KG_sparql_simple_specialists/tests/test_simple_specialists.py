"""KG_sparql_simple_specialists: KG_sparql_simple_multiagent with its one reader replaced by five specialists, each
reading one domain of simpleV2, as KG_sparql_full_specialists replaces KG_sparql_full_multiagent's (whose tests cover
the tools, the bounds of a request and the record of each). What is tested here is what the simple ontology changes:
the specialists' prompts read the simple graph, each with its domain's part of KG_sparql_simple's card of the types,
their retrieval is kept to simpleV2's split, and an episode repairs on the simple graph with every agent's tokens
counted.

The harness is KG_sparql_simple_multiagent's: KG_sparql_simple's (test_simple_graph_only_episodes) with scripted
agents."""
from __future__ import annotations

import json
import sys

from sut.common.langchain import delegation
from sut.KG_full_context.agent import BUILT_BEFORE_FIRST_TURN
from sut.KG_sparql_full.tests.test_graph_only_episodes import FORWARD, apply, submit, validate
from sut.KG_sparql_full.tests.test_kg_sparql_full import TASK, answer_of, call, model_replying
from sut.KG_sparql_full_multiagent import agent as multi
from sut.KG_sparql_full_multiagent.tests.test_full_multiagent import counted, kept_rules, own, said
from sut.KG_sparql_full_specialists import agent as specialists
from sut.KG_sparql_full_specialists import domains
from sut.KG_sparql_full_specialists.tests.test_full_specialists import (SPECIALIST_EVERY_TOOL, ask,
                                                                        make_agent as make_full_agent, write)
from sut.KG_sparql_simple import agent as simple_module
from sut.KG_sparql_simple.tests.test_simple_graph_only_episodes import (  # noqa: F401 - builds is a fixture
    PORT, PORT_DOWN, builds)
from sut.KG_sparql_simple_multiagent import agent as simple_multi
from sut.KG_sparql_simple_specialists import agent as agent_module
from sut.KG_sparql_simple_specialists.agent import KGSparqlSimpleSpecialists, KGSparqlSimpleSpecialistsConfig

STATUS = f"SELECT ?status WHERE {{ {PORT} :admin_status|:admin_status_L1 ?status }}"
READ_REQUEST = "Find firewall's interface eth1: its id in the graph and its administrative status."
WRITE_REQUEST = f"Set the admin_status of {PORT} from \"up\" to \"down\"."


def make_agent(tmp_path, store, index, orchestrator, **kwargs):
    return make_full_agent(tmp_path, store, index, orchestrator, subject=KGSparqlSimpleSpecialists,
                           config_class=KGSparqlSimpleSpecialistsConfig, **kwargs)


def test_each_specialist_reads_the_simple_graph_with_its_domains_part_of_the_card(tmp_path, store, simple_index):
    agent = make_agent(tmp_path, store, simple_index, model_replying())
    base = multi.prompt_sections(agent.base_prompt().read_text(encoding="utf-8"))
    prompts = {"orchestrator": agent.system_prompt, **agent.agent_prompts}
    assert not any(token in text for text in prompts.values()
                   for token in ("{BASE_SECTION", "{DOMAIN_", "{OTHER_SPECIALISTS}"))
    assert base["Configuration compliance"] in prompts["orchestrator"]
    assert "d:<device>:<interface>" in prompts["orchestrator"] and "# Ontology" not in prompts["orchestrator"]
    for domain in domains.DOMAINS:
        text = prompts[domain]
        assert domains.simple_section(domain, base["Ontology"]) in text and base["Ontology"] not in text
        assert "d:<device>:<interface>" in text and ":L3Interface" not in text and "factKind" not in text
        assert f"with `{domains.READ_TOOLS[domain]}`" in text
    qos = multi.prompt_sections(prompts["qos"])["Ontology"]
    assert "`shaping_rate`" in qos and "`ip_forwarding`" not in qos
    # The writer is KG_sparql_simple_multiagent's, word for word.
    reference = simple_multi.KGSparqlSimpleMultiAgent(
        simple_multi.KGSparqlSimpleMultiAgentConfig(artifact_directory=str(tmp_path), shacl=False),
        ani=None, model=model_replying(), graphdb=store.client(simple_multi.DEFAULT_REPOSITORY), index=simple_index)
    assert prompts[delegation.WRITER] == reference.agent_prompts[delegation.WRITER]
    for role, tools in specialists.TOOL_SETS.items():
        named = {name for name in SPECIALIST_EVERY_TOOL if name in prompts[role]}
        allowed = set(tools) | (set(domains.READ_TOOLS.values()) if role in domains.DOMAINS else set())
        assert named <= allowed, (role, named - allowed)


def test_each_specialist_keeps_every_reading_rule_of_kg_sparql_simples_prompt(tmp_path, store, simple_index):
    agent = make_agent(tmp_path, store, simple_index, model_replying())
    for domain in domains.DOMAINS:
        reading, _ = kept_rules(agent.base_prompt(), {"reader": agent.agent_prompts[domain], "writer": ""})
        assert [line.split("`")[1] for line in reading] == ["execute_sparql_query(sparql_query)"], domain


def test_the_orchestrator_has_the_specialists_tools_described_for_the_simple_graph(tmp_path, store, simple_index):
    agent = make_agent(tmp_path, store, simple_index, model_replying())
    adapter = agent.adapter_class(agent.ani, task=TASK, artifact_directory=tmp_path, max_context_chars=12_000)
    assert isinstance(adapter, simple_module.KGSparqlSimpleANIAdapter)
    orchestrator = {tool.name: tool.description for tool in agent._tools(adapter)}
    assert list(orchestrator) == list(specialists.ORCHESTRATOR_TOOLS)
    assert set(adapter.delegates) == {*domains.DOMAINS, delegation.WRITER}
    writer = {tool.name: tool.description for tool in adapter.writer_tools()}
    assert writer == {tool.name: tool.description for tool in simple_multi.KGSparqlSimpleMultiAgentANIAdapter(
        agent.ani, task=TASK, artifact_directory=tmp_path, max_context_chars=12_000).writer_tools()}


def test_a_specialist_repairs_with_the_writer_on_the_simple_graph_and_every_agents_tokens_are_counted(
        tmp_path, store, simple_index, builds):
    orchestrator = model_replying(*(counted(message, 100, 10) for message in (
        ask("interfaces", 0, READ_REQUEST), write(1, WRITE_REQUEST), apply(2), validate(3), submit(4))))
    interfaces = model_replying(counted(call("execute_sparql_query", 0, sparql_query=STATUS), 30, 3),
                                said(f"firewall's eth1 is {PORT}, admin_status up.", 30, 3))
    writer = model_replying(counted(call("execute_sparql_update", 0, sparql_update=PORT_DOWN), 20, 2),
                            said(f"Kept: {PORT} is down.", 20, 2))
    agent = make_agent(tmp_path, store, simple_index, orchestrator, interfaces=interfaces, writer=writer)
    report = json.loads(agent.invoke(json.dumps(TASK)))

    assert report["status"] == "completed" and report["verified"] is True
    execution = report["execution"]
    assert execution["llm_calls"] == 9
    assert execution["token_usage"] == {"input_tokens": 600, "output_tokens": 60, "total_tokens": 660}
    assert {role: item["llm_calls"] for role, item in execution["agents"].items()} == {
        "orchestrator": 5, "interfaces": 2, "routing": 0, "filtering": 0, "services": 0, "qos": 0, "writer": 2}
    [query] = own(report, "execute_sparql_query")
    [update] = own(report, "execute_sparql_update")
    assert (query["agent"], update["agent"], update["ok"]) == ("interfaces", "writer", True)
    applied = json.loads(answer_of(orchestrator, 3, 2))
    assert applied["applied"] is True and applied["changes"][0]["commands"] == [FORWARD]
    # The orchestrator reads the graph's messages as its specialists read it; a specialist reads the simple graph's.
    told = [message.content for turn in orchestrator.seen for message in turn
            if message.type in ("human", "tool") and isinstance(message.content, str)]
    assert any(text.startswith(specialists.ORCHESTRATOR_HEADER.format(built=BUILT_BEFORE_FIRST_TURN))
               for text in told)
    assert not any("# Ontology" in text or "execute_sparql" in text or "prefix `d:`" in text for text in told)
    assert not any("The reader" in text for text in told)
    system, state, documents, request = interfaces.seen[0]
    assert system.content == agent.agent_prompts["interfaces"]
    assert state.content.startswith(simple_module.graph_header())
    assert documents.content.startswith(specialists.SPECIALIST_DOCUMENTS) and "d:" in documents.content
    assert request.content == f"{delegation.REQUEST_LEAD}\n\n{READ_REQUEST}"
    # Its retrieval kept to its domain of simpleV2.
    [first, _] = report["delegations"]
    partition = agent_module.KGSparqlSimpleSpecialistsANIAdapter.partition
    assert first["retrieved"]["domain"] == "interfaces" and partition.name == "simpleV2"
    classes = {doc["id"].rsplit(":", 1)[-1] for doc in first["retrieved"]["documents"] if doc["type"] == "class"}
    assert classes and classes <= partition.domain_classes["interfaces"] | partition.anchor_classes


def test_it_reads_its_own_settings_and_serves_on_its_own_port(monkeypatch):
    from sut.KG_sparql_full_multiagent import serving
    from sut.KG_sparql_simple_specialists import a2a_server

    monkeypatch.setenv("KG_SPARQL_SIMPLE_MULTIAGENT_DELEGATE_MAX_TURNS", "3")
    config = KGSparqlSimpleSpecialistsConfig.from_env()
    assert config.delegate_max_turns == multi.DELEGATE_MAX_TURNS
    assert config.graphdb_repository == "network-kg-sparql-simple-specialists"
    assert config.index_directory == str(agent_module.INDEX_DIRECTORY)
    monkeypatch.setenv("KG_SPARQL_SIMPLE_SPECIALISTS_DELEGATE_MAX_TURNS", "6")
    assert KGSparqlSimpleSpecialistsConfig.from_env().delegate_max_turns == 6
    monkeypatch.setattr(sys, "argv", ["a2a_server.py", "--dry-run"])
    args = a2a_server.parse_args()
    assert args.port == 8028
    assert serving.build_config(args, KGSparqlSimpleSpecialistsConfig).delegate_max_turns == 6
    assert KGSparqlSimpleSpecialists.identity == "KG_sparql_simple_specialists"
    assert issubclass(KGSparqlSimpleSpecialists, simple_multi.KGSparqlSimpleMultiAgent)
    assert agent_module.KGSparqlSimpleSpecialistsANIAdapter.artifact_name == "kg_sparql_simple_specialists"
