"""The GraphDB repository KG_sparql_full loads each graph it builds into and queries, through RDF4J's REST protocol.

Before each episode's first turn and after each rebuild, `load` empties the repository (`DELETE
/repositories/<id>/statements`), sends each Turtle file of the build (`POST .../statements`, `text/turtle`), and
reads the repository's size back (`GET .../size`) to compare it with the triples of the Turtle. The logic is
`populate_graphdb.py`'s, which loaded the graph subjects' builds until they were removed (2026-11-30).

`query` sends one query (`POST /repositories/<id>`) with `infer=false`, so the model reads the triples of the Turtle
and none GraphDB would derive (the repository's ruleset is `empty` besides, `deploy/graphdb/network-kg-sparql.ttl`),
and with GraphDB's own `timeout`.

`repository_problem` is `ibn-agentic-ai-eval/webui/graph_store.py`'s check: the repository's size, which GraphDB
answers 404 for a repository it does not hold.

Only httpx; a test gives its own transport (`httpx.MockTransport`).
"""
from __future__ import annotations

import time
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

DEFAULT_URL = "http://localhost:7200"
DEFAULT_REPOSITORY = "network-kg-sparql"
#: How long GraphDB has to answer a request that is no query: a size, a load.
REQUEST_SECONDS = 60.0
#: What a query's HTTP request waits beyond GraphDB's own timeout, for the answer to arrive.
QUERY_MARGIN_SECONDS = 5.0
#: How much of an error body is kept: GraphDB answers a malformed query with the parser's message.
ERROR_CHARS = 800

ACCEPT = {
    "SELECT": "application/sparql-results+json",
    "ASK": "application/sparql-results+json",
    "CONSTRUCT": "text/turtle",
    "DESCRIBE": "text/turtle",
}


@dataclass
class Answer:
    """GraphDB's answer to one query: the SPARQL JSON results (SELECT, ASK) or Turtle (CONSTRUCT, DESCRIBE), or why
    there is none."""
    ok: bool
    payload: Any = None
    error: str | None = None
    status: int | None = None
    seconds: float = 0.0


def _error(response: httpx.Response) -> str:
    text = response.text.strip()
    return f"GraphDB answered {response.status_code}: {text[:ERROR_CHARS]}" if text else \
        f"GraphDB answered {response.status_code}"


class GraphDB:
    """One repository of one GraphDB."""

    def __init__(self, url: str = DEFAULT_URL, repository: str = DEFAULT_REPOSITORY, *,
                 transport: httpx.BaseTransport | None = None) -> None:
        self.url = url.rstrip("/")
        self.repository = repository
        self.client = httpx.Client(transport=transport, timeout=REQUEST_SECONDS)

    @property
    def endpoint(self) -> str:
        return f"{self.url}/repositories/{urllib.parse.quote(self.repository, safe='')}"

    def describe(self) -> dict[str, str]:
        return {"url": self.url, "repository": self.repository}

    def repository_problem(self, timeout: float = 5.0) -> str | None:
        """Why no graph could be loaded into the repository, or None when it answers."""
        try:
            response = self.client.get(f"{self.endpoint}/size", timeout=timeout)
        except httpx.HTTPError as exc:
            return f"GraphDB at {self.url} does not answer ({exc}); every graph the subject builds is loaded into it"
        if response.status_code == 404:
            return (f"GraphDB at {self.url} has no repository {self.repository!r}, which every graph the subject "
                    "builds is loaded into; create it with scripts/graphdb_setup.py")
        if response.status_code >= 400:
            return f"GraphDB at {self.url} answered {response.status_code} for repository {self.repository!r}"
        return None

    def size(self) -> int:
        """How many statements the repository holds."""
        response = self.client.get(f"{self.endpoint}/size", headers={"Accept": "text/plain"})
        if response.status_code >= 400:
            raise RuntimeError(_error(response))
        return int(response.text.strip())

    def load(self, directory: str | Path, expected: int | None = None) -> dict[str, Any]:
        """Empty the repository and load every `*.ttl` of `directory` into it: what happened, for the record. `ok`
        when every request succeeded and the repository holds `expected` statements (the build's triples)."""
        started = time.monotonic()
        files = sorted(Path(directory).glob("*.ttl"))
        report: dict[str, Any] = {**self.describe(), "ok": False, "files": [path.name for path in files],
                                  "bytes": sum(path.stat().st_size for path in files),
                                  "triples_expected": expected, "triples": None, "error": None}
        try:
            if not files:
                raise RuntimeError(f"no Turtle file in {directory}")
            response = self.client.delete(f"{self.endpoint}/statements")
            if response.status_code >= 400:
                raise RuntimeError(f"emptying the repository: {_error(response)}")
            for path in files:
                response = self.client.post(f"{self.endpoint}/statements", content=path.read_bytes(),
                                            headers={"Content-Type": "text/turtle"})
                if response.status_code >= 400:
                    raise RuntimeError(f"loading {path.name}: {_error(response)}")
            report["triples"] = self.size()
            if expected is not None and report["triples"] != expected:
                raise RuntimeError(f"the repository holds {report['triples']} statements, the Turtle {expected} triples")
            report["ok"] = True
        except (httpx.HTTPError, RuntimeError, ValueError, OSError) as exc:
            report["error"] = f"{type(exc).__name__}: {exc}"[:ERROR_CHARS] if isinstance(exc, httpx.HTTPError) \
                else str(exc)[:ERROR_CHARS]
        report["seconds"] = round(time.monotonic() - started, 3)
        return report

    def query(self, query: str, form: str | None, timeout_seconds: float) -> Answer:
        """Run one query, read-only and without inference, within `timeout_seconds` (GraphDB's own timeout)."""
        started = time.monotonic()
        accept = ACCEPT.get(form or "SELECT", ACCEPT["SELECT"])
        seconds = max(1, int(timeout_seconds))
        try:
            response = self.client.post(
                self.endpoint, data={"query": query, "infer": "false", "timeout": str(seconds)},
                headers={"Accept": accept}, timeout=seconds + QUERY_MARGIN_SECONDS)
        except httpx.TimeoutException:
            return Answer(False, error=f"no answer within {seconds} s", seconds=round(time.monotonic() - started, 3))
        except httpx.HTTPError as exc:
            return Answer(False, error=f"GraphDB at {self.url} does not answer: {exc}",
                          seconds=round(time.monotonic() - started, 3))
        elapsed = round(time.monotonic() - started, 3)
        if response.status_code >= 400:
            return Answer(False, error=_error(response), status=response.status_code, seconds=elapsed)
        if accept == "text/turtle":
            return Answer(True, payload=response.text, status=response.status_code, seconds=elapsed)
        try:
            return Answer(True, payload=response.json(), status=response.status_code, seconds=elapsed)
        except ValueError:
            return Answer(False, error=f"GraphDB answered with no JSON: {response.text[:ERROR_CHARS]}",
                          status=response.status_code, seconds=elapsed)

    def close(self) -> None:
        self.client.close()
