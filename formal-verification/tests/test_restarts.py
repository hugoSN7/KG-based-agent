"""A query that runs out of its budget of Z3 resource units is asked again with another seed."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
import z3

from fol_fixtures import requires_ontology, write_kg
from kgfv.logic import prove
from kgfv.logic.prove import RESTARTS, Prover
from kgfv.logic.run import verify_kg
from kgfv.model import ValidationResult
from test_hld_compliance import COMPLIANT
from test_parallel import REPRESENTATIVE, verdicts

BUDGET = 1000
CANCELED = (z3.unknown, "canceled")
OUT_OF_UNITS = (z3.unknown, "max. resource limit exceeded")
SAT = (z3.sat, "")


class ScriptedSolver:
    """Answers from a script of (result, reason) and records the parameters in force at each check."""

    def __init__(self, answers):
        self.answers = list(answers)
        self.params = {}
        self.checks = []

    def add(self, *_):
        pass

    def set(self, name, value):
        self.params[name] = value

    def check(self, *_):
        self.checks.append(dict(self.params))
        self.answer = self.answers.pop(0)
        return self.answer[0]

    def reason_unknown(self):
        return self.answer[1]

    def model(self):
        return "the model"


def scripted(monkeypatch, answers, budget=BUDGET):
    monkeypatch.setattr(prove, "FIRST_BUDGET", budget)
    solver = ScriptedSolver(answers)
    return Prover(SimpleNamespace(T=SimpleNamespace(solver=lambda timeout_ms: solver))), solver


def test_an_answer_within_the_budget_leaves_the_seed_alone(monkeypatch):
    prover, solver = scripted(monkeypatch, [SAT])
    assert prover._decide() == z3.sat
    assert solver.checks == [{"rlimit": BUDGET}]
    assert solver.params == {"rlimit": BUDGET}
    assert prover.model == "the model"


def test_a_query_out_of_budget_gets_another_seed_and_twice_the_budget(monkeypatch):
    prover, solver = scripted(monkeypatch, [CANCELED, OUT_OF_UNITS, SAT])
    assert prover._decide() == z3.sat
    assert [(c["rlimit"], c.get("random_seed")) for c in solver.checks] == [(BUDGET, None), (2 * BUDGET, 1), (4 * BUDGET, 2)]
    assert prover.model == "the model" and prover.reason == ""


def test_the_next_query_starts_from_the_first_budget_and_seed(monkeypatch):
    prover, solver = scripted(monkeypatch, [CANCELED, SAT, SAT])
    prover._decide()
    prover._decide()
    assert (solver.checks[-1]["rlimit"], solver.checks[-1]["random_seed"]) == (BUDGET, 0)


def test_the_last_attempt_has_no_budget_and_its_failure_is_reported(monkeypatch):
    prover, solver = scripted(monkeypatch, [CANCELED] * (RESTARTS + 1))
    assert prover._decide() == z3.unknown
    assert [c["rlimit"] for c in solver.checks] == [BUDGET * 2**i for i in range(RESTARTS)] + [0]
    assert prover.reason == "canceled" and prover.model is None


@pytest.mark.parametrize("reason", ["timeout", "(incomplete quantifiers)"])
def test_only_an_exhausted_budget_is_asked_again(monkeypatch, reason):
    prover, solver = scripted(monkeypatch, [(z3.unknown, reason)])
    assert prover._decide() == z3.unknown
    assert len(solver.checks) == 1
    assert prover.reason == reason


def test_a_zero_budget_turns_restarts_off(monkeypatch):
    prover, solver = scripted(monkeypatch, [CANCELED], budget=0)
    assert prover._decide() == z3.unknown
    assert solver.checks == [{"rlimit": 0}]


def pigeons(pigeons_count: int, holes: int) -> z3.BoolRef:
    p = [[z3.Bool(f"p_{i}_{j}") for j in range(holes)] for i in range(pigeons_count)]
    placed = [z3.Or(row) for row in p]
    alone = [z3.Or(z3.Not(p[a][j]), z3.Not(p[b][j])) for j in range(holes) for a in range(pigeons_count) for b in range(a + 1, pigeons_count)]
    return z3.And(*placed, *alone)


@pytest.mark.parametrize("formula, expected", [(pigeons(6, 5), z3.unsat), (pigeons(5, 5), z3.sat)])
def test_z3_gives_the_same_answer_after_restarts(monkeypatch, formula, expected):
    checks = []

    class Counting(z3.Solver):
        def check(self, *assumptions):
            checks.append(1)
            return super().check(*assumptions)

    monkeypatch.setattr(prove, "FIRST_BUDGET", 1)
    prover = Prover(SimpleNamespace(T=SimpleNamespace(solver=lambda timeout_ms: Counting())))
    assert prover.check(formula) == expected
    assert len(checks) > 1


@requires_ontology
def test_the_compliant_campus_gets_the_same_verdicts_when_queries_restart(tmp_path, monkeypatch):
    kg = write_kg(tmp_path, COMPLIANT)

    def run(budget):
        monkeypatch.setattr(prove, "FIRST_BUDGET", budget)
        result = ValidationResult()
        return verdicts(result, verify_kg(kg, result, explain=False, only=REPRESENTATIVE))

    assert run(2000) == run(0)
