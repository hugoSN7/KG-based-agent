"""KG_sparql_full_specialists_qwen27b: KG_sparql_full_specialists with its five specialists always on a Qwen3.8-27B,
as KG_perfect_tools puts KG_sparql_simple_multiagent's one reader on it.

The orchestrator and the writer run on the model the subject is started with (`--model`). The five specialists, the
agents behind `read_interfaces`, `read_routing`, `read_filtering`, `read_services` and `read_qos`, run on a
Qwen3.8-27B whatever that model is. Their model is built, routed and checked as KG_perfect_tools builds, routes and
checks its reader's (`sut/KG_perfect_tools/agent.py`), from the same four settings (`ReaderSettings`) read under this
subject's prefix. By default that is `qwen/qwen3.8-27b` on OpenRouter, with the repository's OpenRouter key, served by
deepinfra/fp8, else coreweave/fp8, else reka/fp8, and by no other provider. It is never reached at the run's endpoint.

That is the only change. The domains, the prompts, the tools, the retrieval kept to a domain, the writer and the
record are KG_sparql_full_specialists'. The prompts under `prompts/` are copies of its prompts, and a test holds them
equal.

"Always" is checked as KG_perfect_tools checks it. At construction, a reader model that does not name a Qwen3.8-27B,
or providers named on an endpoint that is not OpenRouter, are refused (`reader_setting_problem`). Before serving, the
server refuses an endpoint with no key, one that does not serve the model, and providers that do not serve it with
every parameter sent in one precision (`reader_endpoint_problem`, in `a2a_server.py`).

The record says which model the specialists ran on: `model_parameters.specialists` (the model, how it was asked to
think, the providers routed to, the endpoint's serving), and `agents.<domain>.configured_model` for each specialist.

`ReaderSettings`, `with_reader_settings` and `SpecialistsOnQwenMixin` are shared with
KG_sparql_simple_specialists_qwen27b, which applies them to KG_sparql_simple_specialists.
"""
from __future__ import annotations

import dataclasses
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar

from sut.common.langchain.delegation import compose_prompt
from sut.common.serving_info import probe_serving
from sut.common.thinking import apply_directive
from sut.KG_perfect_tools import agent as _perfect
from sut.KG_sparql_full_specialists import agent as _specialists
from sut.KG_sparql_full_specialists import domains as _domains

from .graphdb import DEFAULT_REPOSITORY

SUBJECT_DIR = Path(__file__).resolve().parent
#: Where the retrieval's index is kept: this subject's own, built from KG_sparql_full's documents.
INDEX_DIRECTORY = SUBJECT_DIR / "data" / "index"
#: The agents that run on the Qwen3.8-27B: the five specialists. The orchestrator and the writer stay on the run's
#: model.
SPECIALIST_ROLES = _domains.DOMAINS


# --- the configuration --------------------------------------------------------------------------

@dataclass(frozen=True)
class ReaderSettings:
    """The specialists' model, a Qwen3.8-27B (`_perfect.READER_FAMILY`), its endpoint, its key and the OpenRouter
    providers a request may go to, in order. These are KG_perfect_tools' reader settings (`KGPerfectToolsConfig`), under
    the same names, so that its checks and its model read them as they are. The run's endpoint and key are never the
    specialists'. Put before the configuration of the specialists subject built on."""

    reader_model: str = _perfect.READER_MODEL
    reader_api_base: str | None = _perfect.OPENROUTER_API_BASE
    reader_api_key: str | None = None
    #: Empty to let OpenRouter choose. Only for OpenRouter.
    reader_providers: tuple[str, ...] = _perfect.READER_PROVIDERS

    def reader_endpoint(self) -> tuple[str | None, str | None]:
        """The specialists' base URL and key."""
        return self.reader_api_base, self.reader_api_key


def with_reader_settings(config: Any, cls: type) -> Any:
    """`config` with what `{prefix}_READER_MODEL`, `_READER_API_BASE`, `_READER_API_KEY` and `_READER_PROVIDERS` set, read
    as `KGPerfectToolsConfig.from_env` reads them. On OpenRouter, the key is the subject's own, else the repository's
    (`OPENROUTER_KEY`, then `OPENROUTER_API_KEY`), and the providers default to KG_perfect_tools' three. On any other
    endpoint, no key is read but the subject's own, so that the OpenRouter key is never sent elsewhere, and no provider is
    routed to unless named."""
    prefix = cls.ENV_PREFIX
    base = os.getenv(f"{prefix}_READER_API_BASE") or cls.reader_api_base
    openrouter = _perfect.is_openrouter(base)
    key = os.getenv(f"{prefix}_READER_API_KEY") or (
        next((os.environ[name] for name in _perfect.OPENROUTER_KEYS if os.getenv(name)), None) if openrouter else None)
    named = (os.getenv(f"{prefix}_READER_PROVIDERS") or "").strip()
    providers = _perfect.parse_providers(named) if named else (cls.reader_providers if openrouter else ())
    return dataclasses.replace(config, reader_model=os.getenv(f"{prefix}_READER_MODEL") or cls.reader_model,
                               reader_api_base=base, reader_api_key=key, reader_providers=providers)


