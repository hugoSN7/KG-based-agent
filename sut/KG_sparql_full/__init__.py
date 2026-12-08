"""KG_sparql_full: the lab's knowledge graph loaded in GraphDB and read in SPARQL, with sparql-llm's retrieval and validation."""

from .agent import KGSparqlFullAgent, KGSparqlFullConfig

__all__ = ["KGSparqlFullAgent", "KGSparqlFullConfig"]
