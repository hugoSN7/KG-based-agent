"""KG_sparql_full_specialists: KG_sparql_full_multiagent with its one reader replaced by five specialists, each reading
one domain of baseV2, which the orchestrator chooses among.

What KG_sparql_full_multiagent's tests cover (a request's bounds, the writer's note, the working copy, the record of
each request) is unchanged here; what is tested is what five specialists change: each agent's prompt and tools, the
retrieval kept to a specialist's domain, an episode with every agent's tokens counted, the words the orchestrator and
the writer read, and the subject's settings.

The harness is KG_sparql_full_multiagent's: a scripted model for each agent (the orchestrator's is `model`, the others'
are given by `role_models`), the healthy campus_small Turtle (`builds`), GraphDB as an rdflib graph behind httpx's
MockTransport, fastembed by a bag of words (conftest), an ANI that answers each change it is sent (`LabANI`)."""
from __future__ import annotations

import json
import sys

from sut.common.langchain import delegation
from sut.common.prompt_variants import available_variants
from sut.KG_full_context.agent import BUILT_BEFORE_FIRST_TURN
from sut.KG_sparql_full import agent as full_module
from sut.KG_sparql_full.tests.test_graph_only_episodes import FORWARD, LabANI, apply, submit, validate
from sut.KG_sparql_full.tests.test_kg_sparql_full import (  # noqa: F401 - builds is a fixture
    PORT_DOWN, PORT_STATUS, TASK, answer_of, builds, call, model_replying)
from sut.KG_sparql_full_multiagent import agent as multi
from sut.KG_sparql_full_multiagent.tests.test_full_multiagent import (EVERY_TOOL, FailingModel, counted, kept_rules,
                                                                      own, said)
from sut.KG_sparql_full_specialists import agent as agent_module
from sut.KG_sparql_full_specialists import domains
from sut.KG_sparql_full_specialists.agent import KGSparqlFullSpecialists, KGSparqlFullSpecialistsConfig

READ_REQUEST = "Find firewall's interface eth1: its id in the graph and its administrative status."
WRITE_REQUEST = "Set the administrative status of :L1Interface_firewall_eth1 from \"up\" to \"down\"."
ROUTES_REQUEST = "The static routes of firewall, with their next hop and exit interface."
#: Every tool a prompt could name, the specialists' included.
SPECIALIST_EVERY_TOOL = {*EVERY_TOOL, *agent_module.ORCHESTRATOR_TOOLS}


def make_agent(tmp_path, store, index, orchestrator, *, ani=None, subject=KGSparqlFullSpecialists,
               config_class=KGSparqlFullSpecialistsConfig, **models_and_config):
    """The subject with scripted models: the orchestrator's, and any agent's by its role (`routing=...`)."""
    roles = {*domains.DOMAINS, delegation.WRITER}
    models = {role: model for role, model in models_and_config.items() if role in roles}
    config = {key: value for key, value in models_and_config.items() if key not in roles}
    config.setdefault("shacl", False)
    return subject(config_class(artifact_directory=str(tmp_path), **config), ani=ani or LabANI(), model=orchestrator,
                   graphdb=store.client(config_class.graphdb_repository),
                   index=index, role_models=models)


def episode(tmp_path, store, index, orchestrator, **kwargs):
    agent = make_agent(tmp_path, store, index, orchestrator, **kwargs)
    return json.loads(agent.invoke(json.dumps(TASK))), agent


def ask(domain: str, position: int, request: str = READ_REQUEST):
    return call(domains.READ_TOOLS[domain], position, request=request)


def write(position: int, request: str = WRITE_REQUEST):
    return call(agent_module.WRITE_TOOL, position, request=request)


# --- the prompts and the tools ------------------------------------------------------------------

