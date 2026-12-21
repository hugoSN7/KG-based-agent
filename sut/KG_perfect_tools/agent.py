"""KG_perfect_tools: KG_sparql_simple_multiagent with its reader always on a Qwen3.8-27B.

The orchestrator and the writer run on the model the subject is started with (`--model`). The reader, the agent
behind the orchestrator's `read_knowledge_graph`, runs on a Qwen3.8-27B whatever that model is: `reader_model`,
reached at `reader_api_base`. By default that is `qwen/qwen3.8-27b` on OpenRouter, with the repository's OpenRouter
key, served by one of a short ordered list of fp8 providers and by no other (`reader_providers`). It is never reached at
the run's endpoint. It is the only change. The graph, the three agents, their prompts, their tools and the record are
KG_sparql_simple_multiagent's.

"Always" is checked twice. The agent refuses to start when `reader_model` does not name a Qwen3.8-27B
(`READER_FAMILY`), or when providers are named on an endpoint that is not OpenRouter. Before serving, the server
refuses to start in three cases (`reader_endpoint_problem`):
- the reader has no key;
- its endpoint does not list the model, or lists it on another checkpoint;
- one of the providers does not serve the model with every parameter the reader sends, or they do not all serve it
  in the same precision.

The record says which model the reader ran on (`model_parameters.reader`):
- the model it was configured with;
- how it was asked to think;
- the providers it was routed to;
- its endpoint's serving.

`agents.reader.provider_model` gives the model the provider answered with.
"""
from __future__ import annotations

import copy
import dataclasses
import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar
from urllib.error import URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

import litellm

from sut.common.agent_config import request_max_tokens
from sut.common.serving_info import probe_serving
from sut.common.thinking import (AUTO, DEFAULT_EFFORT, EFFORT_LEVELS, REASONING_EFFORT, ThinkingPlan,
                                 ThinkingUnsupported, apply_directive, family_mechanism, resolve_thinking)
from sut.common.langchain.baseline_agent import ForcedToolChoiceRelaxed
from sut.common.langchain.delegation import READER, compose_prompt, load_agent_prompt
from sut.KG_sparql_simple_multiagent import agent as _simple_multi

from .graphdb import DEFAULT_REPOSITORY

#: Where the retrieval's index is kept: this subject's own, built from KG_sparql_simple's documents.
INDEX_DIRECTORY = Path(__file__).resolve().parent / "data" / "index"
#: The reader's model when nothing else is named: the Qwen3.8-27B on OpenRouter, through LiteLLM's OpenRouter provider
#: (as the web interface stores an OpenRouter model, `webui.endpoints.OPENROUTER_PREFIX`). `{prefix}_READER_MODEL`
#: names another id for the same checkpoint: the bench's vLLM server names it `openai/qwen38-27b-think` (main01 to
#: main09, checkpoint `/opt/models/Qwen3.8-27B`).
READER_MODEL = "openrouter/qwen/qwen3.8-27b"
#: Where the reader is reached unless `{prefix}_READER_API_BASE` names another endpoint: OpenRouter's API.
OPENROUTER_API_BASE = "https://openrouter.ai/api/v1"
#: The reader's key on OpenRouter when `{prefix}_READER_API_KEY` names none: the repository's (`.env`), then LiteLLM's
#: name for it. Read only for an OpenRouter base: that key is never sent to another endpoint.
OPENROUTER_KEYS = ("OPENROUTER_KEY", "OPENROUTER_API_KEY")
#: The upstream providers a reader request may go to on OpenRouter, as OpenRouter tags them, tried in this order and no
#: other: three that serve the model in fp8. OpenRouter would otherwise pick one per request among the 23 that served it
#: on 2026-12-21, in fp4, fp8, bf16 or an unknown precision. DeepInfra first, the provider the bench's Qwen3.8-27B runs
#: through OpenRouter were pinned to (z3sizes27b, 2026-11). It is not alone because it answered 429 `engine_overloaded`
#: four times running on 2026-12-21, and a reader request is not retried. CoreWeave next, which answered the request
#: DeepInfra refused. Then Reka, at 100 % uptime over that day. All three take up to 235 929 output tokens.
READER_PROVIDERS = ("deepinfra/fp8", "coreweave/fp8", "reka/fp8")
#: The words `{prefix}_READER_PROVIDERS` takes to leave the choice of provider to OpenRouter.
ANY_PROVIDER = ("none", "any")
#: How the reader is asked to think on OpenRouter: OpenRouter's own `reasoning` field, which it maps onto each
#: provider's control. LiteLLM 1.96's OpenRouter provider refuses `reasoning_effort` for a Qwen model it does not list
#: (`UnsupportedParamsError`, qwen/qwen3.8-27b and qwen/qwen3.5-9b alike on 2026-12-21), and sends `extra_body`
#: as it is. The name is the one the z3sizes27b records give this mechanism.
OPENROUTER_REASONING = "openrouter_reasoning"
#: What a Qwen3.8-27B's name holds, in a model id or a checkpoint's path: `qwen38-27b-think`, `qwen/qwen3.8-27b`,
#: `/opt/models/Qwen3.8-27B`, `Qwen3.8-27B-FP8`. Not `qwen35-27b` (Qwen3.5), nor `qwen3.8-9b`, nor `qwen3.8-127b`.
READER_FAMILY = re.compile(r"qwen-?3[._-]?8[-_]?27b", re.IGNORECASE)
#: The LiteLLM providers whose prefix the model id carries and the endpoint does not (`openai/qwen38-27b-think` is
#: served as `qwen38-27b-think`).
PROVIDER_PREFIXES = ("openai/", "openrouter/", "hosted_vllm/", "litellm_proxy/")
#: How long OpenRouter has to list the model's providers at startup.
ENDPOINTS_TIMEOUT_SECONDS = 15.0


