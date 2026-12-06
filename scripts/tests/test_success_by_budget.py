"""What a shorter budget would have kept, read from records written the way the judge writes them."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location("success_by_budget", REPO / "scripts" / "success_by_budget.py")
success_by_budget = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(success_by_budget)

VALIDATE = {"operation": "execute_validation", "ok": True, "duration_seconds": 60.0,
            "arguments": {"checks": [{"type": "public_success_criteria"}]}}


def record(scenario: str, *, success: bool, elapsed: float, turns: list[dict], operations: list[dict],
           status: str = "completed", created_at: str = "2026-11-15T00:00:00+00:00") -> dict:
    return {"status": status, "created_at": created_at, "scenario": {"id": scenario},
            "metrics": {"success": success},
            "sut_result": {"ani_operations": operations,
                           "execution": {"elapsed_seconds": elapsed, "budget_seconds": 3600,
                                         "model_turns": turns}}}


def write(cell: Path, name: str, document: dict) -> None:
    (cell / "records").mkdir(parents=True, exist_ok=True)
    (cell / "records" / f"{name}.json").write_text(json.dumps(document), encoding="utf-8")


def test_the_timeline_adds_turns_then_their_operations_and_skips_nested_ones():
    nested = {"operation": "get_running_config", "source": "apply_evidence_refresh", "duration_seconds": 5.0}
    apply = {"operation": "apply_graph_to_network", "ok": True, "duration_seconds": 20.0}
    document = record("s", success=True, elapsed=200.0,
                      turns=[{"seconds": 10.0, "operations": [1, 2]}, {"seconds": 30.0, "operations": [3]}],
                      operations=[nested, apply, VALIDATE])
    assert success_by_budget.operation_ends(document) == [10.0, 30.0, 120.0]
    assert success_by_budget.first_passing_check(document) == 120.0


def test_a_check_that_failed_or_named_no_public_criterion_is_not_a_passing_one():
    icmp = {**VALIDATE, "arguments": {"checks": [{"type": "icmp", "source": "a", "destination_ip": "b"}]}}
    failed = {**VALIDATE, "ok": False}
    refused = {**VALIDATE, "dispatched": False}
    document = record("s", success=False, elapsed=100.0, turns=[{"seconds": 1.0, "operations": [1, 2, 3]}],
                      operations=[icmp, failed, refused])
    assert success_by_budget.first_passing_check(document) is None


def test_the_table_counts_by_conclusion_and_by_first_passing_check(tmp_path):
    cell = tmp_path / "model" / "lab" / "subject" / "high"
    write(cell, "fast", record("a", success=True, elapsed=600.0,
                               turns=[{"seconds": 500.0, "operations": [1]}], operations=[VALIDATE]))
    write(cell, "slow", record("b", success=True, elapsed=3000.0,
                               turns=[{"seconds": 2000.0, "operations": [1]}], operations=[VALIDATE]))
    # Repaired by its own check at 31 min and never concluded: a check, not a success.
    write(cell, "cut", record("c", success=False, elapsed=3600.0,
                              turns=[{"seconds": 1800.0, "operations": [1]}], operations=[VALIDATE]))
    # The judge did not complete the first run of d; the completed one is the episode.
    write(cell, "d-first", record("d", success=True, elapsed=60.0, status="failed",
                                  turns=[{"seconds": 1.0, "operations": [1]}], operations=[VALIDATE]))
    write(cell, "d", record("d", success=False, elapsed=900.0, turns=[], operations=[],
                            created_at="2026-11-15T01:00:00+00:00"))

    text = success_by_budget.table(tmp_path, [15, 30, 45, 60])

    # a concluded at 10 min, b at 50; their checks ended at 9 and 34 min, c's at 31.
    assert "| `model/lab/subject/high` | 4 | 1 | 1 | 1 | 2 | 1 | 1 | 3 | 3 |" in text
