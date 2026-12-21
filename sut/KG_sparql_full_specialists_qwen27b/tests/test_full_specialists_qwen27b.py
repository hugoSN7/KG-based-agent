"""KG_sparql_full_specialists_qwen27b: KG_sparql_full_specialists with its five specialists always on a Qwen3.8-27B.

What is tested here is that one change. Each specialist's model is built on the Qwen3.8-27B at the specialists'
endpoint, by default OpenRouter with the repository's OpenRouter key, never at the run's. The orchestrator and the
writer stay on the run's model. The settings are read under the subject's own prefix and refused as KG_perfect_tools
refuses its reader's. The record names the specialists' model. The rest is KG_sparql_full_specialists', whose tests
cover it: its prompts are copied here unchanged, and a test holds them equal. KG_perfect_tools' tests cover the
functions both subjects share (the routing, the thinking, the checks of the endpoint and of the providers).

The harness is KG_sparql_full_specialists' (a scripted model per agent, the healthy campus_small Turtle, GraphDB as an
rdflib graph). No endpoint is asked: `probed` answers for every base URL."""
from __future__ import annotations

import json
import sys

import pytest

from sut.common.langchain import delegation
from sut.KG_sparql_full.tests.test_graph_only_episodes import apply, submit, validate
from sut.KG_sparql_full.tests.test_kg_sparql_full import (  # noqa: F401 - builds is a fixture
    PORT_DOWN, PORT_STATUS, TASK, builds, call, model_replying)
from sut.KG_sparql_full_multiagent import agent as multi
from sut.KG_sparql_full_multiagent.tests.test_full_multiagent import counted, said
from sut.KG_sparql_full_specialists import agent as specialists
from sut.KG_sparql_full_specialists import domains
from sut.KG_sparql_full_specialists.tests.test_full_specialists import ask, make_agent as make_specialists_agent, write
from sut.KG_perfect_tools.agent import OPENROUTER_API_BASE, READER_MODEL, READER_PROVIDERS, reader_endpoint_problem
from sut.KG_perfect_tools.tests.test_perfect_tools import (ENDPOINTS, OPENROUTER_SERVING, ROUTED, RUN_BASE, RUN_MODEL,
                                                           VLLM_BASE, VLLM_MODEL, VLLM_SERVING)
from sut.KG_sparql_full_specialists_qwen27b import agent as agent_module
from sut.KG_sparql_full_specialists_qwen27b.agent import (KGSparqlFullSpecialistsQwen27b,
                                                          KGSparqlFullSpecialistsQwen27bConfig)

PREFIX = KGSparqlFullSpecialistsQwen27bConfig.ENV_PREFIX


@pytest.fixture(autouse=True)
def probed(monkeypatch):
    """No endpoint is asked: each base URL is answered from `answers`, and every base asked is kept in `asked`."""
    answers = {OPENROUTER_API_BASE: OPENROUTER_SERVING, VLLM_BASE: VLLM_SERVING,
               RUN_BASE: {"served_model_names": [RUN_MODEL]}}
    asked: list[str | None] = []

    def probe(base):
        asked.append(base)
        return answers.get(base)

    monkeypatch.setattr(agent_module, "probe_serving", probe)
    monkeypatch.setattr("sut.common.langchain.baseline_agent.probe_serving", probe)
    return asked


@pytest.fixture
def no_keys(monkeypatch):
    """None of the keys and endpoints the configuration reads is in the environment."""
    for name in ("OPENROUTER_KEY", "OPENROUTER_API_KEY", f"{PREFIX}_READER_API_KEY", f"{PREFIX}_READER_API_BASE",
                 f"{PREFIX}_READER_MODEL", f"{PREFIX}_READER_PROVIDERS"):
        monkeypatch.delenv(name, raising=False)


def make_agent(tmp_path, store, index, orchestrator=None, **models_and_config):
    """The subject, with scripted models for the orchestrator and for any agent named by its role (`writer=...`)."""
    return make_specialists_agent(tmp_path, store, index, orchestrator, subject=KGSparqlFullSpecialistsQwen27b,
                                  config_class=KGSparqlFullSpecialistsQwen27bConfig, **models_and_config)


# --- the prompts ----------------------------------------------------------------------------------

