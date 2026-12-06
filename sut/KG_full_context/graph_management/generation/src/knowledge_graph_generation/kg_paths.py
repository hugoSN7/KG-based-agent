#!/usr/bin/env python3
"""
Where the generated knowledge graph is written.

One definition for the whole generation stage: the six per-layer scripts and
generate_kg_all.py each build their own OUTPUT from KG_DIR, so moving the graph
elsewhere is one edit here instead of seven — and no script can drift from the
others, which is how a stale layer ends up beside fresh ones.

Careful: main.py cleans this directory before the `kg` stage through the same KG_DIR.
"""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SUT_ROOT = ROOT.parents[1]

# Output directory of the knowledge graph: one instances_<layer>.ttl per script.
#
# It used to be a staging directory of its own, `generation/data/knowledge_graph/`,
# which the SUT then copied into the episode's snapshot directory — two identical
# sets of Turtle on disk after every build. The stage now writes straight into the
# episode's directory: `build.run_pipeline`'s caller decides which one and it is
# passed down through KG_OUTPUT_DIR, which every stage subprocess inherits.
#
# The fallback is what a hand-run of `main.py` gets, and it is deliberately the
# "current" bucket: a manual replay is never the reference state of an episode.
KG_DIR = Path(os.environ.get("KG_OUTPUT_DIR") or SUT_ROOT / "current_graph")

# There used to be a second copy under /var/lib/neo4j/import, so that a layer could
# be imported by hand from the Neo4j browser (`file://` only reads the server's own
# import directory). Neo4j left with the subtree, and the copy went with it: it wrote
# outside the repository into a system path, and its `mkdir(parents=True)` fails with
# PermissionError on any machine where /var/lib is not writable — which would have
# broken the `kg` stage on a fresh clone, for a database nothing here queries.
