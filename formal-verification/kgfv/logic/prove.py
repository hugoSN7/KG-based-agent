"""Z3 decides every clause against the theory; counterexamples become findings.

For a clause with outer variables x̄ (``dsl.Clause``), the variables become
fresh constants c̄ (explicit Skolemization) and Z3 is asked for a model of

* ``never``:  Δ ∧ C̄(c̄) ∧ guard(c̄) ∧ bad(c̄, h, w̄)
* ``always``: Δ ∧ C̄(c̄) ∧ guard(c̄) ∧ ¬ok(c̄, h)

(the definitions are unfolded into the query, see ``dsl.Definition``). UNSAT
proves the clause (PASS). SAT gives a counterexample; it is blocked (c̄ ≠ its
values) and the query repeated, so that every violating tuple is reported. An
``exists`` clause ∀x̄. guard → ∃ȳ. body is decided tuple by tuple: the tuples
satisfying the guard are enumerated and each must make ``body`` satisfiable.
A clause whose guard no tuple satisfies holds vacuously, which is reported. A
solver timeout is an error, never a PASS.

Explanations use a second solver in which every KG fact has a selector: the
unsat core of a proof is the set of facts it used (``checked``); for a
counterexample, the core of ¬violation is the set of facts that make it one.
"""

from __future__ import annotations

import contextlib
import time
from dataclasses import dataclass, field
from typing import Any, Sequence

import z3

from . import datatypes
from .dsl import Clause, Logic, Packet, Witness

PREFERRED_PROTOCOLS = (6, 17, 1)

# Z3's time on one query depends on the order of its search: on a campus_medium
# graph, the same query took 204 s with one random seed and 1.4 s with another.
# So a query that spends its budget is asked again with another seed and twice
# the budget, RESTARTS times, and then without a budget, the timeout alone
# bounding it. The answer does not depend on the seed, only the model a
# counterexample quotes does. The budget is in Z3's resource units, not in
# seconds, so that which queries restart does not depend on the host's load.
# Every query of 20 campus_medium graphs that was answered at the first attempt
# took less than 15 million units (about 5 s). Zero turns restarts off.
FIRST_BUDGET = 15_000_000
RESTARTS = 6
OUT_OF_BUDGET = ("canceled", "max. resource limit exceeded")


@dataclass
class ClauseOutcome:
    rule_id: str
    clause: Clause
    status: str  # pass | violated | error
    formula: z3.BoolRef | None = None
    query: z3.BoolRef | None = None
    witnesses: list[Witness] = field(default_factory=list)
    vacuous: bool = False
    truncated: bool = False
    seconds: float = 0.0
    error: str = ""
    checked: list[tuple[str, str, str]] = field(default_factory=list)


@dataclass
class _Built:
    xs: list[z3.ExprRef]
    h: Packet | None
    ws: list[z3.ExprRef]
    extra: list[z3.ExprRef]
    guard: z3.BoolRef
    query: z3.BoolRef
    formula: z3.BoolRef
    ys: list[z3.ExprRef] = field(default_factory=list)


def _split(result: Any) -> tuple[list[z3.ExprRef], z3.BoolRef]:
    """A clause callable returns a formula, or (existential variables, formula)."""
    if isinstance(result, tuple):
        extra, formula = result
        return list(extra), formula
    return [], result


def _exists(xs: Sequence[z3.ExprRef], body: z3.BoolRef) -> z3.BoolRef:
    return z3.Exists(list(xs), body) if xs else body


def _forall(xs: Sequence[z3.ExprRef], body: z3.BoolRef) -> z3.BoolRef:
    return z3.ForAll(list(xs), body) if xs else body


