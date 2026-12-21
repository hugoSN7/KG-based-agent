"""KG_sparql_simple_multiagent: KG_sparql_simple with the repair's orchestration, the graph's reading and its writing
handed to three agents, as KG_sparql_full_multiagent hands KG_sparql_full's.

The orchestrator, the reader and the writer, their tools, the messages each request starts from and the record are
KG_sparql_full_multiagent's (`MultiAgentAdapterMixin`, `MultiAgentMixin`), put before KG_sparql_simple's adapter and
agent: the graph is the simple one (simpleV2), built, loaded, checked at each write and applied as KG_sparql_simple
does it. What differs from KG_sparql_full_multiagent is the words: the orchestrator's prompt names the simple ontology's
objects, the reader's and the writer's prompts read and write the simple graph, and their `# Ontology` section is
KG_sparql_simple's card of the eight types (`{BASE_SECTION:Ontology}`).
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

from sut.common.langchain.delegation import with_delegate_settings
from sut.KG_sparql_full_multiagent import agent as _multi
from sut.KG_sparql_simple import agent as _simple

from .graphdb import DEFAULT_REPOSITORY

#: Where the retrieval's index is kept: this subject's own, built from KG_sparql_simple's documents.
INDEX_DIRECTORY = Path(__file__).resolve().parent / "data" / "index"


@dataclass(frozen=True)
class KGSparqlSimpleMultiAgentConfig(_simple.KGSparqlSimpleConfig):
    ENV_PREFIX: ClassVar[str] = "KG_SPARQL_SIMPLE_MULTIAGENT"
    graphdb_repository: str = DEFAULT_REPOSITORY
    index_directory: str = str(INDEX_DIRECTORY)
    #: How many model calls one request of the reader or the writer may make.
    delegate_max_turns: int = _multi.DELEGATE_MAX_TURNS

    @classmethod
    def from_env(cls) -> "KGSparqlSimpleMultiAgentConfig":
        return with_delegate_settings(super().from_env(), cls)


class KGSparqlSimpleMultiAgentANIAdapter(_multi.MultiAgentAdapterMixin, _simple.KGSparqlSimpleANIAdapter):
    """KG_sparql_simple's adapter, its graph read and changed by two agents of the orchestrator's."""

    descriptions: ClassVar[dict[str, str]] = _multi.delegated_descriptions(_simple.KGSparqlSimpleANIAdapter.descriptions)
    artifact_name: ClassVar[str] = "kg_sparql_simple_multiagent"


class KGSparqlSimpleMultiAgent(_multi.MultiAgentMixin, _simple.KGSparqlSimpleAgent):
    identity = "KG_sparql_simple_multiagent"
    #: 1.0.0 (2026-12-16, Hugo): KG_sparql_simple 4.0.0 with KG_sparql_full_multiagent 1.0.0's three agents.
    #: 1.1.0 (2026-12-17, Hugo): KG_sparql_full_multiagent 1.1.0's: a write refused for an object the graph does not
    #: hold sends the writer back to the orchestrator for its IRI (`WRITER_WORDS`).
    #: 1.2.0 (2026-12-18, Hugo): KG_sparql_simple 4.1.0's examples, made up and said to be, as KG_sparql_full_multiagent
    #: 1.2.0 gives KG_sparql_full 4.1.0's.
    version = "1.2.0"
    subject_dir = Path(__file__).resolve().parent
    adapter_class = KGSparqlSimpleMultiAgentANIAdapter
    config_class = KGSparqlSimpleMultiAgentConfig
    base_subject_dir = Path(_simple.__file__).resolve().parent
