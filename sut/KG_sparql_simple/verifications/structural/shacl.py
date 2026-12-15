"""The structural check of the simple graph: the shapes NetworkManagementOntology has for simpleV2, in SHACL.

The graph the model writes is simpleV2's, so its shapes are simpleV2's too, not baseV2's: they speak of `:Interface`,
`:addresses` and `:rules`, and check what only the simple form can get wrong (an id that is not its object's, a
reference to another device's interface, two rules of a ruleset at one `:order`, an admin status said once and per
layer). Three files of `shapes/`:

- `shapes_simpleV2.ttl`, the hand-written shapes, and `shapes_generated_simpleV2.ttl`, the domain and range of every
  object property, copied from NetworkManagementOntology (`shapes/SOURCES.json`);
- `axioms_generated_simpleV2.ttl`, the disjointness axioms of `ontology/axiome_reasoner_simple.ttl` as shapes, written
  by KG_sparql_full's generator:

    python -m sut.KG_sparql_simple.verifications.structural.shacl --check | --write

pyshacl is called as KG_sparql_full calls it (`sut/KG_sparql_full/verifications/structural/shacl.py`).
"""
from __future__ import annotations

import sys
from pathlib import Path

from rdflib import Graph, Literal

from sut.KG_sparql_full.verifications.structural import axioms_to_shapes
from sut.KG_sparql_full.verifications.structural import shacl as _shacl

SUBJECT_DIR = Path(__file__).resolve().parents[2]
SHAPES_DIRECTORY = Path(__file__).resolve().parent / "shapes"
ONTOLOGY = SUBJECT_DIR / "ontology" / "ontologySimple.ttl"
AXIOMS = SUBJECT_DIR / "ontology" / "axiome_reasoner_simple.ttl"
AXIOMS_SHAPES = SHAPES_DIRECTORY / "axioms_generated_simpleV2.ttl"
#: The shape files, each with the origin its violations are filed under.
SHAPE_FILES = {"shapes_simpleV2.ttl": "shapes", "shapes_generated_simpleV2.ttl": "generated",
               "axioms_generated_simpleV2.ttl": "axioms"}
HEADER = """\
# ==========================================================================
# AUTO-GENERATED FILE by verifications/structural/shacl.py: DO NOT EDIT BY HAND.
# The owl:AllDisjointClasses axioms of ontology/axiome_reasoner_simple.ttl (NetworkManagementOntology simpleV2),
# one node shape per type they name. Regenerate after any change to the axioms (--write).
# ==========================================================================
"""


def bundle() -> _shacl.ShapesBundle:
    """simpleV2's shapes, read once per process."""
    return _shacl.bundle(SHAPES_DIRECTORY, ONTOLOGY, SHAPE_FILES)


def validate(graph: Graph) -> _shacl.Report:
    """Every violation of a graph in the simple ontology."""
    return _shacl.validate(graph, bundle())


def axioms_shapes() -> Graph:
    """The disjointness axioms as shapes, their messages naming this subject's file."""
    shapes = axioms_to_shapes.generated(AXIOMS, ONTOLOGY)
    for node, message in list(shapes.subject_objects(axioms_to_shapes.SH.message)):
        shapes.remove((node, axioms_to_shapes.SH.message, message))
        shapes.add((node, axioms_to_shapes.SH.message,
                    Literal(str(message).replace("axiome_reasoner.ttl", AXIOMS.name))))
    return shapes


def in_sync() -> bool:
    return AXIOMS_SHAPES.exists() and axioms_to_shapes.signature(Graph().parse(AXIOMS_SHAPES)) == \
        axioms_to_shapes.signature(axioms_shapes())


def main(arguments: list[str]) -> int:
    if arguments == ["--write"]:
        AXIOMS_SHAPES.write_text(HEADER + axioms_shapes().serialize(format="turtle"), encoding="utf-8")
        print(f"wrote {AXIOMS_SHAPES}")
        return 0
    if arguments == ["--check"]:
        print(f"{AXIOMS_SHAPES} is {'in sync' if in_sync() else 'stale: run with --write'}")
        return 0 if in_sync() else 1
    print("usage: python -m sut.KG_sparql_simple.verifications.structural.shacl --check | --write", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
