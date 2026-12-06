"""The first-order theory Δ of the KG (closed world).

Signature, from the OWL ontology (``signature.py``):

* one finite sort ``Ind`` whose elements are the named individuals of the KG
  (a Z3 enumeration: distinct names denote distinct individuals and there are
  no others -- unique-name and domain-closure assumptions);
* a predicate ``C : Ind -> Bool`` per class and ``P : Ind x Ind -> Bool`` per
  object property;
* a relation ``D : Ind x V -> Bool`` per data property, V being Int, Bool or
  String after its XSD range, plus the interpreted relations of
  ``datatypes.py`` (IPv4 values and prefixes as 32-bit bit-vectors, ...);
* ``rank : Ind -> Int``, a fixed total order on the names (used only to break
  ties deterministically, e.g. between two routes of the same prefix).

The KG facts and the Horn axioms of the ontology form a Horn program::

    C(x) <- D(x)          for D ⊑ C        P(x,y) <- Q(x,y)   for Q ⊑ P
    C(x) <- P(x,y)        for dom(P) = C   P(y,x) <- P(x,y)   for P symmetric
    C(y) <- P(x,y)        for rng(P) = C   P(y,x) <- R(x,y)   for R inverse of P

It is acyclic (checked by ``signature.py``), so its Clark completion has one
model: the least model -- what the KG and the ontology entail, and nothing
else (closed world). ``horn_completion`` writes that completion as Z3 axioms::

    ∀x. C(x) ↔ ⋁ x = a ∨ ⋁_{D ⊑ C} D(x) ∨ ⋁_{dom(P) = C} ∃y. P(x,y) ∨ ⋁_{rng(P) = C} ∃y. P(y,x)

Its existentials make every query pay for them, so the theory the rules are
checked against, Δ, is the same model written extensionally::

    ∀x̄. P(x̄) ↔ ⋁_{t ∈ ext(P)} x̄ = t

with ext(P) the least model computed by ``least_model``. Two checks tie Δ to
the ontology: ``verify_horn`` has Z3 prove that Δ satisfies every Horn axiom
(the model is closed under them), and ``verify_least_model`` that Δ and the
Horn completion define the same extensions (it is the least such model).
"""

from __future__ import annotations

import itertools
from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Iterable, Sequence

import z3
from rdflib import OWL, RDF, RDFS, Literal, URIRef

from ..rdfutil import local_name
from . import datatypes
from .ontology import BUILTIN_NAMESPACES, Diagnostic, Ontology
from .signature import RESERVED, Signature, horn_dependencies

BV32 = z3.BitVecSort(32)
ACTION, (ACCEPT, DROP, OTHER_ACTION) = z3.EnumSort("Action", list(datatypes.ACTIONS))
ACTION_CONST = {"accept": ACCEPT, "drop": DROP, "other": OTHER_ACTION}
_SORT_IDS = itertools.count()


def _sort_name(base: str) -> str:
    # Z3 declares an enumeration sort once per context: every theory built in
    # the same process (tests) gets its own name.
    n = next(_SORT_IDS)
    return base if n == 0 else f"{base}_{n}"


@dataclass(frozen=True)
class Fact:
    symbol: str
    args: tuple
    triple: tuple[str, str, str]




