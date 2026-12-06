"""The ANI reads a subject makes on its own behalf, and the counts that leave them out.

From the step-back subject `sut/dumb_baseline` (removed 2026-11-30), which read every
node's configuration before the model's first turn. `KG_full_context` and
`KG_simple_context` read the devices the same way to build their graph.
"""
from __future__ import annotations

import time
from typing import Any

from sut.common.ani_report import operation_summary

from .baseline_tools import ExecutionBudgetExceeded
from .v2_tools import PlainANIAdapter


def read_on_own_behalf(adapter: PlainANIAdapter, operation: str, arguments: dict[str, Any],
                       source: str, category: str = "read") -> dict[str, Any]:
    """One ANI read a subject makes itself: the ANI's whole answer, filed with `source`.

    Not through a tool: no cut at `max_context_chars`, no paging, and not a failure of the
    model's in `failed_operations`, which the judge does not count for such a row. A row
    with `source` is no call of the model's (`benchmarks/core/sut_client.py`).
    """
    if adapter.deadline is not None and time.monotonic() >= adapter.deadline:
        raise ExecutionBudgetExceeded(f"execution budget exhausted before the {source} reads")
    started = time.monotonic()
    try:
        raw = adapter.ani.dispatch(operation, arguments, task=adapter.task)
    except Exception as exc:  # noqa: BLE001 - answered to the model as the ANI's refusal is
        raw = {"ok": False, "operation": operation, "error": str(exc)}
    event = operation_summary(operation, raw, time.monotonic() - started, arguments)
    event.update(category=category, artifact_ref=None, source=source)
    adapter.trace.operations.append(event)
    return raw


def count_the_models_calls(report: dict[str, Any]) -> None:
    """`execution`'s counts of the model's calls only, as the judge and the shared loop count
    them: a row with `source` is the subject's, and a call refused before any tool ran is no
    read, write or validation."""
    execution = report["execution"]
    own = [item for item in report["ani_operations"] if not item.get("source")]
    performed = [item for item in own if item.get("dispatched") is not False]
    execution["tool_call_count"] = len(own)
    for key, category in (("reads", "read"), ("mutations", "mutation"), ("validations", "validation")):
        execution[key] = sum(item["category"] == category for item in performed)
