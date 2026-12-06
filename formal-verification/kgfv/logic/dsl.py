"""The language the rules are written in: first-order formulas over Σ, built
with z3py.

A rule (``@rule``) returns *clauses*. A clause is a closed formula of one of
three shapes, all over the outer variables x̄ (individuals, typed by an
ontology class, or values):

* ``never``  -- ¬∃x̄ [h] w̄. C̄(x̄) ∧ guard(x̄) ∧ bad(x̄, h, w̄)
* ``always`` -- ∀x̄ [h]. C̄(x̄) ∧ guard(x̄) → ok(x̄, h)
* ``exists`` -- ∀x̄. C̄(x̄) ∧ guard(x̄) → ∃ȳ. body(x̄, ȳ)

``[h]`` is a symbolic packet (32-bit source and destination, protocol, port)
when ``packet=True``. ``prove.py`` decides each clause with Z3 against the
theory and the definitions, and turns every counterexample x̄ into a finding.

``Logic`` provides the quantifiers. In ``native`` mode they are Z3 quantifiers
over ``Ind`` guarded by the class predicate; in ``ground`` mode a quantifier
over a class is expanded over the members of that class in the (unique) model
-- equivalent under the domain-closure assumption, and used to cross-check
the native verdicts.
"""

from __future__ import annotations

import contextlib
import itertools
from dataclasses import dataclass, field
from typing import Any, Callable, NamedTuple, Sequence

import z3

from .theory import ACTION, BV32, Theory

Spec = tuple[str, str]  # (variable name, ontology class) or (name, ":bv" | ":int" | ":action" | ":ind")
VALUE_TYPES = {":bv": BV32, ":int": z3.IntSort(), ":action": ACTION, ":bool": z3.BoolSort()}


class Packet(NamedTuple):
    src: z3.BitVecRef
    dst: z3.BitVecRef
    proto: z3.ArithRef
    port: z3.ArithRef


@dataclass
class Clause:
    name: str
    severity: str  # fail | warn | info
    over: Sequence[Spec] = ()
    never: Callable[..., z3.BoolRef] | None = None
    always: Callable[..., z3.BoolRef] | None = None
    exists: Callable[..., tuple[Sequence[z3.ExprRef], z3.BoolRef]] | None = None
    guard: Callable[..., z3.BoolRef] | None = None
    some: Sequence[Spec] = ()
    packet: bool = False
    message: Callable[["Witness"], str] | None = None
    # One finding listing every witness instead of one finding per witness.
    aggregate: bool = False
    # Also block on the `some` witnesses (one finding per (x̄, w̄) instead of per x̄).
    block_some: bool = False
    block: Callable[["Witness"], z3.BoolRef] | None = None
    # ``exists`` shape: a further condition ∃ȳ. when(x̄, ȳ) on the guard, as
    # (ȳ, formula). It is decided for each tuple the guard admits, with the
    # tuple's values: a costly condition (a forwarding path) stays out of the
    # enumeration of the guard.
    when: Callable[..., tuple[Sequence[z3.ExprRef], z3.BoolRef]] | None = None

    @property
    def shape(self) -> str:
        if self.never is not None:
            return "never"
        if self.always is not None:
            return "always"
        if self.exists is not None:
            return "exists"
        raise ValueError(f"clause {self.name} has no formula")


@dataclass
class RuleSpec:
    rule_id: str
    requires: tuple[str, ...]
    build: Callable[[Any], list[Clause]]
    doc: str


RULES: dict[str, RuleSpec] = {}


def rule(rule_id: str, requires: Sequence[str] = ()) -> Callable:
    """Register a rule: a function from the network definitions to its clauses."""

    def register(fn: Callable) -> Callable:
        RULES[rule_id] = RuleSpec(rule_id, tuple(requires), fn, (fn.__doc__ or "").strip())
        return fn

    return register