@dataclass(frozen=True)
class KGSparqlFullSpecialistsQwen27bConfig(ReaderSettings, _specialists.KGSparqlFullSpecialistsConfig):
    ENV_PREFIX: ClassVar[str] = "KG_SPARQL_FULL_SPECIALISTS_QWEN27B"
    graphdb_repository: str = DEFAULT_REPOSITORY
    index_directory: str = str(INDEX_DIRECTORY)

    @classmethod
    def from_env(cls) -> "KGSparqlFullSpecialistsQwen27bConfig":
        return with_reader_settings(super().from_env(), cls)


# --- the agent ----------------------------------------------------------------------------------

class SpecialistsOnQwenMixin:
    """What KG_perfect_tools changes in KG_sparql_simple_multiagent's reader, applied to the five specialists of a
    KG_sparql_*_specialists subject. Each specialist's request runs on the Qwen3.8-27B (`_reader_model`), unless the
    test gives its role a scripted model. Its prompt carries the thinking directive the specialists' own plan calls for,
    not the run's. The record names their model. Put before the specialists subject, with a configuration that has
    `ReaderSettings`."""

    #: The roles whose requests run on the Qwen3.8-27B.
    reader_roles: ClassVar[tuple[str, ...]] = SPECIALIST_ROLES

    def __init__(self, config: Any = None, *args: Any, **kwargs: Any) -> None:
        config = config or self.config_class.from_env()
        problem = _perfect.reader_setting_problem(config)
        if problem:
            raise ValueError(f"{self.identity}: {problem}")
        # Before the agents' prompts are written (`setup_agents`, at the end of the base's construction): each
        # specialist's carries the directive its own thinking plan calls for.
        self._reader_thinking = _perfect.reader_thinking(config)
        self._reader_request = _perfect.reader_request(config, self._reader_thinking)
        # Asked once, as the run's endpoint is (`LangChainAgent.__init__`, baseline_agent.py): a property of the
        # server, not of the episode.
        self._reader_serving = probe_serving(config.reader_endpoint()[0]) or {}
        super().__init__(config, *args, **kwargs)

    def setup_agents(self, role_models: dict[str, Any] | None) -> None:
        super().setup_agents(role_models)
        base = self.base_prompt()
        for role in self.reader_roles:
            self.agent_prompts[role] = apply_directive(compose_prompt(self.agent_prompt_text(role), base),
                                                       self._reader_thinking, self.config.thinking_directive)

    def _delegate_model(self, role: str, seconds: float | None) -> Any:
        if role in self.reader_roles and role not in self.role_models:
            return self._reader_model(request_timeout=seconds)
        return super()._delegate_model(role, seconds)

    def _reader_model(self, *, request_timeout: float | None = None) -> Any:
        """The specialists' model, built as KG_perfect_tools builds its reader's (`KGPerfectTools._reader_model`): the
        Qwen3.8-27B's model id, endpoint, key, thinking and routing, and the run's output limit, temperature and tool
        choice. A model supplied for the run (`model=`) is not used."""
        return _perfect.KGPerfectTools._reader_model(self, request_timeout=request_timeout)

    def _report(self, adapter: Any, *args: Any, **kwargs: Any) -> dict[str, Any]:
        """The specialists subject's record, with the specialists' model: as configured, how it was asked to think,
        the providers it was routed to and its serving (`model_parameters.specialists`), and on each specialist's
        entry (`agents.<domain>.configured_model`)."""
        report = super()._report(adapter, *args, **kwargs)
        execution = report["execution"]
        providers = self.config.reader_providers
        execution["model_parameters"]["specialists"] = {
            "roles": list(self.reader_roles), "model": self.config.reader_model,
            **self._reader_thinking.as_record(),
            "provider_routing": _perfect.provider_routing(providers) if providers else None,
            "serving": dict(self._reader_serving)}
        for role in self.reader_roles:
            execution["agents"][role]["configured_model"] = self.config.reader_model
        return report


class KGSparqlFullSpecialistsQwen27bANIAdapter(_specialists.KGSparqlFullSpecialistsANIAdapter):
    """KG_sparql_full_specialists' adapter, under this subject's name."""

    artifact_name: ClassVar[str] = "kg_sparql_full_specialists_qwen27b"


class KGSparqlFullSpecialistsQwen27b(SpecialistsOnQwenMixin, _specialists.KGSparqlFullSpecialists):
    identity = "KG_sparql_full_specialists_qwen27b"
    #: 1.0.0 (2026-12-21, Hugo): KG_sparql_full_specialists 1.0.0 with its five specialists on a Qwen3.8-27B whatever
    #: the run's model, the orchestrator and the writer on the run's: KG_perfect_tools 1.1.0's reader settings, checks
    #: and model (`qwen/qwen3.8-27b` on OpenRouter, routed to deepinfra/fp8, coreweave/fp8, then reka/fp8 and no other,
    #: asked to think by OpenRouter's `reasoning` field), applied to each domain.
    version = "1.0.0"
    subject_dir = SUBJECT_DIR
    adapter_class = KGSparqlFullSpecialistsQwen27bANIAdapter
    config_class = KGSparqlFullSpecialistsQwen27bConfig