def test_its_prompts_are_kg_sparql_full_specialists():
    mine = KGSparqlFullSpecialistsQwen27b.subject_dir / "prompts"
    theirs = specialists.KGSparqlFullSpecialists.subject_dir / "prompts"
    assert sorted(path.relative_to(mine) for path in mine.rglob("*.txt")) == sorted(
        path.relative_to(theirs) for path in theirs.rglob("*.txt"))
    for path in theirs.rglob("*.txt"):
        assert (mine / path.relative_to(theirs)).read_text(encoding="utf-8") == path.read_text(encoding="utf-8")


def test_each_agents_prompt_is_kg_sparql_full_specialists(tmp_path, store, words_index):
    agent = make_agent(tmp_path, store, words_index, model_replying())
    reference = make_specialists_agent(tmp_path, store, words_index, model_replying())
    assert agent.system_prompt == reference.system_prompt
    assert agent.agent_prompts == reference.agent_prompts
    assert list(agent.agent_prompts) == [*domains.DOMAINS, delegation.WRITER]


def test_the_specialists_prompts_carry_their_own_thinking_directive_not_the_runs(tmp_path, store, words_index):
    # The run asks its model to think through the prompt; the specialists are asked through OpenRouter's field.
    agent = make_agent(tmp_path, store, words_index, model=RUN_MODEL, api_base=RUN_BASE, api_key="run-key",
                       enable_thinking=True, thinking_style="system_prompt", thinking_directive="Think first.")
    assert agent.system_prompt.startswith("Think first.")
    assert agent.agent_prompts[delegation.WRITER].startswith("Think first.")
    for domain in domains.DOMAINS:
        assert not agent.agent_prompts[domain].startswith("Think first."), domain
        assert agent.agent_prompts[domain].startswith("# Role"), domain


# --- the models -----------------------------------------------------------------------------------

def test_each_specialist_runs_on_the_qwen38_27b_on_openrouter_and_the_others_on_the_runs_model(
        tmp_path, store, words_index, probed):
    agent = make_agent(tmp_path, store, words_index, model=RUN_MODEL, api_base=RUN_BASE, api_key="run-key",
                       reader_api_key="openrouter-key", enable_thinking=True, temperature=0.2, max_tokens=4096)
    for domain in domains.DOMAINS:
        model = agent._delegate_model(domain, 30.0)
        assert (model.model, model.api_base, model.api_key, model.request_timeout) == (
            "openrouter/qwen/qwen3.8-27b", OPENROUTER_API_BASE, "openrouter-key", 30.0), domain
        # Through OpenRouter each is asked to think by OpenRouter's own field, and routed to three fp8 providers.
        assert model.model_kwargs == {"extra_body": {"reasoning": {"effort": "medium"}, "provider": ROUTED}}
        assert (model.temperature, model.max_tokens) == (0.2, 4096)
    writer = agent._delegate_model(delegation.WRITER, 30.0)
    assert (writer.model, writer.api_base, writer.api_key) == (RUN_MODEL, RUN_BASE, "run-key")
    assert agent._model().model == RUN_MODEL
    # Each endpoint is asked once, at construction.
    assert sorted(probed) == sorted([OPENROUTER_API_BASE, RUN_BASE])


def test_the_specialists_can_be_reached_on_a_vllm_server_instead(tmp_path, store, words_index):
    agent = make_agent(tmp_path, store, words_index, model=RUN_MODEL, api_base=RUN_BASE, api_key="run-key",
                       reader_model=VLLM_MODEL, reader_api_base=VLLM_BASE, reader_api_key="vllm-key",
                       reader_providers=(), enable_thinking=True)
    model = agent._delegate_model("routing", None)
    assert (model.model, model.api_base, model.api_key) == (VLLM_MODEL, VLLM_BASE, "vllm-key")
    assert model.model_kwargs == {"extra_body": {"chat_template_kwargs": {"enable_thinking": True}}}


def test_a_model_supplied_for_the_run_is_not_the_specialists(tmp_path, store, words_index):
    orchestrator, scripted = model_replying(), model_replying()
    agent = make_agent(tmp_path, store, words_index, orchestrator, qos=scripted)
    assert agent._delegate_model(delegation.WRITER, None) is orchestrator
    for domain in ("interfaces", "routing", "filtering", "services"):
        model = agent._delegate_model(domain, None)
        assert model is not orchestrator and model.model == READER_MODEL, domain
    # A test's scripted model for a role stands in for the Qwen3.8-27B.
    assert agent._delegate_model("qos", None) is scripted