def served_name(model: str) -> str:
    """The model id as the endpoint names it: without the LiteLLM provider's prefix."""
    for prefix in PROVIDER_PREFIXES:
        if model.startswith(prefix):
            return model[len(prefix):]
    return model


def is_openrouter(base: str | None) -> bool:
    host = (urlparse(base or "").hostname or "").lower()
    return host == "openrouter.ai" or host.endswith(".openrouter.ai")


def is_reader_model(name: str | None) -> bool:
    """Whether this model id or checkpoint path names a Qwen3.8-27B."""
    return bool(name) and READER_FAMILY.search(str(name)) is not None


def provider_routing(providers: tuple[str, ...]) -> dict[str, Any]:
    """OpenRouter's routing to these providers: tried in this order, the next when one fails or is overloaded, and no
    provider outside them (`allow_fallbacks`). A provider is not chosen for a request it cannot take every parameter
    of (`require_parameters`)."""
    return {"order": list(providers), "allow_fallbacks": False, "require_parameters": True}


def parse_providers(value: str) -> tuple[str, ...]:
    """`{prefix}_READER_PROVIDERS`: tags or names separated by commas, in order; `none` for none."""
    names = tuple(name.strip() for name in value.split(",") if name.strip())
    return () if len(names) == 1 and names[0].lower() in ANY_PROVIDER else names


@dataclass(frozen=True)
class KGPerfectToolsConfig(_simple_multi.KGSparqlSimpleMultiAgentConfig):
    ENV_PREFIX: ClassVar[str] = "KG_PERFECT_TOOLS"
    graphdb_repository: str = DEFAULT_REPOSITORY
    index_directory: str = str(INDEX_DIRECTORY)
    #: The reader's model, a Qwen3.8-27B (`READER_FAMILY`), its endpoint and its key. The run's endpoint and key are
    #: never the reader's.
    reader_model: str = READER_MODEL
    reader_api_base: str | None = OPENROUTER_API_BASE
    reader_api_key: str | None = None
    #: The OpenRouter providers a reader request may go to, in order; empty to let OpenRouter choose. Only for
    #: OpenRouter.
    reader_providers: tuple[str, ...] = READER_PROVIDERS

    @classmethod
    def from_env(cls) -> "KGPerfectToolsConfig":
        config = super().from_env()
        prefix = cls.ENV_PREFIX
        base = os.getenv(f"{prefix}_READER_API_BASE") or cls.reader_api_base
        openrouter = is_openrouter(base)
        key = os.getenv(f"{prefix}_READER_API_KEY") or (
            next((os.environ[name] for name in OPENROUTER_KEYS if os.getenv(name)), None) if openrouter else None)
        # The default routes on OpenRouter only; providers named for another endpoint are refused by name.
        named = (os.getenv(f"{prefix}_READER_PROVIDERS") or "").strip()
        providers = parse_providers(named) if named else (cls.reader_providers if openrouter else ())
        return dataclasses.replace(config, reader_model=os.getenv(f"{prefix}_READER_MODEL") or cls.reader_model,
                                   reader_api_base=base, reader_api_key=key, reader_providers=providers)

    def reader_endpoint(self) -> tuple[str | None, str | None]:
        """The reader's base URL and key."""
        return self.reader_api_base, self.reader_api_key


