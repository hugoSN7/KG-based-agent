"""Decide the first-order rules of one KG in several processes: ``kgfv verify --jobs N``.

``verify_kg`` does everything but the rules' queries as usual: translation,
consistency, integrity constraints, roles. The clauses are then split into at
most four fixed groups (``partition``), each decided by a process of its own.
A worker repeats the translation and the roles (about 7 s on campus_medium).

Processes, because every formula lives in Z3's global context, which is not
thread-safe. ``spawn``, because Z3 keeps timer threads a forked child would not
have.

A worker sends back plain data (``Decision``): a ``ClauseOutcome`` holds Z3
objects and the clause's lambdas, which do not cross a process boundary, so
messages and counterexamples are rendered in the worker. The parent builds its
own clauses and assembles the records clause by clause in the sequential order,
which leaves the reports and the SMT-LIB export as they are after one process.

A worker that fails fails the run, and nothing is reported. The status ``error``
would say that Z3 did not decide a rule, which is a verdict about the query.
"""

from __future__ import annotations

import ctypes
import importlib
import multiprocessing
import os
import signal
import sys
import traceback
from dataclasses import dataclass
from multiprocessing.connection import Connection, wait
from pathlib import Path
from typing import Any, Callable, Sequence

from ..catalog import SEVERITY_RANK
from ..model import Counterexample, Finding, ValidationResult
from .dsl import RULES, Clause, RuleSpec, Witness
from .network import Network
from .ontology import Catalog, load_ontology
from .prove import ClauseOutcome, Prover
from .run import RULE_ORDER, FolRun, RuleRecord, _resolve_roles, _run_rule
from .signature import build_signature
from .theory import Theory

Task = tuple[str, str]  # (rule id, clause name)

# What gets a process of its own, one more entry with each job; the last process
# decides everything else. None is every clause of the rule. These clauses take
# most of the first-order time on the campus labs, the first alone about half,
# so more than four processes gains nothing. The split is fixed rather than a
# queue because Z3's time on a clause depends on what its process decided before
# (53 s or 276 s for the first one, on one graph): a queue would change that
# history from one run to the next.
ISOLATED: tuple[tuple[str, str | None], ...] = (
    ("HLD_DZF_USER_TO_DMZ_BOTH_FW", "dmz-firewall-refuses"),
    ("HLD_DZF_USER_TO_DMZ_BOTH_FW", "delivered"),
    ("DHCP_DNS_UNREACHABLE", None),
)
MAX_JOBS = len(ISOLATED) + 1
PR_SET_PDEATHSIG = 1


class WorkerFailed(RuntimeError):
    """A process deciding clauses raised or died: the run has no verdict."""


@dataclass(frozen=True)
class Options:
    """What a worker needs to rebuild the run."""

    kg_dir: Path
    catalog: Catalog | None
    mode: str
    timeout_ms: int
    explain: bool
    validation_axioms: bool


@dataclass
class Decision:
    """One clause decided in a worker."""

    status: str
    vacuous: bool
    truncated: bool
    seconds: float
    error: str
    checked: list[tuple[str, str, str]]
    witnesses: list[tuple[dict[str, Any], dict[str, Any] | None]]
    rule_findings: list[dict[str, Any]]
    findings: list[Finding]
    counterexamples: list[Counterexample]


def partition(tasks: Sequence[Task], jobs: int) -> list[list[Task]]:
    """The groups for ``jobs`` processes, tasks in their given order, none empty."""
    isolated = ISOLATED[: max(jobs, 1) - 1]
    groups: list[list[Task]] = [[] for _ in range(len(isolated) + 1)]
    for task in tasks:
        index = next((i for i, (rule, clause) in enumerate(isolated) if task[0] == rule and clause in (None, task[1])), len(isolated))
        groups[index].append(task)
    return [group for group in groups if group]


def _with_clauses(spec: RuleSpec, clauses: list[Clause]) -> RuleSpec:
    return RuleSpec(spec.rule_id, spec.requires, lambda _network: clauses, spec.doc)


# ---------------------------------------------------------------------- #
# In a worker.
def _die_with_parent(parent: int) -> None:
    """Have the kernel kill this process when the one that started it dies. A
    query may run for the whole rule timeout, so a killed ``kgfv`` would
    otherwise leave its workers running."""
    if sys.platform.startswith("linux"):
        ctypes.CDLL(None, use_errno=True).prctl(PR_SET_PDEATHSIG, int(signal.SIGKILL), 0, 0, 0)
    if os.getppid() != parent:  # it died before the call above
        os._exit(1)


def _decide_clause(run: FolRun, spec: RuleSpec, clause: Clause) -> Decision:
    local = ValidationResult()
    record = _run_rule(run, _with_clauses(spec, [clause]), local)
    outcome = record.outcomes[0]
    return Decision(
        status=outcome.status,
        vacuous=outcome.vacuous,
        truncated=outcome.truncated,
        seconds=outcome.seconds,
        error=outcome.error,
        checked=outcome.checked,
        witnesses=[(w.values, w.packet) for w in outcome.witnesses],
        rule_findings=record.findings,
        findings=local.findings,
        counterexamples=local.counterexamples,
    )


