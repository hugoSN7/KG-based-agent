"""The ontology's non-Horn axioms as integrity constraints, decided by Z3.

Under the closed world they are checked against the model, not used to derive
facts (Tao et al., "Integrity Constraints in OWL", AAAI 2010):

=====================================  ======================================
OWL axiom                              constraint (a violation is a witness)
=====================================  ======================================
FunctionalProperty(P)                  ∀x,y,z. P(x,y) ∧ P(x,z) → y = z
InverseFunctionalProperty(P)           ∀x,y,z. P(x,z) ∧ P(y,z) → x = y
IrreflexiveProperty(P)                 ∀x. ¬P(x,x)
AsymmetricProperty(P)                  ∀x,y. P(x,y) → ¬P(y,x)
DisjointClasses(C₁ … Cₙ)               ∀x. ⋀_{i<j} ¬(Cᵢ(x) ∧ Cⱼ(x))
Domain(P, C₁ ⊔ … ⊔ Cₙ)                 ∀x,y. P(x,y) → ⋁ Cᵢ(x)
HasKey(C, (D))                         ∀x,y. C(x) ∧ C(y) ∧ D(x,v) ∧ D(y,v) → x = y
=====================================  ======================================

Each kind is first decided as one disjunction (the usual answer is UNSAT,
i.e. the KG satisfies every axiom of that kind); only a violated kind is
split into its axioms to report them. The existential of a violation is
guarded by a relation (``Logic.some``): in the ground unfolding it ranges over
that relation's extension, and the witness variables are tied to it by
equalities, so Z3 still reports them.
"""

from __future__ import annotations

from dataclasses import dataclass

import z3

from .dsl import _FALSE, _SYMBOLIC, _TRUE, Logic, _concrete, mk_and, mk_eq, mk_or
from .prove import Prover


@dataclass
class Violation:
    rule_id: str
    axiom: str
    witness: dict[str, str]


def _differ(a: z3.ExprRef, b: z3.ExprRef) -> z3.BoolRef:
    """a ≠ b; two value terms differ iff they are different terms (unique names)."""
    if _concrete(a) is not _SYMBOLIC and _concrete(b) is not _SYMBOLIC:
        return _TRUE if a.get_id() != b.get_id() else _FALSE
    return a != b


def _not(f: z3.BoolRef) -> z3.BoolRef:
    if f.eq(_TRUE):
        return _FALSE
    if f.eq(_FALSE):
        return _TRUE
    return z3.Not(f)


