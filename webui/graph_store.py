"""Whether a subject's GraphDB repository exists, asked before anything runs.

KG_sparql_full, KG_sparql_simple, their multi-agent and specialists versions and KG_perfect_tools load every graph they build into a
GraphDB repository, each its own, then answer the model's queries from it. On a host where that repository was never
created, every load fails and every query with it, so the episode measures the host rather than
the subject. The check is
one read per subject: GraphDB's size of that repository, which answers 404 for a repository it
does not hold. It comes from ibn-agentic-ai-eval (webui/graph_store.py), written after its
campaign-20261122T102143Z (2026-11-22) ran eleven hours with two graph subjects whose
repository did not exist: all 89 builds of its 30 graph cells failed to load, and nothing said
so before.

The repository is the one the subject is started with: the request's, or the catalog's default,
which is the subject's own (`webui/tests/test_graph_store.py` holds the two equal). A subject
with no repository (full_baseline, KG_full_context, KG_simple_context, which keep their graph
in their own process) is not asked about. The subject asks again itself when it starts
(`sut/KG_sparql_full/graphdb.py`, `repository_problem`).
"""
from __future__ import annotations

import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

from webui.catalog.architectures import Architecture

#: How long GraphDB has to answer. A local store answers in milliseconds.
TIMEOUT_SECONDS = 5.0
#: How GraphDB is asked: `urlopen`, which a test replaces (`webui/tests`), so that no test
#: depends on the repositories the host it runs on happens to hold.
OPENER: Callable[..., Any] = urllib.request.urlopen
#: What to run when the repository is missing.
SETUP = "docker compose -f deploy/graphdb/compose.yml up -d, then .venv/bin/python scripts/graphdb_setup.py"


def subject_repository(request: Any, architecture: Architecture) -> tuple[str, str] | None:
    """The GraphDB base URL and repository this subject will load its graphs into, or None."""
    repository = getattr(request, "graphdb_repository", None) or architecture.default_graphdb_repository
    url = getattr(request, "graphdb_url", None) or architecture.default_graphdb_url
    if not repository or not url:
        return None
    return url.rstrip("/"), repository


def repository_problem(request: Any, architecture: Architecture, *,
                       opener: Callable[..., Any] | None = None,
                       timeout: float = TIMEOUT_SECONDS) -> str | None:
    """Why this subject could not load a graph, or None when its repository answers."""
    opener = opener or OPENER
    target = subject_repository(request, architecture)
    if target is None:
        return None
    url, repository = target
    size = f"{url}/repositories/{urllib.parse.quote(repository, safe='')}/size"
    try:
        with opener(size, timeout=timeout):
            return None
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return (f"{architecture.label}: GraphDB at {url} has no repository {repository!r}, which "
                    f"this subject loads every graph it builds into; create it ({SETUP})")
        return f"{architecture.label}: GraphDB at {url} answered {exc.code} for repository {repository!r}"
    except (urllib.error.URLError, OSError) as exc:
        reason = getattr(exc, "reason", exc)
        return (f"{architecture.label}: GraphDB at {url} does not answer ({reason}); this subject needs "
                f"it ({SETUP})")


def check_repositories(pairs: list[tuple[Any, Architecture]], **kwargs: Any) -> None:
    """Raise, naming every subject whose repository GraphDB does not hold."""
    problems = [problem for request, architecture in pairs
                if (problem := repository_problem(request, architecture, **kwargs))]
    if problems:
        raise RuntimeError("; ".join(problems))
