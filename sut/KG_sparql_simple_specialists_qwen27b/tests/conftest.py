"""What KG_sparql_simple_specialists_qwen27b's tests stand in for, as KG_sparql_simple_specialists' (KG_sparql_full's
conftest's `Store`, `WordsEmbedding` and `write_build`): GraphDB, fastembed and the pipeline's build. The index is built
from the simple ontology's documents, and the store holds this subject's repository."""
from __future__ import annotations

import functools

import pytest

from sut.KG_sparql_full import index as index_module
from sut.KG_sparql_full.tests.conftest import Store, WordsEmbedding, write_build
from sut.KG_sparql_simple import rdf
from sut.KG_sparql_simple.vocabulary import SIMPLE
from sut.KG_sparql_simple_specialists_qwen27b.graphdb import DEFAULT_REPOSITORY


@pytest.fixture(scope="session")
def simple_index(tmp_path_factory) -> index_module.Index:
    """The retrieval's index of the simple ontology's documents, embedded by `WordsEmbedding`, built once."""
    built = index_module.Index(tmp_path_factory.mktemp("simple-specialists-qwen27b-index"), "kg-sparql-words",
                               embedder=WordsEmbedding(), vocabulary=SIMPLE)
    built.warm()
    return built


@pytest.fixture
def store() -> Store:
    return Store(DEFAULT_REPOSITORY)


@pytest.fixture
def turtle_build():
    """KG_sparql_full's `write_build` of its healthy campus_small Turtle in baseV2 (`rdf.PIPELINE_HEALTHY`), which the
    subject rewrites in the simple ontology, for the `builds` fixture that stands in for the pipeline."""
    return functools.partial(write_build, source=rdf.PIPELINE_HEALTHY)
