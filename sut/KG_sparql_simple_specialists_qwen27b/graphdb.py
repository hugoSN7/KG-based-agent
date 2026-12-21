"""The GraphDB repository KG_sparql_simple_specialists_qwen27b loads each graph it builds into: KG_sparql_full's client
(`sut/KG_sparql_full/graphdb.py`), on a repository of its own, so that it can run beside the other SPARQL subjects (each
load empties the repository first)."""
from __future__ import annotations

from sut.KG_sparql_full.graphdb import DEFAULT_URL, GraphDB

#: The repository `scripts/graphdb_setup.py` creates for this subject.
DEFAULT_REPOSITORY = "network-kg-sparql-simple-specialists-qwen27b"

__all__ = ["DEFAULT_REPOSITORY", "DEFAULT_URL", "GraphDB"]