def test_each_agent_has_its_own_prompt_and_each_specialist_its_domains_ontology(tmp_path, store, words_index):
    agent = make_agent(tmp_path, store, words_index, model_replying())
    base = multi.prompt_sections(agent.base_prompt().read_text(encoding="utf-8"))
    prompts = {"orchestrator": agent.system_prompt, **agent.agent_prompts}
    assert list(agent.agent_prompts) == [*domains.DOMAINS, delegation.WRITER]
    assert not any(token in text for text in prompts.values()
                   for token in ("{BASE_SECTION", "{DOMAIN_", "{OTHER_SPECIALISTS}"))
    # The orchestrator: the compliance rules, each specialist's tool and domain, no ontology.
    assert base["Configuration compliance"] in prompts["orchestrator"]
    assert base["Ontology"] not in prompts["orchestrator"] and "# Ontology" not in prompts["orchestrator"]
    for domain in domains.DOMAINS:
        line = f"- `{domains.READ_TOOLS[domain]}(request)`: {agent.scopes[domain]}"
        assert line in prompts["orchestrator"]
    # Each specialist: its domain's part of the ontology in place of the whole, its own tool, the other four.
    for domain in domains.DOMAINS:
        text = prompts[domain]
        assert agent.adapter_class.partition.ontology_section(domain) in text
        assert base["Ontology"] not in text and len(text) < len(base["Ontology"]) + 8_000
        assert f"with `{domains.READ_TOOLS[domain]}`" in text and agent.scopes[domain] in text
        others = [other for other in domains.DOMAINS if other != domain]
        assert all(f"`{domains.READ_TOOLS[other]}(request)`" in text for other in others)
        assert f"`{domains.READ_TOOLS[domain]}(request)`" not in text
    # The writer is KG_sparql_full_multiagent's, word for word.
    reference = multi.KGSparqlFullMultiAgent(
        multi.KGSparqlFullMultiAgentConfig(artifact_directory=str(tmp_path), shacl=False), ani=LabANI(),
        model=model_replying(), graphdb=store.client(multi.DEFAULT_REPOSITORY), index=words_index)
    assert prompts[delegation.WRITER] == reference.agent_prompts[delegation.WRITER]
    # Each prompt names its own agent's tools, and a specialist the other specialists' too.
    for role, tools in agent_module.TOOL_SETS.items():
        named = {name for name in SPECIALIST_EVERY_TOOL if name in prompts[role]}
        allowed = set(tools) | (set(domains.READ_TOOLS.values()) if role in domains.DOMAINS else set())
        assert named <= allowed, (role, named - allowed)
    assert available_variants(agent.subject_dir) == ["default"]


def test_each_specialist_keeps_every_reading_rule_of_kg_sparql_fulls_prompt(tmp_path, store, words_index):
    agent = make_agent(tmp_path, store, words_index, model_replying())
    for domain in domains.DOMAINS:
        reading, _ = kept_rules(agent.base_prompt(), {"reader": agent.agent_prompts[domain], "writer": ""})
        assert [line.split("`")[1] for line in reading] == ["execute_sparql_query(sparql_query)"], domain


def test_each_agent_is_handed_its_own_tools(tmp_path, store, words_index):
    agent = make_agent(tmp_path, store, words_index, model_replying())
    adapter = agent.adapter_class(agent.ani, task=TASK, artifact_directory=tmp_path, max_context_chars=12_000)
    orchestrator = agent._tools(adapter)
    assert [tool.name for tool in orchestrator] == list(agent_module.ORCHESTRATOR_TOOLS)
    assert [tool.name for tool in adapter.specialist_tools()] == list(multi.READER_TOOLS)
    assert [tool.name for tool in adapter.writer_tools()] == list(multi.WRITER_TOOLS)
    assert set(adapter.delegates) == {*domains.DOMAINS, delegation.WRITER}
    described = {tool.name: tool.description for tool in orchestrator}
    assert multi.READ_TOOL not in described and not any(multi.READ_TOOL in text for text in described.values())
    for domain in domains.DOMAINS:
        text = described[domains.READ_TOOLS[domain]]
        assert agent.scopes[domain] in text and "does not remember your earlier requests" in text
    assert "as a specialist gave it" in described[agent_module.WRITE_TOOL]
    assert "the reader" not in described[agent_module.WRITE_TOOL]
    assert "(your specialists)" in described[agent_module.APPLY_TOOL]


# --- an episode -----------------------------------------------------------------------------------