def test_a_specialist_model_that_is_not_a_qwen38_27b_is_refused(tmp_path, store, words_index):
    with pytest.raises(ValueError, match="KG_sparql_full_specialists_qwen27b: the reader runs on a Qwen3.8-27B"):
        make_agent(tmp_path, store, words_index, model_replying(), reader_model="openai/qwen35-27b-think")
    with pytest.raises(ValueError, match=f"is not OpenRouter: set {PREFIX}_READER_PROVIDERS=none"):
        make_agent(tmp_path, store, words_index, model_replying(), reader_model=VLLM_MODEL, reader_api_base=VLLM_BASE)
    # Left to OpenRouter, the request carries no routing.
    agent = make_agent(tmp_path, store, words_index, model_replying(), reader_providers=(), enable_thinking=None)
    assert agent._delegate_model("filtering", None).model_kwargs == {}


def test_the_server_starts_only_on_an_endpoint_that_serves_the_qwen38_27b_with_a_key():
    openrouter = KGSparqlFullSpecialistsQwen27bConfig(reader_api_key="openrouter-key")
    assert reader_endpoint_problem(openrouter, OPENROUTER_SERVING, ENDPOINTS) is None
    vllm = KGSparqlFullSpecialistsQwen27bConfig(reader_model=VLLM_MODEL, reader_api_base=VLLM_BASE,
                                                reader_api_key="vllm-key", reader_providers=())
    assert reader_endpoint_problem(vllm, VLLM_SERVING) is None
    # The problem names this subject's settings.
    assert f"set {PREFIX}_READER_API_KEY or OPENROUTER_KEY" in reader_endpoint_problem(
        KGSparqlFullSpecialistsQwen27bConfig())
    assert "does not serve openrouter/qwen/qwen3.8-27b" in reader_endpoint_problem(
        openrouter, {"served_model_names": ["qwen/qwen3.5-9b"]})
    assert "not a Qwen3.8-27B" in reader_endpoint_problem(vllm, {**VLLM_SERVING, "root": "/opt/models/Qwen3.5-27B"})
    assert "no provider 'coreweave/fp8'" in reader_endpoint_problem(openrouter, OPENROUTER_SERVING, ENDPOINTS[:2])


# --- an episode -----------------------------------------------------------------------------------

def test_the_specialist_asked_runs_on_its_own_model_and_the_record_names_it(tmp_path, store, words_index, builds):
    orchestrator = model_replying(*(counted(message, 100, 10) for message in (
        validate(0), ask("interfaces", 1), write(2), apply(3), validate(4), submit(5))))
    interfaces = model_replying(counted(call("execute_sparql_query", 0, sparql_query=PORT_STATUS), 50, 5),
                                said("firewall's eth1 is :L1Interface_firewall_eth1, administratively up.", 50, 5))
    writer = model_replying(counted(call("execute_sparql_update", 0, sparql_update=PORT_DOWN), 40, 4),
                            said("Kept: :L1Interface_firewall_eth1 is now down.", 40, 4))
    agent = make_agent(tmp_path, store, words_index, orchestrator, writer=writer)
    built: list[float | None] = []

    def reader_model(*, request_timeout=None):
        built.append(request_timeout)
        return interfaces

    agent._reader_model = reader_model
    report = json.loads(agent.invoke(json.dumps(TASK)))

    assert report["status"] == "completed" and report["verified"] is True
    assert len(built) == 1 and interfaces.seen and len(orchestrator.seen) == 6
    execution = report["execution"]
    assert {role: item["llm_calls"] for role, item in execution["agents"].items()} == {
        "orchestrator": 6, "interfaces": 2, "routing": 0, "filtering": 0, "services": 0, "qos": 0, "writer": 2}
    assert execution["token_usage"] == {"input_tokens": 780, "output_tokens": 78, "total_tokens": 858}
    for domain in domains.DOMAINS:
        assert execution["agents"][domain]["configured_model"] == READER_MODEL, domain
    assert "configured_model" not in execution["agents"]["writer"]
    assert execution["model_parameters"]["specialists"] == {
        "roles": list(domains.DOMAINS), "model": READER_MODEL, "thinking_mechanism": "unset", "thinking_request": {},
        "thinking_directive_applied": False, "provider_routing": ROUTED, "serving": OPENROUTER_SERVING}
    [first, second] = report["delegations"]
    assert (first["agent"], second["agent"]) == ("interfaces", "writer")


# --- the configuration and the server -----------------------------------------------------------------

