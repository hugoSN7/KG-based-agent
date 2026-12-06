"""KG_sparql: the lab's knowledge graph loaded in GraphDB and read in SPARQL, with sparql-llm's retrieval and validation."""

from .agent import KGSparqlAgent, KGSparqlConfig

__all__ = ["KGSparqlAgent", "KGSparqlConfig"]