def openrouter_thinking(enable_thinking: bool | None, effort: str | None) -> ThinkingPlan:
    """OpenRouter's `reasoning` field for the run's condition: an effort level (`medium` unless the run names one),
    `none` to turn it off (the level that stopped qwen3.5-9b's reasoning, `sut.common.thinking`), nothing when the run
    says nothing."""
    if enable_thinking is None:
        if effort:
            raise ThinkingUnsupported("thinking_effort was set without enable_thinking; say whether thinking is on")
        return ThinkingPlan(mechanism="unset")
    level = (effort or DEFAULT_EFFORT).lower() if enable_thinking else "none"
    if level not in EFFORT_LEVELS:
        raise ThinkingUnsupported(f"unknown thinking_effort {level!r}; use one of {list(EFFORT_LEVELS)}")
    return ThinkingPlan(mechanism=OPENROUTER_REASONING, request_kwargs={"extra_body": {"reasoning": {"effort": level}}})


def reader_thinking(config: KGPerfectToolsConfig) -> ThinkingPlan:
    """How the reader is asked to think: as the run asks its model (`enable_thinking`), by the mechanism of the
    reader's endpoint. That is OpenRouter's `reasoning` field on OpenRouter, and the model family's own mechanism
    elsewhere (the chat template's flag on vLLM). The run's `thinking_style` names its own model's mechanism and is
    not carried over. Its effort is carried over only to a reader asked by effort."""
    if is_openrouter(config.reader_api_base):
        return openrouter_thinking(config.enable_thinking, config.thinking_effort)
    effort = config.thinking_effort if family_mechanism(config.reader_model) == REASONING_EFFORT else None
    return resolve_thinking(config.reader_model, config.enable_thinking, AUTO, effort)


def reader_request(config: KGPerfectToolsConfig, plan: ThinkingPlan) -> dict[str, Any]:
    """What every reader request carries beyond the model's fields (`ChatLiteLLM.model_kwargs`): the thinking plan's
    request and the provider's routing, both in `extra_body` on OpenRouter."""
    kwargs = copy.deepcopy(plan.request_kwargs)
    if config.reader_providers:
        kwargs.setdefault("extra_body", {})["provider"] = provider_routing(config.reader_providers)
    return kwargs


def reader_setting_problem(config: KGPerfectToolsConfig) -> str | None:
    """Why the reader's settings name something other than a Qwen3.8-27B, or a routing they cannot have, or None."""
    prefix = config.ENV_PREFIX
    if not is_reader_model(config.reader_model):
        return f"the reader runs on a Qwen3.8-27B: {config.reader_model!r} does not name one ({prefix}_READER_MODEL)"
    if config.reader_providers and not is_openrouter(config.reader_api_base):
        return (f"the reader's providers {', '.join(config.reader_providers)} are OpenRouter providers, and "
                f"{config.reader_api_base} is not OpenRouter: set {prefix}_READER_PROVIDERS=none")
    return None


def openrouter_endpoints(base: str, model: str) -> list[dict[str, Any]] | None:
    """The providers OpenRouter lists for this model (`/models/<id>/endpoints`, public), or None when it does not
    answer."""
    url = f"{base.rstrip('/')}/models/{served_name(model)}/endpoints"
    try:
        with urlopen(Request(url, headers={"Accept": "application/json"}),  # noqa: S310 - an https URL of ours
                     timeout=ENDPOINTS_TIMEOUT_SECONDS) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (URLError, OSError, ValueError):
        return None
    data = payload.get("data") if isinstance(payload, dict) else None
    endpoints = data.get("endpoints") if isinstance(data, dict) else None
    return [item for item in endpoints if isinstance(item, dict)] if isinstance(endpoints, list) else None


