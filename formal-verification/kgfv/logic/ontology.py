"""KG -> OWL: the KG files and the closure of their imports, as one ontology.

The KG files are already OWL: each declares an ``owl:Ontology`` that imports
the network-management ontology. kgfv does not rewrite them. It follows their
``owl:imports`` through ``ontology-catalog.yml`` (IRI -> local file, like a
Protégé catalog), adds the ontology's validation axioms, checks that every term
the KG uses is declared by that closure, and exports the merged ontology as
RDF/XML. The result is the input of the first-order translation.
"""

from __future__ import annotations

import os
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from rdflib import OWL, RDF, RDFS, Graph, Literal, URIRef
from rdflib.namespace import XSD

from ..rdfutil import local_name

CATALOG_ENV = "KGFV_CATALOG"
DEFAULT_CATALOG = Path(__file__).resolve().parents[2] / "ontology-catalog.yml"
BUILTIN_NAMESPACES = (str(RDF), str(RDFS), str(OWL), str(XSD))
DECLARATION_TYPES = (
    OWL.Class,
    RDFS.Class,
    OWL.ObjectProperty,
    OWL.DatatypeProperty,
    OWL.AnnotationProperty,
    RDF.Property,
    RDFS.Datatype,
)


class OntologyError(Exception):
    """The KG cannot be read as an OWL ontology (no ontology could be loaded)."""


@dataclass
class Diagnostic:
    """A translation finding: reported like a rule finding, under its own ID."""

    rule_id: str
    severity: str
    message: str
    evidence: list[dict[str, str]] = field(default_factory=list)


@dataclass
class Catalog:
    path: Path
    ontologies: dict[str, Path]
    validation: list[str]
    default_imports: list[str]

    @classmethod
    def load(cls, path: Path | str | None = None) -> "Catalog":
        path = Path(path or os.environ.get(CATALOG_ENV) or DEFAULT_CATALOG)
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        base = path.parent
        return cls(
            path=path,
            ontologies={str(iri): (base / str(file)).resolve() for iri, file in (data.get("ontologies") or {}).items()},
            validation=[str(iri) for iri in data.get("validation") or []],
            default_imports=[str(iri) for iri in data.get("default_imports") or []],
        )

    def lookup(self, iri: str) -> tuple[str | None, Path | None]:
        """The catalog IRI and file for an imported IRI. A trailing '#' (the
        namespace written instead of the ontology IRI) is tolerated."""
        if iri in self.ontologies:
            return iri, self.ontologies[iri]
        stripped = iri.rstrip("#")
        if stripped != iri and stripped in self.ontologies:
            return stripped, self.ontologies[stripped]
        return None, None


@dataclass
class Ontology:
    """The KG (ABox) and the ontologies of its import closure (TBox)."""

    abox: Graph
    tbox: Graph
    kg_files: list[Path]
    loaded: dict[str, Path]
    imports: list[dict[str, str]]
    diagnostics: list[Diagnostic]
    declared: set[URIRef]
    # KG terms that no loaded ontology declares: their triples are not translated.
    undeclared: set[URIRef]
    kg_ontologies: set[URIRef]

    @property
    def triples(self) -> int:
        return len(self.abox)

    def merged(self) -> Graph:
        graph = Graph()
        for prefix, namespace in self.abox.namespaces():
            graph.bind(prefix, namespace, override=False)
        for triple in self.tbox:
            graph.add(triple)
        for triple in self.abox:
            graph.add(triple)
        # Every imported ontology is merged in: the import directives would only
        # make a reader fetch them again.
        graph.remove((None, OWL.imports, None))
        return graph

    def export(self, out_dir: Path) -> Path:
        """Write the merged ontology as RDF/XML (readable by Protégé, OWL API,
        Owlready2 and HermiT)."""
        out_dir.mkdir(parents=True, exist_ok=True)
        path = out_dir / "kg.owl"
        self.merged().serialize(destination=path, format="xml")
        return path

    def summary(self) -> dict[str, object]:
        return {
            "kg_files": [str(p) for p in self.kg_files],
            "kg_triples": len(self.abox),
            "ontologies": {iri: str(path) for iri, path in self.loaded.items()},
            "ontology_triples": len(self.tbox),
            "imports": self.imports,
            "undeclared_terms": sorted(str(t) for t in self.undeclared),
        }


