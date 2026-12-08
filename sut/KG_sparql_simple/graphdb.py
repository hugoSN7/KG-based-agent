"""The GraphDB repository KG_sparql_simple loads each graph it builds into: KG_sparql_full's client
(`sut/KG_sparql_full/graphdb.py`), on a repository of its own, so that both subjects can run at once."""
from __future__ import annotations

from sut.KG_sparql_full.graphdb import DEFAULT_URL, GraphDB

#: The repository `scripts/graphdb_setup.py` creates for this subject.
DEFAULT_REPOSITORY = "network-kg-sparql-simple"

__all__ = ["DEFAULT_REPOSITORY", "DEFAULT_URL", "GraphDB"]
