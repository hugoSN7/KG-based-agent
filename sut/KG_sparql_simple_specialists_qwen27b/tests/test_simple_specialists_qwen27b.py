"""KG_sparql_simple_specialists_qwen27b: KG_sparql_simple_specialists with its five specialists always on a
Qwen3.8-27B, as KG_sparql_full_specialists_qwen27b (whose tests cover the models, the refusals, the thinking directive
and the settings' reading in full). What is tested here is that the same change holds on the simple subject: its
prompts are KG_sparql_simple_specialists', each specialist runs on the Qwen3.8-27B and the writer on the run's model,
an episode repairs on the simple graph with the record naming the specialists' model, and the subject reads its own
settings and serves on its own port.

The harness is KG_sparql_simple_specialists' (KG_sparql_simple's stand-ins, scripted agents). No endpoint is asked:
`probed` answers for every base URL."""
from __future__ import annotations

import json
import sys

import pytest

from sut.common.langchain import delegation
from sut.KG_sparql_full.tests.test_graph_only_episodes import apply, submit, validate
from sut.KG_sparql_full.tests.test_kg_sparql_full import TASK, call, model_replying
from sut.KG_sparql_full_multiagent import agent as multi
from sut.KG_sparql_full_multiagent.tests.test_full_multiagent import counted, said
from sut.KG_sparql_full_specialists import domains
from sut.KG_sparql_full_specialists.tests.test_full_specialists import ask, make_agent as make_full_agent, write
from sut.KG_perfect_tools.agent import OPENROUTER_API_BASE, READER_MODEL, READER_PROVIDERS
from sut.KG_perfect_tools.tests.test_perfect_tools import (OPENROUTER_SERVING, ROUTED, RUN_BASE, RUN_MODEL, VLLM_BASE,
                                                           VLLM_MODEL, VLLM_SERVING)
from sut.KG_sparql_simple.tests.test_simple_graph_only_episodes import (  # noqa: F401 - builds is a fixture
    PORT, PORT_DOWN, builds)
from sut.KG_sparql_simple_specialists import agent as simple_specialists
from sut.KG_sparql_simple_specialists.tests.test_simple_specialists import make_agent as make_specialists_agent
from sut.KG_sparql_full_specialists_qwen27b import agent as full_qwen
from sut.KG_sparql_simple_specialists_qwen27b import agent as agent_module
from sut.KG_sparql_simple_specialists_qwen27b.agent import (KGSparqlSimpleSpecialistsQwen27b,
                                                            KGSparqlSimpleSpecialistsQwen27bConfig)

PREFIX = KGSparqlSimpleSpecialistsQwen27bConfig.ENV_PREFIX
STATUS = f"SELECT ?status WHERE {{ {PORT} :admin_status|:admin_status_L1 ?status }}"
READ_REQUEST = "Find firewall's interface eth1: its id in the graph and its administrative status."
WRITE_REQUEST = f"Set the admin_status of {PORT} from \"up\" to \"down\"."


@pytest.fixture(autouse=True)
def probed(monkeypatch):
    """No endpoint is asked: each base URL is answered from `answers`, and every base asked is kept in `asked`."""
    answers = {OPENROUTER_API_BASE: OPENROUTER_SERVING, VLLM_BASE: VLLM_SERVING,
               RUN_BASE: {"served_model_names": [RUN_MODEL]}}
    asked: list[str | None] = []

    def probe(base):
        asked.append(base)
        return answers.get(base)

    # The specialists' endpoint is asked by the mixin, in KG_sparql_full_specialists_qwen27b's module.
    monkeypatch.setattr(full_qwen, "probe_serving", probe)
    monkeypatch.setattr("sut.common.langchain.baseline_agent.probe_serving", probe)
    return asked


def make_agent(tmp_path, store, index, orchestrator=None, **models_and_config):
    return make_full_agent(tmp_path, store, index, orchestrator, subject=KGSparqlSimpleSpecialistsQwen27b,
                           config_class=KGSparqlSimpleSpecialistsQwen27bConfig, **models_and_config)


