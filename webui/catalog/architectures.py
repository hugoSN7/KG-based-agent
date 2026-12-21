"""The subjects this interface can start, and the flags each one accepts.

The flag sets are declared rather than read from the servers, because reading
them means importing three agent packages to draw a form. `tests/test_architectures.py`
holds them to their server's real argparse, so a flag added or dropped there
fails a test instead of reaching a subject that refuses it.
"""
from __future__ import annotations

from dataclasses import dataclass, field


#: The model and run settings, and the two limits the ANI and the model caller enforce
#: whatever the loop. Every subject applies them.
BASE_FLAGS = frozenset({
    "model", "api_base", "api_key", "temperature", "max_tokens", "dry_run",
    "max_execution_seconds", "prompt_variant", "enable_thinking", "debug_trace",
    "ani_call_limit", "min_retry_tokens",
})

#: What the LangChain subjects add: limits, bounds, gates and artifacts.
SHARED_FLAGS = BASE_FLAGS | frozenset({
    "graph_call_limit", "tool_result_chars", "context_budget_chars", "artifact_directory",
    "max_consecutive_rejections", "recursion_limit",
})

@dataclass(frozen=True)
class Architecture:
    key: str
    label: str
    module: str
    #: What the subject reports as `sut_identity` in its runtime document.
    identity: str
    #: The prefix its `from_env()` reads. Credentials are passed under it rather
    #: than under the repository-wide `LLM_*`, which it only falls back to: a
    #: `.env` naming this subject would otherwise win over the chosen endpoint.
    env_prefix: str
    default_port: int
    default_model: str
    flags: frozenset[str]
    prompt_variants: tuple[str, ...] = field(default_factory=tuple)
    #: The GraphDB the subject loads its graphs into, passed as `--graphdb-url` and
    #: `--graphdb-repository`, and asked about before anything runs (`webui/graph_store.py`).
    #: None for a subject that needs no GraphDB.
    default_graphdb_url: str | None = None
    default_graphdb_repository: str | None = None

    def accepts(self, flag: str) -> bool:
        return flag in self.flags


