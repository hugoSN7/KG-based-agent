"""What KG_sparql_full_specialists_qwen27b's tests stand in for, as KG_sparql_full_specialists' (KG_sparql_full's
conftest's `Store`, `WordsEmbedding` and `write_build`): GraphDB, fastembed and the pipeline's build. The store holds
this subject's repository."""
from __future__ import annotations

import pytest

from sut.KG_sparql_full import index as index_module
from sut.KG_sparql_full.tests.conftest import Store, WordsEmbedding, write_build
from sut.KG_sparql_full_specialists_qwen27b.graphdb import DEFAULT_REPOSITORY


@pytest.fixture(scope="session")
def words_index(tmp_path_factory) -> index_module.Index:
    """The retrieval's index of KG_sparql_full's documents, embedded by `WordsEmbedding`, built once."""
    built = index_module.Index(tmp_path_factory.mktemp("specialists-qwen27b-index"), "kg-sparql-words",
                               embedder=WordsEmbedding())
    built.warm()
    return built


@pytest.fixture
def store() -> Store:
    return Store(DEFAULT_REPOSITORY)


@pytest.fixture
def turtle_build():
    """KG_sparql_full's `write_build`, for the `builds` fixture that stands in for the pipeline."""
    return write_build