def test_the_orchestrator_asks_one_specialist_and_every_agents_tokens_are_counted(
        tmp_path, store, words_index, builds):
    orchestrator = model_replying(*(counted(message, 100, 10) for message in (
        validate(0), ask("interfaces", 1), write(2), apply(3, dry_run=True), apply(4), validate(5), submit(6))))
    interfaces = model_replying(counted(call("execute_sparql_query", 0, sparql_query=PORT_STATUS), 50, 5),
                                said("firewall's eth1 is :L1Interface_firewall_eth1, administratively up.", 50, 5))
    writer = model_replying(counted(call("execute_sparql_update", 0, sparql_update=PORT_DOWN), 40, 4),
                            said("Kept: :L1Interface_firewall_eth1 is now down.", 40, 4))
    report, agent = episode(tmp_path, store, words_index, orchestrator, interfaces=interfaces, writer=writer)

    assert report["status"] == "completed" and report["verified"] is True
    execution = report["execution"]
    assert execution["llm_calls"] == 11
    assert execution["token_usage"] == {"input_tokens": 880, "output_tokens": 88, "total_tokens": 968}
    agents = execution["agents"]
    assert list(agents) == list(agent_module.TOOL_SETS)
    assert (agents["interfaces"]["requests"], agents["interfaces"]["llm_calls"]) == (1, 2)
    assert agents["interfaces"]["token_usage"] == {"input_tokens": 100, "output_tokens": 10, "total_tokens": 110}
    assert agents["interfaces"]["system_prompt_chars"] == len(agent.agent_prompts["interfaces"])
    assert agents["interfaces"]["tools"] == list(multi.READER_TOOLS)
    for domain in ("routing", "filtering", "services", "qos"):
        assert (agents[domain]["requests"], agents[domain]["llm_calls"]) == (0, 0), domain
    assert (agents["writer"]["requests"], agents["writer"]["llm_calls"]) == (1, 2)

    # Each row names the agent that made it.
    [query] = own(report, "execute_sparql_query")
    [update] = own(report, "execute_sparql_update")
    [reading] = own(report, domains.READ_TOOLS["interfaces"])
    [writing] = own(report, agent_module.WRITE_TOOL)
    assert (query["agent"], update["agent"], reading["agent"], writing["agent"]) == (
        "interfaces", "writer", "orchestrator", "orchestrator")
    operations = report["ani_operations"]
    assert reading["delegation"]["operations"] == [operations.index(query)]
    assert writing["delegation"]["writes"] == {"kept": 1, "refused": 0, "pending": 1}

    # What the orchestrator read: the specialist's words, the writer's with the system's note, the application.
    assert answer_of(orchestrator, 2, 1) == "firewall's eth1 is :L1Interface_firewall_eth1, administratively up."
    assert "1 write(s) kept and 0 refused" in answer_of(orchestrator, 3, 2)
    [change] = json.loads(answer_of(orchestrator, 4, 3))["payload"]["changes"]
    assert change["commands"] == [FORWARD]
    assert json.loads(answer_of(orchestrator, 5, 4))["applied"] is True
    told = [message.content for turn in orchestrator.seen for message in turn
            if message.type in ("human", "tool") and isinstance(message.content, str)]
    assert not any("# Ontology" in text or "execute_sparql" in text or "prefix `:`" in text for text in told)
    assert not any("The reader" in text or multi.READ_TOOL in text for text in told)
    assert any("Your specialists read this graph from now on." in text for text in told)

    # The record: each request with its agent, the specialist's retrieval with its domain; each agent's tools.
    [first, second] = report["delegations"]
    assert (first["agent"], first["request"], first["ok"]) == ("interfaces", READ_REQUEST, True)
    assert first["retrieved"]["ok"] is True and first["retrieved"]["domain"] == "interfaces"
    assert second["agent"] == "writer"
    access = report["graph_tool_access"]
    assert access["agents"] == {role: list(tools) for role, tools in agent_module.TOOL_SETS.items()}
    assert access["domains"]["routing"]["tool"] == "read_routing"
    assert "Route" in access["domains"]["routing"]["classes"]


def test_each_specialist_reads_its_own_messages_and_starts_afresh(tmp_path, store, words_index, builds):
    orchestrator = model_replying(ask("routing", 0, ROUTES_REQUEST), ask("filtering", 1, READ_REQUEST),
                                  ask("routing", 2, ROUTES_REQUEST), submit(3))
    routing = model_replying(said("No static route."), said("Still none."))
    filtering = model_replying(said("Ask read_interfaces."))
    report, agent = episode(tmp_path, store, words_index, orchestrator, routing=routing, filtering=filtering)

    # The orchestrator: its own prompt, the graph's build as its specialists read it.
    first = orchestrator.seen[0]
    assert first[0].type == "system" and "# Your agents" in first[0].content
    told = "\n".join(message.content for message in first[1:] if isinstance(message.content, str))
    assert agent_module.ORCHESTRATOR_HEADER.format(built=BUILT_BEFORE_FIRST_TURN) in told
    assert "Documents retrieved" not in told and "execute_sparql_query" not in told

    # A specialist: its own prompt, the graph the store holds, its domain's documents, the request.
    system, state, documents, request = routing.seen[0]
    assert system.content == agent.agent_prompts["routing"] and "# Your domain" in system.content
    assert state.content.startswith(full_module.graph_header())
    assert documents.content.startswith(agent_module.SPECIALIST_DOCUMENTS)
    assert request.content == f"{delegation.REQUEST_LEAD}\n\n{ROUTES_REQUEST}"
    assert filtering.seen[0][0].content == agent.agent_prompts["filtering"]
    # Its second request is a conversation of its own.
    assert [message.type for message in routing.seen[1]] == ["system", "human", "human", "human"]
    agents = report["execution"]["agents"]
    assert (agents["routing"]["requests"], agents["filtering"]["requests"], agents["qos"]["requests"]) == (2, 1, 0)
    assert [row["agent"] for row in report["delegations"]] == ["routing", "filtering", "routing"]
    assert [row["request_number"] for row in report["delegations"]] == [1, 1, 2]


