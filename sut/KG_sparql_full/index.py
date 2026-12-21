"""The documents KG_sparql_full retrieves from, as sparql-llm indexes them: the query examples, the update examples and
one ShEx shape per class.

The documents are those of sparql-llm's own indexing (`sparql_llm/loaders`): each example of `EXAMPLES_FILE`, its
question embedded and its query as the answer; each update example of the vocabulary's `update_examples_file`
(KG_sparql_full's, `examples/network_update_examples.ttl`, or KG_sparql_simple's own), the change it makes embedded
and its update as the answer, a type of its own (`UPDATES`); each class of the schema (`sparql.base_schema`), its
label and its comment embedded and its ShEx shape as the answer. A search reads the documents of one type. They are stored in `directory` and searched by sparql-llm's hybrid
search (dense vectors and BM25, fused by RRF, `sparql_llm/vectordb.py`: LanceDB's, done without LanceDB since
2026-12-07), embedded locally by fastembed.

The index depends on the ontology, the examples and the model, not on an episode: it is built once, by the server
before it serves (`warm`), and kept in `directory`. A manifest (`index.json`) names what it was built from; when the
documents or the model change, it is built again.
"""
from __future__ import annotations

import hashlib
import json
import re
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable

from langchain_core.documents import Document

from . import sparql
from .sparql_llm import vectordb
from .sparql_llm.vectordb import EmbeddingFunction
from .sparql_llm.loaders.sparql_examples_loader import SparqlExamplesLoader
from .sparql_llm.loaders.sparql_void_shapes_loader import SparqlVoidShapesLoader

DATA = sparql.SUBJECT_DIR / "data"
DEFAULT_DIRECTORY = DATA / "index"
#: sparql-llm's default embedding model (`settings.embedding_model`).
DEFAULT_MODEL = "BAAI/bge-small-en-v1.5"
#: Where fastembed keeps the model it downloads the first time.
FASTEMBED_CACHE = DATA / "fastembed"
EXAMPLES = "SPARQL endpoints query examples"
CLASSES = "SPARQL endpoints classes schema"
UPDATES = "SPARQL endpoints update examples"
#: The prefix of every example's IRI (`examples/network_examples.ttl`).
EXAMPLE_IRI = sparql.EXAMPLE_IRI
#: A query's form: its first keyword past its prologue (prefixes, base, comments).
_FORM = re.compile(r"\s*(?:(?:PREFIX\s+[^\s<]*\s*<[^>]*>|BASE\s*<[^>]*>|#[^\n]*)\s*)*(SELECT|ASK|CONSTRUCT|DESCRIBE)\b",
                   re.IGNORECASE)


def query_form(query: str) -> str | None:
    """SELECT, ASK, CONSTRUCT or DESCRIBE; None for what is no query (an update, a class's shape)."""
    found = _FORM.match(query)
    return found.group(1).upper() if found else None


def ordered_shape(shex: str) -> str:
    """A ShEx shape with its predicates in order, and each one's classes: the copied loader writes them in the order
    rdflib reads the VoID back, which changes from one process to the next."""
    lines = shex.strip().splitlines()
    if len(lines) < 3 or not lines[-1].strip() == "}":
        return shex
    head, kind, body = lines[0], lines[1].rstrip(" ;"), [line.strip().rstrip(" ;") for line in lines[2:-1]]

    def sorted_objects(line: str) -> str:
        if "[" in line and line.endswith("]"):
            start = line.index("[")
            return f"{line[:start]}[ {' '.join(sorted(line[start + 1:-1].split()))} ]"
        return line

    members = [kind.strip(), *sorted(sorted_objects(line) for line in body if line)]
    return "\n".join([head, *(f"  {member} ;" for member in members[:-1]), f"  {members[-1]}", "}"])


def document_id(doc: dict[str, Any], vocabulary: sparql.Vocabulary = sparql.FULL) -> str:
    """How the record names a document: `example:<name>` for an example, `update:<name>` for an update example, the
    class as `:Class` for a shape."""
    iri = str(doc.get("iri") or "")
    if iri.startswith(vocabulary.example_iri):
        return "example:" + iri[len(vocabulary.example_iri):]
    if iri.startswith(vocabulary.update_iri):
        return "update:" + iri[len(vocabulary.update_iri):]
    return sparql.compact(iri, vocabulary) if iri else str(doc.get("question") or "")[:80]