def sent_parameters(config: KGPerfectToolsConfig, plan: ThinkingPlan) -> list[str]:
    """The parameters of a reader request each provider must take (`require_parameters`), by OpenRouter's names."""
    names = ["tools", "tool_choice"]
    if plan.mechanism == OPENROUTER_REASONING:
        names.append("reasoning")
    if request_max_tokens(config.max_tokens) is not None:
        names.append("max_tokens")
    if config.temperature is not None:
        names.append("temperature")
    return names


def provider_problem(config: KGPerfectToolsConfig, endpoints: list[dict[str, Any]] | None) -> str | None:
    """Why one of the providers does not serve the reader's model with every parameter it is sent, or why they do not
    all serve it in the same known precision, or None. A provider missing from the list would be passed over without
    a word; one in another precision would change the checkpoint the reader runs on from one request to the next."""
    model = served_name(config.reader_model)
    names = ", ".join(config.reader_providers)
    if endpoints is None:
        return f"OpenRouter did not list the providers of {model}, so {names} cannot be checked"
    tags = [str(item.get("tag") or "") for item in endpoints]
    parameters = sent_parameters(config, reader_thinking(config))
    precisions: dict[str, str] = {}
    for provider in config.reader_providers:
        wanted = provider.lower()
        found = [item for item in endpoints
                 if wanted in (str(item.get("tag") or "").lower(), str(item.get("provider_name") or "").lower())]
        if not found:
            return (f"OpenRouter has no provider {provider!r} for {model} (it lists {', '.join(tags)}); set "
                    f"{config.ENV_PREFIX}_READER_PROVIDERS to some of them, or to none")
        missing = [name for name in parameters if name not in (found[0].get("supported_parameters") or [])]
        if missing:
            return f"OpenRouter's provider {provider!r} for {model} does not take {', '.join(missing)}"
        precisions[provider] = str(found[0].get("quantization") or "unknown")
    if len(set(precisions.values())) > 1 or "unknown" in precisions.values():
        said = ", ".join(f"{provider} {precision}" for provider, precision in precisions.items())
        return f"the reader's providers must serve {model} in one known precision: {said}"
    return None


def reader_endpoint_problem(config: KGPerfectToolsConfig, serving: dict[str, Any] | None = None,
                            endpoints: list[dict[str, Any]] | None = None) -> str | None:
    """Why the reader is not known to be served a Qwen3.8-27B, or None.

    The settings must name one (`reader_setting_problem`). The endpoint must be given a key, answer `/v1/models` and
    list the reader's model. When it names the checkpoint behind the model (vLLM's `root`), the checkpoint must be a
    Qwen3.8-27B too, since a served name is only a name. Each provider routed to must be listed for the model by
    OpenRouter with every parameter the reader sends, all in one precision (`provider_problem`). `serving` and
    `endpoints` stand for what the endpoint answers."""
    problem = reader_setting_problem(config)
    if problem:
        return problem
    base, key = config.reader_endpoint()
    prefix = config.ENV_PREFIX
    if not base:
        return (f"the reader's endpoint is not named: set {prefix}_READER_API_BASE to an endpoint serving "
                f"{config.reader_model}")
    if not key:
        names = f"{prefix}_READER_API_KEY" + (f" or {OPENROUTER_KEYS[0]}" if is_openrouter(base) else "")
        return f"the reader has no key for {base}: set {names} in .env or the environment"
    serving = probe_serving(base) if serving is None else serving
    names = [str(name) for name in (serving or {}).get("served_model_names") or []]
    if not names:
        return f"the reader's endpoint {base} lists no model on /v1/models, so {config.reader_model} cannot be checked"
    if served_name(config.reader_model) not in names and config.reader_model not in names:
        return (f"the reader's endpoint {base} does not serve {config.reader_model} (it lists "
                f"{', '.join(names[:8])}{', ...' if len(names) > 8 else ''}); set {prefix}_READER_MODEL to its "
                f"name for the Qwen3.8-27B, or {prefix}_READER_API_BASE to an endpoint that serves it")
    root = (serving or {}).get("root")
    if root and not is_reader_model(str(root)):
        return f"the reader's endpoint {base} serves {config.reader_model} from {root}, which is not a Qwen3.8-27B"
    if config.reader_providers:
        return provider_problem(config, openrouter_endpoints(base, config.reader_model) if endpoints is None
                                else endpoints)
    return None


