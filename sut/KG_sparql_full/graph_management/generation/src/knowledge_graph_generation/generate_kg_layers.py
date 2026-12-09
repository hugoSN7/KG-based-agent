#!/usr/bin/env python3
"""
Generate ALL the instances_L*.ttl files of the Knowledge Graph (one per layer)
— unlike generate_kg_all.py, which produces a single instances_all.ttl.

Pipeline:
  1. (Re)generate every RML mapping from the export CSVs (generate_rml_all).
  2. Morph-KGC materialisation, layer by layer:
       generate_kg_L1        -> data/knowledge_graph/instances_L1.ttl
       generate_kg_L2        -> data/knowledge_graph/instances_L2.ttl
       generate_kg_L3        -> data/knowledge_graph/instances_L3.ttl
       generate_kg_L4        -> data/knowledge_graph/instances_L4.ttl
       generate_kg_QoS       -> data/knowledge_graph/instances_QoS.ttl
       generate_kg_software  -> data/knowledge_graph/instances_software.ttl

Prerequisites: morph-kgc, rdflib (see requirements.txt at the repo root).
"""

import generate_rml_all

import generate_kg_L1
import generate_kg_L2
import generate_kg_L3
import generate_kg_L4
import generate_kg_QoS
import generate_kg_software

# (label, module) — each module writes its own instances_<label>.ttl
KG_LAYERS = [
    ("L1",       generate_kg_L1),
    ("L2",       generate_kg_L2),
    ("L3",       generate_kg_L3),
    ("L4",       generate_kg_L4),
    ("QoS",      generate_kg_QoS),
    ("software", generate_kg_software),
]


def main() -> None:
    print("=" * 60)
    print("  (Re)generating the RML mappings")
    print("=" * 60)
    generate_rml_all.main()

    print("\n" + "=" * 60)
    print("  Layer-by-layer materialisation (instances_L*.ttl)")
    print("=" * 60)
    for name, module in KG_LAYERS:
        print(f"\n{'─' * 60}\n▶  KG {name}\n{'─' * 60}")
        module.main()

    print("\n" + "=" * 60)
    print(f"  Done: {len(KG_LAYERS)} instances_*.ttl file(s) generated.")
    print("=" * 60)


if __name__ == "__main__":
    main()