def _axioms(L: Logic) -> dict[str, list[tuple[str, list[z3.ExprRef], z3.BoolRef]]]:
    """kind -> [(axiom, witness variables, violation formula)]."""
    T, sig, some = L.T, L.T.sig, L.some
    out: dict[str, list] = {k: [] for k in (
        "OWL_FUNCTIONAL_VIOLATION", "OWL_INVERSE_FUNCTIONAL_VIOLATION", "OWL_IRREFLEXIVE_VIOLATION",
        "OWL_ASYMMETRIC_VIOLATION", "OWL_DISJOINT_VIOLATION", "OWL_UNION_DOMAIN_VIOLATION", "OWL_HASKEY_VIOLATION")}
    ind = lambda n: z3.FreshConst(T.Ind, n)  # noqa: E731

    def is_(*pairs: tuple[z3.ExprRef, z3.ExprRef]) -> list[z3.BoolRef]:
        return [mk_eq(var, term) for var, term in pairs]

    for iri, prop in sig.properties.items():
        P, name = L.sym(prop.name), prop.name
        value_sort = T._z3_sort(T.arg_sorts[name][1])
        if prop.functional:
            x, y, z = ind("x"), z3.FreshConst(value_sort, "y"), z3.FreshConst(value_sort, "z")
            out["OWL_FUNCTIONAL_VIOLATION"].append((f"FunctionalProperty({name})", [x, y, z], some(
                name, (None, None), lambda a, b, name=name, x=x, y=y, z=z: some(
                    name, (a, None), lambda c: mk_and([_differ(b, c), *is_((x, a), (y, b), (z, c))])))))
        if prop.kind != "object":
            continue
        if prop.inverse_functional:
            x, y, z = ind("x"), ind("y"), ind("z")
            out["OWL_INVERSE_FUNCTIONAL_VIOLATION"].append((f"InverseFunctionalProperty({name})", [x, y, z], some(
                name, (None, None), lambda a, c, name=name, x=x, y=y, z=z: some(
                    name, (None, c), lambda b: mk_and([_differ(a, b), *is_((x, a), (y, b), (z, c))])))))
        if prop.irreflexive:
            x = ind("x")
            out["OWL_IRREFLEXIVE_VIOLATION"].append((f"IrreflexiveProperty({name})", [x], some(
                name, (None, None), lambda a, b, x=x: mk_and([_not(_differ(a, b)), *is_((x, a))]))))
        if prop.asymmetric:
            x, y = ind("x"), ind("y")
            out["OWL_ASYMMETRIC_VIOLATION"].append((f"AsymmetricProperty({name})", [x, y], some(
                name, (None, None), lambda a, b, P=P, x=x, y=y: mk_and([P(b, a), *is_((x, a), (y, b))]))))
    for prop in sig.properties.values():
        if prop.kind not in ("object", "data"):
            continue
        for union in prop.union_domains:
            x = ind("x")
            v = z3.FreshConst(T._z3_sort(T.arg_sorts[prop.name][1]), "v")
            classes = [sig.names[c] for c in union]
            out["OWL_UNION_DOMAIN_VIOLATION"].append((f"Domain({prop.name}, {' ⊔ '.join(classes)})", [x, v], some(
                prop.name, (None, None), lambda a, b, classes=classes, x=x, v=v: mk_and([
                    _not(mk_or([L.member(c, a) for c in classes])), *is_((x, a), (v, b))]))))
    for group in sig.disjoint:
        x = ind("x")
        classes = [sig.names[c] for c in group.members]
        out["OWL_DISJOINT_VIOLATION"].append((group.source, [x], mk_or([
            some(c, (None,), lambda a, d=d, x=x: mk_and([L.member(d, a), *is_((x, a))]))
            for i, c in enumerate(classes) for d in classes[i + 1:]])))
    for key in sig.keys:
        if len(key.properties) != 1:
            continue
        prop = sig.properties[key.properties[0]]
        cls = sig.names[key.cls]
        x, y = ind("x"), ind("y")
        v = z3.FreshConst(T._z3_sort(T.arg_sorts[prop.name][1]), "v")
        out["OWL_HASKEY_VIOLATION"].append((f"HasKey({cls}, ({prop.name}))", [x, y, v], some(
            prop.name, (None, None), lambda a, va, prop=prop, cls=cls, x=x, y=y, v=v: some(
                prop.name, (None, va), lambda b: mk_and([
                    L.member(cls, a), L.member(cls, b), _differ(a, b), *is_((x, a), (y, b), (v, va))])))))
    return out


def check_constraints(prover: Prover, max_witnesses: int = 10) -> tuple[list[Violation], dict[str, int]]:
    """Violations of the ontology's integrity constraints, and the number of
    axioms checked per kind."""
    violations: list[Violation] = []
    counts: dict[str, int] = {}
    for kind, axioms in _axioms(prover.L).items():
        counts[kind] = len(axioms)
        if not axioms or not prover.satisfiable(z3.Or(*[f for _, _, f in axioms])):
            continue
        for name, xs, formula in axioms:
            blocks: list[z3.BoolRef] = []
            for _ in range(max_witnesses):
                if prover.check(formula, *blocks) != z3.sat:
                    break
                model = prover.model
                values = [model.eval(x, model_completion=True) for x in xs]
                violations.append(Violation(kind, name, {str(x).split("!")[0]: str(v) for x, v in zip(xs, values)}))
                blocks.append(z3.Or(*[x != v for x, v in zip(xs, values)]))
    return violations, counts
