"""The parts of sparql-llm (https://github.com/sib-swiss/sparql-llm, MIT) that KG_sparql_full runs.

A copy rather than a dependency: the `sparql-llm` package declares rdflib>=7.6, and morph-kgc, which the
graph pipeline's `kg` stage runs in this same virtualenv, declares rdflib<7.3. See README.md for what was
copied from which commit, and what changed.
"""
