"""Building the knowledge graph from the evidence a subject read through the ANI.

`collect.py` reads every graphable device through the ANI. `build.py` turns that evidence
into a graph through the pipeline in `main.py`/`src/` (`parse`, then `kg`, which writes one
Turtle file per layer). `snapshot.py` writes the manifest beside a finished graph.
"""
from .build import (
    EVIDENCE_SNAPSHOT_NAME,
    GRAPHABLE_KINDS,
    is_graphable,
    KGBuildError,
    run_pipeline,
    snapshot_evidence,
    staging_lock,
    write_evidence,
)
from .collect import collect_evidence, graphable_nodes, prime_learned_tables
from .snapshot import read_manifest, write_manifest

__all__ = [
    "EVIDENCE_SNAPSHOT_NAME",
    "GRAPHABLE_KINDS",
    "is_graphable",
    "KGBuildError",
    "collect_evidence",
    "graphable_nodes",
    "prime_learned_tables",
    "read_manifest",
    "run_pipeline",
    "snapshot_evidence",
    "staging_lock",
    "write_evidence",
    "write_manifest",
]
