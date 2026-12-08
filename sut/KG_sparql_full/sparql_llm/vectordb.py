"""The documents' store, searched with hybrid search: dense vectors and BM25 full-text search, fused with Reciprocal
Rank Fusion. Embeddings are computed locally with fastembed (ONNX, no torch).

Adapted from sib-swiss/sparql-llm's `vectordb.py` at 42a6f16 (MIT, LICENSE.txt), the `docs` table only. sparql-llm
keeps its documents in LanceDB. Since 2026-12-07 this copy does without it: LanceDB's x86-64 binary needs AVX2, and
on a machine without it (a QEMU VM's default CPU) importing it kills the process with SIGILL, so KG_sparql_full could not
start. What LanceDB did is done here in numpy, with the settings sparql-llm gave it (lancedb 0.42.1):

- **vectors**: the documents' and the query's embeddings by the same function, exact nearest neighbours by L2
  distance, as LanceDB searches a table with no vector index;
- **full text**: BM25 over `question`, analysed as `create_fts_index`'s defaults say -- words split on what is not a
  letter or a digit, those of 40 bytes or more dropped, lower case, English Snowball stemming (`py_rust_stemmers`,
  the crate LanceDB's tokenizer uses), English stop words removed, ASCII folding;
- **hybrid**: each search finds `limit` documents, the two lists are fused by RRF (each document scores
  1 / (rank + 60), its ranks counted from 1, summed over both lists, in float32), and the `limit` best are kept,
  ties in the order vectors first, then full text -- `RRFReranker` and `LanceHybridQueryBuilder`'s defaults.

Read in lancedb 0.42.1's Python source: the analyser's settings, the L2 metric, the hybrid query and RRF. Read in its
binary: the stop words. Not checkable here, since that part is compiled: the order the analyser's filters run in
(taken as lance's source has them: lower case, stem, stop words, folding) and BM25's form (taken as lance's:
k1 1.2, b 0.75, idf ln(1 + (N - n + 0.5) / (n + 0.5)), statistics over the whole index, each query word once).
Documents that score the same may also come in another order than LanceDB's. So a search here can rank a few
documents differently from LanceDB; it is not a byte-for-byte copy.

Other changes from sparql-llm: it reads the index path, the embedding model and its cache from its global `settings`;
here they are arguments (`embedding_function`, `index_docs`, `search_docs`), so the subject names them and a test can
give its own embedding function. The `entities` table is left out.
"""

import json
import os
import re
import tempfile
import time
import unicodedata
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any, Protocol

import numpy as np
from fastembed import TextEmbedding
from langchain_core.documents import Document
from py_rust_stemmers import SnowballStemmer

from .utils import logger

#: The files the documents are stored in, under the index's directory.
DOCS_FILE = "docs.json"
VECTORS_FILE = "vectors.npy"
#: The columns of a document, as LanceDB's table held them.
COLUMNS = ("doc_type", "question", "answer", "endpoint_url", "iri")

#: BM25's parameters, as LanceDB's full-text index scores.
BM25_K1 = 1.2
BM25_B = 0.75
#: RRF's constant (`RRFReranker`'s K).
RRF_K = 60
#: A token this long or longer, in bytes, is dropped (`max_token_length`).
MAX_TOKEN_BYTES = 40
#: The English stop words LanceDB's full-text index removes: tantivy's English list, as built into lancedb 0.42.1
#: (read from its binary on 2026-12-07): NLTK's English list without its negations.
STOP_WORDS = frozenset("""
a about above after again against all am an and any are as at be because been before being below between both but by
can did do does doing down during each few for from further had has have having he he'd he'll her here hers herself
he's him himself his how i i'd if i'll i'm in into is it it'd it'll it's its itself i've just me more most my myself
now of off on once only or other our ours ourselves out over own re same she she'd she'll she's should should've so
some such than that that'll the their theirs them themselves then there these they they'd they'll they're they've this
those through to too under until up very was we we'd we'll we're were we've what when where which while who whom why
will with you you'd you'll your you're yours yourself yourselves you've
""".split())

_WORD = re.compile(r"[^\W_]+")
_STEMMER = SnowballStemmer("english")


def tokens(text: str) -> list[str]:
    """`text` as the full-text index reads it, in LanceDB's order: split, long words dropped, lower case, stemmed,
    stop words dropped, ASCII folded."""
    words = [word.lower() for word in _WORD.findall(text) if len(word.encode()) < MAX_TOKEN_BYTES]
    kept = [stem for stem in (_STEMMER.stem_word(word) for word in words) if stem not in STOP_WORDS]
    return [unicodedata.normalize("NFKD", word).encode("ascii", "ignore").decode() or word for word in kept]


class EmbeddingFunction(Protocol):
    """What embeds the documents and the queries: a model `name`, and a vector per text."""

    name: str

    def generate_embeddings(self, texts: list[str]) -> list[np.ndarray]: ...


@cache
def fastembed_model(name: str, cache_dir: str | None = None) -> TextEmbedding:
    """Loaded on first use, it takes a few seconds (and downloads the model the first time)"""
    return TextEmbedding(name, cache_dir=cache_dir)


@dataclass(frozen=True)
class FastEmbedEmbeddings:
    name: str = "BAAI/bge-small-en-v1.5"
    cache_dir: str | None = None

    def generate_embeddings(self, texts: list[str]) -> list[np.ndarray]:
        return list(fastembed_model(self.name, self.cache_dir).embed(list(texts)))


def embedding_function(name: str, cache_dir: str | Path | None = None) -> EmbeddingFunction:
    """The fastembed embedding function of model `name`. The model is stored with the index: searches of an index
    use the model it was built with."""
    return FastEmbedEmbeddings(name=name, cache_dir=str(cache_dir) if cache_dir else None)


