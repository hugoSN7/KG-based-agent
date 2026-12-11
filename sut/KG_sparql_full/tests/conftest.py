"""What KG_sparql_full's tests stand in for: GraphDB (an rdflib graph behind httpx's MockTransport, so the subject's own
`GraphDB` client is the one tested), fastembed (a bag-of-words embedding), and the pipeline's build (the healthy
campus_small Turtle, or a variant of it). KG_sparql_simple's tests import `Store`, `WordsEmbedding` and `write_build`
from here."""
from __future__ import annotations

import re
import shutil
import urllib.parse
import zlib
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pytest
import rdflib

from sut.KG_sparql_full import index as index_module
from sut.KG_sparql_full import sparql
from sut.KG_sparql_full.graphdb import GraphDB


class WordsEmbedding:
    """Each word hashed to one of `dims` dimensions: no model to download, the same vectors every run."""
    name = "kg-sparql-words"
    dims = 64

    def generate_embeddings(self, texts: Any) -> list[np.ndarray]:
        vectors = []
        for text in texts:
            vector = np.full(self.dims, 1e-3, dtype=np.float32)
            for word in re.findall(r"\w+", str(text).lower()):
                vector[zlib.crc32(word.encode()) % self.dims] += 1.0
            vectors.append(vector / np.linalg.norm(vector))
        return vectors


@pytest.fixture(scope="session")
def words_index(tmp_path_factory) -> index_module.Index:
    """The retrieval's index of the real documents, embedded by `WordsEmbedding`, built once."""
    built = index_module.Index(tmp_path_factory.mktemp("index"), "kg-sparql-words", embedder=WordsEmbedding())
    built.warm()
    return built


class Store:
    """GraphDB's REST protocol on an rdflib graph: the repositories it holds, every request, and failures to give."""

    def __init__(self, *repositories: str, fail: dict[str, int] | None = None,
                 fail_loads: set[int] | frozenset[int] = frozenset()) -> None:
        self.graphs = {name: rdflib.Graph() for name in repositories}
        #: The status to answer instead, by `METHOD path-suffix` (`POST statements`, `DELETE statements`).
        self.fail = dict(fail or {})
        #: The loads (counted from 1 by the repository's emptying that starts each) whose Turtle is refused.
        self.fail_loads = set(fail_loads)
        self.loads = 0
        self.requests: list[httpx.Request] = []

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def client(self, repository: str = "network-kg-sparql") -> GraphDB:
        return GraphDB("http://graphdb.test:7200", repository, transport=self.transport())

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        parts = request.url.path.strip("/").split("/")
        if len(parts) < 2 or parts[0] != "repositories":
            return httpx.Response(404)
        graph = self.graphs.get(urllib.parse.unquote(parts[1]))
        if graph is None:
            return httpx.Response(404, text="Unknown repository")
        suffix = parts[2] if len(parts) > 2 else ""
        failure = self.fail.get(f"{request.method} {suffix}".strip())
        if failure:
            return httpx.Response(failure, text="store failure")
        if suffix == "size":
            return httpx.Response(200, text=str(len(graph)))
        if suffix == "statements" and request.method == "DELETE":
            self.loads += 1
            graph.remove((None, None, None))
            return httpx.Response(204)
        if suffix == "statements" and request.method == "POST" and self.loads in self.fail_loads:
            return httpx.Response(500, text="store failure")
        if suffix == "statements" and request.method == "POST":
            graph.parse(data=request.content.decode(), format="turtle")
            return httpx.Response(204)
        if suffix == "" and request.method == "POST":
            form = dict(urllib.parse.parse_qsl(request.content.decode()))
            try:
                result = graph.query(form["query"])
            except Exception as exc:  # noqa: BLE001 - as GraphDB answers a query it cannot run
                return httpx.Response(400, text=f"MALFORMED QUERY: {exc}")
            if request.headers.get("Accept") == "text/turtle":
                return httpx.Response(200, text=result.serialize(format="turtle").decode())
            return httpx.Response(200, content=result.serialize(format="json"),
                                  headers={"Content-Type": "application/sparql-results+json"})
        return httpx.Response(405)

    def queries(self) -> list[dict[str, str]]:
        """The queries sent, to any repository: a POST to the repository itself."""
        return [dict(urllib.parse.parse_qsl(request.content.decode())) for request in self.requests
                if request.method == "POST" and len(request.url.path.strip("/").split("/")) == 2]


@pytest.fixture
def store() -> Store:
    return Store("network-kg-sparql")


def write_build(directory: Path, change: Any = None, source: Path | None = None) -> None:
    """The healthy campus_small Turtle (`source`, `sparql.HEALTHY` by default) in `directory`, as the `kg` stage
    writes it; `change(graph)` edits it."""
    directory.mkdir(parents=True, exist_ok=True)
    for path in sorted(Path(source or sparql.HEALTHY).glob("*.ttl")):
        if change is None:
            shutil.copy(path, directory / path.name)
            continue
        graph = rdflib.Graph().parse(path, format="turtle")
        change(graph)
        graph.serialize(directory / path.name, format="turtle")


@pytest.fixture
def make_store() -> type[Store]:
    """`Store` itself, for a test that needs other repositories or failures."""
    return Store


@pytest.fixture
def turtle_build():
    """`write_build`, for a test that stands in for the pipeline."""
    return write_build
