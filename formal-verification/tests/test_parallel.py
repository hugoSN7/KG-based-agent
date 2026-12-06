"""``verify_kg(jobs=N)``: the verdicts of one process, and no worker left behind."""

from __future__ import annotations

import json
import multiprocessing
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from fol_fixtures import requires_ontology, write_kg
from kgfv.cli import main as kgfv_main
from kgfv.logic import parallel
from kgfv.logic.parallel import WorkerFailed, partition
from kgfv.logic.run import verify_kg
from kgfv.model import ValidationResult
from test_hld_compliance import COMPLIANT, MUTATIONS, build

HEAVY = "HLD_DZF_USER_TO_DMZ_BOTH_FW"
DNS = "DHCP_DNS_UNREACHABLE"
# Enough for the split (both heavy rules), a violated rule and a passing one, at a fraction of the 34 rules' cost.
REPRESENTATIVE = {HEAVY, DNS, "DP_FORWARDING_LOOP", "HLD_P1_MGMT_CONTROLLED", "HLD_P1_DEFAULT_DENY"}
NO_FIREWALL = """
:c1 a :PhysicalChassis ; rdfs:label "a" .
:p1 a :L1Interface ; :belongsTo :c1 .
"""
TASKS = [("A", "a1"), (HEAVY, "other"), (HEAVY, "delivered"), (HEAVY, "dmz-firewall-refuses"), (DNS, "dns-reached"), ("B", "b1")]


@pytest.mark.parametrize(
    "jobs, expected",
    [
        (1, [TASKS]),
        (2, [[(HEAVY, "dmz-firewall-refuses")], [t for t in TASKS if t[1] != "dmz-firewall-refuses"]]),
        (3, [[(HEAVY, "dmz-firewall-refuses")], [(HEAVY, "delivered")], [("A", "a1"), (HEAVY, "other"), (DNS, "dns-reached"), ("B", "b1")]]),
        (4, [[(HEAVY, "dmz-firewall-refuses")], [(HEAVY, "delivered")], [(DNS, "dns-reached")], [("A", "a1"), (HEAVY, "other"), ("B", "b1")]]),
    ],
)
def test_partition_isolates_the_heavy_clauses_one_more_with_each_job(jobs, expected):
    assert partition(TASKS, jobs) == expected


def test_partition_has_no_empty_group_and_ignores_extra_jobs():
    assert partition([("A", "a1")], 4) == [[("A", "a1")]]
    assert partition([], 4) == []
    assert partition(TASKS, 9) == partition(TASKS, 4)


def verdicts(result: ValidationResult, run) -> dict:
    """What must not depend on the number of processes. Not the finding messages: a counterexample
    is one Z3 model among others."""
    return {
        "records": {
            rule_id: (record.status, record.applicable, record.reason, len(record.findings),
                      [(o.clause.name, o.clause.severity, o.status, o.vacuous, o.truncated, len(o.witnesses)) for o in record.outcomes])
            for rule_id, record in run.records.items()
        },
        "finding_rules": [(f.rule_id, f.severity) for f in result.findings],
        "counterexample_rules": [c.rule_id for c in result.counterexamples],
        "passed": result.passed_checks,
    }


def formulas(result: ValidationResult) -> dict:
    """The printed formulas, without the counters of Z3's fresh constants."""
    return {(rule_id, clause["name"]): re.sub(r"!\d+", "!", clause["formula"])
            for rule_id, rule in result.analysis["fol"]["rules"].items() for clause in rule["clauses"]}


def both(kg_dir: Path, jobs: int, **options):
    sequential, parallel_result = ValidationResult(), ValidationResult()
    one = verify_kg(kg_dir, sequential, **options)
    many = verify_kg(kg_dir, parallel_result, jobs=jobs, **options)
    return (sequential, one), (parallel_result, many)


@requires_ontology
@pytest.mark.parametrize("jobs", [2, 4])
def test_the_compliant_campus_gets_the_same_verdicts(tmp_path, jobs):
    (r1, one), (r2, many) = both(write_kg(tmp_path, COMPLIANT), jobs, explain=False, only=REPRESENTATIVE)
    assert verdicts(r1, one) == verdicts(r2, many)
    assert list(many.records) == list(one.records)
    # A device list decided while printing would change these, not the verdicts.
    assert formulas(r1) == formulas(r2)


@requires_ontology
def test_rules_that_do_not_apply_are_reported_as_in_one_process(tmp_path):
    (r1, one), (r2, many) = both(write_kg(tmp_path, NO_FIREWALL), 4, explain=False)
    assert {record.status for rule, record in many.records.items() if rule.startswith("HLD_")} == {"info"}
    assert verdicts(r1, one) == verdicts(r2, many)
    assert list(many.records) == list(one.records)


