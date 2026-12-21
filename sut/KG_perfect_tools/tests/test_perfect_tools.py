"""KG_perfect_tools: KG_sparql_simple_multiagent with its reader always on a Qwen3.8-27B.

What is tested here is that one change. The reader's model is built on the Qwen3.8-27B at the reader's endpoint, by
default OpenRouter with the repository's OpenRouter key, never at the run's. The orchestrator and the writer stay on
the run's model. A reader model that is not a Qwen3.8-27B is refused, and so is an endpoint that does not serve one or
has no key. The record names the reader's model. The rest is KG_sparql_simple_multiagent's, whose tests cover it: its
prompts are copied here unchanged, and a test holds them equal.

The harness is KG_sparql_simple_multiagent's (KG_sparql_simple's stand-ins, KG_sparql_full_multiagent's scripted
agents). No endpoint is asked: `probed` answers for every base URL."""
from __future__ import annotations

import dataclasses
import json
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from langchain_core.messages import HumanMessage

from sut.KG_sparql_full.tests.test_graph_only_episodes import LabANI, apply, submit, validate
from sut.KG_sparql_full.tests.test_kg_sparql_full import TASK, call, model_replying
from sut.KG_sparql_full_multiagent import agent as multi
from sut.KG_sparql_full_multiagent.tests.test_full_multiagent import counted, said
from sut.KG_sparql_simple.tests.test_simple_graph_only_episodes import (  # noqa: F401 - builds is a fixture
    PORT, PORT_DOWN, builds)
from sut.KG_sparql_simple_multiagent import agent as simple_multi
from sut.KG_perfect_tools import agent as agent_module
from sut.KG_perfect_tools.agent import (OPENROUTER_API_BASE, READER_MODEL, READER_PROVIDERS, KGPerfectTools,
                                        KGPerfectToolsConfig, reader_endpoint_problem)

RUN_MODEL = "openai/qwen35-9b-think"
RUN_BASE, VLLM_BASE = "http://run.example:8000/v1", "http://reader.example:8001/v1"
VLLM_MODEL = "openai/qwen38-27b-think"
#: What vLLM's /v1/models says of an endpoint serving the Qwen3.8-27B (main09's), as `probe_serving` records it.
VLLM_SERVING = {"max_model_len": 163840, "owned_by": "vllm", "root": "/opt/models/Qwen3.8-27B",
                "served_model_names": ["openai/qwen38-27b-think", "qwen38-27b-think"]}
#: What OpenRouter's /models says, narrowed to the Qwen family by `probe_serving` (some of the 48 of 2026-12-21).
OPENROUTER_SERVING = {"served_model_names": ["qwen/qwen3.8-max-prime", "qwen/qwen3.8-27b", "qwen/qwen3.8-27b:batch",
                                             "qwen/qwen3.5-9b"]}
#: OpenRouter's /models/qwen/qwen3.8-27b/endpoints, four of the 23 providers of 2026-12-21, with some of their fields.
EVERY_PARAMETER = ["max_tokens", "temperature", "tools", "tool_choice", "reasoning", "include_reasoning",
                   "reasoning_effort"]
ENDPOINTS = [{"provider_name": "Darkbloom", "tag": "darkbloom/fp4", "quantization": "fp4",
              "supported_parameters": EVERY_PARAMETER},
             {"provider_name": "DeepInfra", "tag": "deepinfra/fp8", "quantization": "fp8",
              "supported_parameters": EVERY_PARAMETER},
             {"provider_name": "CoreWeave", "tag": "coreweave/fp8", "quantization": "fp8",
              "supported_parameters": EVERY_PARAMETER},
             {"provider_name": "Reka", "tag": "reka/fp8", "quantization": "fp8",
              "supported_parameters": EVERY_PARAMETER}]
#: The routing every reader request carries by default: three fp8 providers in order, and no other.
ROUTED = {"order": ["deepinfra/fp8", "coreweave/fp8", "reka/fp8"], "allow_fallbacks": False,
          "require_parameters": True}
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

    monkeypatch.setattr(agent_module, "probe_serving", probe)
    monkeypatch.setattr("sut.common.langchain.baseline_agent.probe_serving", probe)
    return asked


