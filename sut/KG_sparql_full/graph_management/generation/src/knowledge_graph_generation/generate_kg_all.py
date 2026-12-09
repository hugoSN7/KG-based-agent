#!/usr/bin/env python3
"""
Generate instances_all.ttl by combining every graph in a single Morph-KGC pass.

Prerequisite: none (this script calls every generate_rml_* internally).

Pipeline:
  1. CSV preprocessing and generation of mappings_L1.ttl      (via generate_rml_L1).
  2. CSV preprocessing and generation of mappings_L2.ttl      (via generate_rml_L2).
  3. CSV preprocessing and generation of mappings_L3.ttl      (via generate_rml_L3).
  4. CSV preprocessing and generation of mappings_L4.ttl      (via generate_rml_L4).
  5. CSV preprocessing and generation of mappings_software.ttl (via generate_rml_software).
  6. CSV preprocessing and generation of mappings_QoS.ttl     (via generate_rml_QoS).
  7. Combined materialisation with Morph-KGC.
  8. Add the OWL header and serialise to Turtle.
"""

import tempfile
from pathlib import Path

import morph_kgc
from rdflib import OWL, RDF, Graph, Namespace, URIRef

import generate_rml_L1
import generate_rml_L2
import generate_rml_L3
import generate_rml_L4
import generate_rml_software
import generate_rml_QoS
from kg_paths import KG_DIR

# ── Paths ─────────────────────────────────────────────────────────────────────

RML_L1       = Path(__file__).parent / "rml/mappings_L1.ttl"
RML_L2       = Path(__file__).parent / "rml/mappings_L2.ttl"
RML_L3       = Path(__file__).parent / "rml/mappings_L3.ttl"
RML_L4       = Path(__file__).parent / "rml/mappings_L4.ttl"
RML_SOFTWARE = Path(__file__).parent / "rml/mappings_software.ttl"
RML_QOS      = Path(__file__).parent / "rml/mappings_QoS.ttl"
OUTPUT       = KG_DIR / "instances_all.ttl"

BASE_IRI = "http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#"
ONTOLOGY_IRI = "http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management-v2"


# ── Config Morph-KGC ──────────────────────────────────────────────────────────

def generate_config(
    rml_l1: Path, rml_l2: Path, rml_l3: Path,
    rml_l4: Path, rml_software: Path, rml_qos: Path,
) -> str:
    return (
        "[CONFIGURATION]\n"
        "na_values = N/A, n/a\n"
        "\n"
        "[DataSource_L1]\n"
        f"mappings = {rml_l1}\n"
        "\n"
        "[DataSource_L2]\n"
        f"mappings = {rml_l2}\n"
        "\n"
        "[DataSource_L3]\n"
        f"mappings = {rml_l3}\n"
        "\n"
        "[DataSource_L4]\n"
        f"mappings = {rml_l4}\n"
        "\n"
        "[DataSource_software]\n"
        f"mappings = {rml_software}\n"
        "\n"
        "[DataSource_QoS]\n"
        f"mappings = {rml_qos}\n"
    )


# ── Main ──────────────────────────────────────────────────────────────────────

def main() -> None:
    print("=== Step 1/8: L2 RML generation (produces os_devices.csv) ===")
    generate_rml_L2.main()

    print("\n=== Step 2/8: L1 RML generation ===")
    generate_rml_L1.main()

    print("\n=== Step 3/8: L3 RML generation ===")
    generate_rml_L3.main()

    print("\n=== Step 4/8: L4 RML generation ===")
    generate_rml_L4.main()

    print("\n=== Step 5/8: Software RML generation ===")
    generate_rml_software.main()

    print("\n=== Step 6/8: QoS RML generation ===")
    generate_rml_QoS.main()

    cfg_file = Path(tempfile.mktemp(suffix=".ini", prefix="morphkgc_"))

    print("\n=== Step 7/8: combined materialisation with Morph-KGC ===")
    cfg_file.write_text(
        generate_config(RML_L1, RML_L2, RML_L3, RML_L4, RML_SOFTWARE, RML_QOS),
        encoding="utf-8",
    )
    g: Graph = morph_kgc.materialize(str(cfg_file))
    cfg_file.unlink(missing_ok=True)

    print("\n=== Step 8/8: adding the OWL header and Turtle serialisation ===")
    BASE = Namespace(BASE_IRI)
    g.bind("",    BASE)
    g.bind("owl", OWL)

    onto = BASE["instances_all"]
    g.add((onto, RDF.type,    OWL.Ontology))
    # The baseV2 ontology (2.0.0), whose document IRI is not its terms' namespace.
    g.add((onto, OWL.imports, URIRef(ONTOLOGY_IRI)))

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    g.serialize(destination=str(OUTPUT), format="turtle")

    n_triples = len(g)
    print(f"    {n_triples} triplets → {OUTPUT}")


if __name__ == "__main__":
    main()