class Theory:
    """Δ: the KG and its ontology as a closed first-order theory."""

    def __init__(self, onto: Ontology, sig: Signature) -> None:
        self.onto = onto
        self.sig = sig
        self.diagnostics: list[Diagnostic] = []
        self._values: dict[tuple[str, Any], z3.ExprRef] = {}
        self._true_ids: dict[str, set[tuple[int, ...]]] = {}
        self._tracked: tuple[list[z3.BoolRef], dict[str, tuple[z3.BoolRef, Fact]]] | None = None
        self._selector_of: dict[tuple, z3.BoolRef] = {}
        self._index: dict[tuple[str, int], dict[Any, list[tuple]]] = {}
        self._sorted: dict[str, list[tuple]] = {}
        self._collect_individuals()
        self._declare()
        self._collect_facts()
        self.least_model()
        self._interpret_labels()
        self._build_axioms()
        self._model: z3.ModelRef | None = None

    # ------------------------------------------------------------------ #
    # Individuals and symbols
    # ------------------------------------------------------------------ #
    def _collect_individuals(self) -> None:
        onto, sig = self.onto, self.sig
        terms = set(sig.names) | onto.declared | onto.undeclared | onto.kg_ontologies
        terms |= set(onto.abox.objects(None, OWL.imports))
        found: set[URIRef] = set()
        for s, p, o in onto.abox:
            if p == RDF.type or p in onto.undeclared:
                candidates = (s,)
            else:
                candidates = (s, o)
            for term in candidates:
                if isinstance(term, URIRef) and term not in terms and not str(term).startswith(BUILTIN_NAMESPACES):
                    found.add(term)
        self.individuals = sorted(found, key=lambda t: (local_name(t), str(t)))
        taken = set(sig.names.values()) | RESERVED
        self.ind_name: dict[URIRef, str] = {}
        used: set[str] = set()
        for iri in self.individuals:
            base = local_name(iri) or "ind"
            name = base if base not in taken else f"{base}_ind"
            suffix = 2
            while name in used:
                name = f"{base}_{suffix}"
                suffix += 1
            used.add(name)
            self.ind_name[iri] = name
        self.iri = {name: iri for iri, name in self.ind_name.items()}
        self.labels: dict[str, str] = {}
        for iri, name in self.ind_name.items():
            label = next((str(o) for o in onto.abox.objects(iri, RDFS.label)), None)
            if label is not None:
                self.labels[name] = label
        if not self.individuals:
            raise ValueError("The KG has no named individual to translate.")
        self.Ind, consts = z3.EnumSort(_sort_name("Ind"), [self.ind_name[i] for i in self.individuals])
        self.const: dict[str, z3.ExprRef] = {self.ind_name[i]: c for i, c in zip(self.individuals, consts)}
        self.names = [self.ind_name[i] for i in self.individuals]
        self.rank_of = {name: n for n, name in enumerate(self.names)}

    def _declare(self) -> None:
        self.decls: dict[str, z3.FuncDeclRef] = {}
        self.arg_sorts: dict[str, tuple[str, ...]] = {}
        self.kind: dict[str, str] = {}
        self.data_sort: dict[str, str] = {}
        for iri, cls in self.sig.classes.items():
            self._decl(cls.name, ("ind",), "class")
        for iri, prop in self.sig.properties.items():
            if prop.kind == "object":
                self._decl(prop.name, ("ind", "ind"), "object")
            else:
                sort = datatypes.literal_sort(prop.datatype)
                self.data_sort[prop.name] = sort
                self._decl(prop.name, ("ind", sort), "data")
        self.interpretations: dict[str, tuple[str, datatypes.Interpretation]] = {}
        for iri, prop in self.sig.data_properties.items():
            interp = datatypes.INTERPRETATIONS.get(local_name(iri))
            if interp is not None:
                self.interpretations[prop.name] = (prop.name, interp)
                self._declare_interpretation(interp)
        self.label_interpretations: dict[str, datatypes.Interpretation] = {}
        for iri, cls in self.sig.classes.items():
            interp = datatypes.LABEL_INTERPRETATIONS.get(local_name(iri))
            if interp is not None:
                self.label_interpretations[cls.name] = interp
                self._declare_interpretation(interp)
        self.rank = z3.Function("rank", self.Ind, z3.IntSort())

    def _declare_interpretation(self, interp: datatypes.Interpretation) -> None:
        sorts = {
            "ipv4": ("ind", "bv"),
            "prefix": ("ind", "bv", "bv", "int"),
            "port_range": ("ind", "int", "int"),
            "protocol": ("ind", "int"),
            "action": ("ind", "action"),
            "text": ("ind", "string"),
        }[interp.kind]
        self._decl(interp.symbol, sorts, "interpreted")
        if interp.kind == "protocol":
            self._decl(interp.any_symbol, ("ind",), "interpreted")

    def _z3_sort(self, sort: str) -> z3.SortRef:
        return {
            "ind": self.Ind,
            "bv": BV32,
            "int": z3.IntSort(),
            "bool": z3.BoolSort(),
            "string": z3.StringSort(),
            "action": ACTION,
        }[sort]

    def _decl(self, name: str, sorts: tuple[str, ...], kind: str) -> None:
        self.decls[name] = z3.Function(name, *[self._z3_sort(s) for s in sorts], z3.BoolSort())
        self.arg_sorts[name] = sorts
        self.kind[name] = kind

    # ------------------------------------------------------------------ #
    # Facts
    # ------------------------------------------------------------------ #
    def _collect_facts(self) -> None:
        self.facts: dict[str, list[Fact]] = defaultdict(list)
        sig, onto = self.sig, self.onto
        unreadable: dict[str, list[tuple[str, str]]] = defaultdict(list)
        ill_typed: list[tuple[str, str, str]] = []
        for s, p, o in onto.abox:
            if s not in self.ind_name:
                continue
            subject = self.ind_name[s]
            if p == RDF.type:
                if o in sig.classes:
                    name = sig.classes[o].name
                    self.facts[name].append(Fact(name, (subject,), (subject, "rdf:type", name)))
                continue
            prop = sig.properties.get(p)
            if prop is None:
                continue
            if prop.kind == "object":
                if o in self.ind_name:
                    target = self.ind_name[o]
                    self.facts[prop.name].append(Fact(prop.name, (subject, target), (subject, prop.name, target)))
                else:
                    ill_typed.append((subject, prop.name, str(o)))
                continue
            if not isinstance(o, Literal):
                ill_typed.append((subject, prop.name, local_name(o)))
                continue
            value = datatypes.coerce(o, self.data_sort[prop.name])
            if value is None:
                unreadable[prop.name].append((subject, str(o)))
                continue
            self.facts[prop.name].append(Fact(prop.name, (subject, value), (subject, prop.name, str(o))))
            if prop.name in self.interpretations:
                _, interp = self.interpretations[prop.name]
                tuples = datatypes.interpret(interp.kind, o)
                if tuples is None:
                    unreadable[prop.name].append((subject, str(o)))
                    continue
                for values in tuples:
                    if interp.kind == "protocol" and values == ("any",):
                        symbol = interp.any_symbol
                        self.facts[symbol].append(Fact(symbol, (subject,), (subject, prop.name, str(o))))
                    else:
                        self.facts[interp.symbol].append(Fact(interp.symbol, (subject, *values), (subject, prop.name, str(o))))
        for prop, items in sorted(unreadable.items()):
            self.diagnostics.append(
                Diagnostic(
                    "KG_UNINTERPRETED_LITERAL",
                    "warn",
                    f"{len(items)} value(s) of {prop} cannot be read by its interpretation and are left out of the theory, "
                    f"e.g. {items[0][1]!r} on {items[0][0]}.",
                    [{"subject": s, "predicate": prop, "object": v} for s, v in items[:5]],
                )
            )
        if ill_typed:
            self.diagnostics.append(
                Diagnostic(
                    "KG_ILL_TYPED_TRIPLE",
                    "fail",
                    f"{len(ill_typed)} triple(s) use an object property with a literal, or a data property with a resource; "
                    "they are not translated.",
                    [{"subject": s, "predicate": p, "object": o} for s, p, o in ill_typed[:5]],
                )
            )

    def _interpret_labels(self) -> None:
        counts: dict[str, int] = defaultdict(int)
        unreadable: list[tuple[str, str]] = []
        for cls_name, interp in self.label_interpretations.items():
            for (subject,) in sorted(self.ext[cls_name]):
                label = self.labels.get(subject)
                if label is None:
                    continue
                tuples = datatypes.interpret(interp.kind, label)
                if tuples is None:
                    unreadable.append((subject, label))
                    continue
                for values in tuples:
                    self.facts[interp.symbol].append(Fact(interp.symbol, (subject, *values), (subject, "rdfs:label", label)))
                    self.ext[interp.symbol].add((subject, *values))
                counts[cls_name] += 1
        if counts:
            self.diagnostics.append(
                Diagnostic(
                    "KG_LABEL_INTERPRETED",
                    "info",
                    "Values read from rdfs:label, which OWL treats as an annotation: "
                    + ", ".join(
                        f"{n} {cls} ({self.label_interpretations[cls].kind})" for cls, n in sorted(counts.items())
                    )
                    + ". The ontology has no typed property for them.",
                )
            )
        if unreadable:
            self.diagnostics.append(
                Diagnostic(
                    "KG_UNINTERPRETED_LITERAL",
                    "warn",
                    f"{len(unreadable)} rdfs:label value(s) cannot be interpreted, e.g. {unreadable[0][1]!r} on {unreadable[0][0]}.",
                    [{"subject": s, "predicate": "rdfs:label", "object": v} for s, v in unreadable[:5]],
                )
            )

    # ------------------------------------------------------------------ #
    # Least model (Python) -- the model the completion defines
    # ------------------------------------------------------------------ #
    def least_model(self) -> dict[str, set[tuple]]:
        """Each predicate's extension, computed from its completion in
        dependency order (the program is acyclic, so one pass suffices)."""
        sig = self.sig
        base = {symbol: {f.args for f in facts} for symbol, facts in self.facts.items()}
        ext: dict[str, set[tuple]] = defaultdict(set)
        for symbol, tuples in base.items():
            ext[symbol] |= tuples
        domain_of: dict[URIRef, list] = defaultdict(list)
        range_of: dict[URIRef, list] = defaultdict(list)
        for prop in sig.properties.values():
            for cls in prop.domains:
                domain_of[cls].append(prop)
            if prop.kind == "object":
                for cls in prop.ranges:
                    range_of[cls].append(prop)
        for iri in _topological(horn_dependencies(sig), list(sig.classes) + list(sig.properties)):
            if iri in sig.properties:
                prop = sig.properties[iri]
                direct = set(base.get(prop.name, ())) | {t for sub in prop.subproperties for t in ext[sig.names[sub]]}
                ext[prop.name] |= direct
                if prop.kind == "object":
                    if prop.symmetric:
                        ext[prop.name] |= {(b, a) for a, b in direct}
                    for inverse in prop.inverses:
                        inv = sig.properties[inverse]
                        rev = set(base.get(inv.name, ())) | {t for sub in inv.subproperties for t in ext[sig.names[sub]]}
                        ext[prop.name] |= {(b, a) for a, b in rev}
            else:
                cls = sig.classes[iri]
                for sub in cls.subclasses:
                    ext[cls.name] |= ext[sig.names[sub]]
                for prop in domain_of[iri]:
                    ext[cls.name] |= {(t[0],) for t in ext[prop.name]}
                for prop in range_of[iri]:
                    ext[cls.name] |= {(t[1],) for t in ext[prop.name]}
        self.ext = ext
        return ext

    def members(self, cls: str) -> list[str]:
        return sorted((t[0] for t in self.ext.get(cls, ())), key=self.rank_of.__getitem__)

    def holds(self, symbol: str, *args: Any) -> bool:
        return tuple(args) in self.ext.get(symbol, ())

    # ------------------------------------------------------------------ #
    # Axioms of Δ
    # ------------------------------------------------------------------ #
    def value(self, sort: str, value: Any) -> z3.ExprRef:
        """The term for a Python value of a sort (memoised)."""
        key = (sort, value)
        term = self._values.get(key)
        if term is None:
            if sort == "ind":
                term = self.const[value]
            elif sort == "bv":
                term = z3.BitVecVal(value, 32)
            elif sort == "int":
                term = z3.IntVal(value)
            elif sort == "bool":
                term = z3.BoolVal(bool(value))
            elif sort == "string":
                term = z3.StringVal(value)
            elif sort == "action":
                term = ACTION_CONST[value]
            else:
                raise ValueError(sort)
            self._values[key] = term
        return term

    def truth(self, symbol: str, args: Sequence[z3.ExprRef]) -> bool:
        """Δ's value for symbol(args) when every argument is a value term (an
        individual, a number, a string, a Boolean, an action). Δ states
        symbol(x̄) ↔ ⋁_{t ∈ ext(symbol)} x̄ = value(t), and distinct value terms
        denote distinct values (unique names), so the atom holds iff the
        arguments are, term for term, a tuple of the extension. Z3 hash-conses
        terms and ``value`` keeps the extension's terms alive, so comparing
        term ids is comparing terms."""
        table = self._true_ids.get(symbol)
        if table is None:
            sorts = self.arg_sorts[symbol]
            table = {tuple(self.value(s, v).get_id() for s, v in zip(sorts, t)) for t in self.ext.get(symbol, ())}
            self._true_ids[symbol] = table
        return tuple(a.get_id() for a in args) in table

    def lookup(self, symbol: str, fixed: dict[int, Any]) -> list[tuple]:
        """The tuples of ext(symbol) whose positions in ``fixed`` have the given
        values, in a fixed order."""
        if not fixed:
            return self._sorted_ext(symbol)
        pos, value = next(iter(fixed.items()))
        index = self._index.get((symbol, pos))
        if index is None:
            index = {}
            for values in self._sorted_ext(symbol):
                index.setdefault(values[pos], []).append(values)
            self._index[(symbol, pos)] = index
        rows = index.get(value, [])
        if len(fixed) > 1:
            rows = [r for r in rows if all(r[p] == v for p, v in fixed.items())]
        return rows

    def _sorted_ext(self, symbol: str) -> list[tuple]:
        rows = self._sorted.get(symbol)
        if rows is None:
            rows = sorted(self.ext.get(symbol, ()), key=repr)
            self._sorted[symbol] = rows
        return rows

    def atom(self, symbol: str, *args: Any) -> z3.BoolRef:
        """The atom symbol(args) with Python values converted to terms."""
        sorts = self.arg_sorts[symbol]
        return self.decls[symbol](*[a if isinstance(a, z3.ExprRef) else self.value(s, a) for s, a in zip(sorts, args)])

    def _vars(self, symbol: str) -> list[z3.ExprRef]:
        return [z3.Const(f"v{i}", self._z3_sort(s)) for i, s in enumerate(self.arg_sorts[symbol])]

    def _fact_disjuncts(self, symbol: str, xs: list[z3.ExprRef], selectors: dict | None) -> list[z3.BoolRef]:
        out = []
        sorts = self.arg_sorts[symbol]
        for fact in self.facts.get(symbol, []):
            eq = [x == self.value(s, v) for x, s, v in zip(xs, sorts, fact.args)]
            if selectors is not None:
                sel = z3.Bool(f"fact!{len(selectors)}")
                selectors[sel.decl().name()] = (sel, fact)
                eq.insert(0, sel)
            out.append(z3.And(*eq) if len(eq) > 1 else eq[0])
        return out

    def _definition(self, symbol: str, selectors: dict | None = None) -> z3.BoolRef:
        sig = self.sig
        xs = self._vars(symbol)
        body = self._fact_disjuncts(symbol, xs, selectors)
        iri = self._iri_of_symbol.get(symbol)
        if iri in sig.classes:
            cls = sig.classes[iri]
            body += [self.decls[sig.names[sub]](xs[0]) for sub in sorted(cls.subclasses, key=str)]
            for prop in sig.properties.values():
                if iri in prop.domains:
                    y = z3.Const("y", self._z3_sort(self.arg_sorts[prop.name][1]))
                    body.append(z3.Exists([y], self.decls[prop.name](xs[0], y)))
                if prop.kind == "object" and iri in prop.ranges:
                    y = z3.Const("y", self.Ind)
                    body.append(z3.Exists([y], self.decls[prop.name](y, xs[0])))
        elif iri in sig.properties:
            prop = sig.properties[iri]
            body += [self.decls[sig.names[sub]](*xs) for sub in sorted(prop.subproperties, key=str)]
            if prop.kind == "object":
                x, y = xs
                if prop.symmetric:
                    body += self._fact_disjuncts(symbol, [y, x], selectors)
                    body += [self.decls[sig.names[sub]](y, x) for sub in sorted(prop.subproperties, key=str)]
                for inverse in sorted(prop.inverses, key=str):
                    inv = sig.properties[inverse]
                    body += self._fact_disjuncts(inv.name, [y, x], selectors)
                    body += [self.decls[sig.names[sub]](y, x) for sub in sorted(inv.subproperties, key=str)]
        rhs = z3.Or(*body) if len(body) > 1 else (body[0] if body else z3.BoolVal(False))
        return z3.ForAll(xs, self.decls[symbol](*xs) == rhs)

    def _extension_axiom(self, symbol: str, selectors: dict | None = None) -> z3.BoolRef:
        """∀x̄. symbol(x̄) ↔ ⋁_{t ∈ ext(symbol)} x̄ = t (a selector per KG fact when tracked)."""
        xs = self._vars(symbol)
        sorts = self.arg_sorts[symbol]
        facts: dict[tuple, Fact] = {}
        if selectors is not None:
            for fact in self.facts.get(symbol, []):
                facts.setdefault(fact.args, fact)
        body = []
        for args in sorted(self.ext.get(symbol, ()), key=repr):
            eq = [x == self.value(s, v) for x, s, v in zip(xs, sorts, args)]
            if args in facts:
                sel = z3.Bool(f"fact!{len(selectors)}")
                selectors[sel.decl().name()] = (sel, facts[args])
                eq.insert(0, sel)
            body.append(z3.And(*eq) if len(eq) > 1 else eq[0])
        rhs = z3.Or(*body) if len(body) > 1 else (body[0] if body else z3.BoolVal(False))
        return z3.ForAll(xs, self.decls[symbol](*xs) == rhs)

    def _build_axioms(self) -> None:
        self._iri_of_symbol = {name: iri for iri, name in self.sig.names.items()}
        self.axioms: list[tuple[str, z3.BoolRef]] = [(name, self._extension_axiom(name)) for name in self.decls]
        self.axioms += [("rank", z3.And(*[self.rank(self.const[n]) == i for n, i in self.rank_of.items()]))]

    def horn_completion(self) -> list[z3.BoolRef]:
        """The Clark completion of the Horn program (intensional form of Δ)."""
        return [self._definition(name) for name in self.decls] + [self.axioms[-1][1]]

    def horn_axioms(self) -> list[tuple[str, z3.BoolRef]]:
        """The ontology's Horn axioms as first-order formulas."""
        sig = self.sig
        out: list[tuple[str, z3.BoolRef]] = []
        x, y = z3.Const("x", self.Ind), z3.Const("y", self.Ind)
        for iri, cls in sig.classes.items():
            for sub in sorted(cls.subclasses, key=str):
                out.append((f"SubClassOf({sig.names[sub]}, {cls.name})",
                            z3.ForAll([x], z3.Implies(self.decls[sig.names[sub]](x), self.decls[cls.name](x)))))
        for iri, prop in sig.properties.items():
            P = self.decls[prop.name]
            v = z3.Const("v", self._z3_sort(self.arg_sorts[prop.name][1]))
            for sub in sorted(prop.subproperties, key=str):
                out.append((f"SubPropertyOf({sig.names[sub]}, {prop.name})",
                            z3.ForAll([x, v], z3.Implies(self.decls[sig.names[sub]](x, v), P(x, v)))))
            for dom in sorted(prop.domains, key=str):
                out.append((f"Domain({prop.name}, {sig.names[dom]})",
                            z3.ForAll([x, v], z3.Implies(P(x, v), self.decls[sig.names[dom]](x)))))
            if prop.kind == "object":
                for rng in sorted(prop.ranges, key=str):
                    out.append((f"Range({prop.name}, {sig.names[rng]})",
                                z3.ForAll([x, y], z3.Implies(P(x, y), self.decls[sig.names[rng]](y)))))
                if prop.symmetric:
                    out.append((f"SymmetricProperty({prop.name})", z3.ForAll([x, y], z3.Implies(P(x, y), P(y, x)))))
                for inverse in sorted(prop.inverses, key=str):
                    out.append((f"InverseObjectProperties({prop.name}, {sig.names[inverse]})",
                                z3.ForAll([x, y], z3.Implies(self.decls[sig.names[inverse]](x, y), P(y, x)))))
        return out

    def tracked_axioms(self) -> tuple[list[z3.BoolRef], dict[str, tuple[z3.BoolRef, Fact]]]:
        """Δ with one selector per KG fact, for unsat cores (the facts a proof uses)."""
        if self._tracked is None:
            selectors: dict[str, tuple[z3.BoolRef, Fact]] = {}
            axioms = [self._extension_axiom(name, selectors) for name in self.decls]
            axioms.append(self.axioms[-1][1])
            self._tracked = (axioms, selectors)
            for sel, fact in selectors.values():
                sorts = self.arg_sorts[fact.symbol]
                key = (fact.symbol, tuple(self.value(s, v).get_id() for s, v in zip(sorts, fact.args)))
                self._selector_of[key] = sel
        return self._tracked

    def selector(self, symbol: str, args: Sequence[z3.ExprRef]) -> z3.BoolRef | None:
        """The selector of the KG fact symbol(args), for value arguments (None
        when the tuple is not a KG fact). With the tracked axioms the atom is
        equivalent to it: the expansion of ``tracked_axioms``."""
        self.tracked_axioms()
        return self._selector_of.get((symbol, tuple(a.get_id() for a in args)))

    def solver(self, timeout_ms: int | None = None) -> z3.Solver:
        solver = z3.Solver()
        solver.set("smt.macro_finder", True)
        if timeout_ms:
            solver.set("timeout", timeout_ms)
        solver.add(*[axiom for _, axiom in self.axioms])
        return solver

    def model(self) -> z3.ModelRef:
        """The model of Δ (unique on Σ)."""
        if self._model is None:
            solver = self.solver()
            if solver.check() != z3.sat:
                raise RuntimeError("Δ is unsatisfiable: the translation is inconsistent")
            self._model = solver.model()
        return self._model

    def consistent(self) -> bool:
        return self.solver().check() == z3.sat

    def verify_horn(self) -> list[str]:
        """Horn axioms of the ontology that Δ does not satisfy (empty: the model
        is closed under all of them). Each is proved by Z3."""
        solver = self.solver()
        return [name for name, axiom in self.horn_axioms() if solver.check(z3.Not(axiom)) != z3.unsat]

    def verify_least_model(self, symbols: Iterable[str] | None = None) -> list[str]:
        """Symbols whose extension under the Horn completion differs from Δ
        (empty when they agree): for each symbol P, Z3 must find
        Comp ∧ ∃x̄. P(x̄) ≠ x̄ ∈ ext(P) unsatisfiable."""
        solver = z3.Solver()
        solver.set("smt.macro_finder", True)
        solver.add(*self.horn_completion())
        mismatches = []
        for symbol in symbols or self.decls:
            xs = [z3.FreshConst(self._z3_sort(s), "w") for s in self.arg_sorts[symbol]]
            sorts = self.arg_sorts[symbol]
            members = [
                z3.And(*[x == self.value(s, v) for x, s, v in zip(xs, sorts, args)])
                for args in self.ext.get(symbol, ())
            ]
            listed = z3.Or(*members) if members else z3.BoolVal(False)
            if solver.check(self.decls[symbol](*xs) != listed) != z3.unsat:
                mismatches.append(symbol)
        return mismatches

    def to_smt2(self) -> str:
        return self.solver().to_smt2()

    def summary(self) -> dict[str, object]:
        return {
            "individuals": len(self.names),
            "symbols": {kind: sum(1 for k in self.kind.values() if k == kind) for kind in sorted(set(self.kind.values()))},
            "facts": sum(len(v) for v in self.facts.values()),
            "axioms": len(self.axioms),
        }


def _topological(deps: dict, nodes: list) -> list:
    seen: set = set()
    order: list = []

    def visit(node) -> None:
        if node in seen:
            return
        seen.add(node)
        for nxt in sorted(deps.get(node, ()), key=str):
            visit(nxt)
        order.append(node)

    for node in nodes:
        visit(node)
    return order