def _write(path: Path, write: Callable[[Any], None], mode: str) -> None:
    """Write a file of the index in one step: a search never reads one half written."""
    handle, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(handle, mode) as stream:
            write(stream)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


@dataclass(frozen=True)
class _Stored:
    model: str
    rows: list[dict[str, str]]
    vectors: np.ndarray
    terms: list[Counter]
    lengths: np.ndarray
    document_frequency: Counter


@cache
def _load(path: Path, stamp: tuple[int, int]) -> _Stored | None:
    """The index at `path` as written at `stamp` (its files' modification times), or None when there is none."""
    try:
        document = json.loads((path / DOCS_FILE).read_text(encoding="utf-8"))
        vectors = np.load(path / VECTORS_FILE)
    except (OSError, ValueError):
        return None
    rows = document.get("rows") or []
    if len(rows) != len(vectors):
        return None
    terms = [Counter(tokens(row["question"])) for row in rows]
    return _Stored(model=str(document.get("model") or ""), rows=rows, vectors=vectors.astype(np.float32),
                   terms=terms, lengths=np.array([sum(counts.values()) for counts in terms], dtype=np.float32),
                   document_frequency=Counter(term for counts in terms for term in counts))


def _stored(path: str | Path) -> _Stored | None:
    path = Path(path)
    try:
        stamp = ((path / DOCS_FILE).stat().st_mtime_ns, (path / VECTORS_FILE).stat().st_mtime_ns)
    except OSError:
        return None
    return _load(path, stamp)


def count_docs(path: str | Path) -> int:
    """Number of documents in the index, 0 when it does not exist"""
    stored = _stored(path)
    return len(stored.rows) if stored else 0


def index_docs(docs: list[Document], path: str | Path, embedder: EmbeddingFunction) -> None:
    """(Re)create the index at `path` with the given documents, embedded by `embedder`"""
    start = time.time()
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True)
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
    vectors = np.asarray(embedder.generate_embeddings([row["question"] for row in rows]), dtype=np.float32)
    _write(path / VECTORS_FILE, lambda stream: np.save(stream, vectors), "wb")
    _write(path / DOCS_FILE, lambda stream: json.dump({"model": embedder.name, "rows": rows}, stream), "w")
    logger.info(f"Indexed {len(rows)} documents in {path} in {time.time() - start:.1f}s")


def _vector_ranks(stored: _Stored, candidates: list[int], query: np.ndarray, limit: int) -> list[int]:
    distances = ((stored.vectors[candidates] - query) ** 2).sum(axis=1)
    order = np.argsort(distances, kind="stable")[:limit]
    return [candidates[i] for i in order]


def _text_ranks(stored: _Stored, candidates: list[int], query: str, limit: int) -> list[int]:
    """The `limit` best candidates by BM25, its statistics those of the whole index; only those holding a word of the
    query."""
    words = list(dict.fromkeys(tokens(query)))
    if not words or not candidates:
        return []
    total = len(stored.rows)
    average = float(stored.lengths.mean()) or 1.0
    scores = []
    for row in candidates:
        counts, score = stored.terms[row], 0.0
        norm = BM25_K1 * (1 - BM25_B + BM25_B * stored.lengths[row] / average)
        for word in words:
            frequency = counts.get(word, 0)
            if frequency:
                found = stored.document_frequency[word]
                idf = np.log((total - found + 0.5) / (found + 0.5) + 1.0)
                score += idf * (BM25_K1 + 1) * frequency / (frequency + norm)
        if score > 0:
            scores.append((score, row))
    scores.sort(key=lambda item: -item[0])
    return [row for _, row in scores[:limit]]


def _hybrid(stored: _Stored, candidates: list[int], query: str, query_vector: np.ndarray,
            limit: int) -> list[dict[str, Any]]:
    by_vector = _vector_ranks(stored, candidates, query_vector, limit)
    by_text = _text_ranks(stored, candidates, query, limit)
    fused: dict[int, float] = {}
    for ranked in (by_vector, by_text):
        for rank, row in enumerate(ranked, 1):
            fused[row] = fused.get(row, 0.0) + 1 / (rank + RRF_K)
    # Vectors first, then what full text alone found; Python's sort keeps that order among equal scores.
    merged = list(dict.fromkeys([*by_vector, *by_text]))
    scored = [(float(np.float32(fused[row])), row) for row in merged]
    scored.sort(key=lambda item: -item[0])
    return [{**stored.rows[row], "_relevance_score": score} for score, row in scored[:limit]]


def search_docs(
    queries: list[str], path: str | Path, embedder: EmbeddingFunction,
    where: Callable[[dict[str, str]], bool] | None = None, limit: int = 10,
) -> list[dict[str, Any]]:
    """Hybrid search of the documents `where` accepts (all of them without it) for each query, deduplicated by their
    answer (or question when they have none), in the order of the queries. The RRF score of each document is in
    `_relevance_score`"""
    stored = _stored(path)
    if not stored or not stored.rows:
        raise LookupError(f"The index in {path} is empty")
    if stored.model != embedder.name:
        raise LookupError(f"The index in {path} was embedded with {stored.model!r}, not {embedder.name!r}")
    candidates = [row for row, values in enumerate(stored.rows) if where is None or where(values)]
    results: dict[str, dict[str, Any]] = {}
    for query in queries:
        # One query at a time, as LanceDB embeds a query: a batch would pad it to the longest.
        [vector] = embedder.generate_embeddings([query])
        for hit in _hybrid(stored, candidates, query, np.asarray(vector, dtype=np.float32), limit):
            results.setdefault(hit["answer"] or hit["question"], hit)
    return list(results.values())