def test_a_specialist_retrieves_only_the_documents_of_its_domain(tmp_path, store, words_index, builds):
    request = "The QoS rules of firewall's interfaces, with their shaping rate, and the static routes toward them."
    orchestrator = model_replying(ask("qos", 0, request), ask("routing", 1, request), submit(2))
    report, _ = episode(tmp_path, store, words_index, orchestrator, qos=model_replying(said("x")),
                        routing=model_replying(said("y")))
    partition = domains.full_partition()
    for delegated in report["delegations"]:
        domain, retrieved = delegated["agent"], delegated["retrieved"]
        assert retrieved["ok"] is True and retrieved["domain"] == domain
        classes = {doc["id"].rsplit(":", 1)[-1] for doc in retrieved["documents"] if doc["type"] == "class"}
        assert classes and classes <= partition.domain_classes[domain] | partition.anchor_classes, domain
        examples = [doc for doc in retrieved["documents"] if doc["type"] == "example"]
        assert len(examples) <= agent_module.SPECIALIST_EXAMPLES
    [qos, routing] = report["delegations"]
    assert {doc["id"] for doc in qos["retrieved"]["documents"]} != {doc["id"] for doc in routing["retrieved"]["documents"]}


def test_a_specialist_that_fails_is_named_and_the_episode_goes_on(tmp_path, store, words_index, builds):
    orchestrator = model_replying(ask("services", 0), submit(1))
    report, _ = episode(tmp_path, store, words_index, orchestrator, services=FailingModel(messages=iter([])))
    answered = answer_of(orchestrator, 1, 0)
    assert answered.startswith("The services specialist gave no answer to this request: RuntimeError")
    [reading] = own(report, domains.READ_TOOLS["services"])
    assert reading["ok"] is False and reading["error"] == answered


def test_a_refused_write_sends_the_writer_back_to_a_specialist(tmp_path, store, words_index, builds):
    missing = PORT_DOWN.replace(":L1Interface_firewall_eth1", ":L1Interface_firewall_eth9")
    orchestrator = model_replying(write(0), submit(1))
    writer = model_replying(call("execute_sparql_update", 0, sparql_update=missing), said("Refused."))
    episode(tmp_path, store, words_index, orchestrator, writer=writer)
    refused = json.loads(next(message.content for message in writer.seen[1] if message.type == "tool"))
    assert refused["ok"] is False and "the orchestrator can have a specialist check each pattern" in refused["error"]
    assert "the reader" not in refused["error"]


# --- the configuration and the server -----------------------------------------------------------------

def test_it_reads_its_own_settings(monkeypatch):
    monkeypatch.setenv("KG_SPARQL_FULL_MULTIAGENT_DELEGATE_MAX_TURNS", "3")
    config = KGSparqlFullSpecialistsConfig.from_env()
    assert config.delegate_max_turns == multi.DELEGATE_MAX_TURNS
    assert config.graphdb_repository == "network-kg-sparql-specialists"
    assert config.index_directory == str(agent_module.INDEX_DIRECTORY)
    monkeypatch.setenv("KG_SPARQL_FULL_SPECIALISTS_DELEGATE_MAX_TURNS", "7")
    monkeypatch.setenv("KG_SPARQL_FULL_SPECIALISTS_MAX_APPLICATIONS", "2")
    config = KGSparqlFullSpecialistsConfig.from_env()
    assert (config.delegate_max_turns, config.max_applications) == (7, 2)


def test_the_server_serves_on_its_own_port(monkeypatch):
    from sut.KG_sparql_full_multiagent import serving
    from sut.KG_sparql_full_specialists import a2a_server

    monkeypatch.setattr(sys, "argv", ["a2a_server.py", "--delegate-max-turns", "4", "--dry-run"])
    args = a2a_server.parse_args()
    assert (args.port, args.delegate_max_turns) == (8027, 4)
    config = serving.build_config(args, KGSparqlFullSpecialistsConfig)
    assert config.delegate_max_turns == 4 and config.graphdb_repository == "network-kg-sparql-specialists"


def test_the_subject_is_kg_sparql_full_multiagent_with_a_name_of_its_own():
    assert issubclass(KGSparqlFullSpecialists, multi.KGSparqlFullMultiAgent)
    assert KGSparqlFullSpecialists.identity == "KG_sparql_full_specialists"
    assert agent_module.KGSparqlFullSpecialistsANIAdapter.artifact_name == "kg_sparql_full_specialists"
    assert KGSparqlFullSpecialists.delegate_roles() == (*domains.DOMAINS, delegation.WRITER)
    # The three-agent subjects keep their agents.
    assert multi.KGSparqlFullMultiAgent.delegate_roles() == (delegation.READER, delegation.WRITER)