@pytest.fixture
def no_keys(monkeypatch):
    """None of the keys the configuration reads is in the environment."""
    for name in ("OPENROUTER_KEY", "OPENROUTER_API_KEY", "KG_PERFECT_TOOLS_READER_API_KEY",
                 "KG_PERFECT_TOOLS_READER_API_BASE", "KG_PERFECT_TOOLS_READER_MODEL"):
        monkeypatch.delenv(name, raising=False)


def make_agent(tmp_path, store, index, orchestrator=None, *, writer=None, **config):
    config.setdefault("shacl", False)
    return KGPerfectTools(
        KGPerfectToolsConfig(artifact_directory=str(tmp_path), **config), ani=LabANI(), model=orchestrator,
        graphdb=store.client(agent_module.DEFAULT_REPOSITORY), index=index,
        role_models={"writer": writer} if writer is not None else None)


def test_its_prompts_are_kg_sparql_simple_multiagents():
    mine, theirs = KGPerfectTools.subject_dir / "prompts", simple_multi.KGSparqlSimpleMultiAgent.subject_dir / "prompts"
    for relative in ("default.txt", "agents/reader.txt", "agents/writer.txt"):
        assert (mine / relative).read_text(encoding="utf-8") == (theirs / relative).read_text(encoding="utf-8")
    assert sorted(path.relative_to(mine) for path in mine.rglob("*.txt")) == sorted(
        path.relative_to(theirs) for path in theirs.rglob("*.txt"))


def test_the_reader_runs_on_the_qwen38_27b_on_openrouter_and_the_others_on_the_runs_model(
        tmp_path, store, simple_index, probed):
    agent = make_agent(tmp_path, store, simple_index, model=RUN_MODEL, api_base=RUN_BASE, api_key="run-key",
                       reader_api_key="openrouter-key", enable_thinking=True, temperature=0.2, max_tokens=4096)
    reader, writer = agent._delegate_model("reader", 30.0), agent._delegate_model("writer", 30.0)
    assert (reader.model, reader.api_base, reader.api_key, reader.request_timeout) == (
        "openrouter/qwen/qwen3.8-27b", OPENROUTER_API_BASE, "openrouter-key", 30.0)
    # Through OpenRouter the reader is asked to think by OpenRouter's own field, and routed to three fp8 providers.
    assert reader.model_kwargs == {"extra_body": {"reasoning": {"effort": "medium"}, "provider": ROUTED}}
    assert (reader.temperature, reader.max_tokens) == (0.2, 4096)
    assert (writer.model, writer.api_base, writer.api_key) == (RUN_MODEL, RUN_BASE, "run-key")
    assert agent._model().model == RUN_MODEL
    # Each endpoint is asked once, at construction.
    assert sorted(probed) == sorted([OPENROUTER_API_BASE, RUN_BASE])


def test_the_reader_can_be_reached_on_a_vllm_server_instead(tmp_path, store, simple_index):
    agent = make_agent(tmp_path, store, simple_index, model=RUN_MODEL, api_base=RUN_BASE, api_key="run-key",
                       reader_model=VLLM_MODEL, reader_api_base=VLLM_BASE, reader_api_key="vllm-key",
                       reader_providers=(), enable_thinking=True)
    reader = agent._delegate_model("reader", None)
    assert (reader.model, reader.api_base, reader.api_key) == (VLLM_MODEL, VLLM_BASE, "vllm-key")
    assert reader.model_kwargs == {"extra_body": {"chat_template_kwargs": {"enable_thinking": True}}}


def test_a_model_supplied_for_the_run_is_not_the_readers(tmp_path, store, simple_index):
    orchestrator = model_replying()
    agent = make_agent(tmp_path, store, simple_index, orchestrator)
    assert agent._delegate_model("writer", None) is orchestrator
    reader = agent._delegate_model("reader", None)
    assert reader is not orchestrator and reader.model == READER_MODEL