class Definition:
    """A named predicate ``name(x̄) ↔ body(x̄)``.

    Applied while ``logic.symbolic`` is set it is the uninterpreted symbol (for
    printing and the SMT-LIB export, where it becomes a ``define-fun``);
    otherwise it is unfolded into its body. Z3 would unfold it as a macro
    anyway: unfolding while building the formula keeps every query to the
    definitions it uses.
    """

    def __init__(self, logic: "Logic", name: str, params: list[Spec], fn: Callable[..., z3.BoolRef], doc: str,
                 split: tuple[int, str] | None = None) -> None:
        self.logic = logic
        self.name = name
        self.params = params
        self.fn = fn
        self.doc = doc
        # (position, class): when that argument is not a constant, the ground
        # unfolding is a case split over the members of the class -- each case
        # unfolds the definition for one known individual.
        self.split = split
        self.decl = z3.Function(name, *[logic.sort(kind) for _, kind in params], z3.BoolSort())

    def __call__(self, *args: z3.ExprRef) -> z3.BoolRef:
        if self.logic.symbolic:
            return self.decl(*args)
        if self.split is not None and self.logic.mode == "ground":
            pos, cls = self.split
            if _concrete(args[pos]) is _SYMBOLIC:
                cases = []
                for name in self.logic.T.members(cls):
                    const = self.logic.T.const[name]
                    cases.append(mk_and([mk_eq(args[pos], const), self(*args[:pos], const, *args[pos + 1:])]))
                return mk_or(cases)
        # The same application unfolds to the same formula: build it once.
        key = (self.name, self.logic.tracking, *[a.get_id() if isinstance(a, z3.AstRef) else ("value", a) for a in args])
        memo = self.logic._memo
        hit = memo.get(key)
        if hit is None:
            hit = (self.fn(*args), args)
            memo[key] = hit
        return hit[0]

    def body(self) -> tuple[list[z3.ExprRef], z3.BoolRef]:
        """Parameters and body, with the definitions it uses kept symbolic."""
        with self.logic.symbolic_view():
            xs = [z3.FreshConst(self.logic.sort(kind), n) for n, kind in self.params]
            return xs, self.fn(*xs)


