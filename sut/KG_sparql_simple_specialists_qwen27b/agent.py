"""KG_sparql_simple_specialists_qwen27b: KG_sparql_simple_specialists with its five specialists always on a
Qwen3.8-27B, as KG_sparql_full_specialists_qwen27b puts KG_sparql_full_specialists' on it.

The orchestrator and the writer run on the model the subject is started with (`--model`). The five specialists run on
a Qwen3.8-27B whatever that model is, built, routed and checked as KG_perfect_tools builds, routes and checks its
reader's. The settings (`ReaderSettings`, read under this subject's prefix by `with_reader_settings`) and the agent's
change (`SpecialistsOnQwenMixin`) are KG_sparql_full_specialists_qwen27b's, put before KG_sparql_simple_specialists'
configuration and agent. The simple graph, its domains (simpleV2's split), the prompts, the tools, the writer and the
record are KG_sparql_simple_specialists'. The prompts under `prompts/` are copies of its prompts, and a test holds them
equal.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

from sut.KG_sparql_full_specialists_qwen27b import agent as _full_qwen
from sut.KG_sparql_simple_specialists import agent as _simple_specialists

from .graphdb import DEFAULT_REPOSITORY

SUBJECT_DIR = Path(__file__).resolve().parent
#: Where the retrieval's index is kept: this subject's own, built from KG_sparql_simple's documents.
INDEX_DIRECTORY = SUBJECT_DIR / "data" / "index"


@dataclass(frozen=True)
class KGSparqlSimpleSpecialistsQwen27bConfig(_full_qwen.ReaderSettings,
                                             _simple_specialists.KGSparqlSimpleSpecialistsConfig):
    ENV_PREFIX: ClassVar[str] = "KG_SPARQL_SIMPLE_SPECIALISTS_QWEN27B"
    graphdb_repository: str = DEFAULT_REPOSITORY
    index_directory: str = str(INDEX_DIRECTORY)

    @classmethod
    def from_env(cls) -> "KGSparqlSimpleSpecialistsQwen27bConfig":
        return _full_qwen.with_reader_settings(super().from_env(), cls)


class KGSparqlSimpleSpecialistsQwen27bANIAdapter(_simple_specialists.KGSparqlSimpleSpecialistsANIAdapter):
    """KG_sparql_simple_specialists' adapter, under this subject's name."""

    artifact_name: ClassVar[str] = "kg_sparql_simple_specialists_qwen27b"


class KGSparqlSimpleSpecialistsQwen27b(_full_qwen.SpecialistsOnQwenMixin,
                                       _simple_specialists.KGSparqlSimpleSpecialists):
    identity = "KG_sparql_simple_specialists_qwen27b"
    #: 1.0.0 (2026-12-21, Hugo): KG_sparql_simple_specialists 1.0.0 with its five specialists on a Qwen3.8-27B whatever
    #: the run's model, the orchestrator and the writer on the run's, as KG_sparql_full_specialists_qwen27b 1.0.0.
    version = "1.0.0"
    subject_dir = SUBJECT_DIR
    adapter_class = KGSparqlSimpleSpecialistsQwen27bANIAdapter
    config_class = KGSparqlSimpleSpecialistsQwen27bConfig
