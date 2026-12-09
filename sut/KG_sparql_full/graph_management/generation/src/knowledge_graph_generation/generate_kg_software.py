#!/usr/bin/env python3
"""
Generates instances_software.ttl via Morph-KGC from the software RML mapping.

Prerequisite: run generate_rml_software.py first.

Pipeline:
  1. Read the RML mapping (rml/mappings_software.ttl).
  2. Materialization of the graph with Morph-KGC.
  3. Add the OWL header and Turtle serialization.
"""

import tempfile
from pathlib import Path

import morph_kgc
from rdflib import OWL, RDF, Graph, Namespace, URIRef

from fact_kind import tag_fact_kind
from kg_paths import KG_DIR

# ── Paths ───────────────────────────────────────────────────────────────────

RML_FILE     = Path(__file__).parent / "rml/mappings_software.ttl"
OUTPUT       = KG_DIR / "instances_software.ttl"

BASE_IRI = "http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#"
ONTOLOGY_IRI = "http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management-v2"


# ── Config Morph-KGC ──────────────────────────────────────────────────────────

def generate_config(rml_path: Path) -> str:
    return (
        "[CONFIGURATION]\n"
        "na_values = N/A, n/a\n"
        "\n"
        "[DataSource_Software]\n"
        f"mappings = {rml_path}\n"
    )


# ── Main ──────────────────────────────────────────────────────────────────────

def main() -> None:
    if not RML_FILE.exists():
        raise FileNotFoundError(
            f"RML mapping not found: {RML_FILE}\n"
            "Run generate_rml_software.py first."
        )

    cfg_file = Path(tempfile.mktemp(suffix=".ini", prefix="morphkgc_"))

    print("[1/3] Materialization with Morph-KGC …")
    cfg_file.write_text(generate_config(RML_FILE), encoding="utf-8")
    g: Graph = morph_kgc.materialize(str(cfg_file))
    cfg_file.unlink(missing_ok=True)

    print("[2/3] Adding the OWL header …")
    BASE = Namespace(BASE_IRI)
    g.bind("",    BASE)
    g.bind("owl", OWL)

    onto = BASE["instances_software"]
    g.add((onto, RDF.type,    OWL.Ontology))
    # The baseV2 ontology (2.0.0), whose document IRI is not its terms' namespace.
    g.add((onto, OWL.imports, URIRef(ONTOLOGY_IRI)))

    # Provenance: tells configuration apart from learned state, without which a
    # diff between two graphs of the same network cannot tell which gap is normal.
    n_cfg, n_obs, n_dep = tag_fact_kind(g, BASE_IRI)
    print(f"    :factKind — {n_cfg} configuration, {n_obs} observed, "
          f"{n_dep} deployment-default")

    print("[3/3] Turtle serialization …")
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    g.serialize(destination=str(OUTPUT), format="turtle")

    n_triples = len(g)
    print(f"    {n_triples} triples → {OUTPUT}")


if __name__ == "__main__":
    main()