class Logic:
    """Σ, quantifiers and named definitions over a theory."""

    def __init__(self, theory: Theory, mode: str = "ground") -> None:
        if mode not in ("native", "ground"):
            raise ValueError(f"unknown quantifier mode {mode}")
        self.T = theory
        self.mode = mode
        self.definitions: dict[str, Definition] = {}
        self.symbolic = False
        self.tracking = False
        # Unfolded applications (the arguments are kept alive with them, so
        # their AST ids stay unique).
        self._memo: dict[tuple, tuple[z3.BoolRef, tuple]] = {}

    @contextlib.contextmanager
    def symbolic_view(self):
        """Build formulas with the definitions as symbols (printing, export)."""
        previous, self.symbolic = self.symbolic, True
        try:
            yield
        finally:
            self.symbolic = previous

    @contextlib.contextmanager
    def tracked_view(self):
        """Build formulas for explanations: an atom that is a KG fact becomes
        the fact's selector (``Theory.selector``), so that an unsat core over
        the selectors names the facts a verdict uses."""
        previous, self.tracking = self.tracking, True
        try:
            yield
        finally:
            self.tracking = previous

    def atom(self, name: str, args: Sequence[z3.ExprRef]) -> z3.BoolRef:
        """name(args). In the ground unfolding, an atom whose arguments are all
        values is replaced by its truth value in Δ (``Theory.truth``) -- or, in
        the tracked view, by its fact's selector."""
        if self.mode == "ground" and not self.symbolic and all(_concrete(a) is not _SYMBOLIC for a in args):
            if self.tracking:
                selector = self.T.selector(name, args)
                if selector is not None:
                    return selector
            return _TRUE if self.T.truth(name, args) else _FALSE
        return self.T.decls[name](*args)

    # -- Σ ---------------------------------------------------------------- #
    def sym(self, name: str) -> Callable[..., z3.BoolRef]:
        sorts = self.T.arg_sorts[name]

        def apply(*args: Any) -> z3.BoolRef:
            return self.atom(name, [a if isinstance(a, z3.ExprRef) else self.T.value(s, a) for s, a in zip(sorts, args)])

        return apply

    def member(self, cls: str, x: z3.ExprRef) -> z3.BoolRef:
        return self.atom(cls, (x,))

    def ind(self, name: str) -> z3.ExprRef:
        return self.T.const[name]

    def sort(self, kind: str) -> z3.SortRef:
        return VALUE_TYPES[kind] if kind in VALUE_TYPES else self.T.Ind

    def fresh(self, name: str, kind: str) -> z3.ExprRef:
        return z3.FreshConst(self.sort(kind), name)

    def packet(self, name: str = "h") -> Packet:
        return Packet(
            z3.FreshConst(BV32, f"{name}_src"),
            z3.FreshConst(BV32, f"{name}_dst"),
            z3.FreshConst(z3.IntSort(), f"{name}_proto"),
            z3.FreshConst(z3.IntSort(), f"{name}_port"),
        )

    @staticmethod
    def dom(h: Packet) -> z3.BoolRef:
        """IP protocol numbers and L4 ports are bounded header fields."""
        return z3.And(h.proto >= 0, h.proto <= 255, h.port >= 0, h.port <= 65535)

    # -- quantifiers ------------------------------------------------------ #
    def _guard(self, specs: Sequence[Spec], xs: Sequence[z3.ExprRef]) -> list[z3.BoolRef]:
        return [self.member(kind, x) for (_, kind), x in zip(specs, xs) if not kind.startswith(":")]

    def exists(self, specs: Sequence[Spec], fn: Callable[..., z3.BoolRef]) -> z3.BoolRef:
        return self._quantify(specs, fn, existential=True)

    def forall(self, specs: Sequence[Spec], fn: Callable[..., z3.BoolRef]) -> z3.BoolRef:
        return self._quantify(specs, fn, existential=False)

    def _quantify(self, specs: Sequence[Spec], fn: Callable[..., z3.BoolRef], existential: bool) -> z3.BoolRef:
        specs = list(specs)
        if self.mode == "ground" and not self.symbolic and any(not kind.startswith(":") for _, kind in specs):
            classes = [(i, kind) for i, (_, kind) in enumerate(specs) if not kind.startswith(":")]
            values = [(i, spec) for i, spec in enumerate(specs) if spec[1].startswith(":")]
            parts = []
            for combo in itertools.product(*[self.T.members(kind) for _, kind in classes]):
                bound = {i: self.T.const[name] for (i, _), name in zip(classes, combo)}

                def body(*vs: z3.ExprRef, bound=bound) -> z3.BoolRef:
                    args = dict(bound)
                    args.update({i: v for (i, _), v in zip(values, vs)})
                    return fn(*[args[i] for i in range(len(specs))])

                inner = self._quantify([spec for _, spec in values], body, existential) if values else body()
                parts.append(inner)
            return mk_or(parts) if existential else mk_and(parts)
        xs = [self.fresh(name, kind) for name, kind in specs]
        guard = self._guard(specs, xs)
        body = fn(*xs)
        if existential:
            return z3.Exists(xs, z3.And(*guard, body)) if xs else body
        return z3.ForAll(xs, z3.Implies(z3.And(*guard), body) if guard else body) if xs else body

    def some(self, name: str, args: Sequence[Any], fn: Callable[..., z3.BoolRef] | None = None) -> z3.BoolRef:
        """∃ȳ. name(args) ∧ fn(ȳ): the positions of ``args`` that are None are the
        quantified variables ȳ, the others are given terms.

        The relation guards the quantifier, so in ``ground`` mode it ranges over
        the relation's extension in the model -- a join, exact under the closed
        world -- instead of the product of the variables' classes.
        """
        decl = self.T.decls[name]
        sorts = self.T.arg_sorts[name]
        args = list(args)
        if self.mode == "ground" and not self.symbolic:
            known = [None if arg is None else _concrete(arg) for arg in args]
            fixed = {pos: k for pos, k in enumerate(known) if args[pos] is not None and k is not _SYMBOLIC}
            symbolic = [pos for pos, k in enumerate(known) if args[pos] is not None and k is _SYMBOLIC]
            free_pos = [pos for pos, arg in enumerate(args) if arg is None]
            value = self.T.value
            parts = []
            for values in self.T.lookup(name, fixed):
                conj = [mk_eq(args[pos], value(sorts[pos], values[pos])) for pos in symbolic]
                if self.tracking:  # otherwise true: values is a tuple of the extension
                    conj.append(self.atom(name, [value(s, v) for s, v in zip(sorts, values)]))
                if fn is not None:
                    conj.append(fn(*[value(sorts[pos], values[pos]) for pos in free_pos]))
                parts.append(mk_and(conj))
            return mk_or(parts)
        free = [z3.FreshConst(self.T._z3_sort(sort), f"y{i}") for i, (arg, sort) in enumerate(zip(args, sorts)) if arg is None]
        it = iter(free)
        terms = [next(it) if arg is None else (arg if isinstance(arg, z3.ExprRef) else self.T.value(sort, arg)) for arg, sort in zip(args, sorts)]
        body = z3.And(decl(*terms), *([fn(*free)] if fn else []))
        return z3.Exists(free, body) if free else body

    def values(self, symbol: str, subject: z3.ExprRef, fn: Callable[..., z3.BoolRef], names: Sequence[str] = ()) -> z3.BoolRef:
        """∃v̄. symbol(subject, v̄) ∧ fn(v̄), over the values of a data relation."""
        return self.some(symbol, [subject] + [None] * (len(self.T.arg_sorts[symbol]) - 1), fn)

    # -- definitions ------------------------------------------------------ #
    def define(self, name: str, specs: Sequence[Spec], fn: Callable[..., z3.BoolRef], doc: str = "",
               split: tuple[int, str] | None = None) -> Definition:
        """A named predicate ∀x̄. name(x̄) ↔ fn(x̄)."""
        if name in self.T.decls or name in self.definitions:
            raise ValueError(f"definition {name} clashes with an existing symbol")
        definition = Definition(self, name, list(specs), fn, doc, split)
        self.definitions[name] = definition
        return definition


