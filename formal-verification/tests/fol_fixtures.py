"""Shared helpers for the first-order (KG -> OWL -> FOL -> Z3) tests.

Fixtures are written in the ontology's vocabulary and import it, as the KG
files do; the ontology comes from ontology-catalog.yml (NetworkManagementOntology
in ontology/). Tests skip when its files are missing.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

import pytest

from kgfv.logic.ontology import Catalog
from kgfv.model import ValidationResult

ROOT = Path(__file__).resolve().parents[2]
CURRENT_KG = ROOT / "submodule" / "containerlab2kg" / "data" / "knowledge_graph"
NS = "http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#"
ONTOLOGY = "http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management"
HEADER = f"""@prefix : <{NS}> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
:fixture a owl:Ontology ; owl:imports <{ONTOLOGY}> .
"""


@lru_cache(maxsize=1)
def ontology_available() -> bool:
    catalog = Catalog.load()
    return all(path.exists() for path in catalog.ontologies.values())


requires_ontology = pytest.mark.skipif(
    not ontology_available(),
    reason="the ontology files of ontology-catalog.yml are missing (formal-verification/ontology/)",
)
requires_kg = pytest.mark.skipif(not CURRENT_KG.exists(), reason="shared KG directory is not present")


def write_kg(tmp_path: Path, body: str, header: str = HEADER) -> Path:
    kg_dir = tmp_path / "kg"
    kg_dir.mkdir(parents=True, exist_ok=True)
    (kg_dir / "fixture.ttl").write_text(header + body, encoding="utf-8")
    return kg_dir


def fol(tmp_path: Path, body: str, only: set[str] | None = None, mode: str = "ground", explain: bool = False):
    """Run the first-order verification on a fixture; (result, run)."""
    from kgfv.logic.run import verify_kg

    result = ValidationResult()
    run = verify_kg(write_kg(tmp_path, body), result, mode=mode, only=only, explain=explain)
    return result, run


def statuses(run) -> dict[str, str]:
    return {rule_id: record.status for rule_id, record in run.records.items()}


def messages(run, rule_id: str) -> list[str]:
    return [f["message"] for f in run.records[rule_id].findings]


def clause_status(run, rule_id: str) -> dict[str, str]:
    return {o.clause.name: o.status for o in run.records[rule_id].outcomes}


def mutate(body: str, *edits: tuple[str, str]) -> str:
    for old, new in edits:
        assert old in body, old
        body = body.replace(old, new)
    return body


def without(body: str, subject: str) -> str:
    """The fixture without the statement about ``subject`` (all its triples)."""
    lines = body.splitlines()
    start = next(i for i, line in enumerate(lines) if line.startswith(f"{subject} "))
    end = start
    while not re.search(r"\s\.\s*$", lines[end]):
        end += 1
    return "\n".join(lines[:start] + lines[end + 1:]) + "\n"
