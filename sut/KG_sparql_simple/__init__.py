"""KG_sparql_simple: the lab's knowledge graph in the simple ontology, loaded in GraphDB, read and changed in SPARQL, with sparql-llm's retrieval and validation."""

from .agent import KGSparqlSimpleAgent, KGSparqlSimpleConfig

__all__ = ["KGSparqlSimpleAgent", "KGSparqlSimpleConfig"]
