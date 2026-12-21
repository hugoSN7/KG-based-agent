#!/usr/bin/env python3
"""Turn one unified benchmark result into a report meant to be processed.

The result JSON the runner writes is a record, not a report: what an episode did with
the knowledge graph is spread across `sut_result.ani_operations`, where a graph query
sits between device writes under the generic `tool` category, and the arguments the
model chose are one long list away from the counts that summarise them.

This script derives the report from it. Every call to the graph — build, query, graph
write, apply — is lifted out into a ledger of its own, in the order the episode made
them, each with the parameters the model passed and the error it got back, alongside
per-tool and per-kind totals computed once here rather than in every consumer.

Both renderings are written for every result: the JSON is the report as data, for
whatever reads it next, and the HTML is the same document as a page for a human.
`--format json` or `--format html` restricts a run to one of them.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import shutil
import sys
from pathlib import Path
from typing import Any, Mapping

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

from benchmarks.core.reporting import device_changes_of, repair_without_change_of, validate_result

DEFAULT_OUTPUT_DIR = Path("reports/manual")

#: Bumped when a consumer would have to change to keep reading these files.
REPORT_VERSION = "1.0"

#: The graph surface of the graph subjects' records (tool_kg_based_agentic_ai and its
#: siblings; kg_layer_agentic_ai adds one read and one write per layer). The subjects were
#: removed on 2026-11-30 and their records stay in reports/, so their tools are kept here
#: as their routers declared them. The writes include the two retired on 2026-10-20, which
#: the records of every campaign up to E16 call.
KG_BUILD_TOOL = "build_knowledge_graph"
KG_APPLY_TOOL = "apply_graph_to_network"
KG_READ_TOOLS: tuple[str, ...] = (
    "lookup_ontology", "list_nodes", "get_node", "search_nodes", "count_nodes", "count_by",
    "get_neighbors", "find_path", "are_connected", "traverse", "get_interfaces",
    "find_device_by_ip", "get_routes", "get_routing_instances", "get_arp_table",
    "get_subnet_members", "get_vlans", "find_interfaces_in_vlan", "get_mac_table", "find_mac",
    "get_mlag", "get_firewall_rules", "get_nat_rules", "list_security_zones",
    "get_zone_interfaces", "check_traffic_allowed", "get_qos_rules",
    "read_l1", "read_l2", "read_l3", "read_l4", "read_qos", "read_services",
    # KG_sparql_full and KG_sparql_simple (sut/KG_sparql_full/agent.py): sparql-llm's three tools, on the graph in GraphDB.
    *("search_sparql_examples", "search_sparql_classes", "execute_sparql_query"),
    # KG_sparql_full from 3.0.0 (2026-12-10): the search of the update examples.
    "search_sparql_update_examples")
#: The tool of KG_sparql_full and KG_sparql_simple that runs a query, whose rows carry the query in `sparql`.
SPARQL_QUERY_TOOL = "execute_sparql_query"
#: The SPARQL subjects' graph write (since their 3.0.0), whose rows carry the update and its checks in `graph_write`.
SPARQL_UPDATE_TOOL = "execute_sparql_update"
KG_WRITE_TOOLS: tuple[str, ...] = (
    "create_node", "update_node", "create_relationship", "delete_node", "edit_predicate",
    "merge_node", "set_node_property",
    "write_l1", "write_l2", "write_l3", "write_l4", "write_qos", "write_services",
    SPARQL_UPDATE_TOOL)
#: The subdirectory a build keeps its device evidence in, inside its graph directory.
KG_EVIDENCE_DIR = "network_state"
#: full_baseline_multiagent's own tools (sut/full_baseline_multiagent/agent.py): the orchestrator's requests to its two
#: agents, the writer's staging of a change and the apply that sends the staged batch. No graph is behind them, so they
#: are no knowledge-graph call. In the time by phase the staging is counted as editing and the apply as action, as a
#: graph write and a graph apply are for the SPARQL subjects it is compared with.
NETWORK_REQUEST_TOOLS: tuple[str, ...] = ("read_network", "write_network")
STAGING_TOOLS: tuple[str, ...] = ("stage_config_change", "withdraw_staged_change")
STAGED_APPLY_TOOL = "apply_changes_to_network"

#: Every kind a graph call can have, listed so a consumer gets the same columns from
#: every run — a SUT that never wrote to the graph reports `graph_write: 0`, not a
#: missing key that has to be defaulted at the other end.
KG_KINDS = ("build", "graph_read", "graph_write", "apply", "graph_call")


def load_payload(raw: bytes, path: Path) -> dict[str, Any]:
    payload = json.loads(raw.decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError(f"expected JSON object in {path}")
    validate_result(payload)
    return payload


# -- extraction -----------------------------------------------------------------


def kg_call_kind(operation: str, category: Any) -> str | None:
    """What kind of graph call this operation was, or None if it never touched the graph.

    The name is asked first and the category second: `build_knowledge_graph` is filed by
    the platform under `graph_build`, while every other graph tool is dispatched inside
    the SUT and reaches the result under the generic `tool` category. That last clause is
    what keeps a graph tool visible here when the surface is imported and a tool has been
    added to it that this script has never heard of.
    """
    if operation in (*NETWORK_REQUEST_TOOLS, *STAGING_TOOLS, STAGED_APPLY_TOOL):
        return None
    if operation == KG_BUILD_TOOL or category == "graph_build":
        return "build"
    if operation == KG_APPLY_TOOL:
        return "apply"
    if operation in KG_WRITE_TOOLS:
        return "graph_write"
    if operation in KG_READ_TOOLS:
        return "graph_read"
    if category == "tool":
        return "graph_call"
    return None


def graph_details(operation: Mapping[str, Any]) -> dict[str, Any]:
    """The SPARQL subjects' own record of a graph write (`graph_write`: the update, its checks and its delta) or of an
    apply (`graph_apply`: its outcome, the kinds of a refusal and the plan's size), kept when the row carries it."""
    return {key: dict(operation[key]) for key in ("graph_write", "graph_apply", "network_apply")
            if isinstance(operation.get(key), Mapping) and operation[key]}


def knowledge_graph_calls(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Every call the episode made against the knowledge graph, in order.

    `position` is the one the call had among all ANI operations, not among the graph
    calls, so a consumer can place a query relative to an `update_config` or an
    `execute_validation` without re-reading the source.

    `arguments` is the parameters the model chose, verbatim. It is null when the
    operation carried none at all, which is not the same thing as the empty object a
    parameterless tool like `build_knowledge_graph` is called with.
    """
    sut_result = payload.get("sut_result")
    operations = (sut_result or {}).get("ani_operations") or []
    calls = []
    for position, operation in enumerate(operations, start=1):
        if not isinstance(operation, Mapping):
            continue
        tool = str(operation.get("operation") or "")
        kind = kg_call_kind(tool, operation.get("category"))
        if kind is None:
            continue
        if isinstance(operation.get("delegation"), Mapping):
            # A request to another agent is no read of its own, whatever its name: KG_sparql_*_specialists'
            # `read_qos` and `read_services` are the names kg_layer_agentic_ai's graph reads had (`KG_READ_TOOLS`).
            # Each is filed as `read_knowledge_graph` is, a graph call; the queries its agent made are its reads.
            kind = "graph_call"
        calls.append({
            "position": position,
            "tool": tool,
            "kind": kind,
            "ok": operation.get("ok") is True,
            "duration_seconds": operation.get("duration_seconds"),
            "arguments": operation.get("arguments") if "arguments" in operation else None,
            "error": operation.get("error"),
            "transaction_id": operation.get("transaction_id"),
            # A SPARQL subject's query, its check and its rows, or the documents a search found.
            **({"sparql": operation["sparql"]} if isinstance(operation.get("sparql"), Mapping) else {}),
            **graph_details(operation),
        })
    return calls


def kg_seconds(calls: list[Mapping[str, Any]]) -> float:
    return round(sum(
        call["duration_seconds"] for call in calls
        if isinstance(call.get("duration_seconds"), (int, float))
    ), 3)


def kg_summary(calls: list[Mapping[str, Any]]) -> dict[str, Any]:
    return {
        "calls": len(calls),
        "by_kind": {
            kind: sum(1 for call in calls if call["kind"] == kind) for kind in KG_KINDS
        },
        "failed": sum(1 for call in calls if not call["ok"]),
        "seconds": kg_seconds(calls),
    }


def kg_tool_totals(calls: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """One entry per tool the model actually used, most used first."""
    tools: dict[str, dict[str, Any]] = {}
    for call in calls:
        entry = tools.setdefault(
            call["tool"], {"tool": call["tool"], "kind": call["kind"], "calls": 0, "failed": 0, "seconds": 0.0})
        entry["calls"] += 1
        entry["failed"] += int(not call["ok"])
        duration = call.get("duration_seconds")
        entry["seconds"] += duration if isinstance(duration, (int, float)) else 0.0
    for entry in tools.values():
        entry["seconds"] = round(entry["seconds"], 3)
    return sorted(tools.values(), key=lambda entry: (-entry["calls"], entry["tool"]))


def knowledge_graph_digest(payload: Mapping[str, Any]) -> dict[str, Any]:
    """The graph half of the report: the ledger, its totals, and what the SUT reported.

    Present for every run, graph or not, so results stay comparable: a LangChain episode
    reports zero calls and null graph fields rather than an absent section a consumer
    would have to tell apart from an older report.

    `builds` is promoted out of `build` because the build history is a list of records
    and the rest of `graph_build` is one summary; the promoted key is removed from the
    summary rather than repeated in both places.
    """
    sut_result = payload.get("sut_result")
    sut_result = sut_result if isinstance(sut_result, Mapping) else {}
    calls = knowledge_graph_calls(payload)
    build = sut_result.get("graph_build")
    build = dict(build) if isinstance(build, Mapping) else None
    builds = build.pop("history", []) if build else []
    return {
        "summary": kg_summary(calls),
        "by_tool": kg_tool_totals(calls),
        "calls": calls,
        "builds": list(builds),
        "build": build,
        "validation": sut_result.get("graph_validation"),
        "coverage": sut_result.get("graph_coverage"),
        "artifacts": sut_result.get("scenario_graphs"),
    }


def sparql_digest(payload: Mapping[str, Any]) -> dict[str, Any] | None:
    """The SPARQL subjects' half of the report (KG_sparql_full, KG_sparql_simple): what was retrieved before the first
    turn, every query in order, and every load of the graph into GraphDB. None for a subject that makes no SPARQL call
    and loads nothing, so that the reports of the other subjects do not change."""
    sut_result = payload.get("sut_result")
    sut_result = sut_result if isinstance(sut_result, Mapping) else {}
    execution = sut_result.get("execution") if isinstance(sut_result.get("execution"), Mapping) else {}
    operations = [item if isinstance(item, Mapping) else {} for item in (sut_result.get("ani_operations") or [])]
    queries = [{"position": position, "ok": operation.get("ok") is True,
                "seconds": operation.get("duration_seconds"), "error": operation.get("error"),
                # A query refused before it ran (past graph_call_limit, after submit_result) has only its arguments.
                "query": (operation.get("arguments") or {}).get("sparql_query"),
                **dict(operation["sparql"])}
               for position, operation in enumerate(operations, start=1)
               if operation.get("operation") == SPARQL_QUERY_TOOL and isinstance(operation.get("sparql"), Mapping)]
    loads = []
    first = execution.get("knowledge_graph_before_first_turn")
    if isinstance(first, Mapping) and isinstance(first.get("graphdb"), Mapping):
        loads.append({"role": "before turn 1", **dict(first["graphdb"])})
    for number, rebuild in enumerate(execution.get("knowledge_graph_after_changes") or [], start=1):
        if isinstance(rebuild, Mapping) and isinstance(rebuild.get("graphdb"), Mapping):
            after = ", ".join(str(change.get("operation")) for change in rebuild.get("after") or []
                              if isinstance(change, Mapping))
            loads.append({"role": f"after change {number}" + (f" ({after})" if after else ""),
                          **dict(rebuild["graphdb"])})
    retrieval = execution.get("retrieval_before_first_turn")
    if not queries and not loads and not isinstance(retrieval, Mapping):
        return None
    return {"retrieval": retrieval if isinstance(retrieval, Mapping) else None, "queries": queries, "loads": loads,
            "summary": execution.get("sparql"), "store": execution.get("sparql_store")}


#: The two device-facing families, named the way `sut/common/ani_report.py` categorises
#: them. They are matched by category first and by name second, so an operation recorded
#: by an older SUT that predates the categories still lands in the right column.
DEVICE_READ_OPERATIONS = ("get_topology", "get_state", "get_running_config")
DEVICE_MUTATION_OPERATIONS = ("update_config", "rollback_config")

#: Where each blocking check keeps the number of problems it raised. OWL reports a single
#: contradiction with no count of its own, so a failed verdict counts as one problem.
VALIDATOR_PROBLEM_COUNTS = {"shacl": "violation_count", "vocab": "undeclared_count", "owl": None}


def is_dry_run(call: Mapping[str, Any]) -> bool:
    arguments = call.get("arguments")
    return isinstance(arguments, Mapping) and bool(arguments.get("dry_run"))


def containerlab_counts(payload: Mapping[str, Any]) -> dict[str, Any]:
    """What the episode did to the lab itself, and how it split across the tool surface.

    An `apply_graph_to_network` that reached the ANI is already categorised as a mutation
    by `sut/common/ani_report.py`, which files a call by what it performed rather than by
    the tool name it was invoked under — so it lands in `containerlab_mutations` through
    the ordinary branch. The applies left under `tool` are the ones that changed nothing:
    a dry run, or a refusal before dispatch.

    `sut_validations` counts the agent's own `execute_validation` calls, and is named
    apart from the result's `validations` because that one is a different quantity: the
    lifecycle adds its own oracle runs — healthy, every degradation draw that measured,
    repair, preservation — to the same field.
    """
    operations = ((payload.get("sut_result") or {}).get("ani_operations")) or []
    counts = {
        "containerlab_reads": 0,
        "containerlab_mutations": 0,
        "containerlab_mutations_ok": 0,
        "sut_validations": 0,
        "failed_operations": 0,
        "graph_apply_dry_runs": 0,
    }
    for operation in operations:
        if not isinstance(operation, Mapping):
            continue
        name = str(operation.get("operation") or "")
        category = operation.get("category")
        ok = operation.get("ok") is True
        counts["failed_operations"] += int(not ok)
        if operation.get("dispatched") is False:
            # Refused by an interaction cap before anything ran: an attempt the subject
            # made and a failed operation, but not a read, a write or a validation that
            # happened, so no category counter may claim it.
            continue
        if category == "read" or name in DEVICE_READ_OPERATIONS:
            counts["containerlab_reads"] += 1
        elif category == "mutation" or name in DEVICE_MUTATION_OPERATIONS:
            counts["containerlab_mutations"] += 1
            counts["containerlab_mutations_ok"] += int(ok)
        elif category == "validation" or name == "execute_validation":
            counts["sut_validations"] += 1
        elif name == KG_APPLY_TOOL and is_dry_run(operation):
            counts["graph_apply_dry_runs"] += 1
    return counts


def validator_counts(validation: Any) -> dict[str, Any]:
    """How much the ontology validator objected to, from the verdict the SUT reported.

    Only the SUT that validates its graph reports one; everywhere else this is zero with
    `validator_checked` false, which is the distinction that matters — a graph nobody
    checked is not a graph found clean.

    The counts are the last verdict's. Earlier rounds are kept as `validator_rounds`
    rather than summed into the total: the SUT records which checks failed in each round
    but not how many violations each raised, and adding rounds together would double-count
    a violation the model was handed and then fixed.
    """
    validation = validation if isinstance(validation, Mapping) else {}
    checks = validation.get("checks") if isinstance(validation.get("checks"), Mapping) else {}
    by_check: dict[str, int] = {}
    for name, count_key in VALIDATOR_PROBLEM_COUNTS.items():
        check = checks.get(name) if isinstance(checks.get(name), Mapping) else {}
        if check.get("status") != "failed":
            by_check[name] = 0
            continue
        raised = check.get(count_key) if count_key else None
        # A check that failed raised at least one problem, whatever it counted.
        by_check[name] = int(raised) if isinstance(raised, int) and raised > 0 else 1
    rounds = validation.get("rounds") or []
    return {
        "validator_checked": bool(validation.get("checked")),
        "validator_problems": sum(by_check.values()),
        "validator_problems_by_check": by_check,
        "validator_failed_checks": len(validation.get("failed_checks") or []),
        "validator_rounds": len(rounds),
        "validator_failed_rounds": sum(
            1 for entry in rounds if isinstance(entry, Mapping) and entry.get("ok") is not True),
    }


def operation_count_block(payload: Mapping[str, Any], digest: Mapping[str, Any]) -> dict[str, Any]:
    """The counts a reader of this report asks for, derived from the ledger.

    The result's own `operation_counts` is kept whole under `recorded` rather than merged
    into these. It is the judge's accounting, it feeds the metrics, and it still counts
    some things differently — `validations` there includes the lifecycle's own oracle
    runs, not only the agent's calls. Two numbers that disagree must be readable side by
    side rather than silently reconciled.
    """
    recorded = payload.get("operation_counts") or {}
    by_kind = digest["summary"]["by_kind"]
    counts: dict[str, Any] = {"llm_calls": recorded.get("llm_calls")}
    counts.update(containerlab_counts(payload))
    counts.update({
        "graph_builds": by_kind["build"],
        "graph_reads": by_kind["graph_read"],
        "graph_writes": by_kind["graph_write"],
        "graph_applies": by_kind["apply"],
        "graph_other_calls": by_kind["graph_call"],
    })
    counts.update(validator_counts(digest.get("validation")))
    counts.update({
        "unsafe_operations": recorded.get("unsafe_operations"),
        "input_tokens": recorded.get("input_tokens"),
        "output_tokens": recorded.get("output_tokens"),
        "total_tokens": recorded.get("total_tokens"),
        "recorded": dict(recorded),
    })
    return counts


#: What a report collects, and where each piece lands under `<report>.artifacts/`.
#: The network states come from inside the graph directories, where each build keeps the
#: evidence it was compiled from; the graph copies leave that subdirectory behind so the
#: same files are not stored twice.
#: (name, destination, source key in `artifacts`, subdirectory of it, what to leave behind)
ARTIFACT_SOURCES = (
    ("network_faulty", "network/faulty", "faulty", KG_EVIDENCE_DIR, None),
    ("network_current", "network/current", "current", KG_EVIDENCE_DIR, None),
    ("graph_before", "graph/before", "faulty", None, KG_EVIDENCE_DIR),
    ("graph_after", "graph/after", "resolved", None, KG_EVIDENCE_DIR),
    ("graph_current", "graph/current", "current", None, KG_EVIDENCE_DIR),
)


def copy_artifact(source: Path, target: Path, *, without: str | None = None) -> dict[str, Any]:
    """Copy one artifact directory into the report's own, and say what landed.

    A missing source is reported rather than raised: the graphs live in the SUT's working
    directories, an episode that never built one leaves nothing to collect, and a report
    of that episode is still a report.
    """
    record: dict[str, Any] = {"source": str(source), "path": str(target)}
    if not source.is_dir():
        record["error"] = "the source directory does not exist"
        return record
    try:
        if target.exists():
            shutil.rmtree(target)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(
            source, target,
            ignore=shutil.ignore_patterns(without) if without else None,
        )
    except OSError as exc:
        record["error"] = f"{type(exc).__name__}: {exc}"
        return record
    files = sorted(path for path in target.rglob("*") if path.is_file())
    record["files"] = [str(path.relative_to(target)) for path in files]
    record["bytes"] = sum(path.stat().st_size for path in files)
    return record


def collect_artifacts(digest: Mapping[str, Any], base: Path) -> dict[str, Any]:
    """Put the faulty network state and the graph before and after the edits aside.

    The SUT files its graphs by scenario and rebuilds in place: `current_graph/` is
    overwritten by every rebuild, `resolv_graph/` by every graph write, and a later run of
    the same scenario lands on the same directories. Whatever a report says about a run is
    therefore only checkable for as long as nobody runs that scenario again — unless the
    files are copied out at report time, which is what this does.

    Everything is copied under one directory named after the report, so a report and its
    evidence travel together.
    """
    artifacts = digest.get("artifacts")
    artifacts = artifacts if isinstance(artifacts, Mapping) else {}
    directory = Path(f"{base}.artifacts")
    collected: dict[str, Any] = {"directory": str(directory)}
    for name, relative, key, subdirectory, without in ARTIFACT_SOURCES:
        source = artifacts.get(key)
        if not source:
            continue
        source = Path(source) / subdirectory if subdirectory else Path(source)
        collected[name] = copy_artifact(source, directory / relative, without=without)
    return collected


#: Where the trace keeps a model message, and where a provider keeps the thinking inside
#: one. `content` is the answer; the rest are the fields the providers seen here use for
#: reasoning returned apart from it.
TRACE_MODEL_TITLE = "SUT raw model message"
#: The two shapes a model message has in a trace: the shared loop logs the provider's
#: raw message (`content`, `reasoning_content`, `tool_calls`); the LangChain baseline
#: logs the callback's generations (`text`, `content` blocks, `tool_calls`,
#: `reasoning_content`) under "SUT model response".
TRACE_MODEL_TITLES = (TRACE_MODEL_TITLE, "SUT model response")
REASONING_FIELDS = ("reasoning_content", "reasoning", "thinking")
#: The title of a model message of an agent the task does not reach, for a subject with several
#: (`SUT model response [reader]`, sut/common/langchain/delegation.py `_labelled_trace`): its payload names the agent
#: and its request, and its `turn` is the turn within that request.
AGENT_MESSAGE_TITLE = re.compile(r"^SUT model response \[([^\]]+)\]$")


def _call_names(calls: Any) -> list[str]:
    names = []
    for call in calls or []:
        if not isinstance(call, Mapping):
            continue
        function = call.get("function") if isinstance(call.get("function"), Mapping) else {}
        name = call.get("name") or function.get("name")
        if name:
            names.append(str(name))
    return names


def trace_message(title: Any, payload: Mapping[str, Any]) -> dict[str, Any]:
    """One model message in the report's shape, whichever subject logged it."""
    if title == "SUT model response":
        generations = [item for item in (payload.get("generations") or []) if isinstance(item, Mapping)]
        first = generations[0] if generations else {}
        blocks = [block for block in (first.get("content") or []) if isinstance(block, Mapping)] \
            if isinstance(first.get("content"), list) else []
        reasoning = first.get("reasoning_content") if isinstance(first.get("reasoning_content"), str) else None
        if not (reasoning and reasoning.strip()):
            reasoning = "\n".join(str(block.get("thinking") or "") for block in blocks
                                  if block.get("type") == "thinking" and block.get("thinking")) or None
        text = first.get("text") if isinstance(first.get("text"), str) else ""
        if not text.strip():
            text = "".join(str(block.get("text") or "") for block in blocks if block.get("type") == "text")
        return {"text": text.strip(), "reasoning": reasoning,
                "tool_calls": _call_names(first.get("tool_calls")), "turn": payload.get("turn")}
    reasoning = next(
        (str(payload[field]) for field in REASONING_FIELDS
         if isinstance(payload.get(field), str) and payload[field].strip()),
        None,
    )
    return {"text": str(payload.get("content") or "").strip(), "reasoning": reasoning,
            "tool_calls": _call_names(payload.get("tool_calls")), "turn": payload.get("turn")}


def read_trace(reference: Any) -> dict[str, Any]:
    """The model messages of this episode, from the trace file the result points at.

    Reasoning never travels in the benchmark result — `sut/common/trace.py` sets that
    boundary and the SUT keeps it — so the only place the model's own words exist is the
    trace, which the result references by path. Reading it here is what the reference is
    for; a report is read by people and by analysis, not by the scorer.

    A missing or unreadable trace is reported as such. It is the normal case for a run
    made with tracing off, and the timeline still has every turn's timing without it.
    """
    record: dict[str, Any] = {"path": str(reference) if reference else None,
                              "available": False, "messages": [], "agent_messages": []}
    if not reference:
        record["reason"] = "the result records no trace file"
        return record
    path = Path(str(reference))
    if not path.is_absolute() and not path.exists():
        # Written by the SUT process, whose working directory was its own.
        path = REPO_ROOT / path
    if not path.is_file():
        record["reason"] = "the trace file no longer exists"
        return record
    messages = []
    # The other agents' messages, for a subject with several: apart, since the turns of `messages` are the
    # orchestrator's, which `thinking_step` finds by their position.
    agent_messages = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(entry, Mapping):
                continue
            payload = entry.get("payload")
            payload = payload if isinstance(payload, Mapping) else {}
            labelled = AGENT_MESSAGE_TITLE.match(str(entry.get("title") or ""))
            if labelled:
                agent_messages.append({**trace_message("SUT model response", payload),
                                       "agent": str(payload.get("agent") or labelled.group(1)),
                                       "request": payload.get("request")})
                continue
            if entry.get("title") not in TRACE_MODEL_TITLES:
                continue
            messages.append(trace_message(entry.get("title"), payload))
    except OSError as exc:
        record["reason"] = f"{type(exc).__name__}: {exc}"
        return record
    record["available"] = True
    record["path"] = str(path)
    record["messages"] = messages
    record["agent_messages"] = agent_messages
    return record


def inferred_turns(trace: Mapping[str, Any], operations: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Turns for a subject that recorded none: one per model message in the trace.

    The LangChain baseline recorded no `model_turns` before 2026-09-16, but its trace has
    every model message with the tool calls it asked for. A turn's operations are matched
    to its tool calls by name, in order: a call the subject refused before the ANI (a
    repeat of a failed request, a malformed argument) has no operation, so a turn can
    name more calls than it has operations. No timing: the trace has none.
    """
    messages = [message for message in (trace.get("messages") or []) if message.get("turn") is not None]
    if not messages:
        return []
    names = [str(operation.get("operation") or "") for operation in operations]
    position = 0
    turns = []
    for index, message in enumerate(messages, start=1):
        calls = list(message.get("tool_calls") or [])
        positions = []
        for name in calls:
            if position < len(names) and names[position] == name:
                position += 1
                positions.append(position)
        turns.append({
            "turn": index, "seconds": None, "kind": "tool_calls" if calls else "text",
            "content_chars": len(message.get("text") or ""), "tool_calls": calls,
            "operations": positions, "error": None, "inferred": True,
        })
    return turns


def thinking_step(turn: Mapping[str, Any], trace: Mapping[str, Any]) -> dict[str, Any]:
    """One turn of the model, with its words when the trace kept them."""
    messages = trace.get("messages") or []
    index = int(turn.get("turn") or 0) - 1
    message = messages[index] if 0 <= index < len(messages) else {}
    return {
        "type": "thinking",
        "turn": turn.get("turn"),
        "seconds": turn.get("seconds"),
        "kind": turn.get("kind"),
        "tool_calls": list(turn.get("tool_calls") or []),
        "content_chars": turn.get("content_chars"),
        "finish_reason": turn.get("finish_reason"),
        "text": message.get("text"),
        "reasoning": message.get("reasoning"),
        "error": turn.get("error"),
    }


def call_step(position: int, operation: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "type": "call",
        "position": position,
        "tool": str(operation.get("operation") or ""),
        "category": operation.get("category"),
        "graph_kind": kg_call_kind(str(operation.get("operation") or ""), operation.get("category")),
        "ok": operation.get("ok") is True,
        "seconds": operation.get("duration_seconds"),
        "arguments": operation.get("arguments") if "arguments" in operation else None,
        "error": operation.get("error"),
        **({"sparql": operation["sparql"]} if isinstance(operation.get("sparql"), Mapping) else {}),
        **graph_details(operation),
        # The agent that made the row, for a subject with several (the multi-agent SPARQL subjects).
        **({"agent": operation["agent"]} if operation.get("agent") else {}),
        # Set on a row a call made on its own behalf (apply_graph_to_network's evidence
        # refresh or compensating rollback): shown where it happened, timed inside the
        # call that made it, and never counted as a call of its own.
        **({"source": operation["source"]} if operation.get("source") else {}),
    }


def budget_block(payload: Mapping[str, Any]) -> dict[str, Any]:
    """What the agent was allowed, what it used, and whether it went over.

    Two different things are reported rather than one, because they answer different
    questions. `exhausted` is the loop's own verdict: it stops opening a turn once the
    deadline has passed and reports the episode as `timeout`, so an exhausted budget means
    the agent was cut off with work still to do. `exceeded` is arithmetic: elapsed beyond
    the budget, which can happen by a little even on an episode that finished, because a
    model turn or a tool call already in flight when the deadline passes is not
    interrupted — the loop waits for it.

    `invoke_sut_seconds` is the same episode measured on the judge's side of the A2A
    boundary; the difference is transport. The judge's client waits `budget + 120 s`
    before giving up, so an episode far past its budget shows up there as a failed phase
    rather than as a long one.
    """
    sut_result = payload.get("sut_result")
    sut_result = sut_result if isinstance(sut_result, Mapping) else {}
    execution = sut_result.get("execution") if isinstance(sut_result.get("execution"), Mapping) else {}
    budget = execution.get("budget_seconds")
    used = execution.get("elapsed_seconds")
    numeric = isinstance(budget, (int, float)) and isinstance(used, (int, float))
    exhausted = sut_result.get("status") == "timeout"
    return {
        "granted_seconds": budget,
        "used_seconds": used,
        "remaining_seconds": round(budget - used, 3) if numeric else None,
        "used_ratio": round(used / budget, 4) if numeric and budget else None,
        # The two verdicts the docstring separates. Null rather than false when the
        # numbers to decide are not in the result.
        "exhausted": exhausted,
        "exceeded": (used > budget) if numeric else None,
        "overrun_seconds": round(max(0.0, used - budget), 3) if numeric else None,
        "sut_status": sut_result.get("status"),
        "invoke_sut_seconds": (payload.get("phase_durations") or {}).get("invoke_sut"),
    }


#: The `source` suffix of the rows a subject's own code issues before the model's first
#: turn: the graph of KG_full_context and KG_subgraph_context
#: (`knowledge_graph_before_first_turn`, `knowledge_subgraph_before_first_turn`), the
#: configurations of dumb_baseline (`configurations_before_first_turn`), the topology of
#: object_baseline (`topology_before_first_turn`). Each of these subjects also records the
#: preparation in an `execution` block of the same name.
BEFORE_FIRST_TURN = "_before_first_turn"


#: The blocks before the first turn that follow the others rather than nest them: their seconds are added.
AFTER_THE_OTHERS = ("retrieval_before_first_turn",)


def before_first_turn(item: Mapping[str, Any]) -> bool:
    """Whether a row was issued by the subject itself before the model's first turn."""
    return str(item.get("source") or "").endswith(BEFORE_FIRST_TURN)


def before_first_turn_seconds(execution: Mapping[str, Any],
                              operations: list[Mapping[str, Any]]) -> float | None:
    """How long the subject prepared before the model's first turn, on the episode's clock.

    The subject's own record first: the `seconds` of its `*_before_first_turn` blocks, which
    hold the reads and what was made of them. KG_full_context's graph took 31 s on
    campus_small, of which the read was 16.8 s and the pipeline's stages the rest. The
    largest block, since they nest: KG_subgraph_context's covers its validation and the graph
    build that its other block reports. The SPARQL subjects' retrieval (`AFTER_THE_OTHERS`) is added
    instead: it follows the build and the load. Without such a block, the rows' own durations; None
    when there is neither. Checked on campaign-test-3-20261119T101006Z: this time is inside
    `elapsed_seconds`, as are the turns and the calls.
    """
    blocks = [float(block["seconds"]) for key, block in execution.items()
              if str(key).endswith(BEFORE_FIRST_TURN) and key not in AFTER_THE_OTHERS and isinstance(block, Mapping)
              and isinstance(block.get("seconds"), (int, float))]
    # The SPARQL subjects' retrieval comes after their graph is built and loaded, inside no other block.
    after = [float(block["seconds"]) for key, block in execution.items()
             if key in AFTER_THE_OTHERS and isinstance(block, Mapping) and isinstance(block.get("seconds"), (int, float))]
    if blocks or after:
        return round(max(blocks, default=0.0) + sum(after), 3)
    rows = [float(item["duration_seconds"]) for item in operations
            if before_first_turn(item) and isinstance(item.get("duration_seconds"), (int, float))]
    return round(sum(rows), 3) if rows else None


def nest_self_issued(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Put each row a call made on its own behalf right after that call, marked `within` it.

    apply_graph_to_network reads the devices before it compiles, so its evidence refresh
    is recorded just before it; its compensating rollback is recorded just after. Either
    way the row is part of the apply, and the timeline shows it under the apply rather
    than as a call the model made before it.

    A row the subject issued before the model's first turn (`before_first_turn`) is
    nobody's call: it stays where it happened, marked `before_first_turn`. Until
    2026-11-20 it waited, like an evidence refresh, for the first call and was shown inside
    it: KG_full_context's graph read read as made "inside update_config".
    """
    ordered: list[dict[str, Any]] = []
    waiting: list[dict[str, Any]] = []
    owner: str | None = None
    for step in steps:
        if step.get("type") == "call" and step.get("source"):
            if before_first_turn(step):
                ordered.append({**step, "before_first_turn": True})
            elif step["source"] == "apply_evidence_refresh" or owner is None:
                waiting.append(step)
            else:
                ordered.append({**step, "within": owner})
            continue
        ordered.append(step)
        if step.get("type") == "call":
            owner = step["tool"]
            ordered.extend({**nested, "within": owner} for nested in waiting)
            waiting = []
    ordered.extend(waiting)
    return ordered


def delegations_of(operations: list[Mapping[str, Any]]) -> list[tuple[int, Mapping[str, Any]]]:
    """Each row that handed a request to another agent, with its index in `ani_operations` (from 0).

    A subject with several agents (KG_sparql_full_multiagent, KG_sparql_simple_multiagent, KG_perfect_tools,
    full_baseline_multiagent, KG_sparql_*_specialists) files each request its orchestrator made to its reader or its
    writer as a row of its own (`read_knowledge_graph`, `write_knowledge_graph`; `read_network`,
    `write_network`; one `read_<domain>` per specialist), after the rows that agent made, with a
    `delegation` block: the agent, its model's seconds for the request (`model_seconds`) and the
    indexes of its rows (`operations`). The request's row is timed whole: its agent's turns and
    calls are inside its seconds.
    """
    return [(index, item["delegation"]) for index, item in enumerate(operations)
            if isinstance(item, Mapping) and isinstance(item.get("delegation"), Mapping)]


def delegated_rows(operations: list[Mapping[str, Any]]) -> dict[int, int]:
    """The rows made inside another agent's request: each one's index, to the index of that request's row."""
    inside: dict[int, int] = {}
    for index, delegation in delegations_of(operations):
        for position in delegation.get("operations") or []:
            if isinstance(position, int) and 0 <= position < len(operations) and position != index:
                inside[position] = index
    return inside


def nest_delegated(steps: list[dict[str, Any]], operations: list[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Put each row another agent made for a request right after that request's row, marked `within` it
    and `delegated`: filed before the request's row, it is part of it, as an evidence refresh is part
    of the apply that made it (`nest_self_issued`)."""
    inside = delegated_rows(operations)
    if not inside:
        return steps
    moved: dict[int, list[dict[str, Any]]] = {}
    kept: list[dict[str, Any]] = []
    for step in steps:
        position = step.get("position") if step.get("type") == "call" else None
        if isinstance(position, int) and position - 1 in inside:
            request = inside[position - 1]
            moved.setdefault(request + 1, []).append({
                **step, "within": str(operations[request].get("operation") or ""), "delegated": True})
            continue
        kept.append(step)
    ordered: list[dict[str, Any]] = []
    for step in kept:
        ordered.append(step)
        if step.get("type") == "call" and not step.get("within") and step.get("position") in moved:
            ordered.extend(moved.pop(step["position"]))
    for rest in moved.values():
        ordered.extend(rest)
    return ordered


def lead_agent(operations: list[Mapping[str, Any]]) -> str | None:
    """The agent the task reaches, for a subject with several: the one that filed the requests to the others
    (`delegations_of`). None for a subject with one agent."""
    requests = delegations_of(operations)
    if not requests:
        return None
    return str(operations[requests[0][0]].get("agent") or "orchestrator")


def agent_turns(execution: Mapping[str, Any], lead: str | None) -> dict[str, list[Mapping[str, Any]]]:
    """Each agent's turns, the lead's first: the lead's are `execution.model_turns`, each other agent's its
    `execution.agents.<agent>.model_turns`, each with its request and its turn within it (`turn_in_request`)."""
    turns = {lead or "orchestrator": [item for item in (execution.get("model_turns") or []) if isinstance(item, Mapping)]}
    agents = execution.get("agents") if isinstance(execution.get("agents"), Mapping) else {}
    for role, block in agents.items():
        if role != lead and isinstance(block, Mapping):
            turns[str(role)] = [item for item in (block.get("model_turns") or []) if isinstance(item, Mapping)]
    return turns


def request_details(delegation: Mapping[str, Any], asked: Mapping[str, Any] | None) -> dict[str, Any]:
    """What a request to another agent was, from its row's `delegation` and the record's `delegations`: the agent
    and its request's number, the request and the answer (the record keeps its first 4,000 characters), and what the
    request cost that agent."""
    asked = asked or {}
    return {"agent": delegation.get("agent"), "request_number": delegation.get("request_number"),
            "request": asked.get("request"), "answer": asked.get("answer"), "answer_chars": asked.get("answer_chars"),
            "answered": asked.get("ok"), "error": asked.get("error"), "llm_calls": delegation.get("llm_calls"),
            "model_seconds": delegation.get("model_seconds"),
            "turn_limit_reached": delegation.get("turn_limit_reached"), "writes": delegation.get("writes")}


def agent_thinking_step(role: str, turn: Mapping[str, Any], within: str,
                        messages: Mapping[tuple, Mapping[str, Any]]) -> dict[str, Any]:
    """One turn of an agent the task does not reach, inside the request it answers, with its words when the trace
    kept them."""
    message = messages.get((role, turn.get("request"), turn.get("turn_in_request"))) or {}
    return {
        "type": "thinking", "agent": role, "request": turn.get("request"), "turn": turn.get("turn_in_request"),
        "turn_of_agent": turn.get("turn"), "seconds": turn.get("seconds"), "kind": turn.get("kind"),
        "tool_calls": list(turn.get("tool_calls") or []), "content_chars": turn.get("content_chars"),
        "finish_reason": turn.get("finish_reason"), "text": message.get("text"), "reasoning": message.get("reasoning"),
        "error": turn.get("error"), "within": within, "delegated": True,
    }


def with_agents(steps: list[dict[str, Any]], operations: list[Mapping[str, Any]], execution: Mapping[str, Any],
                trace: Mapping[str, Any], delegations: Any) -> list[dict[str, Any]]:
    """The timeline of a subject with several agents, each step naming the agent that made it: the lead's turns
    (`agent`), each request with what was asked and answered (`delegation`), and under it the turns of the agent that
    answered it, each before the calls it made (its `operations`), as the lead's turns stand before theirs. Their
    turns are timed inside the request, as their calls are (`delegated_rows`)."""
    lead = lead_agent(operations)
    if lead is None:
        return steps
    turns_of: dict[tuple, list[Mapping[str, Any]]] = {}
    for role, turns in agent_turns(execution, lead).items():
        if role != lead:
            for turn in turns:
                turns_of.setdefault((role, turn.get("request")), []).append(turn)
    messages = {(item.get("agent"), item.get("request"), item.get("turn")): item
                for item in (trace.get("agent_messages") or []) if isinstance(item, Mapping)}
    asked = {item["index"]: item for item in (delegations or [])
             if isinstance(item, Mapping) and isinstance(item.get("index"), int)}
    ordered: list[dict[str, Any]] = []
    index = 0
    while index < len(steps):
        step = steps[index]
        index += 1
        if step.get("type") == "thinking":
            ordered.append({**step, "agent": step.get("agent") or lead})
            continue
        position = step.get("position")
        row = operations[position - 1] if isinstance(position, int) and 0 < position <= len(operations) else {}
        delegation = row.get("delegation") if isinstance(row.get("delegation"), Mapping) else None
        if step.get("within") or delegation is None:
            ordered.append(step)
            continue
        ordered.append({**step, "delegation": request_details(delegation, asked.get(position - 1))})
        calls = []
        while index < len(steps) and steps[index].get("type") == "call" and steps[index].get("delegated"):
            calls.append(steps[index])
            index += 1
        role = str(delegation.get("agent") or "agent")
        for turn in turns_of.get((role, delegation.get("request_number")), []):
            ordered.append(agent_thinking_step(role, turn, step["tool"], messages))
            claimed = {item for item in (turn.get("operations") or []) if isinstance(item, int)}
            ordered.extend(call for call in calls if call.get("position") in claimed)
            calls = [call for call in calls if call.get("position") not in claimed]
        ordered.extend(calls)
    return ordered


def cut_turns_of(turns: list[Mapping[str, Any]]) -> int | None:
    """How many turns were cut at max_tokens; None when none of them records its finish_reason (before
    2026-10-27)."""
    finishing = [turn for turn in turns if "finish_reason" in turn]
    return sum(1 for turn in finishing if turn.get("finish_reason") == "length") if finishing else None


def timeline(payload: Mapping[str, Any], trace: Mapping[str, Any]) -> dict[str, Any]:
    """The episode in order: each turn of thinking, then the calls that turn issued.

    Turns claim their calls by position, so an operation no turn claims — a compensating
    rollback, or evidence a SUT staged before the model's first turn — is emitted where it
    happened rather than dropped.

    `unaccounted` is what the episode's elapsed time holds beyond thinking, tools and the
    subject's preparation before the first turn (`before_first_turn`): transport, the loop's
    own bookkeeping, and anything that happened between them. It is reported rather than
    distributed, because nothing here measured it.
    """
    sut_result = payload.get("sut_result")
    sut_result = sut_result if isinstance(sut_result, Mapping) else {}
    execution = sut_result.get("execution") if isinstance(sut_result.get("execution"), Mapping) else {}
    operations = [item if isinstance(item, Mapping) else {} for item in (sut_result.get("ani_operations") or [])]
    turns = [item for item in (execution.get("model_turns") or []) if isinstance(item, Mapping)]
    turns_source = "record (execution.model_turns)"
    if not turns:
        turns = inferred_turns(trace, operations)
        turns_source = ("trace (inferred: one turn per model message, operations matched to its tool "
                        "calls by name; no per-turn timing)" if turns else "none")

    steps: list[dict[str, Any]] = []
    emitted: set[int] = set()

    def emit_calls_through(last: int) -> None:
        for position in range(1, min(last, len(operations)) + 1):
            if position not in emitted:
                emitted.add(position)
                steps.append(call_step(position, operations[position - 1]))

    # What the subject did before the model's first turn comes before turn 1, whichever
    # calls turn 1 claims: a first turn that made no call claims none, and these rows
    # would then be emitted before the next turn instead.
    leading = 0
    while leading < len(operations) and before_first_turn(operations[leading]):
        leading += 1
    emit_calls_through(leading)
    for turn in turns:
        positions = [int(item) for item in (turn.get("operations") or []) if isinstance(item, int)]
        # Anything that happened before this turn's first call belongs before the turn.
        if positions:
            emit_calls_through(min(positions) - 1)
        steps.append(thinking_step(turn, trace))
        if positions:
            emit_calls_through(max(positions))
    emit_calls_through(len(operations))
    steps = with_agents(nest_delegated(nest_self_issued(steps), operations), operations, execution, trace,
                        sut_result.get("delegations"))
    for index, step in enumerate(steps, start=1):
        step["step"] = index
    lead = lead_agent(operations)
    by_agent = agent_turns(execution, lead) if lead else {}

    timed = [turn for turn in turns if isinstance(turn.get("seconds"), (int, float))]
    thinking_seconds = round(sum(turn["seconds"] for turn in timed), 3) if timed else None
    # A row a call made on its own behalf is timed inside that call's duration, and so is a
    # row another agent made for a request (`delegated_rows`). A row the subject issued
    # before the first turn is inside no call: its time is `before_first_turn`.
    inside = delegated_rows(operations)
    tool_seconds = round(sum(
        operation.get("duration_seconds") or 0.0 for index, operation in enumerate(operations)
        if isinstance(operation.get("duration_seconds"), (int, float)) and not operation.get("source")
        and index not in inside), 3)
    preparation_seconds = before_first_turn_seconds(execution, operations)
    episode_seconds = execution.get("elapsed_seconds")
    # None, not 0, for a record whose turns carry no finish_reason (before 2026-10-27):
    # a reply cut at max_tokens is then told only by its length, and not guessed here.
    finishing = [turn for turn in turns if "finish_reason" in turn]
    return {
        "trace": {key: trace[key] for key in ("path", "available", "reason") if key in trace},
        "budget": budget_block(payload),
        "turns": len(turns),
        "turns_source": turns_source,
        "cut_turns": (sum(1 for turn in finishing if turn.get("finish_reason") == "length")
                      if finishing else None),
        # For a subject with several agents, each one's: `turns` and `cut_turns` are the lead's.
        **({"turns_by_agent": {role: len(turns) for role, turns in by_agent.items()},
            "cut_turns_by_agent": {role: cut_turns_of(turns) for role, turns in by_agent.items()}}
           if by_agent else {}),
        "seconds": {
            # None, not 0, when the subject recorded no turn timing (the baseline before
            # 2026-09-16): an unmeasured quantity must not read as an absent one.
            "thinking": thinking_seconds,
            "tools": tool_seconds,
            # None for a subject that prepares nothing before the first turn.
            "before_first_turn": preparation_seconds,
            "episode": episode_seconds,
            "unaccounted": (
                round(episode_seconds - (thinking_seconds or 0.0) - tool_seconds
                      - (preparation_seconds or 0.0), 3)
                if isinstance(episode_seconds, (int, float)) else None
            ),
        },
        "final_response": sut_result.get("final_response"),
        "steps": steps,
    }


def evaluation_rows(payload: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Oracle verdicts as a list of records rather than a mapping keyed by phase.

    The probes stay in `sut_result`-sized detail in the source; what a report needs is
    the verdict, the oracle that gave it, and how much it measured.
    """
    rows = []
    for phase, evaluation in (payload.get("evaluations") or {}).items():
        evaluation = evaluation if isinstance(evaluation, Mapping) else {}
        rows.append({
            "phase": phase,
            "oracle_id": evaluation.get("oracle_id"),
            "version": evaluation.get("version"),
            "passed": evaluation.get("passed"),
            "probe_count": len(evaluation.get("probes") or []),
        })
    return rows


def tool_access(payload: Mapping[str, Any]) -> dict[str, Any] | None:
    """Which graph tools the subject was given, or None for a subject that has no sets.

    The selection is a run condition, recorded in `model_parameters.tool_sets`; the tools
    it resolved to are what the subject reports under `graph_tool_access`. Both are read,
    so a result whose subject recorded only one of them still says what it knows.
    """
    provenance = payload.get("provenance") or {}
    parameters = provenance.get("model_parameters") or {}
    sut_result = payload.get("sut_result") or {}
    access = sut_result.get("graph_tool_access")
    access = dict(access) if isinstance(access, Mapping) else {}
    tool_sets = access.get("tool_sets") or parameters.get("tool_sets")
    if tool_sets is None and not access:
        return None
    graph_only = access.get("graph_only")
    if graph_only is None:
        graph_only = parameters.get("graph_only")
    return {
        "tool_sets": list(tool_sets or []),
        "tools": access.get("tools"),
        "graph_tools": access.get("graph_tools"),
        "apply_tool": access.get("apply_tool"),
        # Whether update_config and update_object were withdrawn, so that every repair
        # went through the graph; None for a result recorded before the subject said.
        "graph_only": graph_only,
    }


def layer_walk(payload: Mapping[str, Any]) -> dict[str, Any] | None:
    """How a subject that reads the graph by layer walked the layers, or None for another.

    kg_layer_agentic_ai logs every layer call in order (`sut_result.graph_layer.sequence`)
    and summarises the order the layers were visited in: the layers in order, the first
    one read, the layers entered at each device, and whether each device's first entries
    into L1-L4 came bottom-up, as its prompt asks.
    """
    sut_result = payload.get("sut_result") or {}
    graph_layer = sut_result.get("graph_layer")
    if not isinstance(graph_layer, Mapping):
        return None
    walk = {key: graph_layer.get(key) for key in (
        "order", "first_layer", "entries_by_device", "first_visits_in_order",
        "reads_by_layer", "writes_by_layer", "reached", "refused_by_kind", "sequence")}
    walk["guided"] = guided_walk(graph_layer.get("guided"), payload)
    return walk


def hop_walk(payload: Mapping[str, Any]) -> dict[str, Any] | None:
    """How far a subject that reads the graph one hop at a time walked, or None.

    kg_constraint_agentic_ai records it in `sut_result.graph_hop`: the nodes reached,
    every refusal by kind (`withdrawn`, `unreached`, and `unread` since the write contract
    of 2026-10-20) and the walk its refusals guided.
    """
    graph_hop = (payload.get("sut_result") or {}).get("graph_hop")
    if not isinstance(graph_hop, Mapping):
        return None
    return {
        "reached": graph_hop.get("reached"),
        "refused": graph_hop.get("refused"),
        "refused_by_kind": dict(graph_hop.get("refused_by_kind") or {}),
        "guided": guided_walk(graph_hop.get("guided"), payload),
    }


def write_refusals(payload: Mapping[str, Any]) -> dict[str, Any] | None:
    """The graph writes a subject refused before they ran, or None for one that does not.

    tool_kg_based_agentic_ai records them in `sut_result.graph_writes` (2026-10-20): a
    retired write asked for by name, or a change to a node no read had shown since the
    last build (`unread`). Not the `graph_writes` of `operation_counts`, which counts calls.
    """
    graph_writes = (payload.get("sut_result") or {}).get("graph_writes")
    if not isinstance(graph_writes, Mapping):
        return None
    return {"refused": graph_writes.get("refused"),
            "refused_by_kind": dict(graph_writes.get("refused_by_kind") or {})}


def guided_walk(guided: Any, payload: Mapping[str, Any]) -> dict[str, Any] | None:
    """What the walk refusals' pointers led to, apart from the agent's own walk.

    A refusal for a node not reached yet names a node already read next to it; the router
    files every such pointer and every pointed node an answer then brought in (the
    hints added after E15). `written` is those nodes an accepted graph write then named:
    7 of the 19 successes E16 gained wrote one (pistes_e17, B4), which no report showed.
    None when the record predates the hints; `written` is None when this script cannot
    tell a graph write from another call (the SUT's tool names failed to import).
    """
    if not isinstance(guided, Mapping):
        return None
    reached = [entry for entry in guided.get("reached_log") or [] if isinstance(entry, Mapping)]
    nodes = [str(entry.get("node")) for entry in reached if entry.get("node")]
    return {
        "pointers": guided.get("pointers"),
        "reached": guided.get("reached"),
        "reached_nodes": [{"node": str(entry.get("node")), "via": entry.get("via")}
                          for entry in reached if entry.get("node")],
        "written": (sorted(_named_by_accepted_writes(payload, nodes))
                    if KG_WRITE_TOOLS else None),
    }


def _named_by_accepted_writes(payload: Mapping[str, Any], nodes: list[str]) -> set[str]:
    """The nodes among `nodes` an accepted graph write named anywhere in its arguments:
    its node, either end of a relation, or a value such as a route's next hop."""
    named: set[str] = set()
    for operation in (payload.get("sut_result") or {}).get("ani_operations") or []:
        if not isinstance(operation, Mapping) or operation.get("ok") is False:
            continue
        if str(operation.get("operation")) not in KG_WRITE_TOOLS:
            continue
        text = json.dumps(operation.get("arguments") or {}, default=str)
        named.update(node for node in nodes
                     if re.search(r"(?<![\w.-])" + re.escape(node) + r"(?![\w.-])", text))
    return named


def run_summary(payload: Mapping[str, Any]) -> dict[str, Any]:
    """The identifying fields, gathered from the three places they currently live in."""
    provenance = payload.get("provenance") or {}
    sut_result = payload.get("sut_result") or {}
    execution = sut_result.get("execution") if isinstance(sut_result.get("execution"), Mapping) else {}
    metrics = payload.get("metrics") or {}
    return {
        "run_id": payload.get("run_id"),
        "created_at": payload.get("created_at"),
        "status": payload.get("status"),
        "experiment_id": payload.get("experiment_id"),
        "scenario": dict(payload.get("scenario") or {}),
        "sut_identity": provenance.get("sut_identity"),
        "sut_version": provenance.get("sut_version"),
        "configured_model": provenance.get("configured_model"),
        "sut_reported_model": provenance.get("sut_reported_model"),
        "provider_reported_model": provenance.get("provider_reported_model"),
        "model_agreement": model_agreement(provenance),
        "sut_status": sut_result.get("status"),
        "sut_verified": sut_result.get("verified"),
        "final_summary": (sut_result.get("final_response") or {}).get("summary"),
        # Evaluation parameter 13 on this episode: the injected fault in words, the
        # subject's stated diagnosis, and the judge's verdict on the two.
        "diagnosis": (dict(metrics["diagnosis"])
                      if isinstance(metrics.get("diagnosis"), Mapping) else None),
        "success": metrics.get("success"),
        "budget_seconds": execution.get("budget_seconds"),
        "elapsed_seconds": execution.get("elapsed_seconds"),
        "budget_exhausted": sut_result.get("status") == "timeout",
        "trace_ref": execution.get("trace_ref"),
        "tool_access": tool_access(payload),
        "layer_walk": layer_walk(payload),
        "hop_walk": hop_walk(payload),
        "write_refusals": write_refusals(payload),
    }


def report_document(payload: Mapping[str, Any], source_path: Path, source_bytes: bytes,
                    *, trace: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """The report itself: everything derived, plus the blocks it was derived from.

    The source is named and digested rather than only referenced, so a report can be
    matched back to the exact result it came from after either has been moved.
    """
    digest = knowledge_graph_digest(payload)
    trace = trace if trace is not None else read_trace(
        ((payload.get("sut_result") or {}).get("execution") or {}).get("trace_ref"))
    steps = timeline(payload, trace)
    document = {
        "report_version": REPORT_VERSION,
        "source": {
            "path": str(source_path),
            "sha256": hashlib.sha256(source_bytes).hexdigest(),
            "schema_version": payload.get("schema_version"),
        },
        "run": run_summary(payload),
        "error": payload.get("error"),
        "evaluations": evaluation_rows(payload),
        "metrics": payload.get("metrics"),
        # The repair oracle passed on a lab the subject left unchanged: an audit
        # beside the verdict, derived from the snapshots for a record that predates it.
        "repair_without_change": repair_without_change_of(payload),
        "operation_counts": operation_count_block(payload, digest),
        "time_by_phase": time_by_phase(payload, steps),
        "tokens": tokens_block(payload),
        # Each agent's share, for a subject with several; None for one.
        "agents": agents_block(payload),
        "validation": validation_block(payload, digest),
        "evaluation_parameters": evaluation_parameter_facts(payload),
        "device_configurations": device_configuration_summary(payload),
        "phase_durations": payload.get("phase_durations"),
        "timeline": steps,
        "knowledge_graph": digest,
        "sparql": sparql_digest(payload),
        "provenance": payload.get("provenance"),
        "sut_result": payload.get("sut_result"),
        "convergence_result": payload.get("convergence_result"),
        "cleanup_result": payload.get("cleanup_result"),
    }
    document["report_information"] = report_information(document)
    return document


# -- the "report information" items of the parameter sheet ----------------------------
#
# The shared sheet (Testbed parameters.xlsx, "report information") lists what a report
# has to say about one task. Most of it is already in the document above; the blocks
# below add the three it did not have (time split by phase, tokens, the validators'
# verdicts), the per-episode facts of the thirteen evaluation parameters, and an index
# that names where each sheet item lives in this document.

def time_by_phase(payload: Mapping[str, Any], steps: Mapping[str, Any]) -> dict[str, Any]:
    """Sheet item 6: the episode's seconds split into reflection, action and validation.

    Reflection is the model's own time (the turns). Action is what changed the network:
    device mutations and graph applies. Graph editing, graph building and reading are
    reported on their own rather than folded into either. Validation is the subject's
    public validations. Before the first turn is what the subject prepared for the model
    before calling it (`before_first_turn_seconds`). Unaccounted is transport and the loop's
    bookkeeping, as in the timeline.
    """
    sut_result = payload.get("sut_result")
    sut_result = sut_result if isinstance(sut_result, Mapping) else {}
    execution = sut_result.get("execution") if isinstance(sut_result.get("execution"), Mapping) else {}
    every_operation = [item for item in (sut_result.get("ani_operations") or []) if isinstance(item, Mapping)]
    # A row a call made on its own behalf (`source`) is timed inside that call: summed
    # again, the apply's evidence refresh would count its seconds twice. A row the subject
    # issued before the first turn is counted in `preparation` below.
    # A request to another agent (`delegations_of`) is split instead: its agent's model seconds
    # go to reflection, and its agent's calls, which are rows of their own, each to its phase.
    requests = delegations_of(every_operation)
    request_rows = {index for index, _ in requests}
    operations = [item for index, item in enumerate(every_operation)
                  if not item.get("source") and index not in request_rows]

    def seconds(predicate) -> float:
        return round(sum(float(item.get("duration_seconds") or 0.0) for item in operations
                         if isinstance(item.get("duration_seconds"), (int, float)) and predicate(item)), 3)

    def kind(item: Mapping[str, Any]) -> str | None:
        name = str(item.get("operation") or "")
        if name == STAGED_APPLY_TOOL:
            return "apply"
        if name in STAGING_TOOLS:
            return "graph_write"
        return kg_call_kind(name, item.get("category"))

    thinking = steps["seconds"]["thinking"]
    reflection = float(thinking) if isinstance(thinking, (int, float)) else None
    delegated: dict[str, float] = {}
    for _, delegation in requests:
        if isinstance(delegation.get("model_seconds"), (int, float)):
            agent = str(delegation.get("agent") or "agent")
            delegated[agent] = delegated.get(agent, 0.0) + float(delegation["model_seconds"])
    by_agent = None
    if requests:
        # The agent whose turns `model_turns` holds is the one that filed the requests.
        lead = str(every_operation[requests[0][0]].get("agent") or "orchestrator")
        by_agent = {lead: round(reflection, 3) if reflection is not None else None,
                    **{agent: round(value, 3) for agent, value in delegated.items()}}
        if delegated:
            reflection = (reflection or 0.0) + sum(delegated.values())
    action = seconds(lambda item: item.get("category") == "mutation" or kind(item) == "apply")
    editing = seconds(lambda item: kind(item) == "graph_write")
    building = seconds(lambda item: kind(item) == "build")
    reading = seconds(lambda item: item.get("category") == "read" or kind(item) in ("graph_read", "graph_call"))
    validation = seconds(lambda item: item.get("category") == "validation")
    preparation = before_first_turn_seconds(execution, every_operation)
    episode = execution.get("elapsed_seconds")
    accounted = (reflection or 0.0) + action + editing + building + reading + validation + (preparation or 0.0)
    split = {
        "reflection_seconds": round(reflection, 3) if reflection is not None else None,
        "action_seconds": action,
        "graph_editing_seconds": editing,
        "graph_building_seconds": building,
        "reading_seconds": reading,
        "validation_seconds": validation,
        "before_first_turn_seconds": preparation,
        "episode_seconds": episode,
        "unaccounted_seconds": (round(float(episode) - accounted, 3)
                                if isinstance(episode, (int, float)) else None),
        "note": ("the same clock as the timeline: reflection is the model's turns, the rest are the tool "
                 "calls' own durations; before_first_turn is what the subject prepared for the model before "
                 "its first turn, null when it prepared nothing; unaccounted is transport and the loop's "
                 "bookkeeping"
                 + ("; reflection is null because this subject recorded no turn timing, so its share "
                    "sits in unaccounted" if reflection is None else "")
                 + ("; with several agents, reflection is every agent's turns (reflection_by_agent), each "
                    "call an agent made for a request is counted in its own phase, and what a request took "
                    "beyond them (the documents retrieved for it, building its agent) is in unaccounted"
                    if requests else "")
                 + ("; with no graph, graph_editing is the staging of the changes a transaction sends, and "
                    "action includes the previews of that transaction"
                    if any(str(item.get("operation") or "") in (*STAGING_TOOLS, STAGED_APPLY_TOOL)
                           for item in operations) else "")),
    }
    if by_agent is not None:
        split["reflection_by_agent"] = by_agent
    return split


def request_rows(operations: list[Mapping[str, Any]], delegations: Any) -> list[dict[str, Any]]:
    """Each request the lead made to another agent, in order: its row (`position`, from 1), the agent and its request's
    number, the request (the record keeps its first 4,000 characters), the calls that agent made for it, by tool, its
    model calls and seconds, how long its answer was, and what a writer's request left (`writes`)."""
    asked = {item["index"]: item for item in (delegations or [])
             if isinstance(item, Mapping) and isinstance(item.get("index"), int)}
    rows = []
    for index, delegation in delegations_of(operations):
        made = [operations[position] for position in (delegation.get("operations") or [])
                if isinstance(position, int) and 0 <= position < len(operations) and position != index
                and not operations[position].get("source")]
        by_tool: dict[str, int] = {}
        for item in made:
            tool = str(item.get("operation") or "")
            by_tool[tool] = by_tool.get(tool, 0) + 1
        details = request_details(delegation, asked.get(index))
        rows.append({
            "position": index + 1, "agent": details["agent"], "request_number": details["request_number"],
            "request": details["request"] if details["request"] is not None else (
                (operations[index].get("arguments") or {}).get("request")
                if isinstance(operations[index].get("arguments"), Mapping) else None),
            "calls": len(made), "calls_with_error": sum(1 for item in made if item.get("error")),
            "calls_by_tool": by_tool, "llm_calls": details["llm_calls"], "model_seconds": details["model_seconds"],
            "answer_chars": details["answer_chars"], "answered": details["answered"], "error": details["error"],
            "turn_limit_reached": details["turn_limit_reached"], "writes": details["writes"],
        })
    return rows


def agents_block(payload: Mapping[str, Any]) -> dict[str, Any] | None:
    """Each agent's share of the episode, for a subject with several (full_baseline_multiagent, the multi-agent SPARQL
    subjects); None for a subject with one.

    Its model calls, tokens and model seconds are the subject's own counts (`execution.agents`). Its turns are those
    `agent_turns` gives, the ones cut at max_tokens among them. Its calls are the rows of `ani_operations` it made
    (`agent`), by tool and by category, the rows a call made on its own behalf (`source`) left out as everywhere
    else; a call with an error is one the surface refused or that failed, not a validation that found the fault. The
    lead's requests are those it made to each agent; another agent's, those it answered. `requests` lists them in
    order: to whom, what was asked, the calls the request made, by tool, and what it left (`request_rows`).
    """
    sut_result = payload.get("sut_result") if isinstance(payload.get("sut_result"), Mapping) else {}
    execution = sut_result.get("execution") if isinstance(sut_result.get("execution"), Mapping) else {}
    agents = execution.get("agents") if isinstance(execution.get("agents"), Mapping) else {}
    operations = [item if isinstance(item, Mapping) else {} for item in (sut_result.get("ani_operations") or [])]
    lead = lead_agent(operations)
    if lead is None:
        return None
    turns_by_agent = agent_turns(execution, lead)
    asked: dict[str, int] = {}
    for _, delegation in delegations_of(operations):
        role = str(delegation.get("agent") or "agent")
        asked[role] = asked.get(role, 0) + 1
    block: dict[str, Any] = {}
    # The agents the subject counted, then any a row names that it did not (a record without `execution.agents`).
    for role in dict.fromkeys([lead, *agents, *(str(item["agent"]) for item in operations if item.get("agent"))]):
        own = agents.get(role) if isinstance(agents.get(role), Mapping) else {}
        usage = own.get("token_usage") if isinstance(own.get("token_usage"), Mapping) else {}
        rows = [item for item in operations if item.get("agent") == role and not item.get("source")]
        by_tool: dict[str, int] = {}
        by_category: dict[str, int] = {}
        for item in rows:
            tool = str(item.get("operation") or "")
            category = str(item.get("category") or "tool")
            by_tool[tool] = by_tool.get(tool, 0) + 1
            by_category[category] = by_category.get(category, 0) + 1
        turns = turns_by_agent.get(role, [])
        block[role] = {
            "llm_calls": own.get("llm_calls"),
            "model_seconds": own.get("model_seconds"),
            "input_tokens": usage.get("input_tokens"),
            "output_tokens": usage.get("output_tokens"),
            "turns": len(turns),
            "cut_turns": cut_turns_of(turns),
            **({"requests_made": asked} if role == lead else {"requests_answered": asked.get(role, 0)}),
            "calls": len(rows),
            "calls_with_error": sum(1 for item in rows if item.get("error")),
            "calls_by_tool": by_tool,
            "calls_by_category": by_category,
            "tools": list(own.get("tools") or []),
        }
    return {"lead": lead, "agents": block, "requests": request_rows(operations, sut_result.get("delegations")),
            "note": ("each agent's model calls, tokens and model seconds as the subject counted them "
                     "(execution.agents); its turns, cut ones included; the rows of ani_operations it made, by tool "
                     "and by category (a row a call made on its own behalf left out); the lead's requests to each "
                     "agent, and the requests each other agent answered")}


def tokens_block(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Sheet item 5: what the model consumed, as the subject counted it."""
    recorded = payload.get("operation_counts") or {}
    sut_result = payload.get("sut_result")
    sut_result = sut_result if isinstance(sut_result, Mapping) else {}
    execution = sut_result.get("execution") if isinstance(sut_result.get("execution"), Mapping) else {}
    calls = recorded.get("llm_calls") or execution.get("llm_calls")
    output = recorded.get("output_tokens")
    return {
        "input_tokens": recorded.get("input_tokens"),
        "output_tokens": output,
        "total_tokens": recorded.get("total_tokens"),
        "llm_calls": calls,
        "output_tokens_per_call": (round(output / calls, 1) if isinstance(output, (int, float)) and calls else None),
        "recorded": recorded.get("input_tokens") is not None or recorded.get("output_tokens") is not None,
        "note": "counted by the subject from the provider's usage fields; depends on the model's tokenizer",
    }


def validation_block(payload: Mapping[str, Any], digest: Mapping[str, Any]) -> dict[str, Any]:
    """Sheet item 9: what the validators found: the public validation the subject ran,
    and the ontology validator where the subject has one."""
    sut_result = payload.get("sut_result")
    sut_result = sut_result if isinstance(sut_result, Mapping) else {}
    operations = [item for item in (sut_result.get("ani_operations") or []) if isinstance(item, Mapping)]
    public = [item for item in operations if item.get("category") == "validation"]
    failed = [item for item in public if item.get("ok") is not True]
    final = sut_result.get("final_observation") if isinstance(sut_result.get("final_observation"), Mapping) else {}
    return {
        "public_validations": len(public),
        "public_validations_failed": len(failed),
        "last_public_validation_passed": final.get("passed") if final else None,
        "ontology_validator": validator_counts(digest.get("validation")),
    }


def evaluation_parameter_facts(payload: Mapping[str, Any]) -> dict[str, Any]:
    """How this one episode counts in the thirteen evaluation parameters.

    Derived by the same code that computes the cell-level sheet
    (scripts/evaluation_parameters.py), so a per-task report and the numerical report
    cannot disagree about an episode.
    """
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "evaluation_parameters", REPO_ROOT / "scripts" / "evaluation_parameters.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules.setdefault("evaluation_parameters", module)
        spec.loader.exec_module(module)  # type: ignore[union-attr]
        facts = module.episode_facts(payload)
    except Exception as exc:  # noqa: BLE001 - the report must render without the scorer
        return {"available": False, "reason": f"{type(exc).__name__}: {exc}"}
    return {
        "available": True,
        "pass_rate": {"repair_passed": facts.repair_passed, "oracle_reached_a_verdict": facts.repair_judged},
        "tool_call_success_rate": {"accepted": facts.accepted, "calls": facts.actions},
        "repeat_action_rate": {"repeated": facts.repeats, "calls": facts.actions},
        "time_limit_rate": {"hit_time_limit": facts.hit_time_limit},
        "interaction_limit_rate": {"hit_interaction_limit": facts.hit_interaction_limit, "limits_set": facts.capped},
        "early_submission_rate": {"submitted": facts.submitted, "early_submission": facts.early_submission,
                                  "declared_completed": facts.declared_completed},
        "error_submission_rate": {"submitted_and_judged": bool(facts.submitted and facts.repair_judged),
                                  "wrong_submission": bool(facts.submitted and facts.repair_judged
                                                            and facts.repair_passed is not True)},
        "validator_error_detection_rate": {"validator_checked": facts.validator_checked,
                                           "validator_objected": facts.validator_objected},
        "llm_found_problem_rate": {"fault_located": facts.fault_located,
                                   "change_reached_the_faulty_device": facts.fault_device_written,
                                   "change_confirmed_on_the_faulty_device": facts.fault_device_changed,
                                   "edited_any_device": facts.edited_any_device},
        # Not one of the thirteen: where a failed fault episode failed, with the apply
        # log it was read from when the subject keeps one.
        "failure_class": {"class": facts.failure_class,
                          "apply_logged": facts.apply_logged,
                          "apply_outcomes": dict(facts.apply_outcomes),
                          "apply_refusal_kinds": dict(facts.apply_refusal_kinds)},
        "false_positive_rate": {"no_fault_episode": facts.fault_applicable is False,
                                "made_false_positive": facts.made_false_positive},
        "ani_call_type_ratio": dict(facts.buckets),
    }


def device_configuration_summary(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Sheet item 12 from the judge's side: every device's running configuration
    before and after the subject, as the judge snapshotted it (records from
    2026-09-16 on; `device_configurations` in the record points at the files)."""
    manifest = payload.get("device_configurations")
    if not isinstance(manifest, Mapping):
        return {"available": False, "reason": "the judge took no device snapshots for this record"}
    snapshots = {label: snapshot for label, snapshot in (manifest.get("snapshots") or {}).items()
                 if isinstance(snapshot, Mapping)}
    changes = manifest.get("changes") if isinstance(manifest.get("changes"), Mapping) else {}
    # The get_running_config(format=json) reads a graph is built from (2026-10-27 on).
    structured = {label: read for label, read in (manifest.get("structured") or {}).items() if isinstance(read, Mapping)}
    names = sorted({str(name) for snapshot in snapshots.values() for name in (snapshot.get("devices") or {})})
    rows = []
    for name in names:
        entries = {label: (snapshot.get("devices") or {}).get(name) for label, snapshot in snapshots.items()}
        entries = {label: entry for label, entry in entries.items() if isinstance(entry, Mapping)}
        reads = {label: (read.get("devices") or {}).get(name) for label, read in structured.items()}
        fault = (changes.get("healthy_to_before_sut") or {}).get(name)
        sut = (changes.get("before_sut_to_after_sut") or {}).get(name)
        rows.append({
            "device": name,
            "kind": next((entry.get("kind") for entry in entries.values() if entry.get("kind")), None),
            "snapshots": {label: entry.get("ok") is True for label, entry in entries.items()},
            "structured": {label: isinstance(read, Mapping) and read.get("ok") is True for label, read in reads.items()},
            "changed_by_fault": fault is not None,
            "changed_by_sut": sut is not None,
            "fault_change": dict(fault) if isinstance(fault, Mapping) else None,
            "sut_change": dict(sut) if isinstance(sut, Mapping) else None,
        })
    return {
        "available": True,
        "directory": manifest.get("directory"),
        "snapshots_taken": sorted(snapshots),
        "snapshots_failed": sorted(label for label, snapshot in snapshots.items() if snapshot.get("ok") is not True),
        "structured_taken": sorted(structured),
        "changed_by_sut": [str(name) for name in (manifest.get("changed_by_sut") or [])],
        "devices": rows,
        "note": manifest.get("note"),
    }


#: The sheet's items, in its order, and where each one is read in this document.
REPORT_INFORMATION_ITEMS = (
    ("each ANI tool called by the agent, with the parameters",
     "timeline.steps[type=call] (tool, arguments, ok, error); sut_result.ani_operations"),
    ("whether each tool call succeeded", "timeline.steps[type=call].ok; operation_counts"),
    ("each KG tool called by the agent", "knowledge_graph.calls (kind, tool, arguments, error); knowledge_graph.by_tool"),
    ("whether the agent ran out of time", "timeline.budget.exhausted, time_by_phase, run.budget_exhausted"),
    ("number of tokens used by the LLM", "tokens"),
    ("time, split into reflection, action and validation", "time_by_phase"),
    ("number of interactions with the ANI", "operation_counts (containerlab_*), evaluation_parameters.tool_call_success_rate.calls"),
    ("number of interactions with the graph", "operation_counts.graph_*, knowledge_graph.summary"),
    ("number of errors detected by the validators", "validation"),
    ("whether the task is a success", "run.success, evaluations, metrics"),
    ("information on the state of the KG", "knowledge_graph (builds, coverage, artifacts); files.graphs when exported"),
    ("information on the state of the network", "device_configurations (every device's running configuration healthy, before and "
                                                "after the subject, with what changed); evaluations (probes); "
                                                "knowledge_graph.artifacts.network_state; files.devices when exported"),
    ("the model's reasoning", "timeline.steps[type=thinking].reasoning (from the trace)"),
)


def report_information(document: Mapping[str, Any]) -> list[dict[str, Any]]:
    tokens = document.get("tokens") or {}
    validation = document.get("validation") or {}
    counts = document.get("operation_counts") or {}
    steps = (document.get("timeline") or {}).get("steps") or []
    calls = [step for step in steps if step.get("type") == "call"]
    kg = document.get("knowledge_graph") or {}
    values: list[Any] = [
        len(calls),
        f"{sum(1 for step in calls if step.get('ok'))} of {len(calls)} succeeded",
        (kg.get("summary") or {}).get("calls"),
        (document.get("timeline") or {}).get("budget", {}).get("exhausted"),
        tokens.get("total_tokens") if tokens.get("recorded") else "not recorded by this subject",
        {key: value for key, value in (document.get("time_by_phase") or {}).items() if key.endswith("_seconds")},
        counts.get("containerlab_reads", 0) + counts.get("containerlab_mutations", 0) + counts.get("sut_validations", 0)
        if isinstance(counts.get("containerlab_reads"), int) else None,
        (kg.get("summary") or {}).get("calls"),
        validation.get("public_validations_failed"),
        (document.get("run") or {}).get("success"),
        "see knowledge_graph",
        (f"{len(devices['changed_by_sut'])} device(s) changed by the subject: {', '.join(devices['changed_by_sut']) or 'none'}"
         if (devices := document.get("device_configurations") or {}).get("available")
         else "no device snapshots in this record; see evaluations and the network state artifacts"),
        f"{sum(1 for step in steps if step.get('type') == 'thinking' and step.get('reasoning'))} turns carry a reasoning span",
    ]
    return [{"item": item, "where": where, "value": value}
            for (item, where), value in zip(REPORT_INFORMATION_ITEMS, values)]


# -- html rendering, from the same document -------------------------------------


def tool_access_rows(access: Mapping[str, Any] | None) -> dict[str, str]:
    """The run table's rows for the graph tool sets; none for a subject without them."""
    if not access:
        return {}
    rows = {"tool sets": escaped(", ".join(access.get("tool_sets") or []) or "(none)")}
    for name, tools in (access.get("tools") or {}).items():
        rows[f"· {name}"] = (", ".join(f"<code>{escaped(tool)}</code>" for tool in tools)
                             or "<em>no tool</em>")
    if access.get("apply_tool") is not None:
        rows["apply_graph_to_network"] = mark(access["apply_tool"], yes="offered", no="not offered")
    if access.get("graph_only") is not None:
        rows["direct device writes"] = (
            "<strong>withdrawn: graph only</strong>, every repair went through the graph and "
            "<code>apply_graph_to_network</code>" if access["graph_only"]
            else "offered: <code>update_config</code>, <code>update_object</code>")
    return rows


def refused_text(by_kind: Mapping[str, Any] | None) -> str:
    """`unreached 3, unread 1`, the kinds that occurred; `none` when none did."""
    refused = {kind: count for kind, count in (by_kind or {}).items() if count}
    return ", ".join(f"{kind} {count}" for kind, count in refused.items()) or "none"


def guided_text(guided: Mapping[str, Any] | None) -> str:
    """What the refusals' pointers led to, in one line; or why there is nothing to say."""
    if guided is None:
        return "not recorded (the record predates the hints)"
    text = (f"{guided.get('pointers') or 0} pointer(s); {guided.get('reached') or 0} node(s) "
            "reached after one")
    written = guided.get("written")
    if written is not None:
        text += f", {len(written)} then named by an accepted write"
    nodes = guided.get("reached_nodes") or []
    if nodes:
        marked = set(written or ())
        text += ": " + ", ".join(
            entry["node"] + (" [written]" if entry["node"] in marked else "")
            + (f" (via {entry['via']})" if entry.get("via") else "") for entry in nodes)
    return text


def layer_walk_rows(walk: Mapping[str, Any] | None) -> dict[str, str]:
    """The run table's rows for a walk by layer; none for a subject that has none."""
    if not walk:
        return {}
    in_order = walk.get("first_visits_in_order") or {}
    entries = walk.get("entries_by_device") or {}
    reads, writes = walk.get("reads_by_layer") or {}, walk.get("writes_by_layer") or {}
    return {
        "layer order": escaped(" → ".join(walk.get("order") or []) or "(no layer read)"),
        "layers entered, by device": escaped("; ".join(
            f"{device}: {' → '.join(layers)}" + ("" if in_order.get(device, True) else " (not bottom-up)")
            for device, layers in entries.items()) or "(none)"),
        "layer reads / writes": escaped(" · ".join(
            f"{layer} {reads.get(layer, 0)}/{writes.get(layer, 0)}" for layer in reads)),
        "nodes reached": escaped(walk.get("reached") if walk.get("reached") is not None
                                 else "not recorded"),
        "layer refusals": escaped(refused_text(walk.get("refused_by_kind"))),
        "guided by refusals": escaped(guided_text(walk.get("guided"))),
    }


def hop_walk_rows(walk: Mapping[str, Any] | None) -> dict[str, str]:
    """The run table's rows for a walk one hop at a time; none for a subject without one."""
    if not walk:
        return {}
    return {
        "nodes reached": escaped(walk.get("reached") if walk.get("reached") is not None
                                 else "not recorded"),
        "hop refusals": escaped(refused_text(walk.get("refused_by_kind"))),
        "guided by refusals": escaped(guided_text(walk.get("guided"))),
    }


def write_refusal_rows(refusals: Mapping[str, Any] | None) -> dict[str, str]:
    """The run table's row for the graph writes refused before they ran; none without."""
    if not refusals:
        return {}
    return {"graph writes refused": escaped(refused_text(refusals.get("refused_by_kind")))}


def layer_walk_html(walk: Mapping[str, Any] | None) -> str:
    """Every layer call in order, for a subject that reads the graph by layer."""
    if not walk or not walk.get("sequence"):
        return ""
    rows = [[escaped(call.get("step")), f"<code>{escaped(call.get('tool'))}</code>",
             escaped(call.get("kind")), escaped(call.get("device") or ""),
             escaped(" ".join(part for part in (call.get("action"), call.get("node")) if part)),
             mark(call.get("ok"), yes="answered", no=f"refused: {call.get('refused') or 'error'}")]
            for call in walk["sequence"]]
    return ("<section><h2>Layer walk</h2>"
            + rows_table(["Step", "Tool", "Kind", "Device", "Action and node", "Outcome"], rows)
            + "</section>")


def escaped(value: Any) -> str:
    return html.escape(str(value if value is not None else ""))


def json_block(value: Any) -> str:
    rendered = json.dumps(value, indent=2, sort_keys=True, default=str)
    return f"<pre>{html.escape(rendered)}</pre>"


def mapping_table(values: Mapping[str, Any]) -> str:
    rows = "".join(
        f"<tr><th>{escaped(key)}</th><td>{escaped(value)}</td></tr>"
        for key, value in values.items()
    )
    return f"<table><tbody>{rows}</tbody></table>"


def rows_table(headers: list[str], rows: list[list[str]], classes: list[str] | None = None) -> str:
    """A table of rows; `classes`, one per row, names each row's class (an empty one, none)."""
    head = "".join(f"<th>{escaped(header)}</th>" for header in headers)
    body = "".join(
        (f'<tr class="{escaped(classes[index])}">' if classes and index < len(classes) and classes[index] else "<tr>")
        + "".join(f"<td>{cell}</td>" for cell in row) + "</tr>"
        for index, row in enumerate(rows))
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def agent_class(role: Any) -> str:
    """The class of an agent's rows and name, for a subject with several (`agent-reader`)."""
    return "agent-" + (re.sub(r"[^a-z0-9-]", "", str(role or "").lower()) or "agent")


def agent_cell(role: Any) -> str:
    return f'<span class="agent {agent_class(role)}">{escaped(role)}</span>' if role else ""


def seconds_cell(value: Any) -> str:
    return escaped(f"{value:.3f}" if isinstance(value, (int, float)) else value)


def arguments_cell(call: Mapping[str, Any]) -> str:
    """The parameters the model chose for this call, verbatim.

    Null and empty are shown differently on purpose: a tool that takes none is not a
    call whose arguments were never written down.
    """
    arguments = call.get("arguments")
    if arguments is None:
        return "<em>not recorded</em>"
    if arguments in ({}, []):
        return "<em>none</em>"
    rendered = json.dumps(arguments, indent=2, sort_keys=True, default=str, ensure_ascii=False)
    return f'<pre class="args">{html.escape(rendered)}</pre>'


def operation_counts_html(counts: Mapping[str, Any]) -> str:
    """The derived counts, then the judge's own underneath.

    `validator_problems_by_check` is spelled out on one line rather than dropped: the
    total says how much the validator objected to, the breakdown says to what.
    """
    display: dict[str, Any] = {}
    for key, value in counts.items():
        if key == "recorded":
            continue
        if key == "validator_problems_by_check":
            display[key] = ", ".join(f"{name} {count}" for name, count in value.items())
        else:
            display[key] = value
    return ("<section><h2>Operation counts</h2>"
            + mapping_table(display)
            + "<h3>As recorded by the judge</h3>"
            + mapping_table(counts.get("recorded") or {})
            + "</section>")


def collected_artifacts_html(collected: Mapping[str, Any] | None) -> str:
    """What the report copied aside, and what it could not."""
    if not collected:
        return "<p>No artifact was collected for this report.</p>"
    rows = []
    for name, record in collected.items():
        if name == "directory" or not isinstance(record, Mapping):
            continue
        rows.append([
            escaped(name.replace("_", " ")),
            f"<code>{escaped(record.get('path'))}</code>",
            escaped(len(record.get("files") or [])),
            escaped(record.get("bytes")),
            escaped(record.get("error")),
        ])
    return (f"<p>Collected under <code>{escaped(collected.get('directory'))}</code>.</p>"
            + rows_table(["Artifact", "Copied to", "Files", "Bytes", "Error"], rows))


#: The verdict a reader looks for first. Three states, not two: a run that never reached
#: a verdict has not failed the test, and colouring it red would say it did.
VERDICT_STATES = {
    "pass": ("✓", "PASS"),
    "fail": ("✗", "FAIL"),
    "error": ("⚠", "RUN ERROR"),
}


def run_verdict(document: Mapping[str, Any]) -> dict[str, Any]:
    """Passed, failed, or never concluded — and what decided it.

    `metrics.success` is the test verdict: the environment phases, convergence, and the
    SUT's own completion and verification, all four. A lifecycle failure is reported
    apart, because an episode whose testbed never deployed says nothing about the agent.
    """
    metrics = document.get("metrics") or {}
    if document["run"].get("status") == "failed":
        state = "error"
    else:
        state = "pass" if metrics.get("success") is True else "fail"
    symbol, label = VERDICT_STATES[state]
    error = document.get("error") or {}
    return {
        "state": state,
        "symbol": symbol,
        "label": label,
        "detail": (
            f"the run failed in {error.get('phase')}: {error.get('message')}"
            if state == "error" else None
        ),
        # What `success` was made of, so a failure says which part gave way.
        "conditions": {
            "environment (healthy, degradation, repair, preservation)":
                metrics.get("environment_success"),
            "converged": metrics.get("converged"),
            "SUT completed": metrics.get("sut_completed"),
            "SUT verified": metrics.get("sut_verified"),
        },
        "repair_without_change": document.get("repair_without_change"),
    }


def mark(value: Any, yes: str = "passed", no: str = "failed", unknown: str = "unknown") -> str:
    """A verdict as a symbol and a word.

    Never the symbol alone: colour and glyph are the fast read, the word is the one that
    survives a black-and-white print, a screen reader and a copy-paste into a mail.
    """
    if value is True:
        return f'<span class="mark ok">✓</span> {escaped(yes)}'
    if value is False:
        return f'<span class="mark bad">✗</span> {escaped(no)}'
    return f'<span class="mark unknown">–</span> {escaped(unknown)}'


def html_mapping_table(values: Mapping[str, str]) -> str:
    """`mapping_table` for values that are already HTML fragments."""
    rows = "".join(f"<tr><th>{escaped(key)}</th><td>{value}</td></tr>" for key, value in values.items())
    return f"<table><tbody>{rows}</tbody></table>"


def seconds_text(value: Any) -> str | None:
    return f"{value:.3f} s" if isinstance(value, (int, float)) else None


def phase_seconds_text(value: Any) -> str:
    """A value of `time_by_phase` in words: seconds, or each agent's (`reflection_by_agent`)."""
    if isinstance(value, Mapping):
        return ", ".join(f"{key} {seconds_text(seconds) or seconds}" for key, seconds in value.items())
    return f"{value:.3f} s" if isinstance(value, (int, float)) else str(value)


def budget_verdict(budget: Mapping[str, Any]) -> str:
    """The answer to \"did it run out of time?\", in words.

    Exhausted is said first: an episode cut off at the deadline is the case a reader is
    looking for, and it stays true whether or not the arithmetic overran by a second.
    """
    if budget.get("exhausted"):
        return ('<span class="mark bad">✗</span> budget exhausted - the episode was '
                f"cut off at {seconds_text(budget['granted_seconds'])}")
    if budget.get("exceeded"):
        return ('<span class="mark warn">⚠</span> budget exceeded by '
                f"{seconds_text(budget['overrun_seconds'])} - a turn or a call already "
                "running at the deadline was waited for")
    if budget.get("exceeded") is None:
        return ('<span class="mark unknown">–</span> unknown - the result carries '
                "no budget or no elapsed time")
    return '<span class="mark ok">✓</span> within budget'


def thinking_cell(step: Mapping[str, Any]) -> str:
    """What the model said on that turn, reasoning first when it came back apart."""
    blocks = []
    if step.get("reasoning"):
        blocks.append("<p><em>reasoning</em></p>"
                      f'<pre class="args">{html.escape(str(step["reasoning"]))}</pre>')
    if step.get("text"):
        blocks.append(f'<pre class="args">{html.escape(str(step["text"]))}</pre>')
    if blocks:
        return "".join(blocks)
    chars = step.get("content_chars")
    if chars:
        # The turn produced prose the trace did not keep. Saying how much there was is
        # not the same as saying there was none.
        return f"<em>{escaped(chars)} characters, not in the trace</em>"
    return "<em>no text</em>"


def diagnosis_html(block: Mapping[str, Any] | None) -> str:
    """Parameter 13 on this episode, readable without the JSON: what was injected,
    what the subject said, and whether the judge found them to be the same fault."""
    if not isinstance(block, Mapping):
        return ""
    found = block.get("found")
    components = [part for part in (block.get("components") or []) if isinstance(part, Mapping)]
    partly = (f" ({block['components_found']} of {len(components)} faults found)"
              if components and isinstance(block.get("components_found"), int) else "")
    verdict = mark(found, yes="found the problem", no="did not find the problem" + partly,
                   unknown=str(block.get("reason") or "not judged"))
    judge = block.get("judge") if isinstance(block.get("judge"), Mapping) else {}
    score = block.get("score")
    rows = {
        "verdict": verdict,
        "injected fault": escaped(block.get("reference")),
        "stated diagnosis": escaped(block.get("hypothesis")),
        "diagnosis source": escaped(block.get("hypothesis_source")),
        "ParaPLUIE score (log p(Yes) - log p(No))": escaped(
            f"{score:+.3f}" if isinstance(score, (int, float)) else score),
    }
    if components:
        # A combined scenario: each fault was judged alone, and the score above is the
        # lowest of theirs (benchmarks/core/diagnosis.py, assess_diagnosis).
        rows["ParaPLUIE score (log p(Yes) - log p(No))"] += " (the lowest of the faults below)"
        for part in components:
            part_score = part.get("score")
            rows[f"fault {part.get('index')} of {len(components)}"] = (
                mark(part.get("found"), yes="found", no="not found") + " · "
                + escaped(f"{part_score:+.3f}" if isinstance(part_score, (int, float)) else part_score)
                + " · " + escaped(part.get("reference")))
    rows |= {
        "judge": escaped(
            f"{judge.get('model')} at {judge.get('api_base')} ({judge.get('prompt_id')}, {judge.get('method')})"
            if judge else None),
        "reason": escaped(block.get("reason")),
    }
    return ("<section><h2>Diagnosis (LLM found the problem)</h2>"
            + html_mapping_table(rows) + "</section>")


def writes_text(writes: Any) -> str | None:
    """What a request to a writer left: its counts that are not 0 (`{"staged": 1, "pending": 1, ...}`), or
    that it left nothing; None for a request that writes nothing (a reader's)."""
    if isinstance(writes, Mapping):
        counts = [f"{count} {name}" for name, count in writes.items() if count]
        return ", ".join(counts) if counts else "nothing written"
    return f"{writes} writes" if writes else None


def answer_cell(delegation: Mapping[str, Any]) -> str:
    """What a request to another agent cost it, and its answer, folded: the request itself is the call's arguments."""
    agent = delegation.get("agent") or "agent"
    seconds = delegation.get("model_seconds")
    cost = [f"request {delegation.get('request_number')} to the {agent}",
            f"{delegation.get('llm_calls')} model call" + ("" if delegation.get("llm_calls") == 1 else "s"),
            f"{seconds:.1f} s of model time" if isinstance(seconds, (int, float)) else None,
            writes_text(delegation.get("writes")),
            "turn limit reached" if delegation.get("turn_limit_reached") else None]
    head = " · ".join(escaped(part) for part in cost if part)
    answer = delegation.get("answer")
    if isinstance(answer, str) and answer.strip():
        chars = delegation.get("answer_chars")
        kept = (f"<p><em>the first {len(answer)} of its {escaped(chars)} characters</em></p>"
                if isinstance(chars, int) and chars > len(answer) else "")
        body = f"<p><em>the {escaped(agent)}'s answer</em></p>{kept}<pre class=\"args\">{html.escape(answer)}</pre>"
    elif delegation.get("error"):
        body = f"<p><em>no answer: {escaped(delegation['error'])}</em></p>"
    else:
        body = "<p><em>no answer recorded</em></p>"
    return f"<details><summary>{head}</summary>{body}</details>"


def agents_html(block: Mapping[str, Any] | None) -> str:
    """Who did what, for a subject with several agents: each one's model calls, turns, tokens and calls."""
    if not isinstance(block, Mapping) or not isinstance(block.get("agents"), Mapping):
        return ""
    rows, classes = [], []
    for role, own in block["agents"].items():
        cut = own.get("cut_turns")
        made = own.get("requests_made")
        requests = (", ".join(f"{count} to the {escaped(other)}" for other, count in made.items()) or "none"
                    if isinstance(made, Mapping) else f"answered {escaped(own.get('requests_answered'))}")
        seconds = own.get("model_seconds")
        rows.append([
            agent_cell(role) + (" <em>(lead)</em>" if role == block.get("lead") else ""),
            escaped(own.get("llm_calls")),
            escaped(own.get("turns")) + (f" ({escaped(cut)} cut at max_tokens)" if cut else ""),
            escaped(f"{seconds:.1f}" if isinstance(seconds, (int, float)) else seconds),
            f"{escaped(own.get('input_tokens'))} / {escaped(own.get('output_tokens'))}",
            requests,
            escaped(own.get("calls")) + (f" ({escaped(own['calls_with_error'])} with an error)"
                                         if own.get("calls_with_error") else ""),
            escaped(", ".join(f"{tool} {count}" for tool, count in (own.get("calls_by_tool") or {}).items())),
        ])
        classes.append(agent_class(role))
    requests = [item for item in (block.get("requests") or []) if isinstance(item, Mapping)]
    asked = [[
        escaped(item.get("position")), agent_cell(item.get("agent")), escaped(item.get("request_number")),
        f'<pre class="args">{escaped(item.get("request"))}</pre>',
        escaped(item.get("calls")) + (f" ({escaped(item['calls_with_error'])} with an error)"
                                      if item.get("calls_with_error") else "")
        + (f"<br>{escaped(', '.join(f'{tool} {count}' for tool, count in item['calls_by_tool'].items()))}"
           if item.get("calls_by_tool") else ""),
        escaped(item.get("llm_calls")),
        (f"{escaped(item.get('answer_chars'))} characters" if item.get("answered") is not False
         else "no answer: " + escaped(item.get("error")))
        + (" · turn limit reached" if item.get("turn_limit_reached") else "")
        + (f" · {escaped(writes_text(item.get('writes')))}" if writes_text(item.get("writes")) else ""),
    ] for item in requests]
    return ("<section><h2>Agents (who did what)</h2>"
            f"<p>{escaped(block.get('note'))}</p>"
            + rows_table(["Agent", "Model calls", "Turns", "Model seconds", "Tokens in / out", "Requests",
                          "Calls", "Calls by tool"], rows, classes)
            + (("<h3>Requests, in order</h3>"
                + rows_table(["Row", "To", "Its request", "Request", "Calls it made", "Model calls", "Answer"], asked,
                             [agent_class(item.get("agent")) for item in requests])) if requests else "")
            + "</section>")


def timeline_html(steps: Mapping[str, Any]) -> str:
    """The episode in order, thinking and calls in the same table.

    One table rather than two: the point of the timeline is where a thought sits relative
    to the calls around it, which two tables side by side would lose. For a subject with
    several agents, each row names the agent that made it, and is tinted with its colour.
    """
    rows = []
    agents = []
    for step in steps["steps"]:
        agents.append(step.get("agent"))
        if step["type"] == "thinking" and step.get("delegated"):
            # A turn of the agent that answers the request above it: timed inside the request.
            finish = step.get("finish_reason")
            finish = (" · <strong>cut at max_tokens</strong>" if finish == "length"
                      else f" · finish_reason {escaped(finish)}" if finish not in (None, "stop", "tool_calls")
                      else "")
            detail = ", ".join(step.get("tool_calls") or [])
            rows.append([
                "↳", "thinking",
                f"request {escaped(step.get('request'))} · turn {escaped(step.get('turn'))} · "
                f"{escaped(step.get('kind'))}" + (f" · {escaped(detail)}" if detail else "") + finish
                + f" · inside <code>{escaped(step.get('within'))}</code>",
                seconds_cell(step.get("seconds")), thinking_cell(step),
                escaped(step.get("error")),
            ])
        elif step["type"] == "thinking":
            label = f"turn {escaped(step.get('turn'))}"
            what = escaped(step.get("kind"))
            detail = ", ".join(step.get("tool_calls") or [])
            # The ordinary ends say nothing a row does not already show; any other is
            # how the provider stopped the reply, "length" being max_tokens.
            finish = step.get("finish_reason")
            finish = (" · <strong>cut at max_tokens</strong>" if finish == "length"
                      else f" · finish_reason {escaped(finish)}" if finish not in (None, "stop", "tool_calls")
                      else "")
            rows.append([
                escaped(step["step"]), "thinking",
                f"{label} · {what}" + (f" · {escaped(detail)}" if detail else "") + finish,
                seconds_cell(step.get("seconds")), thinking_cell(step),
                escaped(step.get("error")),
            ])
        elif step.get("before_first_turn"):
            # Issued by the subject's own code before the model was first called (its graph,
            # the configurations it hands the model): no call made it, and none is counted.
            rows.append([
                escaped(step["step"]), "before turn 1",
                f"<code>{escaped(step['tool'])}</code> · by the subject, before the model's first turn"
                f" ({escaped(step.get('source'))})",
                seconds_cell(step.get("seconds")),
                mark(step["ok"], "ok", "failed") + " " + arguments_cell(step),
                escaped(step.get("error")),
            ])
        elif step.get("within") and step.get("delegated"):
            # Made by another agent for the request above it: shown, and timed inside the request.
            rows.append([
                "↳", "inside",
                f"<code>{escaped(step['tool'])}</code> · inside <code>{escaped(step['within'])}</code>"
                f", by the {escaped(step.get('agent') or 'agent')}"
                + (f" · {escaped(step.get('graph_kind') or step.get('category'))}"),
                seconds_cell(step.get("seconds")),
                mark(step["ok"], "ok", "failed") + " " + (sparql_cell(step) or arguments_cell(step)),
                escaped(step.get("error")),
            ])
        elif step.get("within"):
            # Made by the call above it, on its own behalf: shown, not counted as a call.
            rows.append([
                "↳", "inside",
                f"<code>{escaped(step['tool'])}</code> · inside <code>{escaped(step['within'])}</code>"
                f" ({escaped(step.get('source'))})",
                seconds_cell(step.get("seconds")),
                mark(step["ok"], "ok", "failed") + " " + arguments_cell(step),
                escaped(step.get("error")),
            ])
        else:
            delegation = step.get("delegation") if isinstance(step.get("delegation"), Mapping) else None
            rows.append([
                escaped(step["step"]), "call",
                f"<code>{escaped(step['tool'])}</code> · {escaped(step.get('graph_kind') or step.get('category'))}"
                + (f" · to the {agent_cell(delegation.get('agent'))}" if delegation else ""),
                seconds_cell(step.get("seconds")),
                mark(step["ok"], "ok", "failed") + " " + (sparql_cell(step) or arguments_cell(step))
                + (answer_cell(delegation) if delegation else ""),
                escaped(step.get("error")),
            ])
    seconds = steps["seconds"]
    budget = steps["budget"]
    by_agent = steps.get("turns_by_agent") or {}
    cut_by_agent = steps.get("cut_turns_by_agent") or {}
    summary = {
        "granted": seconds_text(budget["granted_seconds"]),
        "used": seconds_text(budget["used_seconds"]),
        "remaining": seconds_text(budget["remaining_seconds"]),
        "budget verdict": budget_verdict(budget),
        "turns": steps["turns"],
        "turns cut at max_tokens": (steps["cut_turns"] if steps.get("cut_turns") is not None
                                    else "not recorded (finish_reason is kept from 2026-10-27 on)"),
        # For a subject with several agents, `turns` above are the lead's.
        **({"turns by agent": " · ".join(
            f"{role} {count}" + (f" ({cut_by_agent[role]} cut at max_tokens)" if cut_by_agent.get(role) else "")
            for role, count in by_agent.items())} if by_agent else {}),
        **({"before the first turn (subject)": seconds_text(seconds["before_first_turn"])}
           if seconds.get("before_first_turn") is not None else {}),
        # The other agents think inside the requests they answer, which are timed as calls.
        ("thinking (the lead's; the other agents' is inside their requests)" if by_agent else "thinking"):
            seconds_text(seconds["thinking"]),
        "tools": seconds_text(seconds["tools"]),
        "unaccounted": seconds_text(seconds["unaccounted"]),
        "invoke_sut (judge side)": seconds_text(budget["invoke_sut_seconds"]),
        "trace": steps["trace"].get("path") if steps["trace"].get("available") else (
            steps["trace"].get("reason") or "unavailable"),
    }
    conclusion = ""
    if steps.get("final_response"):
        conclusion = ("<h3>The model's conclusion</h3>"
                      + mapping_table(steps["final_response"]))
    # The verdict carries its own mark, so the table must not escape it.
    return ("<section><h2>Timeline</h2>"
            + html_mapping_table({
                key: value if key == "budget verdict" else escaped(value)
                for key, value in summary.items()})
            + conclusion
            + "<h3>Thinking and calls, in order</h3>"
            + (rows_table(["#", "Agent", "Step", "What", "Seconds", "Detail", "Error"],
                          [[row[0], agent_cell(agent), *row[1:]] for row, agent in zip(rows, agents)],
                          [agent_class(agent) if agent else "" for agent in agents])
               if by_agent else rows_table(["#", "Step", "What", "Seconds", "Detail", "Error"], rows))
            + "</section>")


def knowledge_graph_html(digest: Mapping[str, Any]) -> str:
    summary = digest["summary"]
    if not summary["calls"] and not digest["build"] and not digest["coverage"]:
        return ("<section><h2>Knowledge graph calls</h2>"
                "<p>This run recorded no knowledge-graph calls.</p></section>")
    headline = {"calls": summary["calls"]}
    headline.update({
        kind.replace("_", " "): count
        for kind, count in summary["by_kind"].items() if count
    })
    headline["failed"] = summary["failed"]
    headline["seconds in graph calls"] = f"{summary['seconds']:.3f} s"
    parts = ["<section><h2>Knowledge graph calls</h2>", mapping_table(headline)]
    if summary["calls"]:
        parts.append("<h3>Per tool</h3>" + rows_table(
            ["Tool", "Kind", "Calls", "Failed", "Seconds"],
            [[f"<code>{escaped(entry['tool'])}</code>", escaped(entry["kind"].replace("_", " ")),
              escaped(entry["calls"]), escaped(entry["failed"]), seconds_cell(entry["seconds"])]
             for entry in digest["by_tool"]],
        ))
        parts.append("<h3>Every call, in order</h3>" + rows_table(
            ["#", "Tool", "Kind", "Result", "Seconds", "Parameters chosen by the model", "Error"],
            [[escaped(call["position"]), f"<code>{escaped(call['tool'])}</code>",
              escaped(call["kind"].replace("_", " ")), mark(call["ok"], "ok", "failed"),
              seconds_cell(call["duration_seconds"]), sparql_cell(call) or arguments_cell(call),
              escaped(call["error"])]
             for call in digest["calls"]],
        ))
    parts.append("</section>")
    if digest["build"] or digest["builds"]:
        builds = rows_table(
            ["#", "Role", "Result", "Nodes", "Triples", "Seconds", "Error"],
            [[escaped(index), escaped(entry.get("role")), mark(entry.get("ok") is True, "ok", "failed"),
              escaped(entry.get("nodes")), escaped(entry.get("triples")),
              seconds_cell(entry.get("elapsed_seconds")), escaped(entry.get("error"))]
             for index, entry in enumerate(digest["builds"], start=1)],
        ) if digest["builds"] else "<p>No graph build was recorded for this run.</p>"
        parts.append("<section><h2>Knowledge graph builds</h2>"
                     + builds + json_block(digest["build"]) + "</section>")
    for key, heading in (
        ("validation", "Knowledge graph validation"),
        ("coverage", "Knowledge graph coverage"),
    ):
        if digest.get(key) is not None:
            parts.append(f"<section><h2>{heading}</h2>{json_block(digest[key])}</section>")
    if digest.get("artifacts") is not None or digest.get("collected_artifacts"):
        parts.append("<section><h2>Knowledge graph artifacts</h2>"
                     + collected_artifacts_html(digest.get("collected_artifacts"))
                     + json_block(digest.get("artifacts")) + "</section>")
    return "".join(parts)


def sparql_cell(call: Mapping[str, Any]) -> str:
    """A SPARQL call as its reader wants it: the query in clear rather than escaped JSON, its rows, the check's
    warnings and the query that ran; a search's terms and the documents it found. Empty for any other call."""
    if isinstance(call.get("graph_write"), Mapping):
        return update_cell(call["graph_write"])
    if isinstance(call.get("graph_apply"), Mapping):
        return apply_cell(call["graph_apply"])
    if isinstance(call.get("network_apply"), Mapping):
        return apply_cell(call["network_apply"])
    details = call.get("sparql")
    if not isinstance(details, Mapping) or not details:
        # Not a SPARQL call, or one refused before it ran: its arguments say what was asked.
        return ""
    if call.get("tool") == SPARQL_QUERY_TOOL:
        facts = []
        if details.get("rows") is not None:
            shown = details.get("rows_shown")
            facts.append(f"{details['rows']} rows" + (f", {shown} shown" if shown not in (None, details["rows"]) else ""))
        if details.get("truncated"):
            facts.append("truncated")
        if details.get("graph_version") is not None:
            facts.append(f"graph version {details['graph_version']}")
        if details.get("refusal"):
            facts.append(f"refused: {details['refusal']}")
        for written, read in [*(details.get("rewritten") or []), *(details.get("inverted") or [])]:
            facts.append(f"{written} read as {read}")
        parts = [f'<pre class="sparql">{escaped(details.get("query"))}</pre>']
        if facts:
            parts.append(f"<div>{escaped(' · '.join(facts))}</div>")
        for warning in sparql_warnings(details):
            parts.append(f'<div class="warn">⚠ {escaped(warning)}</div>')
        if details.get("fixed_query"):
            parts.append(f'<details><summary>query run</summary><pre class="sparql">'
                         f'{escaped(details["fixed_query"])}</pre></details>')
        return "".join(parts)
    documents = ", ".join(str(item.get("id")) for item in details.get("documents") or [] if isinstance(item, Mapping))
    return (f"<div>{escaped('; '.join(str(query) for query in details.get('queries') or []))}</div>"
            f"<div>found: {escaped(documents or 'nothing')}</div>")


def update_cell(details: Mapping[str, Any]) -> str:
    """A SPARQL update (the SPARQL subjects' `execute_sparql_update`): the update in clear, what it changed or why it was
    refused, and what the structural check found; the update that ran when the check rewrote it."""
    facts = []
    if details.get("refusal"):
        facts.append(f"refused ({details.get('kind')}): {details['refusal']}")
    else:
        facts.append(f"+{details.get('added', 0)} / -{details.get('removed', 0)} triples")
        if details.get("edit") is not None:
            facts.append(f"edit {details['edit']}")
    shacl = details.get("shacl")
    if isinstance(shacl, Mapping) and shacl.get("checked"):
        facts.append(f"structure: {shacl.get('new', 0)} new, {shacl.get('fixed', 0)} fixed violations")
    for written, read in [*(details.get("rewritten") or []), *(details.get("inverted") or [])]:
        facts.append(f"{written} read as {read}")
    parts = [f'<pre class="sparql">{escaped(details.get("update"))}</pre>',
             f"<div>{escaped(' · '.join(facts))}</div>"]
    for warning in details.get("schema_warnings") or []:
        parts.append(f'<div class="warn">⚠ {escaped(warning)}</div>')
    if details.get("fixed_update"):
        parts.append(f'<details><summary>update run</summary><pre class="sparql">'
                     f'{escaped(details["fixed_update"])}</pre></details>')
    return "".join(parts)


def apply_cell(record: Mapping[str, Any]) -> str:
    """An apply (the SPARQL subjects' `apply_graph_to_network`): preview or application, its outcome, the plan's size
    and, refused, the kinds of problem the compiler named."""
    facts = [("preview" if record.get("dry_run") else "application") + f": {record.get('outcome')}"]
    if record.get("commands") is not None:
        facts.append(f"{record['commands']} commands on {len(record.get('devices') or [])} devices")
    kinds = record.get("kinds")
    if isinstance(kinds, Mapping) and kinds:
        facts.append("problems: " + ", ".join(f"{kind} ×{count}" for kind, count in kinds.items()))
    return f"<div>{escaped(' · '.join(facts))}</div>"


def sparql_warnings(details: Mapping[str, Any]) -> list[str]:
    """A SPARQL query's warnings: sparql-llm's validation against the schema, each variable it selects and no
    pattern binds, then each label it writes that several nodes it matches carry, where it does not select them."""
    return [*(details.get("validation_errors") or []),
            *(f"?{name} is selected and bound by no pattern" for name in details.get("unbound") or []),
            *(f'"{item.get("label")}" matches {item.get("nodes")} nodes and ?{item.get("variable")} is not selected'
              for item in details.get("shared_labels") or [] if isinstance(item, Mapping))]


def sparql_html(digest: Mapping[str, Any] | None) -> str:
    """The SPARQL subjects' sections: the retrieval before the first turn, the SPARQL queries, the GraphDB loads."""
    if not isinstance(digest, Mapping):
        return ""
    parts = []
    retrieval = digest.get("retrieval")
    if isinstance(retrieval, Mapping):
        documents = rows_table(["#", "Type", "Document", "Score"], [
            [escaped(number), escaped(item.get("type")), f"<code>{escaped(item.get('id'))}</code>",
             escaped(item.get("score"))]
            for number, item in enumerate(retrieval.get("documents") or [], start=1) if isinstance(item, Mapping)])
        parts.append("<section><h2>Retrieved before the first turn</h2>" + mapping_table({
            "result": "ok" if retrieval.get("ok") else f"failed: {retrieval.get('error')}",
            "embedding model": retrieval.get("model"),
            "characters handed to the model": retrieval.get("chars"),
            "seconds": retrieval.get("seconds"),
        }) + "<h3>Searched with</h3><ol>"
            + "".join(f"<li>{escaped(query)}</li>" for query in retrieval.get("queries") or [])
            + "</ol><h3>Documents handed to the model</h3>" + documents + "</section>")
    queries = digest.get("queries") or []
    if queries:
        rows = []
        for query in queries:
            fixed = (f'<details><summary>query run</summary><pre class="sparql">{escaped(query["fixed_query"])}'
                     "</pre></details>") if query.get("fixed_query") else ""
            rows.append([
                escaped(query.get("position")), escaped(query.get("graph_version")),
                f'<pre class="sparql">{escaped(query.get("query"))}</pre>{fixed}',
                "".join(f'<div class="warn">⚠ {escaped(item)}</div>' for item in sparql_warnings(query))
                or escaped(query.get("refusal") or ""),
                mark(query.get("ok") is True, "ok", "failed"),
                escaped(query.get("rows")) + (" (truncated)" if query.get("truncated") else ""),
                seconds_cell(query.get("seconds")), escaped(query.get("error")),
            ])
        parts.append("<section><h2>SPARQL queries</h2>" + rows_table(
            ["#", "Graph version", "Query", "Validation", "Result", "Rows", "Seconds", "Error"], rows) + "</section>")
    loads = digest.get("loads") or []
    if loads:
        parts.append("<section><h2>GraphDB loads</h2>" + rows_table(
            ["Role", "Repository", "Files", "Triples", "Result", "Seconds", "Error"],
            [[escaped(load.get("role")), escaped(f"{load.get('repository')} at {load.get('url')}"),
              escaped(len(load.get("files") or [])),
              escaped(f"{load.get('triples')} of {load.get('triples_expected')}"),
              mark(load.get("ok") is True, "ok", "failed"), seconds_cell(load.get("seconds")),
              escaped(load.get("error"))] for load in loads]) + "</section>")
    return "".join(parts)


def device_configurations_html(block: Mapping[str, Any] | None, files: Mapping[str, Any] | None = None) -> str:
    """Every device: which snapshots the judge has and what the fault and the subject changed.
    When the exporter placed the files next to the report (`files.devices`), that link is
    shown instead of the judge's own directory."""
    if not isinstance(block, Mapping):
        return ""
    if not block.get("available"):
        return f"<section><h2>Device configurations</h2><p>{escaped(str(block.get('reason') or 'not available'))}</p></section>"
    rows = []
    with_structured = bool(block.get("structured_taken"))
    for row in block.get("devices") or []:
        taken = ", ".join(f"{label}{'' if ok else ' (failed)'}" for label, ok in (row.get("snapshots") or {}).items())
        read = ", ".join(f"{label}{'' if ok else ' (failed)'}" for label, ok in (row.get("structured") or {}).items())
        fault = row.get("fault_change") or {}
        sut = row.get("sut_change") or {}
        rows.append([
            escaped(row.get("device")), escaped(row.get("kind")), escaped(taken),
            *([escaped(read or "none")] if with_structured else []),
            escaped(f"yes (+{fault.get('lines_added')} -{fault.get('lines_removed')})" if row.get("changed_by_fault") else "no"),
            escaped(f"yes (+{sut.get('lines_added')} -{sut.get('lines_removed')})" if row.get("changed_by_sut") else "no"),
        ])
    failed = block.get("snapshots_failed") or []
    note = (f"<p>Snapshots that failed: {escaped(', '.join(failed))}.</p>" if failed else "")
    exported = files.get("devices") if isinstance(files, Mapping) else None
    where = (f'<a href="{escaped(str(exported))}">{escaped(str(exported))}</a>' if exported
             else escaped(str(block.get("directory"))))
    graph = (" and, before and after the subject and at the end of the episode, its get_running_config(format=json) read as a .json.gz, "
             "from which scripts/build_graph_from_snapshots.py builds the knowledge graph" if with_structured else "")
    return (f"<section><h2>Device configurations</h2>"
            f"<p>Files under {where} (one text file per device and moment, "
            f"a .diff per device that changed{graph}).</p>{note}"
            + rows_table(["Device", "Kind", "Snapshots", *(["Structured read"] if with_structured else []),
                          "Changed by the fault", "Changed by the subject"], rows)
            + "</section>")


def files_html(files: Mapping[str, Any] | None) -> str:
    """Links to the files the report was exported next to (set by the exporter)."""
    if not isinstance(files, Mapping):
        return ""
    items = "".join(f'<li><a href="{escaped(str(value))}">{escaped(key)}</a>: {escaped(str(value))}</li>'
                    for key, value in files.items() if value and key != "note")
    return f"<section><h2>Files</h2><ul>{items}</ul></section>" if items else ""


def model_agreement_html(run: Mapping[str, Any]) -> str:
    """The run table's model row: the name, and whether anything confirmed it.

    A report that shows the declared name alone cannot be read for what actually
    served the episode, which is the whole point of keeping three names.
    """
    verdict = run.get("model_agreement") or model_agreement(run)
    known = verdict.get("known") or {}
    agree = verdict.get("agree")
    if agree is True:
        confirmations = [role for role in ("subject", "provider") if role in known]
        name = known.get("declared") or next(iter(known.values()))
        detail = ("confirmed by " + " and ".join(f"the {role}" for role in confirmations)
                  if confirmations else "the only name recorded")
        return f"{escaped(name)} <small>— {escaped(detail)}</small>"
    if agree is False:
        parts = " · ".join(f"{role} {escaped(name)}" for role, name in known.items())
        return (f'<strong style="color:#a4161a">✗ DISAGREEMENT</strong> — {parts}'
                "<br><small>the provider's name is what answered; the others are what was "
                "asked for</small>")
    name = next(iter(known.values()), None)
    missing = " or ".join(verdict.get("missing") or [])
    return (f"{escaped(name)} <small>— unconfirmed: no {escaped(missing)} model was "
            "recorded to check it against</small>"
            if name else "<small>no model recorded</small>")


def model_agreement(provenance: Mapping[str, Any]) -> dict[str, Any]:
    """Whether the three model names agree, and which of them were known.

    `configured_model` is what the judge was told the campaign runs, `sut_reported_model`
    what the subject says it asked for, `provider_reported_model` what answered -- taken
    from the response, not from the request, so it is the only one that is evidence
    rather than intent. A name that is absent contradicts nothing: a judge that was not
    told has nothing to disagree with, and a provider that reported no model said
    nothing. `agree` is null when fewer than two names are known and there is nothing to
    check.
    """
    names = {
        "declared": provenance.get("configured_model"),
        "subject": provenance.get("sut_reported_model"),
        "provider": provenance.get("provider_reported_model"),
    }
    known = {role: str(name) for role, name in names.items() if name}
    return {
        "agree": None if len(known) < 2 else len(set(known.values())) == 1,
        "known": known,
        "missing": sorted(role for role in names if role not in known),
    }


def subject_activity(document: Mapping[str, Any]) -> dict[str, str]:
    """Two rows a reader cannot mistake for one another: what the subject called, and
    what it changed on the lab.

    They are different counts of different things, and a report that shows only one of
    them reads as if it hid the other. One `update_object` naming two devices is one
    call and two changes, so neither number can be derived from the other.
    """
    counts = document.get("operation_counts") or {}
    sut_result = document.get("sut_result") or {}
    operations = sut_result.get("ani_operations")
    total = len(operations) if isinstance(operations, list) else None
    reads = counts.get("containerlab_reads") or 0
    mutations = counts.get("containerlab_mutations") or 0
    validations = counts.get("sut_validations") or 0
    graph = sum(int(counts.get(key) or 0) for key in
                ("graph_builds", "graph_reads", "graph_writes", "graph_applies", "graph_other_calls"))
    parts = [f"{reads} read", f"{mutations} configuration change", f"{validations} validation"]
    parts = [part if part.startswith("1 ") else part + "s" for part in parts]
    if graph:
        parts.append(f"{graph} graph call" + ("" if graph == 1 else "s"))
    # Only a shortfall is reported. An `apply_graph_to_network` that reached the ANI is
    # both a mutation and a graph call, so the breakdown can exceed the ledger and a
    # difference is not always a kind this line failed to name.
    counted = reads + mutations + validations + graph
    if total is not None and total > counted:
        parts.append(f"{total - counted} other")
    calls = f"{total if total is not None else counted} — " + ", ".join(parts)

    actions = device_changes_of(sut_result)
    if not isinstance(actions, list):
        changes = "not recorded"
    elif not actions:
        changes = "0 — the subject left every device as it found it"
    else:
        accepted = sum(1 for action in actions
                       if isinstance(action, Mapping)
                       and (action.get("result") or {}).get("ok") is True)
        devices = sorted({str((action.get("action") or {}).get("machine"))
                          for action in actions if isinstance(action, Mapping)})
        changes = (f"{len(actions)} on {', '.join(devices)}"
                   f" ({accepted} of {len(actions)} accepted by the ANI)")
    return {"ani calls": escaped(calls), "device changes": escaped(changes)}


#: The page's look, shared with every page built from these reports (the campaign page
#: of scripts/generate_campaign_report.py), so an episode reads the same in either.
STYLE = """    :root { font-family: system-ui, sans-serif; color: #17202a; background: #f5f7fa; }
    body { margin: 0; } header { padding: 2rem; color: white; background: #17202a; }
    main { max-width: 1100px; margin: auto; padding: 1.5rem; }
    section { background: white; border: 1px solid #dbe2ea; border-radius: .5rem; margin: 1rem 0; padding: 1rem; }
    table { width: 100%; border-collapse: collapse; } th, td { padding: .55rem; border-bottom: 1px solid #e5e9ef; text-align: left; vertical-align: top; }
    pre { overflow: auto; padding: 1rem; color: #e5e7eb; background: #111827; border-radius: .35rem; }
    code { font-family: ui-monospace, monospace; }
    h3 { margin: 1.4rem 0 .4rem; font-size: 1rem; color: #3c4a5a; }
    /* A model's arguments can be one word or a full expected_current term list, so the
       cell scrolls rather than pushing the ledger off the page. */
    pre.sparql { margin: 0; padding: .6rem; max-width: 72ch; max-height: 24rem; font-size: .78rem; white-space: pre-wrap; overflow: auto; }
    .warn { color: #8a5a00; font-size: .8rem; }
    pre.args { margin: 0; padding: .6rem; max-width: 46ch; max-height: 16rem; font-size: .78rem; white-space: pre-wrap; overflow-wrap: anywhere; }
    header { display: flex; align-items: center; justify-content: space-between; gap: 1rem; flex-wrap: wrap; }
    header h1 { margin: 0 0 .35rem; } header p { margin: 0; opacity: .8; }
    /* The one thing to be readable across the room. Colour is the fast signal, the word
       is what survives a greyscale print or a screen reader. */
    .verdict { display: flex; align-items: center; gap: .6rem; padding: .7rem 1.3rem; border-radius: .5rem; font-size: 1.2rem; font-weight: 700; letter-spacing: .03em; }
    .verdict .glyph { font-size: 1.7rem; line-height: 1; }
    .verdict.pass { background: #0f7b3f; } .verdict.fail { background: #b42318; }
    .verdict.error { background: #b45309; }
    .mark { font-weight: 700; } .mark.ok { color: #0f7b3f; } .mark.bad { color: #b42318; }
    .mark.warn { color: #b45309; } .mark.unknown { color: #6b7280; }
    /* A subject with several agents: each one's rows tinted, its name in its colour. */
    .agent { font-weight: 600; } .agent.agent-reader { color: #1d4ed8; } .agent.agent-writer { color: #b45309; }
    tr.agent-reader > td { background: #f2f6fd; } tr.agent-writer > td { background: #fdf5ec; }
    /* The domain specialists of KG_sparql_*_specialists, each a reader of its own domain. */
    .agent.agent-interfaces { color: #1d4ed8; } tr.agent-interfaces > td { background: #f2f6fd; }
    .agent.agent-routing { color: #047857; } tr.agent-routing > td { background: #effaf5; }
    .agent.agent-filtering { color: #b42318; } tr.agent-filtering > td { background: #fdf3f2; }
    .agent.agent-services { color: #7c3aed; } tr.agent-services > td { background: #f6f2fe; }
    .agent.agent-qos { color: #0e7490; } tr.agent-qos > td { background: #eff9fb; }
    details summary { cursor: pointer; margin-top: .35rem; font-size: .85rem; }
"""


def render_html(document: Mapping[str, Any]) -> str:
    run = document["run"]
    verdict = run_verdict(document)
    title = f"{run['scenario'].get('id')} · {run['run_id']}"
    run_table = html_mapping_table({
        "verdict": (f'<strong>{verdict["symbol"]} {escaped(verdict["label"])}</strong>'
                    + (f" — {escaped(verdict['detail'])}" if verdict["detail"] else "")),
        **{key: mark(value) for key, value in verdict["conditions"].items()},
        **({"repair without a change": '<span class="mark warn">!</span> '
            + escaped("the repair oracle passed, and the subject changed no device: "
                      "the injected fault was left as it was")}
           if verdict["repair_without_change"] is True else {}),
        "source": escaped(document["source"]["path"]),
        "status": escaped(run["status"]),
        "created_at": escaped(run["created_at"]),
        "experiment": escaped(run["experiment_id"]),
        "scenario": escaped(run["scenario"].get("id")),
        "scenario_version": escaped(run["scenario"].get("version")),
        "domain": escaped(run["scenario"].get("domain")),
        "sut": escaped(run["sut_identity"]),
        "model": model_agreement_html(run),
        **subject_activity(document),
        **tool_access_rows(run.get("tool_access")),
        **layer_walk_rows(run.get("layer_walk")),
        **hop_walk_rows(run.get("hop_walk")),
        **write_refusal_rows(run.get("write_refusals")),
        "conclusion": escaped(run.get("final_summary")),
    })
    evaluations = rows_table(
        ["Phase", "Oracle", "Version", "Passed", "Probes"],
        [[escaped(row["phase"]), escaped(row["oracle_id"]), escaped(row["version"]),
          mark(row["passed"]), escaped(row["probe_count"])]
         for row in document["evaluations"]],
    )
    durations = mapping_table({
        key: f"{value:.6f} s" for key, value in (document["phase_durations"] or {}).items()
    })
    graph = knowledge_graph_html(document["knowledge_graph"]) + sparql_html(document.get("sparql"))
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{verdict["symbol"]} {escaped(title)}</title>
  <style>
{STYLE}  </style>
</head>
<body>
<header>
  <div><h1>IBN benchmark result</h1><p>{escaped(title)}</p></div>
  <div class="verdict {verdict["state"]}"><span class="glyph">{verdict["symbol"]}</span>{escaped(verdict["label"])}</div>
</header>
<main>
  <section><h2>Run</h2>{run_table}</section>
  <section><h2>Error</h2>{json_block(document["error"])}</section>
  <section><h2>Oracle evaluations</h2>{evaluations}</section>
  <section><h2>Metrics</h2>{json_block(document["metrics"])}</section>
  {operation_counts_html(document["operation_counts"])}
  {files_html(document.get("files"))}
  <section><h2>Report information (parameter sheet items)</h2>{rows_table(["Item", "Value", "Where in this report"], [[escaped(row["item"]), escaped(row["value"]), escaped(row["where"])] for row in document.get("report_information", [])])}</section>
  <section><h2>Time by phase</h2>{mapping_table({key: phase_seconds_text(value) for key, value in (document.get("time_by_phase") or {}).items() if key != "note"})}</section>
  <section><h2>Tokens</h2>{mapping_table({key: str(value) for key, value in (document.get("tokens") or {}).items() if key != "note"})}</section>
  {agents_html(document.get("agents"))}
  <section><h2>Validation</h2>{json_block(document.get("validation"))}</section>
  {device_configurations_html(document.get("device_configurations"), document.get("files"))}
  <section><h2>Evaluation parameters, this episode</h2>{json_block(document.get("evaluation_parameters"))}</section>
  {layer_walk_html(run.get("layer_walk"))}
  {timeline_html(document["timeline"])}
  {diagnosis_html(run.get("diagnosis"))}
  {graph}
  <section><h2>Phase durations</h2>{durations}</section>
  <section><h2>Provenance</h2>{json_block(document["provenance"])}</section>
  <section><h2>SUT result</h2>{json_block(document["sut_result"])}</section>
  <section><h2>Cleanup</h2>{json_block(document["cleanup_result"])}</section>
</main>
</body>
</html>
"""


def render_json(document: Mapping[str, Any]) -> str:
    # Not sorted: the top-level order is the reading order, and `calls` must stay in the
    # order the episode made them.
    return json.dumps(document, indent=2, ensure_ascii=False, default=str) + "\n"


RENDERERS = {"json": render_json, "html": render_html}


def output_base(source: Path, output: str | None) -> Path:
    """The name every output of this report is built from.

    The renderings and the collected artifacts are all one report, so they share a base
    name and differ only in what is appended — `<run>.report.json`, `<run>.report.html`,
    `<run>.report.artifacts/`. An explicit `--output` names that base; an extension on it
    is dropped rather than honoured, because it can only name one of those.
    """
    base = Path(output) if output else DEFAULT_OUTPUT_DIR / f"{source.stem}.report"
    if base.suffix.lower() in {".json", ".html"}:
        base = base.with_suffix("")
    return base


def output_paths(base: Path, formats: tuple[str, ...]) -> dict[str, Path]:
    # Appended rather than set with `with_suffix`, which would eat the `.report` part.
    return {fmt: Path(f"{base}.{fmt}") for fmt in formats}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate a processable report from one unified benchmark result JSON file.")
    parser.add_argument("result_json")
    parser.add_argument(
        "-o", "--output",
        help="base path for the report; the format extensions are appended to it.")
    parser.add_argument(
        "-f", "--format", choices=("both", "json", "html"), default="both",
        help="both (default): the report as data and as a page. json: data only. html: page only.")
    parser.add_argument(
        "--no-artifacts", action="store_true",
        help="do not copy the faulty network state and the graphs into <report>.artifacts/.")
    parser.add_argument(
        "--no-trace", action="store_true",
        help="do not read the episode's trace file, so the timeline carries timings without the model's text.")
    return parser.parse_args()


def write_report(source: Path, *, output: str | Path | None = None,
                 formats: tuple[str, ...] = ("json", "html"), artifacts: bool = True,
                 read_trace: bool = True) -> list[Path]:
    """Derive the report from one result file and write it; return the files written.

    The command line below and `benchmarks/run.py`, which reports every episode as soon
    as its result is written, both come through here.
    """
    source_bytes = source.read_bytes()
    payload = load_payload(source_bytes, source)
    trace = (None if read_trace
             else {"path": None, "available": False, "reason": "reading the trace was disabled"})
    document = report_document(payload, source, source_bytes, trace=trace)
    base = output_base(source, None if output is None else str(output))
    if artifacts:
        # Before rendering: both formats must name the copies the report is shipped with.
        document["knowledge_graph"]["collected_artifacts"] = collect_artifacts(
            document["knowledge_graph"], base)
    written = []
    for fmt, path in output_paths(base, formats).items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(RENDERERS[fmt](document), encoding="utf-8")
        written.append(path)
    return written


def main() -> int:
    args = parse_args()
    formats = ("json", "html") if args.format == "both" else (args.format,)
    for path in write_report(Path(args.result_json), output=args.output, formats=formats,
                             artifacts=not args.no_artifacts, read_trace=not args.no_trace):
        print(f"wrote: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
