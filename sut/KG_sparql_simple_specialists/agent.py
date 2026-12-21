"""KG_sparql_simple_specialists: KG_sparql_simple_multiagent with its one reader replaced by five specialists, each
reading one domain of simpleV2, as KG_sparql_full_specialists replaces KG_sparql_full_multiagent's.

The orchestrator, the five specialists, the writer, their tools, the retrieval kept to a specialist's domain and the
record are KG_sparql_full_specialists' (`SpecialistsAdapterMixin`, `SpecialistsMixin`), put before
KG_sparql_simple_multiagent's adapter and agent: the graph is the simple one, built, loaded, checked at each write and
applied as KG_sparql_simple does it. What differs is simpleV2's split (`domains.simple_partition`): the eight types are
no split by layer, so a specialist's `# Ontology` section is KG_sparql_simple's card of the types cut by type and, for
a Device and an Interface, by key (`domains.simple_section`); and the words of the prompts, which read the simple graph
(`prompts/agents/specialist.txt` is the full subject's, its `# Reading the graph` KG_sparql_simple_multiagent's
reader's).
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import ClassVar

from sut.common.langchain.delegation import prompt_sections, with_delegate_settings
from sut.KG_sparql_full_multiagent import agent as _multi
from sut.KG_sparql_full_specialists import agent as _specialists
from sut.KG_sparql_full_specialists import domains as _domains
from sut.KG_sparql_simple import agent as _simple
from sut.KG_sparql_simple_multiagent import agent as _simple_multi

from .graphdb import DEFAULT_REPOSITORY

SUBJECT_DIR = Path(__file__).resolve().parent
#: Where the retrieval's index is kept: this subject's own, built from KG_sparql_simple's documents.
INDEX_DIRECTORY = SUBJECT_DIR / "data" / "index"


@lru_cache(maxsize=None)
def simple_ontology_section() -> str:
    """KG_sparql_simple's `# Ontology` section, without its heading: the card of the eight types the split cuts."""
    prompt = _simple_multi.KGSparqlSimpleMultiAgent.base_prompt()
    return prompt_sections(prompt.read_text(encoding="utf-8"))["Ontology"]


@dataclass(frozen=True)
class KGSparqlSimpleSpecialistsConfig(_simple.KGSparqlSimpleConfig):
    ENV_PREFIX: ClassVar[str] = "KG_SPARQL_SIMPLE_SPECIALISTS"
    graphdb_repository: str = DEFAULT_REPOSITORY
    index_directory: str = str(INDEX_DIRECTORY)
    #: How many model calls one request of a specialist or the writer may make.
    delegate_max_turns: int = _multi.DELEGATE_MAX_TURNS

    @classmethod
    def from_env(cls) -> "KGSparqlSimpleSpecialistsConfig":
        return with_delegate_settings(super().from_env(), cls)


class KGSparqlSimpleSpecialistsANIAdapter(_specialists.SpecialistsAdapterMixin,
                                          _simple_multi.KGSparqlSimpleMultiAgentANIAdapter):
    """KG_sparql_simple_multiagent's adapter, its graph read by five specialists of the orchestrator's."""

    descriptions: ClassVar[dict[str, str]] = _specialists.specialists_descriptions(
        _simple_multi.KGSparqlSimpleMultiAgentANIAdapter.descriptions,
        {domain: _specialists.load_scope(SUBJECT_DIR, domain) for domain in _domains.DOMAINS})
    artifact_name: ClassVar[str] = "kg_sparql_simple_specialists"
    partition: ClassVar[_domains.Partition] = _domains.simple_partition(simple_ontology_section)


class KGSparqlSimpleSpecialists(_specialists.SpecialistsMixin, _simple_multi.KGSparqlSimpleMultiAgent):
    identity = "KG_sparql_simple_specialists"
    #: 1.0.0 (2026-12-21, Hugo): KG_sparql_simple_multiagent 1.2.0 with its one reader replaced by five specialists,
    #: each reading one domain of simpleV2 (interfaces, routing, filtering, services, qos), as KG_sparql_full_specialists
    #: 1.0.0 replaces KG_sparql_full_multiagent's.
    version = "1.0.0"
    subject_dir = SUBJECT_DIR
    adapter_class = KGSparqlSimpleSpecialistsANIAdapter
    config_class = KGSparqlSimpleSpecialistsConfig