def load_ontology(kg_dir: Path, catalog: Catalog | None = None, validation: bool = True) -> Ontology:
    """Read the KG files of ``kg_dir`` and the closure of their imports."""
    catalog = catalog or Catalog.load()
    files = sorted(Path(kg_dir).glob("*.ttl"))
    if not files:
        raise FileNotFoundError(f"No .ttl files found in {kg_dir}")
    abox = Graph()
    for path in files:
        abox.parse(path, format="turtle")

    diagnostics: list[Diagnostic] = []
    kg_ontologies = {s for s in abox.subjects(RDF.type, OWL.Ontology) if isinstance(s, URIRef)}
    requested = sorted({(local_name(s), str(o)) for s, o in abox.subject_objects(OWL.imports)})
    if not requested:
        requested = [("<KG>", iri) for iri in catalog.default_imports]
        diagnostics.append(
            Diagnostic(
                "KG_IMPORT_MISSING",
                "warn",
                "The KG declares no owl:imports; the catalog's default ontology is assumed: "
                + ", ".join(catalog.default_imports),
            )
        )
    queue = list(requested)
    if validation:
        queue += [("<validation axioms>", iri) for iri in catalog.validation]

    tbox = Graph()
    loaded: dict[str, Path] = {}
    files_loaded: set[Path] = set()
    log: list[dict[str, str]] = []
    reported: set[str] = set()
    while queue:
        source, iri = queue.pop(0)
        target, path = catalog.lookup(iri)
        if target is None or path is None or not path.exists():
            if iri not in reported:
                reported.add(iri)
                where = f"catalog entry {path} does not exist" if path is not None else f"no entry in {catalog.path}"
                diagnostics.append(
                    Diagnostic(
                        "KG_IMPORT_UNRESOLVED",
                        "fail",
                        f"Ontology {iri} imported by {source} cannot be loaded ({where}).",
                        [{"subject": source, "predicate": "owl:imports", "object": iri}],
                    )
                )
            log.append({"from": source, "iri": iri, "resolved": "", "file": ""})
            continue
        if target != iri and iri not in reported:
            reported.add(iri)
            diagnostics.append(
                Diagnostic(
                    "KG_IMPORT_IRI_MISMATCH",
                    "warn",
                    f"{source} imports <{iri}>, the ontology's namespace, instead of its IRI <{target}>; "
                    "the import is resolved to that ontology.",
                    [{"subject": source, "predicate": "owl:imports", "object": iri}],
                )
            )
        log.append({"from": source, "iri": iri, "resolved": target, "file": str(path)})
        if path in files_loaded:
            loaded.setdefault(target, path)
            continue
        graph = Graph()
        graph.parse(path, format="turtle")
        tbox += graph
        files_loaded.add(path)
        loaded[target] = path
        queue += [(local_name(target), str(o)) for o in graph.objects(None, OWL.imports)]
    if not loaded:
        raise OntologyError(
            "No ontology could be loaded for the KG: the files of ontology-catalog.yml (formal-verification/ontology/) "
            f"are missing.\nRestore them, or point {CATALOG_ENV} / --catalog to a catalog listing the ontology files."
        )

    declared = {s for kind in DECLARATION_TYPES for s in tbox.subjects(RDF.type, kind) if isinstance(s, URIRef)}
    undeclared, diags = _check_vocabulary(abox, tbox, declared, kg_ontologies)
    diagnostics += diags
    return Ontology(abox, tbox, files, loaded, log, diagnostics, declared, undeclared, kg_ontologies)


def _builtin(term: URIRef) -> bool:
    return str(term).startswith(BUILTIN_NAMESPACES)


def _check_vocabulary(
    abox: Graph, tbox: Graph, declared: set[URIRef], kg_ontologies: set[URIRef]
) -> tuple[set[URIRef], list[Diagnostic]]:
    """Every predicate and class the KG uses must be declared by an imported
    ontology; deprecated terms are reported."""
    uses: dict[URIRef, list[tuple]] = defaultdict(list)
    for s, p, o in abox:
        if s in kg_ontologies:
            continue
        if not _builtin(p):
            uses[p].append((s, p, o))
        if p == RDF.type and isinstance(o, URIRef) and not _builtin(o):
            uses[o].append((s, p, o))
    deprecated = {s for s in tbox.subjects(OWL.deprecated, None) if Literal(True) in tbox.objects(s, OWL.deprecated)}
    diagnostics: list[Diagnostic] = []
    undeclared: set[URIRef] = set()
    for term, triples in sorted(uses.items(), key=lambda item: str(item[0])):
        evidence = [
            {"subject": local_name(s), "predicate": local_name(p), "object": str(o) if isinstance(o, Literal) else local_name(o)}
            for s, p, o in triples[:3]
        ]
        if term not in declared:
            undeclared.add(term)
            diagnostics.append(
                Diagnostic(
                    "KG_UNDECLARED_TERM",
                    "fail",
                    f"{local_name(term)} is used {len(triples)} time(s) by the KG but no imported ontology declares it; "
                    "those triples are not translated.",
                    evidence,
                )
            )
        elif term in deprecated:
            diagnostics.append(
                Diagnostic(
                    "KG_DEPRECATED_TERM",
                    "warn",
                    f"{local_name(term)} is deprecated in the ontology (owl:deprecated) but the KG uses it {len(triples)} time(s).",
                    evidence,
                )
            )
    return undeclared, diagnostics