def _decide(options: Options, tasks: list[Task]) -> dict[Task, Decision]:
    importlib.import_module("kgfv.rules")  # registers every rule
    onto = load_ontology(options.kg_dir, options.catalog, validation=options.validation_axioms)
    signature = build_signature(onto)
    theory = Theory(onto, signature)
    network = Network(theory, options.mode)
    prover = Prover(network, timeout_ms=options.timeout_ms, explain=options.explain)
    run = FolRun(onto, signature, theory, network, prover, True, [], [], {}, {}, {})
    _resolve_roles(run)
    built: dict[str, dict[str, Clause]] = {}
    decided: dict[Task, Decision] = {}
    for rule_id, name in tasks:
        spec = RULES[rule_id]
        if rule_id not in built:
            built[rule_id] = {clause.name: clause for clause in spec.build(network)}
        decided[rule_id, name] = _decide_clause(run, spec, built[rule_id][name])
    return decided


def _worker(options: Options, tasks: list[Task], sender: Connection, parent: int) -> None:
    _die_with_parent(parent)
    try:
        message = ("ok", _decide(options, tasks))
    except BaseException:  # noqa: BLE001 -- whatever stopped it, the parent has to know
        message = ("error", traceback.format_exc())
    sender.send(message)
    sender.close()


# ---------------------------------------------------------------------- #
# In the parent.
def _in_processes(options: Any, groups: Sequence[list[Task]], target: Callable[..., None] = _worker) -> dict[Task, Decision]:
    """One process per group. The first failure stops the others."""
    context = multiprocessing.get_context("spawn")
    running: dict[Connection, tuple[Any, list[Task]]] = {}
    started = []
    try:
        for group in groups:
            receiver, sender = context.Pipe(duplex=False)
            process = context.Process(target=target, args=(options, group, sender, os.getpid()))
            process.start()
            sender.close()  # the worker holds the only write end: its death is an EOF here
            running[receiver] = (process, group)
            started.append(process)
        decided: dict[Task, Decision] = {}
        while running:
            for receiver in wait(list(running)):
                process, group = running.pop(receiver)
                try:
                    kind, payload = receiver.recv()
                except EOFError:
                    process.join()
                    raise WorkerFailed(f"a worker died (exit code {process.exitcode}) deciding {group}") from None
                if kind != "ok":
                    raise WorkerFailed(payload)
                decided.update(payload)
        return decided
    finally:
        for process, _ in running.values():
            process.kill()
        for process in started:
            process.join()


def _assemble(run: FolRun, rule_id: str, clauses: list[Clause], decided: dict[Task, Decision], result: ValidationResult) -> RuleRecord:
    """The rule's record and its findings, clause by clause (as ``_run_rule``)."""
    record = RuleRecord(rule_id, "pass", True)
    for clause in clauses:
        decision = decided[rule_id, clause.name]
        witnesses = [Witness(rule_id, clause.name, values, packet, run.theory) for values, packet in decision.witnesses]
        record.outcomes.append(ClauseOutcome(
            rule_id, clause, decision.status, witnesses=witnesses, vacuous=decision.vacuous, truncated=decision.truncated,
            seconds=decision.seconds, error=decision.error, checked=decision.checked,
        ))
        record.findings.extend(decision.rule_findings)
        record.seconds += decision.seconds
        result.findings.extend(decision.findings)
        result.counterexamples.extend(decision.counterexamples)
    severities = [f["severity"] for f in record.findings]
    if severities:
        record.status = max(severities, key=lambda s: SEVERITY_RANK.get(s, 0))
    else:
        result.pass_check()
    record.seconds = round(record.seconds, 3)
    return record


def _fill_device_lists(network: Network) -> None:
    """Have ``Network`` decide the device lists a printed formula reads (the rules
    unfolding a path over firewalls and egresses). Deciding a clause fills them;
    the parent decides none, and printing runs in the symbolic view, where these
    enumerations would range over uninterpreted symbols: wrong lists, slowly."""
    network.firewalls()
    network.filtering_devices()
    for device in network.T.members("PhysicalChassis"):
        network.egresses_of(device)


def decide_rules(run: FolRun, result: ValidationResult, options: Options, only: set[str] | None, jobs: int) -> dict[str, RuleRecord]:
    """Every rule's record, in rule order, its clauses decided in up to ``jobs`` processes."""
    _fill_device_lists(run.network)
    rule_ids = [rule_id for rule_id in RULE_ORDER if only is None or rule_id in only]
    inapplicable: dict[str, tuple[RuleRecord, ValidationResult]] = {}
    clauses: dict[str, list[Clause]] = {}
    for rule_id in rule_ids:
        spec = RULES[rule_id]
        # Without clauses _run_rule only says whether the rule applies, and why not.
        probe = ValidationResult()
        record = _run_rule(run, _with_clauses(spec, []), probe)
        if record.applicable:
            clauses[rule_id] = spec.build(run.network)
        else:
            inapplicable[rule_id] = (record, probe)
    tasks = [(rule_id, clause.name) for rule_id, built in clauses.items() for clause in built]
    decided = _in_processes(options, partition(tasks, jobs))
    records: dict[str, RuleRecord] = {}
    for rule_id in rule_ids:
        if rule_id in inapplicable:
            records[rule_id], probe = inapplicable[rule_id]
            result.findings.extend(probe.findings)
        else:
            records[rule_id] = _assemble(run, rule_id, clauses[rule_id], decided, result)
    return records
