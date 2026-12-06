"""Embedded LanceDB vector store, searched with hybrid search: dense vectors and BM25 full-text search, fused with
Reciprocal Rank Fusion. Embeddings are computed locally with fastembed (ONNX, no torch).

Copied from sib-swiss/sparql-llm's `vectordb.py` at 42a6f16 (MIT, LICENSE.txt), the `docs` table only. What changed:
sparql-llm reads the index path, the embedding model and its cache from its global `settings` and creates the table
schema once, at import; here they are arguments (`embedding_function`, `index_docs`, `search_docs`), so the subject
names them and a test can give its own embedding function. The `entities` table is left out.
"""

import time
from functools import cache
from pathlib import Path
from typing import Any

import lancedb
import numpy as np
from fastembed import TextEmbedding
from lancedb.embeddings import EmbeddingFunction, TextEmbeddingFunction, get_registry, register
from lancedb.pydantic import LanceModel
from langchain_core.documents import Document

from .utils import logger

#: The table the documents are stored in.
DOCS_TABLE = "docs"


@cache
def fastembed_model(name: str, cache_dir: str | None = None) -> TextEmbedding:
    """Loaded on first use, it takes a few seconds (and downloads the model the first time)"""
    return TextEmbedding(name, cache_dir=cache_dir)


@register("fastembed")
class FastEmbedEmbeddings(TextEmbeddingFunction):
    name: str = "BAAI/bge-small-en-v1.5"
    cache_dir: str | None = None

    def ndims(self) -> int:
        return TextEmbedding.get_embedding_size(self.name)

    def generate_embeddings(self, texts: list[str] | np.ndarray, *args: Any, **kwargs: Any) -> list[np.ndarray | None]:
        return list(fastembed_model(self.name, self.cache_dir).embed(list(texts)))


def embedding_function(name: str, cache_dir: str | Path | None = None) -> EmbeddingFunction:
    """The fastembed embedding function of model `name`. The model is stored in the table metadata: searches of an
    index use the model it was built with."""
    return get_registry().get("fastembed").create(name=name, cache_dir=str(cache_dir) if cache_dir else None)


def doc_model(embedder: EmbeddingFunction) -> type[LanceModel]:
    """The table schema, `question` embedded by `embedder`. `list[float]` vectors with a `VectorField` are stored as
    fixed size lists of the embedder dimension."""

    class Doc(LanceModel):
        doc_type: str
        # Embedded and full-text indexed: question of a query example, label of a class
        question: str = embedder.SourceField()
        # SPARQL query of an example, ShEx shape of a class
        answer: str
        endpoint_url: str
        iri: str
        vector: list[float] = embedder.VectorField()

    return Doc


def db(path: str | Path) -> lancedb.DBConnection:
    return lancedb.connect(str(path))


def count_docs(path: str | Path) -> int:
    """Number of documents in the index, 0 when it does not exist"""
    conn = db(path)
    return conn.open_table(DOCS_TABLE).count_rows() if DOCS_TABLE in conn.list_tables().tables else 0


def index_docs(docs: list[Document], path: str | Path, embedder: EmbeddingFunction) -> None:
    """(Re)create the index at `path` with the given documents, embedded by LanceDB, and their full-text search
    index"""
    start = time.time()
    logger.info(f"Generating embeddings for {len(docs)} documents with {getattr(embedder, 'name', embedder)}")
    rows = [
        {
            "doc_type": str(doc.metadata.get("doc_type", "")),
            "question": doc.page_content,
            "answer": str(doc.metadata.get("answer") or ""),
            "endpoint_url": str(doc.metadata.get("endpoint_url") or ""),
            "iri": str(doc.metadata.get("iri") or ""),
        }
        for doc in docs
    ]
    table = db(path).create_table(DOCS_TABLE, schema=doc_model(embedder), mode="overwrite")
    table.add(rows)
    table.create_fts_index("question", replace=True)
    logger.info(f"Indexed {len(rows)} documents in {path} in {time.time() - start:.1f}s")


def search_docs(
    queries: list[str], path: str | Path, where: str | None = None, limit: int = 10
) -> list[dict[str, Any]]:
    """Hybrid search of the documents matching the `where` SQL filter (e.g. `doc_type = 'x'`) for each query,
    deduplicated by their answer (or question when they have none), in the order of the queries. The RRF score of each
    document is in `_relevance_score`"""
    if not count_docs(path):
        raise LookupError(f"The index in {path} is empty")
    table = db(path).open_table(DOCS_TABLE)
    results: dict[str, dict[str, Any]] = {}
    for query in queries:
        search = table.search(query, query_type="hybrid")
        if where:
            search = search.where(where, prefilter=True)
        for hit in search.limit(limit).to_list():
            results.setdefault(hit["answer"] or hit["question"], hit)
    return list(results.values())
