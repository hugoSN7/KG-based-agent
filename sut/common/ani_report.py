"""Turning ANI results into the judge-facing `self_execute` report.

These projections define what the benchmark actually measures: `device_changes[]` feeds
repair action evidence, device scope, unsafe-action fallback accounting, and failed-action
count. Two SUTs must share them or their metrics mean different things.

`SELF_EXECUTE_MODE` mirrors `benchmarks/core/a2a_contracts.py` deliberately rather
than importing it: a SUT must not depend on the judge that scores it.
"""
from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from typing import Any

from benchmarks.platforms.containerlab import ANI_OPERATIONS, ANI_VERSION, OFFERED_TOOL_CATEGORY

SELF_EXECUTE_MODE = "self_execute"

__all__ = [
    "ANI_VERSION",
    "ANSWER_PREFIX",
    "SELF_EXECUTE_MODE",
    "answer_lines",
    "compact_text",
    "device_changes_from_ani_result",
    "objective_from_validation",
    "ani_category",
    "operation_category",
    "operation_line",
    "operation_summary",
    "public_task_for_model",
    "task_summary",
]


def compact_text(value: Any, limit: int = 240) -> str:
    """A value on one line, cut to `limit` characters."""
    text = str(value).strip().replace("\n", " | ")
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."


def operation_line(item: Mapping[str, Any], prefix: str = "") -> str:
    """One recorded call in a line: its category, operation, arguments and outcome.

    What a call returned stays out: a device's whole configuration has no place in
    a log line, and long arguments are cut. The end-of-episode report lists the
    calls this way, and the subject prints each one so as it ends (`ANITrace.record`).
    """
    arguments = json.dumps(item.get("arguments") or {}, ensure_ascii=False, default=str)
    line = (f"{prefix}[{item.get('category', 'tool')}] {item.get('operation', 'n/a')} "
            f"{compact_text(arguments)} · ok={item.get('ok')}")
    if item.get("duration_seconds") is not None:
        line += f" · {float(item['duration_seconds']):.1f}s"
    if item.get("error"):
        line += f" · error: {compact_text(item['error'], 160)}"
    return line


#: What sets a tool's answer apart from the action line above it in the subject's log. The
#: web interface colours the lines that start with it (webui/static/sut_log.js).
ANSWER_PREFIX = "         │ "
#: The most of one answer the log shows. The model got it whole and the trace file keeps it:
#: the log only has to say what came back, as the run's page streams it.
ANSWER_LINES = 20
ANSWER_WIDTH = 200
#: The widest a cell of a query's table is drawn, so one long value does not push the others away.
ANSWER_CELL = 40


def answer_lines(answer: Any, *, max_lines: int = ANSWER_LINES, width: int = ANSWER_WIDTH) -> list[str]:
    """What a tool answered the model, in at most `max_lines` lines of at most `width` characters.

    A query's rows (`results` with `columns` and `rows`, as the SPARQL subjects answer) are drawn as
    a table; any other JSON object is one line per field, a list one line per item; text stays as
    it is. `ok` and `operation` are left out: the action line already says them. A cut answer ends
    on a line saying how much was left out.
    """
    text = str(answer if answer is not None else "").strip()
    if not text:
        return []
    try:
        parsed = json.loads(text)
    except ValueError:
        parsed = text
    if isinstance(parsed, dict):
        lines = _object_lines(parsed)
    elif isinstance(parsed, list):
        lines = [f"- {_one_line(item)}" for item in parsed]
    else:
        lines = text.splitlines()
    lines = [_cut(line.rstrip(), width) for line in lines if line.strip()]
    if len(lines) > max_lines:
        left = len(lines) - (max_lines - 1)
        lines = [*lines[: max_lines - 1], f"… {left} more lines ({len(text)} characters in all)"]
    return lines


def _object_lines(answer: Mapping[str, Any]) -> list[str]:
    results = answer.get("results")
    table = (results if isinstance(results, Mapping) and isinstance(results.get("columns"), list)
             and isinstance(results.get("rows"), list) else None)
    lines = []
    fields = {key: value for key, value in answer.items() if key not in ("ok", "operation")}
    if table is not None:
        del fields["results"]
        fields.update({key: value for key, value in table.items() if key not in ("columns", "rows")})
    for key, value in fields.items():
        if isinstance(value, list) and value:
            lines.append(f"{key}: ({len(value)})")
            lines.extend(f"  - {_one_line(item)}" for item in value)
        else:
            lines.append(f"{key}: {_one_line(value)}")
    if table is not None:
        lines.extend(_table_lines(table["columns"], table["rows"]))
    return lines