def test_the_readers_endpoint_is_never_the_runs(monkeypatch, no_keys):
    assert KGPerfectToolsConfig(api_base=RUN_BASE, api_key="run-key").reader_endpoint() == (OPENROUTER_API_BASE, None)
    monkeypatch.setenv("KG_PERFECT_TOOLS_API_BASE", RUN_BASE)
    monkeypatch.setenv("KG_PERFECT_TOOLS_API_KEY", "run-key")
    assert KGPerfectToolsConfig.from_env().reader_endpoint() == (OPENROUTER_API_BASE, None)
    # The repository's OpenRouter key (.env), then LiteLLM's name for it, then the subject's own, which wins.
    monkeypatch.setenv("OPENROUTER_API_KEY", "litellm-name")
    assert KGPerfectToolsConfig.from_env().reader_endpoint() == (OPENROUTER_API_BASE, "litellm-name")
    monkeypatch.setenv("OPENROUTER_KEY", "repository-key")
    assert KGPerfectToolsConfig.from_env().reader_endpoint() == (OPENROUTER_API_BASE, "repository-key")
    monkeypatch.setenv("KG_PERFECT_TOOLS_READER_API_KEY", "own-key")
    assert KGPerfectToolsConfig.from_env().reader_endpoint() == (OPENROUTER_API_BASE, "own-key")
    # The OpenRouter key is never sent to another endpoint.
    monkeypatch.delenv("KG_PERFECT_TOOLS_READER_API_KEY")
    monkeypatch.setenv("KG_PERFECT_TOOLS_READER_API_BASE", VLLM_BASE)
    assert KGPerfectToolsConfig.from_env().reader_endpoint() == (VLLM_BASE, None)


@pytest.mark.parametrize("name", ["openrouter/qwen/qwen3.8-27b", "qwen/qwen3.8-27b:batch", "openai/qwen38-27b-think",
                                  "/opt/models/Qwen3.8-27B", "Qwen/Qwen3.8-27B-FP8", "hosted_vllm/qwen3_8_27b"])
def test_these_name_a_qwen38_27b(name):
    assert agent_module.is_reader_model(name)


@pytest.mark.parametrize("name", ["openai/qwen35-27b-think", "/opt/models/Qwen3.5-27B", "openai/qwen35-9b-think",
                                  "qwen/qwen3.8-9b", "qwen/qwen3.8-127b", "qwen/qwen3-27b", "openai/gpt-4o-mini", "",
                                  None])
def test_these_do_not(name):
    assert not agent_module.is_reader_model(name)


def test_a_reader_model_that_is_not_a_qwen38_27b_is_refused(tmp_path, store, simple_index):
    with pytest.raises(ValueError, match="Qwen3.8-27B"):
        make_agent(tmp_path, store, simple_index, model_replying(), reader_model="openai/qwen35-27b-think")


def test_providers_are_routed_to_on_openrouter_only(tmp_path, store, simple_index):
    with pytest.raises(ValueError, match="is not OpenRouter: set KG_PERFECT_TOOLS_READER_PROVIDERS=none"):
        make_agent(tmp_path, store, simple_index, model_replying(), reader_model=VLLM_MODEL, reader_api_base=VLLM_BASE)
    # Left to OpenRouter, the request carries no routing.
    agent = make_agent(tmp_path, store, simple_index, model_replying(), reader_providers=(), enable_thinking=None)
    assert agent._delegate_model("reader", None).model_kwargs == {}