def test_its_prompts_are_kg_sparql_simple_specialists():
    mine = KGSparqlSimpleSpecialistsQwen27b.subject_dir / "prompts"
    theirs = simple_specialists.KGSparqlSimpleSpecialists.subject_dir / "prompts"
    assert sorted(path.relative_to(mine) for path in mine.rglob("*.txt")) == sorted(
        path.relative_to(theirs) for path in theirs.rglob("*.txt"))
    for path in theirs.rglob("*.txt"):
        assert (mine / path.relative_to(theirs)).read_text(encoding="utf-8") == path.read_text(encoding="utf-8")


def test_each_agents_prompt_is_kg_sparql_simple_specialists(tmp_path, store, simple_index):
    agent = make_agent(tmp_path, store, simple_index, model_replying())
    reference = make_specialists_agent(tmp_path, store, simple_index, model_replying())
    assert agent.system_prompt == reference.system_prompt
    assert agent.agent_prompts == reference.agent_prompts
    assert agent.adapter_class.partition.name == "simpleV2"


def test_each_specialist_runs_on_the_qwen38_27b_and_the_others_on_the_runs_model(tmp_path, store, simple_index,
                                                                               probed):
    agent = make_agent(tmp_path, store, simple_index, model=RUN_MODEL, api_base=RUN_BASE, api_key="run-key",
                       reader_api_key="openrouter-key", enable_thinking=True)
    for domain in domains.DOMAINS:
        model = agent._delegate_model(domain, 30.0)
        assert (model.model, model.api_base, model.api_key, model.request_timeout) == (
            READER_MODEL, OPENROUTER_API_BASE, "openrouter-key", 30.0), domain
        assert model.model_kwargs == {"extra_body": {"reasoning": {"effort": "medium"}, "provider": ROUTED}}
    writer = agent._delegate_model(delegation.WRITER, 30.0)
    assert (writer.model, writer.api_base, writer.api_key) == (RUN_MODEL, RUN_BASE, "run-key")
    assert sorted(probed) == sorted([OPENROUTER_API_BASE, RUN_BASE])
    with pytest.raises(ValueError, match="KG_sparql_simple_specialists_qwen27b: the reader runs on a Qwen3.8-27B"):
        make_agent(tmp_path, store, simple_index, model_replying(), reader_model="openai/qwen35-9b-think")


def test_a_specialist_repairs_with_the_writer_on_the_simple_graph_and_the_record_names_its_model(
        tmp_path, store, simple_index, builds):
    orchestrator = model_replying(*(counted(message, 100, 10) for message in (
        ask("interfaces", 0, READ_REQUEST), write(1, WRITE_REQUEST), apply(2), validate(3), submit(4))))
    interfaces = model_replying(counted(call("execute_sparql_query", 0, sparql_query=STATUS), 30, 3),
                                said(f"firewall's eth1 is {PORT}, admin_status up.", 30, 3))
    writer = model_replying(counted(call("execute_sparql_update", 0, sparql_update=PORT_DOWN), 20, 2),
                            said(f"Kept: {PORT} is down.", 20, 2))
    agent = make_agent(tmp_path, store, simple_index, orchestrator, writer=writer)
    built: list[float | None] = []

    def reader_model(*, request_timeout=None):
        built.append(request_timeout)
        return interfaces

    agent._reader_model = reader_model
    report = json.loads(agent.invoke(json.dumps(TASK)))

    assert report["status"] == "completed" and report["verified"] is True
    assert len(built) == 1 and interfaces.seen[0][0].content == agent.agent_prompts["interfaces"]
    execution = report["execution"]
    assert {role: item["llm_calls"] for role, item in execution["agents"].items()} == {
        "orchestrator": 5, "interfaces": 2, "routing": 0, "filtering": 0, "services": 0, "qos": 0, "writer": 2}
    assert execution["token_usage"] == {"input_tokens": 600, "output_tokens": 60, "total_tokens": 660}
    assert all(execution["agents"][domain]["configured_model"] == READER_MODEL for domain in domains.DOMAINS)
    assert execution["model_parameters"]["specialists"] == {
        "roles": list(domains.DOMAINS), "model": READER_MODEL, "thinking_mechanism": "unset", "thinking_request": {},
        "thinking_directive_applied": False, "provider_routing": ROUTED, "serving": OPENROUTER_SERVING}


