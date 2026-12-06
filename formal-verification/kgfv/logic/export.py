"""Artifacts of a first-order verification run.

* ``owl/kg.owl``           the KG merged with its import closure (RDF/XML)
* ``translation.json``     what was translated, how, and what was not
* ``fol/theory.smt2``      Δ, the network definitions (``define-fun``) and the
                           role bindings, in SMT-LIB 2
* ``fol/queries/*.smt2``   one query per clause: ``(assert (not φ))``;
                           ``cat theory.smt2 query.smt2 | z3 -in`` answers
                           ``unsat`` exactly when the clause holds
* ``fol/formulas.md``      every rule and definition in first-order notation,
                           with its verdict and counterexamples
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import z3

from . import datatypes
from .dsl import RULES
from .printer import show
from .run import FolRun


def write_artifacts(out_dir: Path, run: FolRun) -> None:
    run.ontology.export(out_dir / "owl")
    (out_dir / "translation.json").write_text(json.dumps(translation(run), indent=2, ensure_ascii=False), encoding="utf-8")
    fol_dir = out_dir / "fol"
    queries = fol_dir / "queries"
    queries.mkdir(parents=True, exist_ok=True)
    theory = theory_smt2(run)
    (fol_dir / "theory.smt2").write_text(theory, encoding="utf-8")
    declared = _declared(theory)
    for rule_id, record in run.records.items():
        for outcome in record.outcomes:
            text = query_smt2(run, outcome.clause, declared)
            name = re.sub(r"[^A-Za-z0-9_.-]", "_", f"{rule_id}__{outcome.clause.name}")
            (queries / f"{name}.smt2").write_text(text, encoding="utf-8")
    (fol_dir / "formulas.md").write_text(formulas_md(run), encoding="utf-8")


def translation(run: FolRun) -> dict[str, Any]:
    return {
        "ontology": run.ontology.summary(),
        "signature": run.signature.summary(),
        "theory": run.theory.summary(),
        "literal_interpretations": {prop: {"kind": i.kind, "relation": i.symbol} for prop, i in datatypes.INTERPRETATIONS.items()},
        "label_interpretations": {cls: {"kind": i.kind, "relation": i.symbol} for cls, i in datatypes.LABEL_INTERPRETATIONS.items()},
        "diagnostics": [d.__dict__ for d in run.ontology.diagnostics + run.theory.diagnostics],
        "consistent": run.consistent,
        "horn_axioms_violated": run.horn_violations,
        "integrity_constraints_checked": run.constraint_counts,
        "integrity_violations": [v.__dict__ for v in run.violations],
        "roles": run.roles,
    }


def theory_smt2(run: FolRun) -> str:
    """Δ, then every definition as a define-fun (in dependency order), then the
    role bindings."""
    text = run.theory.to_smt2()
    text = text.replace("(check-sat)\n", "").rstrip() + "\n"
    N = run.network
    # Δ's extensional axioms ∀x̄. P(x̄) ↔ ⋁ x̄ = t are macros: Z3 decides the
    # queries quickly once it expands them (as the prover's solver does).
    lines = ["(set-option :smt.macro_finder true)", text, "; ---- role constants (bound below when Z3 shows the role unique) ----"]
    for symbol in N.role_symbols.values():
        lines.append(f"(declare-fun {symbol.sexpr()} () {symbol.sort().sexpr()})")
    lines.append("; ---- network definitions (kgfv/logic/network.py) ----")
    for definition in N.definitions.values():
        xs, body = definition.body()
        params = " ".join(f"({x.sexpr()} {x.sort().sexpr()})" for x in xs)
        lines.append(f"; {definition.doc}" if definition.doc else f"; {definition.name}")
        lines.append(f"(define-fun {definition.name} ({params}) Bool {body.sexpr()})")
    lines.append("; ---- roles: ιx.C(x), shown unique by Z3 ----")
    for role, value in N.bound_roles.items():
        lines.append(f"(assert {(N.role_symbols[role] == run.theory.const[value]).sexpr()})")
    return "\n".join(lines) + "\n"


def _declared(theory: str) -> set[str]:
    return set(re.findall(r"\((?:declare-fun|define-fun|declare-const) (\|[^|]*\||[^\s()]+)", theory)) | set(
        re.findall(r"\(declare-datatypes \(\((\S+)", theory))


def _toplevel(text: str) -> list[str]:
    forms, depth, start, in_bar, in_str = [], 0, None, False, False
    for i, ch in enumerate(text):
        if in_bar:
            in_bar = ch != "|"
            continue
        if in_str:
            in_str = ch != '"'
            continue
        if ch == "|":
            in_bar = True
        elif ch == '"':
            in_str = True
        elif ch == "(":
            if depth == 0:
                start = i
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0 and start is not None:
                forms.append(text[start:i + 1])
    return forms


def query_smt2(run: FolRun, clause, declared: set[str]) -> str:
    built = run.prover.build(clause, symbolic=True)
    solver = z3.Solver()
    solver.add(z3.Not(built.formula))
    kept = []
    for form in _toplevel(solver.sexpr()):
        match = re.match(r"\((declare-fun|declare-datatypes|define-fun|declare-const) \(?\(?(\|[^|]*\||[^\s()]+)", form)
        if match and match.group(2) in declared:
            continue
        kept.append(form)
    head = f"; {clause.name} -- append to theory.smt2: unsat means the clause holds\n"
    return head + "\n".join(kept) + "\n(check-sat)\n"


def formulas_md(run: FolRun) -> str:
    lines = [
        "# Rules as first-order formulas",
        "",
        "Every rule is a set of closed first-order formulas over the OWL vocabulary of the KG (Σ) and the",
        "network definitions below. Z3 decides each clause against the theory Δ of the KG (closed world).",
        "",
        f"- Individuals: {len(run.theory.names)}; translated symbols: {len(run.theory.decls)}; definitions: {len(run.network.definitions)}",
        f"- Roles: usf = `{run.roles.get('user_services_firewall')}`, dzf = `{run.roles.get('dmz_internet_firewall')}`; forwarding paths unrolled {run.network.path_steps} steps",
        "",
        "## Rules",
        "",
    ]
    for rule_id, record in run.records.items():
        spec = RULES.get(rule_id)
        lines.extend([f"### `{rule_id}` — {record.status.upper()}", ""])
        if spec and spec.doc:
            lines.extend([spec.doc, ""])
        if not record.applicable:
            lines.extend([f"Not applicable: {record.reason}", ""])
            continue
        for outcome in record.outcomes:
            built = run.prover.build(outcome.clause, symbolic=True)
            verdict = {"pass": "holds" + (" (vacuously)" if outcome.vacuous else ""), "violated": f"violated ({len(outcome.witnesses)} counterexample(s))",
                       "error": f"undecided: {outcome.error}"}[outcome.status]
            lines.extend([
                f"- **{outcome.clause.name}** ({outcome.clause.severity}) — {verdict}, {outcome.seconds} s",
                "",
                "  ```",
                f"  {show(built.formula)}",
                "  ```",
                "",
            ])
            for w in outcome.witnesses[:5]:
                values = ", ".join(f"{k} = {datatypes.ip_text(v) if isinstance(v, int) and v > 65535 else v}" for k, v in w.values.items())
                packet = f"; packet {w.packet}" if w.packet else ""
                lines.append(f"  - counterexample: {values}{packet}")
            if outcome.witnesses:
                lines.append("")
    lines.extend(["## Definitions", ""])
    for definition in run.network.definitions.values():
        xs, body = definition.body()
        params = ", ".join(show(x) for x in xs)
        lines.extend([f"- `{definition.name}({params})` — {definition.doc}", "", "  ```", f"  {show(body)}", "  ```", ""])
    return "\n".join(lines)