def test_it_reads_its_own_settings_and_serves_on_its_own_port(monkeypatch, no_keys):
    from sut.KG_sparql_full_specialists_qwen27b import a2a_server

    # The subject it is built on reads its own prefix, not this one.
    monkeypatch.setenv("KG_SPARQL_FULL_SPECIALISTS_DELEGATE_MAX_TURNS", "3")
    monkeypatch.setenv("KG_SPARQL_FULL_SPECIALISTS_GRAPHDB_REPOSITORY", "not-this-one")
    config = KGSparqlFullSpecialistsQwen27bConfig.from_env()
    assert config.delegate_max_turns == multi.DELEGATE_MAX_TURNS
    assert config.graphdb_repository == "network-kg-sparql-specialists-qwen27b"
    assert config.index_directory == str(agent_module.INDEX_DIRECTORY)
    assert (config.reader_model, config.reader_api_base, config.reader_api_key, config.reader_providers) == (
        READER_MODEL, OPENROUTER_API_BASE, None, READER_PROVIDERS)
    # The repository's OpenRouter key, then the subject's own, which wins; never sent to another endpoint.
    monkeypatch.setenv("OPENROUTER_KEY", "repository-key")
    assert KGSparqlFullSpecialistsQwen27bConfig.from_env().reader_endpoint() == (OPENROUTER_API_BASE, "repository-key")
    monkeypatch.setenv(f"{PREFIX}_READER_API_KEY", "own-key")
    assert KGSparqlFullSpecialistsQwen27bConfig.from_env().reader_endpoint() == (OPENROUTER_API_BASE, "own-key")
    monkeypatch.delenv(f"{PREFIX}_READER_API_KEY")
    monkeypatch.setenv(f"{PREFIX}_READER_API_BASE", VLLM_BASE)
    assert KGSparqlFullSpecialistsQwen27bConfig.from_env().reader_endpoint() == (VLLM_BASE, None)
    monkeypatch.setenv(f"{PREFIX}_READER_PROVIDERS", " coreweave/fp8, deepinfra/fp8 ,")
    assert KGSparqlFullSpecialistsQwen27bConfig.from_env().reader_providers == ("coreweave/fp8", "deepinfra/fp8")
    monkeypatch.delenv(f"{PREFIX}_READER_PROVIDERS")

    monkeypatch.setenv(f"{PREFIX}_DELEGATE_MAX_TURNS", "6")
    monkeypatch.setenv(f"{PREFIX}_READER_MODEL", VLLM_MODEL)
    monkeypatch.setenv(f"{PREFIX}_READER_API_KEY", "vllm-key")
    monkeypatch.setattr(sys, "argv", ["a2a_server.py", "--dry-run", "--model", RUN_MODEL])
    args = a2a_server.parse_args()
    assert args.port == 8035
    built = a2a_server.build_config(args)
    assert (built.model, built.delegate_max_turns, built.graphdb_repository) == (
        RUN_MODEL, 6, "network-kg-sparql-specialists-qwen27b")
    # No provider is routed to by default away from OpenRouter.
    assert (built.reader_model, built.reader_api_base, built.reader_api_key, built.reader_providers) == (
        VLLM_MODEL, VLLM_BASE, "vllm-key", ())


def test_the_server_refuses_to_start_on_an_endpoint_that_does_not_serve_it(monkeypatch):
    from sut.KG_sparql_full_specialists_qwen27b import a2a_server

    monkeypatch.setattr(sys, "argv", ["a2a_server.py", "--api-key", "k"])
    # Not the repository's .env: its keys would stay in this process's environment for the tests after this one.
    monkeypatch.setattr(a2a_server.serving, "load_env", lambda: None)
    monkeypatch.setattr(a2a_server, "reader_endpoint_problem", lambda config: "it serves another model")
    monkeypatch.setattr(a2a_server.serving, "serve", lambda *args: pytest.fail("served"))
    with pytest.raises(SystemExit, match="KG_sparql_full_specialists_qwen27b cannot start: it serves another model"):
        a2a_server.main()


def test_the_subject_is_kg_sparql_full_specialists_with_a_name_of_its_own():
    assert issubclass(KGSparqlFullSpecialistsQwen27b, specialists.KGSparqlFullSpecialists)
    assert KGSparqlFullSpecialistsQwen27b.identity == "KG_sparql_full_specialists_qwen27b"
    assert agent_module.KGSparqlFullSpecialistsQwen27bANIAdapter.artifact_name == "kg_sparql_full_specialists_qwen27b"
    assert KGSparqlFullSpecialistsQwen27b.delegate_roles() == (*domains.DOMAINS, delegation.WRITER)
    assert agent_module.SPECIALIST_ROLES == domains.DOMAINS