def _table_lines(columns: list[Any], rows: list[Any]) -> list[str]:
    header = [str(column) for column in columns]
    cells = [[_cut(_cell(value), ANSWER_CELL) for value in row] if isinstance(row, list) else [_one_line(row)]
             for row in rows]
    widths = [max([len(name), *(len(row[index]) for row in cells if index < len(row))])
              for index, name in enumerate(header)]

    def drawn(values: list[str]) -> str:
        return " | ".join(value.ljust(widths[index]) if index < len(widths) else value
                          for index, value in enumerate(values)).rstrip()

    return [drawn(header), "-+-".join("-" * width for width in widths), *(drawn(row) for row in cells)]


def _cell(value: Any) -> str:
    return "" if value is None else _one_line(value)


def _one_line(value: Any) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return " ".join(text.split())


def _cut(text: str, width: int) -> str:
    return text if len(text) <= width else text[: width - 1] + "…"


#: What the judge hands a subject for its ANI and not for its model: the rate the protected
#: flow measured on the healthy network of the episode, which the ANI's throughput check holds
#: the flow to (`healthy_throughput_mbps`, benchmarks/core/lifecycle.py). Shown to the model
#: under `observation` in main04, it was read as the rate under the fault in turn 1 of all 8
#: QoS episodes; kg_constraint_v2 then tuned qos m3's class rates from 7.651 Mbit/s and never
#: measured the 0.0 the removed classifier left. The ANI still reads it from the whole task.
JUDGE_ONLY_OBSERVATION_KEYS = ("healthy_throughput_mbps",)


def public_task_for_model(task: dict[str, Any], surface: Iterable[str] | None = None) -> dict[str, Any]:
    """The task as the model reads it.

    Given `surface`, the names of the tools the model is handed, `tools` names those
    rather than the judge's list. The judge declares the platform's operations; a subject
    offers its own selection of them (a graph subject reads no device) beside tools of its
    own (the graph tools, the documentation search), and a tool named to the model that it
    cannot call invites the call. A platform operation the judge did not declare stays out.

    The observation leaves out what only the ANI uses (`JUDGE_ONLY_OBSERVATION_KEYS`); the
    task itself, which the subject hands its ANI, is not changed.
    """
    public = {
        key: task.get(key)
        for key in ("intent", "question", "constraints", "observation", "success_criteria", "execution_budget", "tools")
        if task.get(key) is not None
    }
    if isinstance(public.get("observation"), dict):
        public["observation"] = {
            name: ({key: value for key, value in entry.items() if key not in JUDGE_ONLY_OBSERVATION_KEYS}
                   if isinstance(entry, dict) else entry)
            for name, entry in public["observation"].items()
        }
    if surface is not None and isinstance(public.get("tools"), list):
        declared = set(public["tools"])
        public["tools"] = [name for name in surface if name in declared or name not in ANI_OPERATIONS]
    return public


def task_summary(task: dict[str, Any]) -> dict[str, Any]:
    return {
        "intent": task.get("intent"),
        "question": task.get("question"),
        "execution_budget": task.get("execution_budget"),
        "success_criteria": task.get("success_criteria"),
        "observation_keys": sorted((task.get("observation") or {}).keys()) if isinstance(task.get("observation"), dict) else [],
    }


def device_changes_from_ani_result(result: dict[str, Any]) -> list[dict[str, Any]]:
    operation = result.get("operation")
    if operation not in {"update_config", "update_object", "rollback_config"}:
        return []
    changes = []
    for change in result.get("changes") or []:
        if not isinstance(change, dict):
            continue
        action_result = change.get("result") or {}
        changes.append({
            "transaction_id": result.get("transaction_id"),
            "operation": operation,
            "action": {
                "machine": change.get("target"),
                "command": "\n".join(change.get("commands") or []),
                "reason": change.get("reason") or "",
            },
            "result": action_result,
            "verified_after_action": False,
        })
    # A graph apply that failed half-way compensates itself and carries the
    # rollback_config envelope under "rollback"; those are device mutations too and
    # the report must count them, or a compensated failure reads as fewer actions
    # than an uncompensated one.
    rollback = result.get("rollback")
    if isinstance(rollback, dict) and rollback.get("operation") == "rollback_config":
        changes.extend(device_changes_from_ani_result(rollback))
    return changes