ARCHITECTURES: tuple[Architecture, ...] = (
    # The step-back subjects: the LangChain v2 base (sut/common/langchain) with its reading
    # taken in hand, each server with v2's flags.
    # v2 without get_object: whole views only (sut/full_baseline/README.md).
    Architecture(
        key="full_baseline",
        label="Full baseline",
        module="sut.full_baseline.a2a_server",
        identity="full_baseline",
        env_prefix="FULL_BASELINE",
        default_port=8017,
        default_model="openai/gpt-4o-mini",
        flags=SHARED_FLAGS | {"max_context_chars"},
    ),
    # The lab's whole knowledge graph as JSON before the first turn, and again after each write,
    # no read tool. The graph is built in the subject's own process, so it takes no GraphDB
    # (sut/KG_full_context/README.md).
    Architecture(
        key="KG_full_context",
        label="KG full context",
        module="sut.KG_full_context.a2a_server",
        identity="KG_full_context",
        env_prefix="KG_FULL_CONTEXT",
        default_port=8018,
        default_model="openai/gpt-4o-mini",
        flags=SHARED_FLAGS | {"max_context_chars"},
    ),
    # KG_full_context with its graph said in a smaller ontology: 8 classes (Device, Interface,
    # Zone, Ruleset, Route, NATRule, DHCPPool, QoSRule), each value written where it is used
    # (sut/KG_simple_context/README.md).
    Architecture(
        key="KG_simple_context",
        label="KG simple context",
        module="sut.KG_simple_context.a2a_server",
        identity="KG_simple_context",
        env_prefix="KG_SIMPLE_CONTEXT",
        default_port=8020,
        default_model="openai/gpt-4o-mini",
        flags=SHARED_FLAGS | {"max_context_chars"},
    ),
    # The lab's graph in the baseV2 ontology, loaded into GraphDB at each build, read in SPARQL
    # with sparql-llm's tools, its query examples and class schemas retrieved before the first
    # turn (sut/KG_sparql_full/README.md). The repository must exist: scripts/graphdb_setup.py.
    Architecture(
        key="KG_sparql_full",
        label="KG SPARQL full (sparql-llm)",
        module="sut.KG_sparql_full.a2a_server",
        identity="KG_sparql_full",
        env_prefix="KG_SPARQL_FULL",
        default_port=8021,
        default_model="openai/gpt-4o-mini",
        flags=SHARED_FLAGS | {"max_context_chars", "graphdb_url", "graphdb_repository"},
        default_graphdb_url="http://localhost:7200",
        default_graphdb_repository="network-kg-sparql",
    ),
    # KG_sparql_full with the graph rewritten in the simple ontology (simpleV2, 8 types of object)
    # before it is loaded, read and changed in SPARQL, in a repository of its own
    # (sut/KG_sparql_simple/README.md). The repository must exist: scripts/graphdb_setup.py.
    Architecture(
        key="KG_sparql_simple",
        label="KG SPARQL simple (sparql-llm)",
        module="sut.KG_sparql_simple.a2a_server",
        identity="KG_sparql_simple",
        env_prefix="KG_SPARQL_SIMPLE",
        default_port=8022,
        default_model="openai/gpt-4o-mini",
        flags=SHARED_FLAGS | {"max_context_chars", "graphdb_url", "graphdb_repository"},
        default_graphdb_url="http://localhost:7200",
        default_graphdb_repository="network-kg-sparql-simple",
    ),
    # KG_sparql_full with the orchestration, the graph's reading and its writing handed to three
    # agents: an orchestrator that validates, applies and submits, a reader that queries the graph
    # and a writer that changes it, every agent's tokens counted, in a repository of its own
    # (sut/KG_sparql_full_multiagent/README.md). The repository must exist: scripts/graphdb_setup.py.
    Architecture(
        key="KG_sparql_full_multiagent",
        label="KG SPARQL full multi-agent (sparql-llm)",
        module="sut.KG_sparql_full_multiagent.a2a_server",
        identity="KG_sparql_full_multiagent",
        env_prefix="KG_SPARQL_FULL_MULTIAGENT",
        default_port=8023,
        default_model="openai/gpt-4o-mini",
        flags=SHARED_FLAGS | {"max_context_chars", "graphdb_url", "graphdb_repository"},
        default_graphdb_url="http://localhost:7200",
        default_graphdb_repository="network-kg-sparql-multiagent",
    ),
    # KG_sparql_simple with KG_sparql_full_multiagent's three agents, in a repository of its own
    # (sut/KG_sparql_simple_multiagent/README.md). The repository must exist: scripts/graphdb_setup.py.
    Architecture(
        key="KG_sparql_simple_multiagent",
        label="KG SPARQL simple multi-agent (sparql-llm)",
        module="sut.KG_sparql_simple_multiagent.a2a_server",
        identity="KG_sparql_simple_multiagent",
        env_prefix="KG_SPARQL_SIMPLE_MULTIAGENT",
        default_port=8024,
        default_model="openai/gpt-4o-mini",
        flags=SHARED_FLAGS | {"max_context_chars", "graphdb_url", "graphdb_repository"},
        default_graphdb_url="http://localhost:7200",
        default_graphdb_repository="network-kg-sparql-simple-multiagent",
    ),
    # KG_sparql_simple_multiagent with its reader always on a Qwen3.8-27B, whatever the model chosen here, which the
    # orchestrator and the writer run on (sut/KG_perfect_tools/README.md). The reader is reached on OpenRouter with the
    # key in .env (OPENROUTER_KEY), never at the endpoint chosen here; the subject refuses to start without that key or
    # when its endpoint does not serve a Qwen3.8-27B. The repository must exist: scripts/graphdb_setup.py.
    Architecture(
        key="KG_perfect_tools",
        label="KG perfect tools (reader on Qwen3.8-27B)",
        module="sut.KG_perfect_tools.a2a_server",
        identity="KG_perfect_tools",
        env_prefix="KG_PERFECT_TOOLS",
        default_port=8026,
        default_model="openai/gpt-4o-mini",
        flags=SHARED_FLAGS | {"max_context_chars", "graphdb_url", "graphdb_repository"},
        default_graphdb_url="http://localhost:7200",
        default_graphdb_repository="network-kg-perfect-tools",
    ),
    # KG_sparql_full_multiagent with its one reader replaced by five specialists, one per domain of baseV2 (interfaces,
    # routing, filtering, services, QoS), which the orchestrator chooses among; the writer is the same
    # (sut/KG_sparql_full_specialists/README.md). The repository must exist: scripts/graphdb_setup.py.
    Architecture(
        key="KG_sparql_full_specialists",
        label="KG SPARQL full specialists (5 domain readers)",
        module="sut.KG_sparql_full_specialists.a2a_server",
        identity="KG_sparql_full_specialists",
        env_prefix="KG_SPARQL_FULL_SPECIALISTS",
        default_port=8027,
        default_model="openai/gpt-4o-mini",
        flags=SHARED_FLAGS | {"max_context_chars", "graphdb_url", "graphdb_repository"},
        default_graphdb_url="http://localhost:7200",
        default_graphdb_repository="network-kg-sparql-specialists",
    ),
    # KG_sparql_simple_multiagent with KG_sparql_full_specialists' five specialists, each on its domain of simpleV2
    # (sut/KG_sparql_simple_specialists/README.md). The repository must exist: scripts/graphdb_setup.py.
    Architecture(
        key="KG_sparql_simple_specialists",
        label="KG SPARQL simple specialists (5 domain readers)",
        module="sut.KG_sparql_simple_specialists.a2a_server",
        identity="KG_sparql_simple_specialists",
        env_prefix="KG_SPARQL_SIMPLE_SPECIALISTS",
        default_port=8028,
        default_model="openai/gpt-4o-mini",
        flags=SHARED_FLAGS | {"max_context_chars", "graphdb_url", "graphdb_repository"},
        default_graphdb_url="http://localhost:7200",
        default_graphdb_repository="network-kg-sparql-simple-specialists",
    ),
    # KG_sparql_full_specialists with its five specialists always on a Qwen3.8-27B, whatever the model chosen here,
    # which the orchestrator and the writer run on: KG_perfect_tools' reader settings and checks, applied to each
    # domain (sut/KG_sparql_full_specialists_qwen27b/README.md). The specialists are reached on OpenRouter with the key
    # in .env (OPENROUTER_KEY), never at the endpoint chosen here; the subject refuses to start without that key or when
    # its endpoint does not serve a Qwen3.8-27B. The repository must exist: scripts/graphdb_setup.py.
    Architecture(
        key="KG_sparql_full_specialists_qwen27b",
        label="KG SPARQL full specialists (5 domain readers on Qwen3.8-27B)",
        module="sut.KG_sparql_full_specialists_qwen27b.a2a_server",
        identity="KG_sparql_full_specialists_qwen27b",
        env_prefix="KG_SPARQL_FULL_SPECIALISTS_QWEN27B",
        default_port=8035,
        default_model="openai/gpt-4o-mini",
        flags=SHARED_FLAGS | {"max_context_chars", "graphdb_url", "graphdb_repository"},
        default_graphdb_url="http://localhost:7200",
        default_graphdb_repository="network-kg-sparql-specialists-qwen27b",
    ),
    # KG_sparql_simple_specialists with its five specialists always on a Qwen3.8-27B, as the subject above
    # (sut/KG_sparql_simple_specialists_qwen27b/README.md). The repository must exist: scripts/graphdb_setup.py.
    Architecture(
        key="KG_sparql_simple_specialists_qwen27b",
        label="KG SPARQL simple specialists (5 domain readers on Qwen3.8-27B)",
        module="sut.KG_sparql_simple_specialists_qwen27b.a2a_server",
        identity="KG_sparql_simple_specialists_qwen27b",
        env_prefix="KG_SPARQL_SIMPLE_SPECIALISTS_QWEN27B",
        default_port=8036,
        default_model="openai/gpt-4o-mini",
        flags=SHARED_FLAGS | {"max_context_chars", "graphdb_url", "graphdb_repository"},
        default_graphdb_url="http://localhost:7200",
        default_graphdb_repository="network-kg-sparql-simple-specialists-qwen27b",
    ),
    # full_baseline with KG_sparql_full_multiagent's three agents and no graph: the reader reads the
    # devices, the writer stages their changes, the orchestrator sends them as one transaction
    # (sut/full_baseline_multiagent/README.md).
    Architecture(
        key="full_baseline_multiagent",
        label="Full baseline multi-agent",
        module="sut.full_baseline_multiagent.a2a_server",
        identity="full_baseline_multiagent",
        env_prefix="FULL_BASELINE_MULTIAGENT",
        default_port=8025,
        default_model="openai/gpt-4o-mini",
        flags=SHARED_FLAGS | {"max_context_chars"},
    ),
)

BY_KEY = {architecture.key: architecture for architecture in ARCHITECTURES}


def architecture(key: str) -> Architecture:
    try:
        return BY_KEY[key]
    except KeyError:
        raise ValueError(f"unknown subject: {key}") from None