def test_it_reads_its_own_settings_and_serves_on_its_own_port(monkeypatch):
    from sut.KG_sparql_simple_specialists_qwen27b import a2a_server

    for name in ("OPENROUTER_KEY", "OPENROUTER_API_KEY", f"{PREFIX}_READER_API_KEY", f"{PREFIX}_READER_API_BASE",
                 f"{PREFIX}_READER_MODEL", f"{PREFIX}_READER_PROVIDERS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("KG_SPARQL_SIMPLE_SPECIALISTS_DELEGATE_MAX_TURNS", "3")
    config = KGSparqlSimpleSpecialistsQwen27bConfig.from_env()
    assert config.delegate_max_turns == multi.DELEGATE_MAX_TURNS
    assert config.graphdb_repository == "network-kg-sparql-simple-specialists-qwen27b"
    assert config.index_directory == str(agent_module.INDEX_DIRECTORY)
    assert (config.reader_model, config.reader_api_base, config.reader_api_key, config.reader_providers) == (
        READER_MODEL, OPENROUTER_API_BASE, None, READER_PROVIDERS)
    monkeypatch.setenv(f"{PREFIX}_DELEGATE_MAX_TURNS", "6")
    monkeypatch.setenv(f"{PREFIX}_READER_MODEL", VLLM_MODEL)
    monkeypatch.setenv(f"{PREFIX}_READER_API_BASE", VLLM_BASE)
    monkeypatch.setenv(f"{PREFIX}_READER_API_KEY", "vllm-key")
    monkeypatch.setattr(sys, "argv", ["a2a_server.py", "--dry-run", "--model", RUN_MODEL])
    args = a2a_server.parse_args()
    assert args.port == 8036
    built = a2a_server.build_config(args)
    assert (built.model, built.delegate_max_turns) == (RUN_MODEL, 6)
    assert (built.reader_model, built.reader_api_base, built.reader_api_key, built.reader_providers) == (
        VLLM_MODEL, VLLM_BASE, "vllm-key", ())


def test_the_server_refuses_to_start_on_an_endpoint_that_does_not_serve_it(monkeypatch):
    from sut.KG_sparql_simple_specialists_qwen27b import a2a_server

    monkeypatch.setattr(sys, "argv", ["a2a_server.py", "--api-key", "k"])
    monkeypatch.setattr(a2a_server.serving, "load_env", lambda: None)
    monkeypatch.setattr(a2a_server, "reader_endpoint_problem", lambda config: "it serves another model")
    monkeypatch.setattr(a2a_server.serving, "serve", lambda *args: pytest.fail("served"))
    with pytest.raises(SystemExit, match="KG_sparql_simple_specialists_qwen27b cannot start: it serves another model"):
        a2a_server.main()


def test_the_subject_is_kg_sparql_simple_specialists_with_a_name_of_its_own():
    assert issubclass(KGSparqlSimpleSpecialistsQwen27b, simple_specialists.KGSparqlSimpleSpecialists)
    assert issubclass(KGSparqlSimpleSpecialistsQwen27b, full_qwen.SpecialistsOnQwenMixin)
    assert KGSparqlSimpleSpecialistsQwen27b.identity == "KG_sparql_simple_specialists_qwen27b"
    assert agent_module.KGSparqlSimpleSpecialistsQwen27bANIAdapter.artifact_name == \
        "kg_sparql_simple_specialists_qwen27b"
    assert KGSparqlSimpleSpecialistsQwen27b.delegate_roles() == (*domains.DOMAINS, delegation.WRITER)