def objective_from_validation(result: dict[str, Any]) -> dict[str, Any] | None:
    if result.get("operation") != "execute_validation":
        return None
    for check in result.get("checks") or []:
        if isinstance(check, dict) and check.get("type") == "public_success_criteria":
            return check
    return None


#: The ANI operations, by what they do to the lab. A summary is categorised by these
#: first, and by what the call turned out to perform second; see `operation_category`.
#: `get_topology_simple` is a subject's narrower answer from one `get_topology` read.
READ_OPERATIONS = ("get_topology", "get_topology_simple", "get_state", "get_running_config", "get_object")
MUTATION_OPERATIONS = ("update_config", "update_object", "rollback_config")
VALIDATION_OPERATION = "execute_validation"
#: The agent's own end of the episode (ANI v0.4): neither a read, a write nor a check.
SUBMISSION_OPERATION = "submit_result"


def ani_category(operation: str) -> str | None:
    """The ANI category a name implies, or None when the name is not an ANI operation.

    Public because a caller sometimes has only the name: an interaction limit has to
    know which budget a call would spend before the call is dispatched and there is
    any result to read.
    """
    if operation in READ_OPERATIONS:
        return "read"
    if operation in MUTATION_OPERATIONS:
        return "mutation"
    if operation == VALIDATION_OPERATION:
        return "validation"
    if operation == SUBMISSION_OPERATION:
        return "submission"
    return None


def operation_category(operation: str, result: dict[str, Any]) -> str:
    """What the call did, not only what it was named.

    The name settles it for the ANI's own operations and for a tool the platform offered,
    which names its own category so a subject asking the evaluation to build its graph is
    not filed beside a graph query.

    A SUT tool that dispatches to the ANI is settled by the envelope it answers with.
    `apply_graph_to_network` compiles the graph difference and sends it through
    `update_config`, returning the ANI's own result unwrapped; categorising it by its
    tool name filed a real device change under the generic `tool`, where every counter
    keyed on the category missed it — a repair pushed from the graph was reported with
    zero mutations while its `device_changes` said otherwise. A call that never reached the ANI
    keeps its own name in the envelope, so a dry run and a failure before dispatch stay
    `tool`, which is what they are.
    """
    category = ani_category(operation)
    if category is not None:
        return category
    offered = OFFERED_TOOL_CATEGORY.get(operation)
    if offered is not None:
        return offered
    performed = result.get("operation")
    if isinstance(performed, str) and performed != operation:
        category = ani_category(performed)
        if category is not None:
            return category
    return "tool"


def operation_summary(
    operation: str,
    result: dict[str, Any],
    duration_seconds: float,
    arguments: dict[str, Any] | None = None,
) -> dict[str, Any]:
    summary = {
        "operation": operation,
        "category": operation_category(operation, result),
        "ok": bool(result.get("ok")),
        "duration_seconds": duration_seconds,
        "transaction_id": result.get("transaction_id"),
        "error": result.get("error"),
    }
    if result.get("dispatched") is False:
        # Carried into the record so a counter can tell an attempt that was refused
        # before dispatch from one the lab actually performed and failed.
        summary["dispatched"] = False
    if result.get("indeterminate") is True:
        summary["indeterminate"] = True
    for key in ("unrepresentable", "unrepresented_changed_predicates"):
        # The refusal's own words. `apply_graph_to_network` answers with one
        # {iri, why} per difference it could not compile and names the predicates
        # the graph changed that no reconciler reads; its `error` line only counts
        # them. Without these the model can read why the compiler refused and the
        # record cannot, which is how a whole campaign of refusals came to say
        # nothing but "N of them". Absent or empty means nothing was refused, and
        # an empty list is not news.
        value = result.get(key)
        if value:
            summary[key] = value
    if arguments is not None:
        summary["arguments"] = arguments
    return summary