class _OpenRouter(BaseHTTPRequestHandler):
    """Stands in for OpenRouter's chat completions: keeps each request's body."""
    bodies: list[dict] = []

    def do_POST(self):  # noqa: N802 - the http.server interface
        self.bodies.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        out = json.dumps({"id": "x", "object": "chat.completion", "created": 0, "model": "qwen/qwen3.8-27b",
                          "choices": [{"index": 0, "finish_reason": "stop",
                                       "message": {"role": "assistant", "content": "ok"}}],
                          "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)

    def log_message(self, *args):  # noqa: D102 - silence the test server
        pass


def test_the_readers_request_carries_its_thinking_and_its_routing_on_the_wire(tmp_path, store, simple_index):
    """What LiteLLM sends, not what it is given: its OpenRouter provider refuses `reasoning_effort` for this model, and
    sends `extra_body`'s fields as fields of the request."""
    server = ThreadingHTTPServer(("127.0.0.1", 0), _OpenRouter)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        agent = make_agent(tmp_path, store, simple_index, model=RUN_MODEL, reader_api_key="openrouter-key",
                           enable_thinking=True, max_tokens=4096)
        # The same model, at this stand-in rather than at OpenRouter.
        agent.config = dataclasses.replace(agent.config,
                                           reader_api_base=f"http://127.0.0.1:{server.server_address[1]}/v1")
        agent._delegate_model("reader", None).invoke([HumanMessage("read")])
    finally:
        server.shutdown()
    body = _OpenRouter.bodies[-1]
    assert body["model"] == "qwen/qwen3.8-27b" and body["max_tokens"] == 4096
    assert body["reasoning"] == {"effort": "medium"} and body["provider"] == ROUTED
    assert "reasoning_effort" not in body and "extra_body" not in body


def test_the_readers_thinking_follows_the_run_by_the_readers_own_mechanism():
    # Through OpenRouter the reader is asked by OpenRouter's `reasoning` field. The run's chat-template style is not
    # carried over.
    openrouter = agent_module.reader_thinking(KGPerfectToolsConfig(enable_thinking=True,
                                                                   thinking_style="chat_template"))
    assert openrouter.mechanism == "openrouter_reasoning"
    assert openrouter.request_kwargs == {"extra_body": {"reasoning": {"effort": "medium"}}}
    assert agent_module.reader_thinking(KGPerfectToolsConfig(enable_thinking=True, thinking_effort="high")
                                        ).request_kwargs == {"extra_body": {"reasoning": {"effort": "high"}}}
    assert agent_module.reader_thinking(KGPerfectToolsConfig(enable_thinking=False)).request_kwargs == {
        "extra_body": {"reasoning": {"effort": "none"}}}
    with pytest.raises(ValueError, match="unknown thinking_effort"):
        agent_module.reader_thinking(KGPerfectToolsConfig(enable_thinking=True, thinking_effort="max"))
    # On vLLM it is asked by the chat template's flag; an effort level means nothing there and is not carried over.
    vllm = agent_module.reader_thinking(KGPerfectToolsConfig(enable_thinking=True, thinking_effort="high",
                                                             reader_model=VLLM_MODEL, reader_api_base=VLLM_BASE))
    assert vllm.request_kwargs == {"extra_body": {"chat_template_kwargs": {"enable_thinking": True}}}
    assert agent_module.reader_thinking(KGPerfectToolsConfig()).mechanism == "unset"


def test_the_server_starts_only_on_an_endpoint_that_serves_the_qwen38_27b_with_a_key():
    openrouter = KGPerfectToolsConfig(reader_api_key="openrouter-key")
    assert reader_endpoint_problem(openrouter, OPENROUTER_SERVING, ENDPOINTS) is None
    vllm = KGPerfectToolsConfig(reader_model=VLLM_MODEL, reader_api_base=VLLM_BASE, reader_api_key="vllm-key",
                                reader_providers=())
    assert reader_endpoint_problem(vllm, VLLM_SERVING) is None
    assert "not named" in reader_endpoint_problem(KGPerfectToolsConfig(reader_api_base=None, reader_providers=()))
    assert "does not name one" in reader_endpoint_problem(KGPerfectToolsConfig(reader_model="openai/qwen35-27b-think"))
    # No key: the problem names where to put it, the repository's OpenRouter key for OpenRouter only.
    assert "set KG_PERFECT_TOOLS_READER_API_KEY or OPENROUTER_KEY" in reader_endpoint_problem(KGPerfectToolsConfig())
    no_key = reader_endpoint_problem(KGPerfectToolsConfig(reader_model=VLLM_MODEL, reader_api_base=VLLM_BASE,
                                                          reader_providers=()))
    assert "set KG_PERFECT_TOOLS_READER_API_KEY in" in no_key
    assert "lists no model" in reader_endpoint_problem(openrouter, {})
    assert "does not serve openrouter/qwen/qwen3.8-27b" in reader_endpoint_problem(
        openrouter, {"served_model_names": ["qwen/qwen3.5-9b"]})
    other = {"root": "/opt/models/Qwen3.5-9B", "served_model_names": ["qwen35-9b-think"]}
    assert "does not serve openai/qwen38-27b-think" in reader_endpoint_problem(vllm, other)
    # A served name is only a name: the checkpoint behind it must be a Qwen3.8-27B too.
    renamed = {**VLLM_SERVING, "root": "/opt/models/Qwen3.5-27B"}
    assert "not a Qwen3.8-27B" in reader_endpoint_problem(vllm, renamed)


def test_the_server_starts_only_when_every_provider_serves_the_model_with_every_parameter_sent_in_one_precision():
    config = KGPerfectToolsConfig(reader_api_key="openrouter-key", enable_thinking=True, max_tokens=4096,
                                  temperature=0.2)
    assert reader_endpoint_problem(config, OPENROUTER_SERVING, ENDPOINTS) is None
    # OpenRouter's name of a provider does as well as its tag.
    assert reader_endpoint_problem(KGPerfectToolsConfig(reader_api_key="k", reader_providers=("DeepInfra", "Reka")),
                                   OPENROUTER_SERVING, ENDPOINTS) is None
    # A provider OpenRouter no longer lists would be passed over without a word: it is refused by name.
    gone = reader_endpoint_problem(config, OPENROUTER_SERVING, ENDPOINTS[:2])
    assert "no provider 'coreweave/fp8' for qwen/qwen3.8-27b (it lists darkbloom/fp4, deepinfra/fp8)" in gone
    no_reasoning = [*ENDPOINTS[:2], {**ENDPOINTS[2], "supported_parameters": ["max_tokens", "tools", "tool_choice"]},
                    ENDPOINTS[3]]
    assert "provider 'coreweave/fp8' for qwen/qwen3.8-27b does not take reasoning, temperature" in \
        reader_endpoint_problem(config, OPENROUTER_SERVING, no_reasoning)
    # Every provider serves the model in one precision, a known one.
    mixed = reader_endpoint_problem(KGPerfectToolsConfig(reader_api_key="k",
                                                         reader_providers=("deepinfra/fp8", "darkbloom/fp4")),
                                    OPENROUTER_SERVING, ENDPOINTS)
    assert "one known precision: deepinfra/fp8 fp8, darkbloom/fp4 fp4" in mixed
    unknown = [*ENDPOINTS, {"provider_name": "Modal", "tag": "modal", "quantization": "unknown",
                            "supported_parameters": EVERY_PARAMETER}]
    assert "one known precision" in reader_endpoint_problem(KGPerfectToolsConfig(reader_api_key="k",
                                                                                 reader_providers=("modal",)),
                                                            OPENROUTER_SERVING, unknown)
    assert "cannot be checked" in agent_module.provider_problem(config, None)
    # Left to OpenRouter, nothing is asked of a provider.
    assert reader_endpoint_problem(KGPerfectToolsConfig(reader_api_key="k", reader_providers=()),
                                   OPENROUTER_SERVING, []) is None


def test_the_three_agents_repair_with_the_reader_on_its_own_model_and_the_record_names_it(
        tmp_path, store, simple_index, builds):
    orchestrator = model_replying(*(counted(message, 100, 10) for message in (
        call(multi.READ_TOOL, 0, request=READ_REQUEST), call(multi.WRITE_TOOL, 1, request=WRITE_REQUEST),
        apply(2), validate(3), submit(4))))
    reader = model_replying(counted(call("execute_sparql_query", 0, sparql_query=STATUS), 30, 3),
                            said(f"firewall's eth1 is {PORT}, admin_status up.", 30, 3))
    writer = model_replying(counted(call("execute_sparql_update", 0, sparql_update=PORT_DOWN), 20, 2),
                            said(f"Kept: {PORT} is down.", 20, 2))
    agent = make_agent(tmp_path, store, simple_index, orchestrator, writer=writer)
    built: list[float | None] = []

    def reader_model(*, request_timeout=None):
        built.append(request_timeout)
        return reader

    agent._reader_model = reader_model
    report = json.loads(agent.invoke(json.dumps(TASK)))

    assert report["status"] == "completed" and report["verified"] is True
    assert len(built) == 1 and reader.seen and len(orchestrator.seen) == 5
    execution = report["execution"]
    assert {role: item["llm_calls"] for role, item in execution["agents"].items()} == {
        "orchestrator": 5, "reader": 2, "writer": 2}
    assert execution["token_usage"] == {"input_tokens": 600, "output_tokens": 60, "total_tokens": 660}
    assert execution["agents"]["reader"]["configured_model"] == READER_MODEL
    assert execution["model_parameters"]["reader"] == {
        "model": READER_MODEL, "thinking_mechanism": "unset", "thinking_request": {},
        "thinking_directive_applied": False, "provider_routing": ROUTED, "serving": OPENROUTER_SERVING}


def test_it_reads_its_own_settings_and_serves_on_its_own_port(monkeypatch, no_keys):
    from sut.KG_perfect_tools import a2a_server

    monkeypatch.setenv("KG_SPARQL_SIMPLE_MULTIAGENT_DELEGATE_MAX_TURNS", "3")
    monkeypatch.setenv("KG_SPARQL_SIMPLE_MULTIAGENT_GRAPHDB_REPOSITORY", "not-this-one")
    config = KGPerfectToolsConfig.from_env()
    assert config.delegate_max_turns == multi.DELEGATE_MAX_TURNS
    assert config.graphdb_repository == "network-kg-perfect-tools"
    assert config.index_directory == str(agent_module.INDEX_DIRECTORY)
    assert (config.reader_model, config.reader_api_base, config.reader_api_key, config.reader_providers) == (
        "openrouter/qwen/qwen3.8-27b", "https://openrouter.ai/api/v1", None, READER_PROVIDERS)
    monkeypatch.setenv("KG_PERFECT_TOOLS_READER_PROVIDERS", "none")
    assert KGPerfectToolsConfig.from_env().reader_providers == ()
    monkeypatch.setenv("KG_PERFECT_TOOLS_READER_PROVIDERS", " coreweave/fp8, deepinfra/fp8 ,")
    assert KGPerfectToolsConfig.from_env().reader_providers == ("coreweave/fp8", "deepinfra/fp8")
    monkeypatch.delenv("KG_PERFECT_TOOLS_READER_PROVIDERS")
    monkeypatch.setenv("KG_PERFECT_TOOLS_DELEGATE_MAX_TURNS", "6")
    monkeypatch.setenv("KG_PERFECT_TOOLS_READER_MODEL", VLLM_MODEL)
    monkeypatch.setenv("KG_PERFECT_TOOLS_READER_API_BASE", VLLM_BASE)
    monkeypatch.setenv("KG_PERFECT_TOOLS_READER_API_KEY", "vllm-key")
    monkeypatch.setattr(sys, "argv", ["a2a_server.py", "--dry-run", "--model", RUN_MODEL])
    args = a2a_server.parse_args()
    assert args.port == 8026
    built = a2a_server.build_config(args)
    assert (built.model, built.delegate_max_turns) == (RUN_MODEL, 6)
    # No provider is routed to by default away from OpenRouter.
    assert (built.reader_model, built.reader_api_base, built.reader_api_key, built.reader_providers) == (
        VLLM_MODEL, VLLM_BASE, "vllm-key", ())
    assert KGPerfectTools.identity == "KG_perfect_tools"
    assert issubclass(KGPerfectTools, simple_multi.KGSparqlSimpleMultiAgent)


def test_the_server_refuses_to_start_on_an_endpoint_that_does_not_serve_it(monkeypatch):
    from sut.KG_perfect_tools import a2a_server

    monkeypatch.setattr(sys, "argv", ["a2a_server.py", "--api-key", "k"])
    # Not the repository's .env: its keys would stay in this process's environment for the tests after this one.
    monkeypatch.setattr(a2a_server.serving, "load_env", lambda: None)
    monkeypatch.setattr(a2a_server, "reader_endpoint_problem", lambda config: "it serves another model")
    monkeypatch.setattr(a2a_server.serving, "serve", lambda *args: pytest.fail("served"))
    with pytest.raises(SystemExit, match="KG_perfect_tools cannot start: it serves another model"):
        a2a_server.main()