class Prover:
    def __init__(
        self,
        logic: Logic,
        extra_axioms: Sequence[z3.BoolRef] = (),
        max_witnesses: int = 50,
        timeout_ms: int = 300_000,
        explain: bool = True,
    ) -> None:
        self.L = logic
        self.T = logic.T
        self.extra = list(extra_axioms)
        self.max_witnesses = max_witnesses
        self.timeout_ms = timeout_ms
        self.explain = explain
        # Definitions are unfolded into the queries (dsl.Definition): the
        # solver holds the theory and the role bindings only.
        self.model: z3.ModelRef | None = None
        self.reason = ""
        self._explainer: z3.Solver | None = None
        self._selectors: dict[str, Any] = {}
        self.first_budget = FIRST_BUDGET
        self.reset()

    def reset(self) -> None:
        """A fresh solver holding Δ and the role bindings: a long-lived solver
        slows down as it accumulates learnt state."""
        self.solver = self.T.solver(self.timeout_ms)
        self.solver.set("rlimit", self.first_budget)
        self.solver.add(*self.extra)

    def add(self, *axioms: z3.BoolRef) -> None:
        self.extra.extend(axioms)
        self.solver.add(*axioms)
        if self._explainer is not None:
            self._explainer.add(*axioms)

    # ------------------------------------------------------------------ #
    def check(self, *constraints: z3.BoolRef) -> z3.CheckSatResult:
        """Satisfiability of Δ ∧ constraints. Each query lives in its own scope,
        so the solver does not keep it (and grow) once answered; the model or
        the reason for an unknown is kept in ``model`` / ``reason``."""
        with self.scope(*constraints):
            return self._decide()

    @contextlib.contextmanager
    def scope(self, *constraints: z3.BoolRef):
        """Δ ∧ constraints for a series of checks (``_decide``): the instances
        of Δ's axioms Z3 makes for the query are kept between them."""
        self.solver.push()
        try:
            self.solver.add(*constraints)
            yield
        finally:
            self.solver.pop()

    def _decide(self, *assumptions: z3.BoolRef) -> z3.CheckSatResult:
        """The solver's answer, the query restarted as long as it runs out of budget (FIRST_BUDGET)."""
        result = self.solver.check(*assumptions)
        budget, seed = self.first_budget, 0
        while budget and result == z3.unknown and self.solver.reason_unknown() in OUT_OF_BUDGET:
            seed += 1
            budget = budget * 2 if seed < RESTARTS else 0
            self.solver.set("random_seed", seed)
            self.solver.set("rlimit", budget)
            result = self.solver.check(*assumptions)
        self.model = self.solver.model() if result == z3.sat else None
        self.reason = self.solver.reason_unknown() if result == z3.unknown else ""
        if seed:
            self.solver.set("random_seed", 0)
            self.solver.set("rlimit", self.first_budget)
        return result

    def satisfiable(self, formula: z3.BoolRef) -> bool:
        result = self.check(formula)
        if result == z3.unknown:
            raise TimeoutError(self.reason)
        return result == z3.sat

    def members(self, predicate: Any, cls: str) -> list[str]:
        """The members of ``cls`` satisfying a unary predicate (one query each)."""
        return [name for name in self.T.members(cls) if self.satisfiable(predicate(self.T.const[name]))]

    # ------------------------------------------------------------------ #
    def build(self, clause: Clause, symbolic: bool = False) -> _Built:
        L = self.L
        with (L.symbolic_view() if symbolic else contextlib.nullcontext()):
            xs = [L.fresh(name, kind) for name, kind in clause.over]
            h = L.packet() if clause.packet else None
            args = list(xs) + ([h] if h is not None else [])
            guard = z3.And(*L._guard(clause.over, xs), *([clause.guard(*args)] if clause.guard else []))
            dom = [L.dom(h)] if h is not None else []
            bound = list(xs) + (list(h) if h is not None else [])
            if clause.shape == "never":
                ws = [L.fresh(name, kind) for name, kind in clause.some]
                extra, bad = _split(clause.never(*args, *ws))
                query = z3.And(guard, *L._guard(clause.some, ws), *dom, bad)
                formula = z3.Not(_exists(bound + ws + extra, query))
                return _Built(xs, h, ws, extra, guard, query, formula)
            if clause.shape == "always":
                extra, ok = _split(clause.always(*args))
                ok = _exists(extra, ok)
                query = z3.And(guard, *dom, z3.Not(ok))
                formula = _forall(bound, z3.Implies(z3.And(guard, *dom), ok))
                return _Built(xs, h, [], [], guard, query, formula)
            if not symbolic:
                # Decided tuple by tuple (_run_exists): the formula over symbolic
                # arguments is only printed and exported.
                return _Built(xs, h, [], [], guard, guard, None)
            condition = guard
            if clause.when is not None:
                zs, cond = clause.when(*args)
                condition = z3.And(guard, _exists(zs, cond))
            ys, body = clause.exists(*args)
            formula = _forall(bound, z3.Implies(condition, _exists(ys, body)))
            return _Built(xs, h, [], [], guard, condition, formula, list(ys))

    def run(self, rule_id: str, clause: Clause) -> ClauseOutcome:
        start = time.perf_counter()
        outcome = ClauseOutcome(rule_id, clause, "pass")
        try:
            built = self.build(clause)
            outcome.query, outcome.formula = built.query, built.formula
            if clause.shape == "exists":
                self._run_exists(outcome, built)
            else:
                block_vars = list(built.xs) + (list(built.ws) if clause.block_some else [])
                self._enumerate(outcome, built, block_vars)
                if not outcome.witnesses and outcome.status == "pass":
                    dom = [self.L.dom(built.h)] if built.h is not None else []
                    outcome.vacuous = self.check(z3.And(built.guard, *dom)) == z3.unsat
                    if self.explain:
                        outcome.checked = self._core(self._kept(clause).query)
        except TimeoutError as exc:
            outcome.status = "error"
            outcome.error = f"solver gave up: {exc}"
        outcome.seconds = round(time.perf_counter() - start, 3)
        return outcome

    def _enumerate(self, outcome: ClauseOutcome, built: _Built, block_vars: list[z3.ExprRef]) -> None:
        """Counterexamples one after the other, each blocked once found. The
        query stays in one scope and the blocking clauses are added to it, so
        each check starts from the previous one's instances."""
        clause = outcome.clause
        names = {name: x for (name, _), x in zip(clause.over, built.xs)}
        names.update({name: w for (name, _), w in zip(clause.some, built.ws)})
        preferred = z3.FreshBool("preferred")
        kept: _Built | None = None
        with self.scope(built.query):
            if built.h is not None:
                self.solver.add(z3.Implies(preferred, z3.Or(*[built.h.proto == p for p in PREFERRED_PROTOCOLS])))
            while True:
                result = self._decide()
                if result == z3.unknown:
                    outcome.status = "error"
                    outcome.error = f"solver gave up: {self.reason}"
                    return
                if result == z3.unsat:
                    return
                model = self.model
                # Prefer a tcp/udp/icmp witness: it reads better as evidence.
                if built.h is not None and self._decide(preferred) == z3.sat:
                    model = self.model
                witness = self._witness(outcome.rule_id, clause, model, built)
                outcome.witnesses.append(witness)
                outcome.status = "violated"
                if self.explain and len(outcome.witnesses) <= 5:
                    kept = kept or self._kept(clause)
                    witness.extra["evidence"] = self._core(z3.Not(self._pinned(kept, built, model)))
                if clause.block is not None:
                    self.solver.add(clause.block(witness, names))
                elif block_vars:
                    self.solver.add(z3.Or(*[v != model.eval(v, model_completion=True) for v in block_vars]))
                else:
                    return
                if len(outcome.witnesses) >= self.max_witnesses:
                    outcome.truncated = self._decide() == z3.sat
                    return

    def _run_exists(self, outcome: ClauseOutcome, built: _Built) -> None:
        clause = outcome.clause
        tuples: list[list[z3.ExprRef]] = []
        with self.scope(built.guard):
            while True:
                result = self._decide()
                if result == z3.unknown:
                    raise TimeoutError(self.reason)
                if result == z3.unsat:
                    break
                model = self.model
                values = [model.eval(x, model_completion=True) for x in built.xs]
                tuples.append(values)
                if not built.xs:
                    break
                self.solver.add(z3.Or(*[x != v for x, v in zip(built.xs, values)]))
        applicable = 0
        for values in tuples:
            if clause.when is not None:
                result = self.check(clause.when(*values)[1])
                if result == z3.unknown:
                    outcome.status = "error"
                    outcome.error = f"solver gave up: {self.reason}"
                    return
                if result == z3.unsat:
                    continue
            applicable += 1
            ys, body = clause.exists(*values)
            result = self.check(body)
            if result == z3.unknown:
                outcome.status = "error"
                outcome.error = f"solver gave up: {self.reason}"
                return
            if result == z3.unsat:
                names = {name: self._python(v) for (name, _), v in zip(clause.over, values)}
                witness = Witness(outcome.rule_id, clause.name, names, None, self.T, None,
                                  terms={name: v for (name, _), v in zip(clause.over, values)}, logic=self.L)
                if self.explain and len(outcome.witnesses) < 5:
                    with self.L.tracked_view():
                        _, kept_body = clause.exists(*values)
                    witness.extra["evidence"] = self._core(kept_body)
                outcome.witnesses.append(witness)
                outcome.status = "violated"
                if len(outcome.witnesses) >= self.max_witnesses:
                    outcome.truncated = True
                    return
        outcome.vacuous = applicable == 0

    # ------------------------------------------------------------------ #
    @staticmethod
    def _python(value: z3.ExprRef) -> Any:
        if z3.is_bv_value(value) or z3.is_int_value(value):
            return value.as_long()
        if z3.is_true(value) or z3.is_false(value):
            return z3.is_true(value)
        return str(value)

    def _witness(self, rule_id: str, clause: Clause, model: z3.ModelRef, built: _Built) -> Witness:
        terms = {name: model.eval(x, model_completion=True) for (name, _), x in zip(clause.over, built.xs)}
        terms.update({name: model.eval(w, model_completion=True) for (name, _), w in zip(clause.some, built.ws)})
        values = {name: self._python(t) for name, t in terms.items()}
        packet = None
        if built.h is not None:
            h = built.h
            proto = model.eval(h.proto, model_completion=True).as_long()
            packet = {
                "source_ip": datatypes.ip_text(model.eval(h.src, model_completion=True).as_long()),
                "destination_ip": datatypes.ip_text(model.eval(h.dst, model_completion=True).as_long()),
                "protocol": datatypes.PROTO_NAMES.get(proto, str(proto)),
                "port": model.eval(h.port, model_completion=True).as_long(),
            }
        witness = Witness(rule_id, clause.name, values, packet, self.T, model, terms=terms, logic=self.L)
        witness.extra["path"] = [model.eval(v, model_completion=True) for v in built.extra]
        return witness

    # ------------------------------------------------------------------ #
    def _kept(self, clause: Clause) -> _Built:
        """The clause rebuilt in the tracked view (``Logic.tracked_view``): the
        decided query has its atoms replaced by truth values, which leaves no
        fact for an unsat core to name."""
        with self.L.tracked_view():
            return self.build(clause)

    @staticmethod
    def _pinned(kept: _Built, built: _Built, model: z3.ModelRef) -> z3.BoolRef:
        """kept's query with its variables set to the values ``model`` gives the
        matching variables of ``built`` (the same clause, built twice)."""
        src = built.xs + built.ws + built.extra + (list(built.h) if built.h else [])
        dst = kept.xs + kept.ws + kept.extra + (list(kept.h) if kept.h else [])
        pins = [(d, model.eval(s, model_completion=True)) for s, d in zip(src, dst) if s.sort() == d.sort()]
        return z3.substitute(kept.query, *pins) if pins else kept.query

    def _core(self, formula: z3.BoolRef) -> list[tuple[str, str, str]]:
        """KG facts used to show ``formula`` unsatisfiable (empty if it is not)."""
        if self._explainer is None:
            axioms, self._selectors = self.T.tracked_axioms()
            self._explainer = z3.Solver()
            self._explainer.set("smt.macro_finder", True)
            self._explainer.set("timeout", min(self.timeout_ms, 30_000))
            self._explainer.add(*axioms, *self.extra)
        selectors = [sel for sel, _ in self._selectors.values()]
        self._explainer.push()
        try:
            self._explainer.add(formula)
            if self._explainer.check(*selectors) != z3.unsat:
                return []
            core = self._explainer.unsat_core()
        finally:
            self._explainer.pop()
        used: dict[tuple[str, str, str], None] = {}
        for item in core:
            entry = self._selectors.get(str(item))
            if entry is not None:
                used.setdefault(entry[1].triple, None)
        return list(used)