class KGPerfectToolsANIAdapter(_simple_multi.KGSparqlSimpleMultiAgentANIAdapter):
    artifact_name: ClassVar[str] = "kg_perfect_tools"


class KGPerfectTools(_simple_multi.KGSparqlSimpleMultiAgent):
    identity = "KG_perfect_tools"
    #: 1.0.0 (2026-12-21, Hugo): KG_sparql_simple_multiagent 1.1.0 with its reader on a Qwen3.8-27B whatever the run's
    #: model, the orchestrator and the writer on the run's: `qwen/qwen3.8-27b` on OpenRouter, routed to deepinfra/fp8,
    #: coreweave/fp8, then reka/fp8 and no other, asked to think by OpenRouter's `reasoning` field.
    #: 1.1.0 (2026-12-21): KG_sparql_simple_multiagent 1.2.0's prompts (KG_sparql_simple 4.1.0's made-up examples, said
    #: to be made up), ported from ibn-agentic-ai-eval's sparql-agent with the examples themselves.
    version = "1.1.0"
    subject_dir = Path(__file__).resolve().parent
    adapter_class = KGPerfectToolsANIAdapter
    config_class = KGPerfectToolsConfig

    def __init__(self, config: KGPerfectToolsConfig | None = None, *args: Any, **kwargs: Any) -> None:
        config = config or self.config_class.from_env()
        problem = reader_setting_problem(config)
        if problem:
            raise ValueError(f"{self.identity}: {problem}")
        # Before the agents' prompts are written (`setup_agents`, at the end of the base's construction): the
        # reader's carries the directive its own thinking plan calls for.
        self._reader_thinking = reader_thinking(config)
        self._reader_request = reader_request(config, self._reader_thinking)
        # Asked once, as the run's endpoint is (`LangChainAgent.__init__`, baseline_agent.py): a property of the
        # server, not the episode.
        self._reader_serving = probe_serving(config.reader_endpoint()[0]) or {}
        super().__init__(config, *args, **kwargs)

    def setup_agents(self, role_models: dict[str, Any] | None) -> None:
        super().setup_agents(role_models)
        self.agent_prompts[READER] = apply_directive(
            compose_prompt(load_agent_prompt(self.subject_dir, READER), self.base_prompt()), self._reader_thinking,
            self.config.thinking_directive)

    def _delegate_model(self, role: str, seconds: float | None) -> Any:
        if role == READER and role not in self.role_models:
            return self._reader_model(request_timeout=seconds)
        return super()._delegate_model(role, seconds)

    def _reader_model(self, *, request_timeout: float | None = None) -> Any:
        """The reader's model: `LangChainAgent._model` (`sut/common/langchain/baseline_agent.py`) with the reader's
        model, endpoint, thinking and routing, and the run's output limit, temperature and tool choice. A model
        supplied for the run (`model=`) is not used: the reader is never on the run's model."""
        litellm.suppress_debug_info = True
        base, key = self.config.reader_endpoint()
        kwargs: dict[str, Any] = {
            "model": self.config.reader_model,
            "max_tokens": request_max_tokens(self.config.max_tokens),
            "model_kwargs": copy.deepcopy(self._reader_request),
        }
        if request_timeout is not None:
            kwargs["request_timeout"] = request_timeout
        if base:
            kwargs["api_base"] = base
        if key:
            kwargs["api_key"] = key
        if self.config.temperature is not None:
            kwargs["temperature"] = self.config.temperature
        kwargs["tool_choice_override"] = self.config.tool_choice
        model = ForcedToolChoiceRelaxed(**kwargs)
        model.reasoning_turns = self.reasoning_turns_sent_back
        return model

    def _report(self, adapter: Any, *args: Any, **kwargs: Any) -> dict[str, Any]:
        """KG_sparql_simple_multiagent's record, with the reader's model: as configured, how it was asked to think, the
        providers it was routed to and its serving (`model_parameters.reader`), and on the reader's own entry
        (`agents.reader.configured_model`)."""
        report = super()._report(adapter, *args, **kwargs)
        execution = report["execution"]
        providers = self.config.reader_providers
        execution["model_parameters"]["reader"] = {
            "model": self.config.reader_model, **self._reader_thinking.as_record(),
            "provider_routing": provider_routing(providers) if providers else None,
            "serving": dict(self._reader_serving)}
        execution["agents"][READER]["configured_model"] = self.config.reader_model
        return report