class Index:
    """The retrieval's documents of `vocabulary` under `directory`, embedded with `model` (or `embedder`, a test's)."""

    def __init__(self, directory: str | Path = DEFAULT_DIRECTORY, model: str = DEFAULT_MODEL, *,
                 embedder: EmbeddingFunction | None = None, cache_dir: str | Path | None = FASTEMBED_CACHE,
                 vocabulary: sparql.Vocabulary = sparql.FULL) -> None:
        self.directory = Path(directory)
        self.model = model
        self.vocabulary = vocabulary
        self.cache_dir = cache_dir
        self._embedder = embedder
        self._lock = threading.Lock()
        #: What the last `warm` did, for the record.
        self.state: dict[str, Any] | None = None

    @property
    def embedder(self) -> EmbeddingFunction:
        if self._embedder is None:
            self._embedder = vectordb.embedding_function(self.model, self.cache_dir)
        return self._embedder

    @property
    def model_name(self) -> str:
        return str(getattr(self._embedder, "name", None) or self.model)

    def documents(self) -> list[Document]:
        """The query examples, the update examples and the shape of each class, as sparql-llm's loaders write them."""
        vocabulary = self.vocabulary
        schema = sparql.base_schema(vocabulary)
        examples = SparqlExamplesLoader(sparql.ENDPOINT, examples_file=str(vocabulary.examples_file)).load()
        updates = SparqlExamplesLoader(sparql.ENDPOINT, examples_file=str(vocabulary.update_examples_file),
                                       doc_type=UPDATES).load() if vocabulary.update_examples_file else []
        with tempfile.TemporaryDirectory(prefix="kg-sparql-schema-") as folder:
            void, labels = Path(folder) / "void.ttl", Path(folder) / "labels.ttl"
            void.write_text(sparql.void_turtle(schema, vocabulary), encoding="utf-8")
            labels.write_text(sparql.labels_turtle(schema, vocabulary), encoding="utf-8")
            shapes = SparqlVoidShapesLoader(sparql.ENDPOINT, void_file=str(void),
                                            prefix_map=dict(vocabulary.prefixes), labels_file=str(labels)).load()
        for doc in shapes:
            doc.metadata["answer"] = ordered_shape(str(doc.metadata.get("answer") or ""))
        return sorted(examples, key=lambda doc: str(doc.metadata.get("iri"))) + sorted(
            updates, key=lambda doc: str(doc.metadata.get("iri"))) + sorted(
            shapes, key=lambda doc: (str(doc.metadata.get("iri")), doc.page_content))

    def fingerprint(self, docs: list[Document]) -> str:
        digest = hashlib.sha256(self.model_name.encode())
        for doc in docs:
            for key in ("doc_type", "answer", "iri"):
                digest.update(str(doc.metadata.get(key) or "").encode())
            digest.update(doc.page_content.encode())
        return digest.hexdigest()

    def warm(self) -> dict[str, Any]:
        """Build the index unless the one in `directory` was built from these documents and this model."""
        with self._lock:
            started = time.monotonic()
            docs = self.documents()
            fingerprint = self.fingerprint(docs)
            manifest = self.directory / "index.json"
            try:
                kept = json.loads(manifest.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                kept = {}
            built = not (kept.get("fingerprint") == fingerprint and vectordb.count_docs(self.directory) == len(docs))
            if built:
                self.directory.mkdir(parents=True, exist_ok=True)
                vectordb.index_docs(docs, self.directory, self.embedder)
                manifest.write_text(json.dumps({"fingerprint": fingerprint, "model": self.model_name,
                                                "documents": len(docs)}, indent=2) + "\n", encoding="utf-8")
            self.state = {"directory": str(self.directory), "model": self.model_name, "documents": len(docs),
                          "examples": sum(doc.metadata.get("doc_type") == EXAMPLES for doc in docs),
                          "classes": sum(doc.metadata.get("doc_type") == CLASSES for doc in docs),
                          "updates": sum(doc.metadata.get("doc_type") == UPDATES for doc in docs),
                          "built": built, "seconds": round(time.monotonic() - started, 3)}
            return self.state

    def search(self, queries: list[str], doc_type: str, limit: int,
               forms: tuple[str, ...] | None = None,
               keep: Callable[[dict[str, str]], bool] | None = None) -> list[dict[str, Any]]:
        """sparql-llm's hybrid search for each query among the documents of `doc_type`, deduplicated, each with its
        RRF score in `_relevance_score`. A type is matched whole: an update example is no query example, nor a
        class's shape. With `forms`, only the queries of these forms (`query_form`) are ranked: the others take no
        place among the `limit`. With `keep`, only the documents it keeps, read as stored (`doc_type`, `question`,
        `answer`, `iri`): one domain's examples and shapes (KG_sparql_full_specialists' `domains`)."""
        if self.state is None:
            self.warm()

        def where(row: dict[str, str]) -> bool:
            return (row["doc_type"] == doc_type and (forms is None or query_form(row["answer"]) in forms)
                    and (keep is None or keep(row)))

        return vectordb.search_docs([query for query in queries if query.strip()], self.directory, self.embedder,
                                    where=where, limit=limit)