_SYMBOLIC = object()
_TRUE = z3.BoolVal(True)
_FALSE = z3.BoolVal(False)
_TRUE_ID = _TRUE.get_id()
_FALSE_ID = _FALSE.get_id()


def mk_and(args: Sequence[z3.BoolRef]) -> z3.BoolRef:
    """And(args) through the C API: the z3py wrapper re-checks every argument's
    sort, which dominates the cost of unfolding large formulas."""
    kept = []
    for a in args:
        ident = a.get_id()
        if ident == _FALSE_ID:
            return _FALSE
        if ident != _TRUE_ID:
            kept.append(a)
    if not kept:
        return _TRUE
    if len(kept) == 1:
        return kept[0]
    ctx = kept[0].ctx
    arr = (z3.Ast * len(kept))(*[a.as_ast() for a in kept])
    return z3.BoolRef(z3.Z3_mk_and(ctx.ref(), len(kept), arr), ctx)


def mk_or(args: Sequence[z3.BoolRef]) -> z3.BoolRef:
    kept = []
    for a in args:
        ident = a.get_id()
        if ident == _TRUE_ID:
            return _TRUE
        if ident != _FALSE_ID:
            kept.append(a)
    if not kept:
        return _FALSE
    if len(kept) == 1:
        return kept[0]
    ctx = kept[0].ctx
    arr = (z3.Ast * len(kept))(*[a.as_ast() for a in kept])
    return z3.BoolRef(z3.Z3_mk_or(ctx.ref(), len(kept), arr), ctx)


def mk_eq(a: z3.ExprRef, b: z3.ExprRef) -> z3.BoolRef:
    return z3.BoolRef(z3.Z3_mk_eq(a.ctx.ref(), a.as_ast(), b.as_ast()), a.ctx)


def _concrete(term: Any) -> Any:
    """The Python value of a constant term (individual name, number, Boolean),
    or _SYMBOLIC for a term with variables."""
    if not isinstance(term, z3.ExprRef):
        return term
    if term.num_args() != 0:
        return _SYMBOLIC
    kind = term.decl().kind()
    if kind == z3.Z3_OP_DT_CONSTRUCTOR:
        return term.decl().name()
    if kind in (z3.Z3_OP_BNUM, z3.Z3_OP_ANUM):
        return term.as_long()
    if kind == z3.Z3_OP_TRUE:
        return True
    if kind == z3.Z3_OP_FALSE:
        return False
    if z3.is_string_value(term):
        return term.as_string()
    return _SYMBOLIC


@dataclass
class Witness:
    """A counterexample: the values the solver gives the clause's variables."""

    rule_id: str
    clause: str
    values: dict[str, Any]
    packet: dict[str, Any] | None
    theory: Theory
    model: z3.ModelRef | None = None
    extra: dict[str, Any] = field(default_factory=dict)
    terms: dict[str, z3.ExprRef] = field(default_factory=dict)
    logic: Any = None

    def __getitem__(self, name: str) -> Any:
        return self.values[name]

    def term(self, name: str) -> z3.ExprRef:
        return self.terms[name]

    def label(self, name: str) -> str:
        value = self.values[name]
        return self.theory.labels.get(value, value) if isinstance(value, str) else str(value)

    def net(self, name: str) -> str:
        """The prefix of a Subnet witness."""
        from .datatypes import prefix_text

        value = self.values[name]
        for args in self.theory.lookup("subnetPrefix", {0: value}):
            return prefix_text(args[1], args[2])
        return str(value)

    def ip(self, name: str) -> str:
        from .datatypes import ip_text

        value = self.values[name]
        if isinstance(value, int):
            return ip_text(value)
        for args in self.theory.lookup("hasIpValue_ipv4", {0: value}):
            return ip_text(args[1])
        return str(value)

    def eval(self, expr: z3.ExprRef) -> Any:
        model = self.model if self.model is not None else self.theory.model()
        return model.eval(expr, model_completion=True)

    def holds(self, expr: z3.BoolRef) -> bool:
        return z3.is_true(self.eval(expr))