@requires_ontology
@pytest.mark.parametrize("index", range(0, len(MUTATIONS), 22))
def test_a_mutated_campus_gets_the_same_verdicts(tmp_path, index):
    rule_id, _, edits, removed = MUTATIONS[index]
    (r1, one), (r2, many) = both(write_kg(tmp_path, build(edits, removed)), 4, explain=False, only=REPRESENTATIVE | {rule_id})
    assert verdicts(r1, one) == verdicts(r2, many)


@requires_ontology
def test_explanations_come_back_from_the_workers(tmp_path):
    """Not compared with one process's: an unsat core is not unique, and one process gives another on a second run."""
    rule_id, _, edits, removed = next(m for m in MUTATIONS if m[1] == "fail")
    only = {rule_id, "DP_FORWARDING_LOOP", "HLD_P1_MGMT_CONTROLLED"}
    (r1, one), (r2, many) = both(write_kg(tmp_path, build(edits, removed)), 4, explain=True, only=only)
    assert verdicts(r1, one) == verdicts(r2, many)
    facts = [fact for record in many.records.values() for outcome in record.outcomes for fact in outcome.checked]
    assert facts and all(isinstance(fact, tuple) and len(fact) == 3 for fact in facts)


@requires_ontology
def test_only_restricts_the_rules_decided(tmp_path):
    only = {HEAVY, "DP_FORWARDING_LOOP"}
    (r1, one), (r2, many) = both(write_kg(tmp_path, COMPLIANT), 4, explain=False, only=only)
    assert set(many.records) == only
    assert verdicts(r1, one) == verdicts(r2, many)


@requires_ontology
def test_the_command_writes_the_same_reports(tmp_path):
    kg_dir = write_kg(tmp_path, COMPLIANT)
    outs = {}
    for jobs in (1, 4):
        outs[jobs] = tmp_path / f"out{jobs}"
        assert kgfv_main(["verify", "--kg-dir", str(kg_dir), "--out", str(outs[jobs]), "--no-explain", "--jobs", str(jobs),
                          "--only", ",".join(sorted(REPRESENTATIVE))]) == 0
    files = {jobs: sorted(str(p.relative_to(out)) for p in out.rglob("*") if p.is_file()) for jobs, out in outs.items()}
    assert files[1] == files[4]
    checks = {jobs: json.loads((out / "checks.json").read_text()) for jobs, out in outs.items()}
    project = lambda rows: [(c["rule_id"], c["status"], c["finding_count"]) for c in rows]  # noqa: E731
    assert project(checks[1]) == project(checks[4])


def test_jobs_out_of_range_is_refused(tmp_path, capsys):
    with pytest.raises(SystemExit):
        kgfv_main(["verify", "--kg-dir", str(tmp_path), "--out", str(tmp_path / "o"), "--jobs", "5"])
    assert "--jobs" in capsys.readouterr().err


# ---------------------------------------------------------------------- #
# Worker targets: spawn imports them by name, so they live at module level.
def _exit_or_sleep(options, tasks, sender, parent):
    if tasks[0][0] == "die":
        os._exit(3)
    time.sleep(600)


def _report_pid_and_sleep(options, tasks, sender, parent):
    parallel._die_with_parent(parent)
    Path(options).write_text(str(os.getpid()), encoding="utf-8")
    time.sleep(600)


def test_a_worker_that_raises_fails_the_run_with_its_traceback(tmp_path):
    options = parallel.Options(tmp_path / "no-such-kg", None, "ground", 1000, False, True)
    with pytest.raises(WorkerFailed, match="Traceback"):
        parallel._in_processes(options, [[("A", "a1")]])


def test_a_worker_that_dies_fails_the_run_and_stops_the_others():
    started = time.monotonic()
    with pytest.raises(WorkerFailed, match="exit code 3"):
        parallel._in_processes(None, [[("sleep", "x")], [("die", "x")]], target=_exit_or_sleep)
    assert time.monotonic() - started < 60
    assert multiprocessing.active_children() == []


def _gone(pid: int) -> bool:
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0]
    except OSError:
        return True
    return state == "Z"


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="PR_SET_PDEATHSIG is Linux's")
def test_a_worker_does_not_outlive_a_killed_parent(tmp_path):
    pid_file = tmp_path / "worker.pid"
    script = (
        f"import sys; sys.path[:0] = {sys.path!r}\n"
        "if __name__ == '__main__':\n"
        "    import test_parallel\n"
        "    from kgfv.logic import parallel\n"
        f"    parallel._in_processes({str(pid_file)!r}, [[('sleep', 'x')]], target=test_parallel._report_pid_and_sleep)\n"
    )
    parent = subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + 60
        while not (pid_file.exists() and pid_file.read_text()) and time.monotonic() < deadline:
            time.sleep(0.2)
        worker = int(pid_file.read_text())
        assert not _gone(worker)
        parent.send_signal(signal.SIGKILL)
        parent.wait()
        deadline = time.monotonic() + 20
        while not _gone(worker) and time.monotonic() < deadline:
            time.sleep(0.2)
        assert _gone(worker)
    finally:
        parent.kill()
        parent.wait()
