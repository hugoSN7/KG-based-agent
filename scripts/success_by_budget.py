#!/usr/bin/env python3
"""What a shorter budget would have left of each cell, from the records alone.

    python3 scripts/success_by_budget.py reports/campaigns/main09 [--minutes 15,30,45,60] [--out FILE]

A cell is a directory holding `records/*.json` (in a campaign, `<model>/<lab>/<subject>/<wording>/`). One episode
per scenario: the record the judge completed (`status` "completed"), the latest one if there are several. A record
the judge did not complete is not an episode here.

For each budget B, two counts per cell:

- `success by B`: a success whose subject concluded within B seconds of its own clock (`execution.elapsed_seconds`).
  A success needs the subject's conclusion, so a budget of B would have kept exactly these, had the episode run the
  same way up to B. It need not have: the subject reads its budget in the task, and the model server's load would
  have differed. The column at the campaign's budget is the cell's success count.
- `own check by B`: an episode whose first passing public validation (an `execute_validation` with a
  `public_success_criteria` check, answered `ok`) ended within B seconds. It counts the network the subject's own
  check found repaired, concluded or not. The ANI answers `ok` when every check of the call passed, so a call that
  also asked for an icmp probe that failed is not counted, whatever its public check said.

Both read times from the record: each model turn's `seconds`, then the `duration_seconds` of the operations it
issued (`model_turns[].operations`, 1-based positions in `ani_operations`), in order. An operation with a `source`
was issued inside the call filed after it and its time is in that call's. Over the 379 records of main03 that have
the subject's clock, this timeline ends within 1 s of `elapsed_seconds` in 95% of them, and within 2.7 s in all but
six: budget ends of `langchain_agent_v2`, whose call the clock cut was in no turn before 2026-11-15 (20 to 490 s
missing, after every operation the timeline places).

Beyond the campaign's budget nothing here says what would have happened: that needs the episodes run again.
Standard library only; it changes no record.
"""
from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable

PUBLIC_CHECK = "public_success_criteria"


def counted_records(cell: Path) -> list[dict[str, Any]]:
    """One record per scenario: the one the judge completed, the latest if several."""
    by_scenario: dict[str, list[tuple[str, dict[str, Any]]]] = defaultdict(list)
    for path in sorted((cell / "records").glob("*.json")):
        record = json.loads(path.read_text(encoding="utf-8"))
        scenario = (record.get("scenario") or {}).get("id") or path.stem
        by_scenario[scenario].append((str(record.get("created_at") or ""), record))
    counted = []
    for runs in by_scenario.values():
        completed = [run for run in runs if run[1].get("status") == "completed"]
        if completed:
            counted.append(max(completed, key=lambda run: run[0])[1])
    return counted


def operation_ends(record: dict[str, Any]) -> list[float | None]:
    """When each operation of the record ended, in seconds of the subject's clock."""
    result = record.get("sut_result") or {}
    operations = result.get("ani_operations") or []
    turns = (result.get("execution") or {}).get("model_turns") or []
    ends: list[float | None] = [None] * len(operations)
    clock = 0.0
    for turn in turns:
        clock += float(turn.get("seconds") or 0.0)
        for position in turn.get("operations") or []:
            index = int(position) - 1
            if not 0 <= index < len(operations):
                continue
            operation = operations[index]
            if not operation.get("source"):
                clock += float(operation.get("duration_seconds") or 0.0)
            ends[index] = clock
    return ends


def first_passing_check(record: dict[str, Any]) -> float | None:
    """When the first validation whose public check passed ended, or None."""
    operations = (record.get("sut_result") or {}).get("ani_operations") or []
    for operation, end in zip(operations, operation_ends(record)):
        if operation.get("operation") != "execute_validation" or operation.get("dispatched") is False:
            continue
        checks = (operation.get("arguments") or {}).get("checks") or []
        public = any(isinstance(check, dict) and check.get("type") == PUBLIC_CHECK for check in checks)
        if public and operation.get("ok") is True and end is not None:
            return end
    return None


def episode(record: dict[str, Any]) -> dict[str, Any]:
    execution = (record.get("sut_result") or {}).get("execution") or {}
    return {
        "scenario": (record.get("scenario") or {}).get("id"),
        "success": bool((record.get("metrics") or {}).get("success")),
        "concluded_at": execution.get("elapsed_seconds"),
        "budget": execution.get("budget_seconds"),
        "own_check_at": first_passing_check(record),
    }


def cells(root: Path) -> Iterable[Path]:
    return sorted({path.parent.parent for path in root.rglob("records/*.json")})


def table(root: Path, minutes: list[int]) -> str:
    rows = []
    for cell in cells(root):
        episodes = [episode(record) for record in counted_records(cell)]
        if not episodes:
            continue
        name = str(cell.relative_to(root)) if cell != root else cell.name
        success = [sum(1 for item in episodes if item["success"] and item["concluded_at"] is not None
                       and item["concluded_at"] <= limit * 60) for limit in minutes]
        checked = [sum(1 for item in episodes if item["own_check_at"] is not None
                       and item["own_check_at"] <= limit * 60) for limit in minutes]
        rows.append((name, len(episodes), success, checked))
    header = " | ".join(f"{limit} min" for limit in minutes)
    lines = ["# Success by budget", "",
             "Of each cell's episodes, the successes whose subject concluded within each budget, and the episodes "
             "whose first passing public validation ended within it, by the subject's own clock. Written by "
             "`scripts/success_by_budget.py`, whose docstring says how the times are read and what they do not say.",
             "",
             f"| cell | episodes | success by {header} | own check by {header} |",
             "|---|---|" + "---|" * (2 * len(minutes))]
    for name, count, success, checked in rows:
        lines.append(f"| `{name}` | {count} | " + " | ".join(map(str, success)) + " | "
                     + " | ".join(map(str, checked)) + " |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("root", type=Path, help="a campaign directory, or one cell")
    parser.add_argument("--minutes", default="15,30,45,60", help="the budgets, in minutes, comma-separated")
    parser.add_argument("--out", type=Path, help="write the table there instead of printing it")
    arguments = parser.parse_args(argv)
    minutes = [int(value) for value in arguments.minutes.split(",") if value.strip()]
    text = table(arguments.root, minutes)
    if arguments.out:
        arguments.out.write_text(text, encoding="utf-8")
    else:
        print(text, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
