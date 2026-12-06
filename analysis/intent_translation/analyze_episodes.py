#!/usr/bin/env python3
"""Intent translation analysis of a campaign, what each agent did with its intent, episode by episode.

    python3 analysis/intent_translation/analyze_episodes.py --campaign main08
                [--model M ...] [--topology T ...] [--sut S ...] [--no-figures] [--out DIR]

It reads every cell reports/campaigns/<campaign>/<model>/<topology>/<sut>/<intent>/records/<plate>.json, and
reports/campaigns/<campaign>/post_repair/episodes.json when it is there, and keeps the judge's success boolean as it
is. Everything else is derived here from what the record already holds (the judge's phases, the agent's own
conclusion, the ANI operation log and the model turns). It changes no record. It writes, into
analysis/intent_translation/<campaign>/ unless --out names another folder,

- bilan_intent_translation.md, the report (in English),
- episodes.csv, one row per episode,
- steps.csv.gz, one row per ANI operation (the trajectories),
- figures/, with pandas and matplotlib when they are installed.

Outcome, one label per episode, the first that applies.
- `success`, the judge's success: the oracle's verdict (until 2026-11-21 also converged, the agent
  concluded `completed`, verified, which records written before then still include).
- `budget_exhausted`, the run was stopped at the 3600 s budget (also when the last model request was cut by it).
- `context_window_exceeded`, the model server refused a request longer than the context window.
- `declared_failed`, the agent concluded `failed` itself.
- `declared_completed_fault_remains`, it concluded `completed` and the judge's repair phase failed.
- `declared_completed_broke_other_path`, it concluded `completed` and the judge's preservation phase failed.
- `not_converged`, it concluded `completed`, the judge's phases passed and the network did not converge.
- `declared_completed_unverified`, it concluded `completed` without its own verification, the judge's phases passed.
- `other`, anything else.

Independent of the outcome, per episode
- `network_left`, `repaired` (the judge's repair and preservation phases passed), `passed_without_change` (they
  passed although the agent changed nothing, the judge's `repair_without_change`), `fault_remains` (repair failed),
  or `other_path_broken` (preservation failed).
- `located`, `fault_device` (the agent changed at least one device the fault changed, from the judge's
  snapshots), `other_devices_only`, `no_change`, or `fault_not_visible` (the fault changed no snapshotted
  configuration, for example a sysctl).
- `diagnosis_names_fault_device`, the agent's final diagnosis names a device the fault changed. A name match,
  not a judgement of the diagnosis.
- `how` (successes), `single_write`, `single_write_after_rejections`, `several_writes` or `no_write`.
- `client_fault_replay`, for a fault on DHCP clients only (the clients the judge's lease renewal lists), whether
  the commands the agent applied to the faulty devices, replayed in order on their before_sut snapshot without the
  renewal, give back what the healthy snapshot has: `restored`, `restored_extra_address` (with an address the fault
  added still beside the right one), `not_restored` (`client_fault_missing` says what is left out),
  `no_write_on_fault_device` or `unparsed`. Empty for any other fault. The judge and the ANI renew every DHCP
  client, which undoes such a fault whatever the agent wrote, and this tells the agent's repair from the renewal's.

A live write is an ANI mutation that went through (LangChain `update_config` and `update_object`, kg_constraint the
second step of `apply_graph_to_network`, which sends the compiled graph edits). A rejected write is one that did not,
for kg_constraint mostly the graph compiler's "Nothing was sent", for LangChain mostly the ANI's preflight. A
repeated write is, for LangChain, a write to a device it already wrote in this episode (which includes a repair in
two parts on one device), for kg_constraint any apply after the first, since one apply carries every device. A write
after a failed check is a live write that follows an earlier live write and a public check that failed between
them. Times are rebuilt from the model turns' seconds and the operations' durations.

The trajectory is the operation log compressed to phases. `E` explore (topology, device reads, graph build and
reads, ontology lookups), `M` graph edits and the compile step, `W` live writes and rollbacks, `C` the agent's
public checks, `S` the submission, with consecutive repeats collapsed. `trajectory` keeps the operations with
run lengths, for example `T K g12 e3 P W V S`. A read the agent did not call itself (the harness's before the first
turn, or the running configuration `apply_graph_to_network` reads) is in steps.csv.gz but not in the trajectory.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import importlib.util
import io
import json
import re
import statistics
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import datetime
from itertools import combinations
from math import comb
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CAMPAIGNS = ROOT / "reports" / "campaigns"
MODELS = ("qwen35-9b-think", "qwen38-27b-think", "gpt-6-luna")  # the order of the tables, others follow by name
TOPOLOGIES = ("campus_small", "campus_medium", "campus_large")
INTENTS = ("high", "medium", "low")
SUTS = ("kg_constraint_graph_only", "langchain")  # the default pair, compared when a campaign holds both
SHORT = {"kg_constraint_graph_only": "kgc", "langchain": "lc"}  # their names in the paired table


def pairs_of(suts: list[str], requested: list[list[str]] | None = None) -> list[tuple[str, str]]:
    """The pairs of subjects compared on the same episodes: each --pair, else kg_constraint and LangChain when
    both are there, else every two subjects of the campaign, in the order they were read."""
    if requested:
        return [(a, b) for a, b in requested]
    if set(SUTS) <= set(suts):
        return [SUTS]
    return list(combinations(suts, 2))
OUTCOMES = ("success", "budget_exhausted", "context_window_exceeded", "declared_failed",
            "declared_completed_fault_remains", "declared_completed_broke_other_path", "not_converged",
            "declared_completed_unverified", "other")
LISTED = 40  # episodes listed per section of the bilan

DEVICE_READS = {"get_running_config", "get_state", "get_object"}
GRAPH_READS = {"get_node", "get_neighbors", "lookup_ontology"}
GRAPH_EDITS = {"create_node", "create_relationship", "delete_node", "delete_relationship", "edit_predicate",
               "update_node"}
LIVE_WRITES = {"update_config", "update_object", "apply_graph_to_network"}


# --- one operation -----------------------------------------------------------------------------------------------

def symbol(op: dict) -> str:
    """One letter per operation, upper case when it went through."""
    name, cat, ok = op.get("operation"), op.get("category"), op.get("ok") is True
    if "unsupported ANI operation" in str(op.get("error") or ""):
        return "x"  # a tool the agent does not have
    if name == "get_topology":
        return "T"
    if name == "build_knowledge_graph":
        return "K"
    if name in DEVICE_READS:
        return "R" if ok else "r"
    if name in GRAPH_READS:
        return "g"
    if name in GRAPH_EDITS:
        return "e"
    if name == "apply_graph_to_network" and cat == "tool":
        return "P" if ok else "p"  # compile and preview, nothing sent yet
    if name in LIVE_WRITES and cat == "mutation":
        return "W" if ok else "w"
    if name == "rollback_config":
        return "B" if ok else "b"
    if name == "execute_validation":
        return "V" if ok else "v"
    if name == "submit_result":
        return "S"
    return "o"


PHASE = {"T": "E", "K": "E", "R": "E", "r": "E", "g": "E", "e": "M", "P": "M", "p": "M", "W": "W", "w": "W",
         "B": "W", "b": "W", "V": "C", "v": "C", "S": "S"}


def runs(items: list[str]) -> list[tuple[str, int]]:
    out: list[list] = []
    for item in items:
        if out and out[-1][0] == item:
            out[-1][1] += 1
        else:
            out.append([item, 1])
    return [(a, n) for a, n in out]


def error_class(error) -> str:
    """The error without identifiers, addresses, URLs or numbers, short enough to count."""
    if not error:
        return ""
    text = str(error).splitlines()[0]
    text = re.sub(r"https?://\S+?(?=[,;)\s]|$)", "<iri>", text)  # mostly ontology IRIs of graph nodes
    text = re.sub(r"\b(?:localhost|[a-zA-Z][\w-]*(?:\.[\w-]+)+):\d{2,5}\b", "<host>", text)
    text = re.sub(r"\b\d+\.\d+\.\d+\.\d+(/\d+)?\b", "<ip>", text)
    text = re.sub(r"\b[0-9a-f]{8,}\b|:\S+_\S+", "<id>", text)
    text = re.sub(r"\d+(\.\d+)?", "<n>", text)
    return text[:120]


# --- one episode -------------------------------------------------------------------------------------------------

def op_times(execution: dict, ops: list[dict]) -> tuple[dict[int, float], set[int]]:
    """Seconds since the agent started, at the end of each operation (1-based), from the model turns, and the
    reads the agent did not call itself."""
    times, called, t = {}, set(), 0.0
    for turn in execution.get("model_turns") or []:
        t += turn.get("seconds") or 0.0
        names = set(turn.get("tool_calls") or [])
        for index in turn.get("operations") or []:
            if 1 <= index <= len(ops):
                t += ops[index - 1].get("duration_seconds") or 0.0
                times[index] = t
                if ops[index - 1].get("operation") in names:
                    called.add(index)
    # a read the model did not call, and the priming of the learned tables the step-back graph subjects run before
    # each graph build (prime_learned_tables, no model tool)
    internal = {i for i, op in enumerate(ops, 1)
                if op.get("category") in ("read", "priming") and i not in called}
    return times, internal


def write_targets(op: dict) -> set:
    args = op.get("arguments") or {}
    if not isinstance(args, dict):
        return set()
    if args.get("changes"):  # update_config
        return {c.get("target") for c in args["changes"] if isinstance(c, dict)} - {None}
    return {args.get("node") or args.get("target") or args.get("device")} - {None}  # update_object


# --- a fault on a DHCP client, replayed without the lease renewal ------------------------------------------------

DATA_INTERFACE = "eth1"  # the one udhcpc configures on a desk or a DMZ server


def client_state(snapshot: str) -> dict:
    """The data interface's IPv4 addresses, default route, link state and MTU, from a device snapshot."""
    state = {"addrs": set(), "default": None, "up": False, "mtu": None}
    current = None
    for line in snapshot.splitlines():
        header = re.match(r"^\d+: ([^:@]+)(?:@\S+)?: <([^>]*)> mtu (\d+)", line)
        if header:
            current = header.group(1)
            if current == DATA_INTERFACE:
                state["up"], state["mtu"] = "UP" in header.group(2).split(","), int(header.group(3))
        elif line.startswith(" "):
            address = re.match(r"\s+inet (\d+\.\d+\.\d+\.\d+)/(\d+)", line)
            if address and current == DATA_INTERFACE:
                state["addrs"].add((address.group(1), int(address.group(2))))
        else:
            current = None
            route = re.match(r"^default via (\S+) dev (\S+)", line)
            if route:
                state["default"] = ("via", route.group(1), route.group(2))
            elif re.match(r"^(prohibit|blackhole|unreachable) default", line):
                state["default"] = (line.split()[0], None, None)
    return state


def apply_command(state: dict, command: str) -> None:
    """One `ip` command on the state, with the kernel's rules that matter here: removing the last address or setting
    the link down drops the routes out of the interface, a gateway must be in a connected subnet, `route add` fails
    on an existing default, `addr replace` matches address and prefix length. ValueError for a command not modelled."""
    words = command.split()
    if len(words) < 3 or words[0] != "ip":
        raise ValueError(command)
    kind, verb, rest = words[1], words[2], words[3:]

    def drop_routes():
        if state["default"] and state["default"][2] == DATA_INTERFACE:
            state["default"] = None

    if kind in ("address", "addr", "a"):
        if verb == "flush":
            state["addrs"].clear()
            drop_routes()
            return
        address = re.match(r"(\d+\.\d+\.\d+\.\d+)(?:/(\d+))?$", rest[0]) if rest else None
        if not address or "dev" not in rest or rest[rest.index("dev") + 1] != DATA_INTERFACE:
            raise ValueError(command)
        ip, length = address.group(1), address.group(2)
        if verb in ("add", "replace"):
            state["addrs"].add((ip, int(length) if length else 32))
        elif verb in ("del", "delete"):
            match = [a for a in state["addrs"] if a[0] == ip and (length is None or a[1] == int(length))]
            if match:
                state["addrs"].discard(match[0])
                if not state["addrs"]:
                    drop_routes()
        else:
            raise ValueError(command)
    elif kind == "route":
        if not rest or rest[0] != "default":
            if verb not in ("add", "replace"):
                raise ValueError(command)
            return  # a route to a prefix, which none of these faults removes
        if verb in ("del", "delete"):
            state["default"] = None
        elif verb in ("add", "replace") and "via" in rest:
            gateway = rest[rest.index("via") + 1]
            if "dev" in rest and rest[rest.index("dev") + 1] != DATA_INTERFACE:
                raise ValueError(command)
            on_link = state["up"] and any(re.match(r"\d+\.\d+\.\d+\.\d+$", gateway) and
                                          _in_subnet(gateway, a, n) for a, n in state["addrs"])
            if on_link and not (verb == "add" and state["default"]):
                state["default"] = ("via", gateway, DATA_INTERFACE)
        else:
            raise ValueError(command)
    elif kind == "link" and verb == "set":
        rest = [w for w in rest if w != "dev"]
        if not rest or rest[0] != DATA_INTERFACE:
            raise ValueError(command)
        if "up" in rest:
            state["up"] = True
        if "down" in rest:
            state["up"] = False
            drop_routes()
        if "mtu" in rest:
            state["mtu"] = int(rest[rest.index("mtu") + 1])
    else:
        raise ValueError(command)


def _in_subnet(ip: str, address: str, length: int) -> bool:
    def number(a: str) -> int:
        return int.from_bytes(bytes(int(x) for x in a.split(".")), "big")
    mask = (0xFFFFFFFF << (32 - length)) & 0xFFFFFFFF
    return number(ip) & mask == number(address) & mask


def client_fault_replay(record: dict, fault_devices: list[str], snapshots: Path | None) -> tuple[str, str]:
    """For a fault on DHCP clients only, whether the writes the agent applied to them, replayed in order on their
    before_sut snapshot with no lease renewal, restore what the healthy snapshot has, and what they leave out.
    ("", "") for any other fault, or when the snapshots are not beside the records."""
    renewed = ((record.get("convergence_result") or {}).get("lease_renewal") or {}).get("clients") or []
    clients = {c.get("client") for c in renewed if isinstance(c, dict)}
    if not fault_devices or not set(fault_devices) <= clients or snapshots is None:
        return "", ""
    try:
        healthy = {d: client_state((snapshots / d / "healthy.txt").read_text()) for d in fault_devices}
        states = {d: client_state((snapshots / d / "before_sut.txt").read_text()) for d in fault_devices}
    except OSError:
        return "", ""
    applied = [c for c in (record.get("sut_result") or {}).get("device_changes") or []
               if (c.get("action") or {}).get("machine") in states and (c.get("result") or {}).get("ok") is True]
    if not applied:
        return "no_write_on_fault_device", ""
    try:
        for change in applied:
            apply_command(states[change["action"]["machine"]], str(change["action"].get("command") or ""))
    except ValueError:
        return "unparsed", ""
    missing = set()
    for d in fault_devices:
        state, want = states[d], healthy[d]
        missing |= {gap for gap, ok in (("address", want["addrs"] <= state["addrs"]),
                                        ("default_route", state["default"] == want["default"]),
                                        ("link", state["up"] == want["up"]),
                                        ("mtu", state["mtu"] == want["mtu"])) if not ok}
    if missing:
        return "not_restored", " ".join(sorted(missing))
    extra = any(states[d]["addrs"] != healthy[d]["addrs"] for d in fault_devices)
    return ("restored_extra_address" if extra else "restored"), ""


def outcome(record: dict) -> str:
    m, sut = record["metrics"], record.get("sut_result") or {}
    phases = m.get("phase_passed") or {}
    cause = ((sut.get("execution") or {}).get("termination") or {}).get("cause")
    final = sut.get("final_response") if isinstance(sut.get("final_response"), dict) else {}
    if m.get("success"):
        return "success"
    if cause == "budget" or sut.get("status") == "timeout":
        return "budget_exhausted"
    if cause == "context_window":
        return "context_window_exceeded"
    if final.get("status") == "failed" or sut.get("status") == "failed":
        return "declared_failed"
    if m.get("sut_completed"):
        if not phases.get("repair"):
            return "declared_completed_fault_remains"
        if phases.get("preservation") is False:
            return "declared_completed_broke_other_path"
        if not m.get("converged"):
            return "not_converged"
        if not m.get("sut_verified"):
            return "declared_completed_unverified"
    return "other"


def analyse(record: dict, cell: dict, post: dict | None, snapshots: Path | None = None) -> tuple[dict, list[dict]]:
    sut = record.get("sut_result") or {}
    execution = sut.get("execution") or {}
    ops = sut.get("ani_operations") or []
    times, internal = op_times(execution, ops)
    m = record["metrics"]
    phases = m.get("phase_passed") or {}
    configs = record.get("device_configurations") or {}
    fault_devices = sorted((configs.get("changes") or {}).get("healthy_to_before_sut") or {})
    changed = sorted((configs.get("changes") or {}).get("before_sut_to_after_sut") or {})
    final = sut.get("final_response") if isinstance(sut.get("final_response"), dict) else {}
    diagnosis = str(final.get("diagnosis") or (m.get("diagnosis") or {}).get("hypothesis") or "")

    all_symbols = [symbol(op) for op in ops]
    symbols = [s for i, s in enumerate(all_symbols, 1) if i not in internal]  # what the agent called
    writes = [i for i, s in enumerate(all_symbols, 1) if s == "W"]
    seen, repeats = set(), 0
    for i in writes:
        op = ops[i - 1]
        if op.get("operation") == "apply_graph_to_network":
            repeats += bool(seen)
            seen.add("graph")
            continue
        targets = write_targets(op)
        repeats += len(targets & seen)
        seen |= targets
    # a write after an earlier write whose public check then failed, the clearest sign of trying on the live network
    retries = sum(1 for a, b in zip(writes, writes[1:]) if "v" in all_symbols[a:b - 1])
    first_write = times.get(writes[0]) if writes else None
    checks_before = sum(1 for s in all_symbols[: (writes[0] - 1 if writes else len(all_symbols))] if s in "Vv")
    rejected = symbols.count("w") + symbols.count("p")

    out = outcome(record)
    if phases.get("preservation") is False:
        left = "other_path_broken"
    elif phases.get("repair") and m.get("repair_without_change") is True:
        left = "passed_without_change"  # the judge's own audit, the repair phase passed on a lab the agent left as it was
    elif phases.get("repair"):
        left = "repaired"
    else:
        left = "fault_remains"
    if not fault_devices:
        located = "fault_not_visible"
    elif not changed:
        located = "no_change"
    elif set(changed) & set(fault_devices):
        located = "fault_device"
    else:
        located = "other_devices_only"
    how = ""
    if out == "success":
        how = ("no_write" if not writes else "several_writes" if len(writes) > 1
               else "single_write_after_rejections" if rejected else "single_write")

    turns = execution.get("model_turns") or []
    tokens = execution.get("token_usage") or record.get("operation_counts") or {}
    scenario = record["scenario"]["id"]
    row = {
        **cell,
        "scenario": scenario,
        "family": ".".join(scenario.split(".")[:2]),
        "variant": scenario.split(".")[-1],
        "success": bool(m.get("success")),
        "outcome": out,
        "network_left": left,
        "located": located,
        "has_diagnosis": bool(diagnosis),
        "diagnosis_names_fault_device": (any(d in diagnosis for d in fault_devices)
                                         if fault_devices and diagnosis else ""),
        "how": how,
        "judge_repair": bool(phases.get("repair")),
        "judge_preservation": phases.get("preservation") is not False,
        "converged": bool(m.get("converged")),
        "sut_status": sut.get("status"),
        "sut_conclusion": final.get("status") or "",
        "sut_verified": bool(m.get("sut_verified")),
        "termination": ((execution.get("termination") or {}).get("cause")) or "",
        "fault_devices": " ".join(fault_devices),
        "devices_changed": " ".join(changed),
        **dict(zip(("client_fault_replay", "client_fault_missing"),
                   client_fault_replay(record, fault_devices, snapshots))),
        "post_repair_r0": "", "post_repair_r1": "", "post_repair_r2": "", "post_repair_clean": "",
        "sut_seconds": round(execution.get("elapsed_seconds") or 0.0, 1),
        "model_seconds": round(execution.get("model_seconds") or 0.0, 1),
        "first_write_seconds": round(first_write, 1) if first_write is not None else "",
        "llm_calls": execution.get("llm_calls") or len(turns),
        "turns": len(turns),
        "input_tokens": tokens.get("input_tokens") or 0,
        "output_tokens": tokens.get("output_tokens") or 0,
        "total_tokens": tokens.get("total_tokens") or 0,
        "operations": len(ops),
        "device_reads": sum(s in "Rr" for s in symbols),
        "graph_builds": symbols.count("K"),
        "graph_reads": symbols.count("g"),
        "graph_edits": symbols.count("e"),
        "compiles": symbols.count("P") + symbols.count("p"),
        "compile_rejections": symbols.count("p"),
        "live_writes": len(writes),
        "rejected_writes": rejected,
        "repeated_writes": repeats,
        "writes_after_failed_check": retries,
        "rollbacks": symbols.count("B"),
        "public_checks": symbols.count("V") + symbols.count("v"),
        "public_checks_failed": symbols.count("v"),
        "checks_before_first_write": checks_before,
        "unsupported_tool_calls": symbols.count("x"),
        "tool_call_as_text_turns": sum(1 for t in turns if t.get("kind") in ("text", "malformed_tool_call")),
        "no_action_turns": sum(1 for t in turns if t.get("kind") == "no_action"),
        "elided_tool_results": (execution.get("context") or {}).get("elided_results") or 0,
        "phases": "".join(p for p, _ in runs([PHASE[s] for s in symbols if s in PHASE])),
        "trajectory": " ".join(s + (str(n) if n > 1 else "") for s, n in runs(symbols)),
    }
    if post and post.get("checked") and row["success"]:
        r0, r2 = bool(post.get("r0_untouched_devices_changed")), bool(post.get("r2_faulty_devices_differ"))
        r1 = not (post.get("r1") or {}).get("kept_meaning", True)
        row.update(post_repair_r0=r0, post_repair_r1=r1, post_repair_r2=r2, post_repair_clean=not (r0 or r1 or r2))

    steps = []
    for i, (op, s) in enumerate(zip(ops, all_symbols), 1):
        steps.append({**cell, "scenario": scenario, "step": i,
                      "elapsed_seconds": round(times[i], 2) if i in times else "",
                      "called_by_agent": i not in internal,
                      "symbol": s, "phase": PHASE.get(s, ""), "category": op.get("category"),
                      "operation": op.get("operation"), "ok": op.get("ok") is True,
                      "targets": " ".join(sorted(write_targets(op))) if s in "Ww" else "",
                      "error": error_class(op.get("error"))})
    return row, steps


# --- the campaign ------------------------------------------------------------------------------------------------

def ordered(folder: Path, preferred: tuple[str, ...]) -> list[str]:
    """The subfolders, the known names first in their order, then the others by name."""
    names = sorted(p.name for p in folder.iterdir() if p.is_dir()) if folder.is_dir() else []
    return [n for n in preferred if n in names] + [n for n in names if n not in preferred]


def cells(campaign: Path) -> list[dict]:
    """Every (model, topology, sut) cell with records, in the <campaign>/<model>/<topology>/<sut> layout."""
    found = []
    for model in ordered(campaign, MODELS):
        for topology in ordered(campaign / model, TOPOLOGIES):
            for sut in ordered(campaign / model / topology, SUTS):
                if any((campaign / model / topology / sut).glob("*/records/*.json")):
                    found.append({"model": model, "topology": topology, "sut": sut})
    return found


def episodes(campaign: Path, models=None, topologies=None, suts=None):
    post = {}
    path = campaign / "post_repair" / "episodes.json"
    if path.exists():
        post = {(e["model"], e["lab"], e["subject"], e["scenario"]): e for e in json.loads(path.read_text())}
    for c in cells(campaign):
        if (models and c["model"] not in models) or (topologies and c["topology"] not in topologies) \
                or (suts and c["sut"] not in suts):
            continue
        folder = campaign / c["model"] / c["topology"] / c["sut"]
        for intent in ordered(folder, INTENTS):
            for f in sorted((folder / intent / "records").glob("*.json")):
                record = json.loads(f.read_text())
                key = (c["model"], c["topology"], c["sut"], record["scenario"]["id"])
                yield analyse(record, {**c, "intent": intent}, post.get(key),
                              folder / intent / "logs" / "devices" / record["scenario"]["id"])


# --- the bilan ---------------------------------------------------------------------------------------------------

def med(values) -> str:
    values = [v for v in values if v != "" and v is not None]
    if not values:
        return ""
    x = statistics.median(values)
    return f"{x:.0f}" if abs(x) >= 10 else f"{x:.1f}".rstrip("0").rstrip(".")


def table(header: list[str], rows: list[list]) -> list[str]:
    return ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)] + [
        "| " + " | ".join(str(c) for c in r) + " |" for r in rows]


def sign_p(b: int, c: int) -> float:
    """Exact two-sided sign test (McNemar's exact test on the discordant pairs)."""
    n, k = b + c, min(b, c)
    return min(1.0, 2 * sum(comb(n, i) for i in range(k + 1)) / 2 ** n) if n else 1.0


def p_text(p: float) -> str:
    return f"{p:.2g}" if p < 0.01 else f"{p:.2f}"


def revision() -> str:
    try:
        head = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"], capture_output=True,
                              text=True, check=True).stdout.strip()
        dirty = subprocess.run(["git", "-C", str(ROOT), "status", "--porcelain", "--untracked-files=no"],
                               capture_output=True, text=True, check=True).stdout.strip()
        return head + ("-dirty" if dirty else "")
    except (OSError, subprocess.CalledProcessError):
        return "unknown"


def paired_rows(rows: list[dict], models: list[str], pair: tuple[str, str]) -> list[list]:
    """Per model, the episodes of the pair's two subjects on the same scenario: the repairs only one reached, and
    on those both reached, the ones where only one wrote again after a failed check."""
    index = {(r["model"], r["topology"], r["scenario"], r["sut"]): r for r in rows}
    paired = []
    for m in models:
        pairs = [(r, index.get((m, r["topology"], r["scenario"], pair[1])))
                 for r in rows if r["model"] == m and r["sut"] == pair[0]]
        pairs = [(k, lc) for k, lc in pairs if lc]
        if not pairs:
            continue
        ok_k = sum(k["success"] and not lc["success"] for k, lc in pairs)
        ok_l = sum(lc["success"] and not k["success"] for k, lc in pairs)
        both = [(k, lc) for k, lc in pairs if k["success"] and lc["success"]]
        re_k = sum(k["writes_after_failed_check"] > 0 and not lc["writes_after_failed_check"] > 0 for k, lc in both)
        re_l = sum(lc["writes_after_failed_check"] > 0 and not k["writes_after_failed_check"] > 0 for k, lc in both)
        paired.append([m, len(pairs), ok_k, ok_l, p_text(sign_p(ok_k, ok_l)), len(both), re_k, re_l,
                       p_text(sign_p(re_k, re_l))])
    return paired


def bilan(rows: list[dict], campaign: str, figures: list[str], pairs: list[tuple[str, str]] | None = None) -> str:
    by = defaultdict(list)
    for r in rows:
        by[(r["model"], r["sut"])].append(r)
        by[(r["model"], r["topology"], r["sut"])].append(r)
        by[(r["model"], r["sut"], r["topology"], r["intent"])].append(r)
    first = lambda key: list(dict.fromkeys(r[key] for r in rows))  # noqa: E731, in the order they were read
    models, suts, topologies = first("model"), first("sut"), first("topology")
    intents = [i for i in INTENTS if i in first("intent")] + [i for i in first("intent") if i not in INTENTS]
    keys = [(m, s) for m in models for s in suts if by[(m, s)]]
    present = [o for o in OUTCOMES if any(r["outcome"] == o for r in rows)]
    n_cells = sum(1 for m in models for t in topologies for s in suts if by[(m, t, s)])
    out = [f"# Intent translation report, campaign {campaign}", "",
           f"Updated {datetime.now().astimezone().strftime('%Y-%m-%d %H:%M %Z')}, **{len(rows)} episodes** in "
           f"{n_cells} cells.", "",
           "For each episode, `analysis/intent_translation/analyze_episodes.py` reads the record the judge wrote and "
           "derives what the agent did with its intent. How the episode ended, what the network was left with, how a "
           "repair was reached, what it cost, and the sequence of operations the agent ran. The judge's success is "
           "kept as it is. The labels are derived from the record, which the analysis does not change. Their exact "
           "rules are in the script's docstring.", "",
           f"- this repository at `{revision()}`",
           f"- the records read, `reports/campaigns/{campaign}/`",
           "- beside this report, one row per episode in `episodes.csv`, one row per ANI operation (the "
           "trajectories) in `steps.csv.gz`, the figures in `figures/`",
           "- the same analysis run in a notebook, with more plots and one episode step by step, "
           "[`../episodes.ipynb`](../episodes.ipynb)",
           ""]

    out += ["## Per cell", ""]
    out += table(["model", "topology", "sut", "episodes"] + present,
                 [[m, t, s, len(by[(m, t, s)])] + [sum(r["outcome"] == o for r in by[(m, t, s)]) for o in present]
                  for m in models for t in topologies for s in suts if by[(m, t, s)]])

    out += ["", "## Per cell and intent wording", ""]
    out += table(["model", "sut", "topology", "intent", "episodes"] + present,
                 [[m, s, t, i, len(by[(m, s, t, i)])] + [sum(r["outcome"] == o for r in by[(m, s, t, i)])
                                                        for o in present]
                  for m, s in keys for t in topologies for i in intents if by[(m, s, t, i)]])

    pairs = [p for p in (pairs or []) if set(p) <= set(suts)]
    a, b = (SHORT.get(s, s) for s in pairs[0]) if len(pairs) == 1 else ("", "")
    out += ["", "## The two agents on the same episodes" if len(pairs) < 2 else "## The agents on the same episodes, "
            "two by two", "",
            "Each scenario at each wording and topology ran once per agent, so the episodes pair up. "
            + (f"`only {a}` and `only {b}` are " if len(pairs) == 1 else "`only` counts ")
            + "the pairs one agent repaired and the other did not (exact McNemar test). On the pairs both "
            "repaired, the second comparison counts the pairs in which only one agent wrote to the live network "
            "again after one of its public checks had failed (exact sign test).", ""]
    if not pairs:
        out += ["(one agent only)"]
    for number, pair in enumerate(pairs):
        a, b = (SHORT.get(s, s) for s in pair)
        paired = paired_rows(rows, models, pair)
        if len(pairs) > 1:
            out += ([""] if number else []) + [f"`{pair[0]}` against `{pair[1]}`", ""]
        out += table(["model", "pairs", f"only {a} repaired", f"only {b} repaired", "p", "both repaired",
                      f"only {a} wrote again", f"only {b} wrote again", "p"], paired) if paired \
            else ["(no episode of both)"]

    out += ["", "## Failures, what the network and the agent were left with", "",
            "`repaired` failures are episodes where the judge found the network repaired but the agent did not "
            "conclude `completed` with its verification. `passed without change` are failures whose repair phase "
            "passed although the agent changed nothing (the judge's `repair_without_change`). `fault device` is a "
            "failure in which the agent changed a "
            "device the fault changed. Only an agent that concluded leaves a diagnosis (`with a diagnosis`), and "
            "`diagnosis names it` counts those that name such a device.", ""]
    rows_f = []
    for m, s in keys:
        f = [r for r in by[(m, s)] if not r["success"]]
        visible = [r for r in f if r["located"] != "fault_not_visible"]
        rows_f.append([m, s, len(f),
                       sum(r["network_left"] == "repaired" for r in f),
                       sum(r["network_left"] == "passed_without_change" for r in f),
                       sum(r["network_left"] == "fault_remains" for r in f),
                       sum(r["network_left"] == "other_path_broken" for r in f),
                       sum(r["located"] == "fault_device" for r in visible),
                       sum(r["located"] == "other_devices_only" for r in visible),
                       sum(r["located"] == "no_change" for r in visible),
                       sum(r["has_diagnosis"] for r in visible),
                       sum(r["diagnosis_names_fault_device"] is True for r in visible),
                       len(f) - len(visible)])
    out += table(["model", "sut", "failures", "repaired", "passed without change", "fault remains",
                  "other path broken", "fault device",
                  "other devices only", "no change", "with a diagnosis", "diagnosis names it", "fault not visible"],
                 rows_f)

    out += ["", "## Successes, how the repair was reached", "",
            "`clean` is a success the post-repair check (`post_repair/`) finds identical to the healthy network.", ""]
    hows = ("single_write", "single_write_after_rejections", "several_writes", "no_write")
    out += table(["model", "sut", "successes"] + list(hows) + ["with a repeated write",
                  "with a write after a failed check", "clean", "median public checks",
                  "median checks before first write"],
                 [[m, s, len(ok)] + [sum(r["how"] == h for r in ok) for h in hows]
                  + [sum(r["repeated_writes"] > 0 for r in ok), sum(r["writes_after_failed_check"] > 0 for r in ok),
                     sum(r["post_repair_clean"] is True for r in ok),
                     med(r["public_checks"] for r in ok), med(r["checks_before_first_write"] for r in ok)]
                  for m, s in keys for ok in [[r for r in by[(m, s)] if r["success"]]]])

    out += ["", "## Cost", "", "Medians per episode, over all episodes and over the successes.", ""]
    cost = []
    for m, s in keys:
        for label, sel in (("all", by[(m, s)]), ("successes", [r for r in by[(m, s)] if r["success"]])):
            cost.append([m, s, label, len(sel), med(r["sut_seconds"] for r in sel),
                         med(r["first_write_seconds"] for r in sel), med(r["total_tokens"] / 1000 for r in sel),
                         med(r["output_tokens"] / 1000 for r in sel), med(r["llm_calls"] for r in sel),
                         med(r["operations"] for r in sel), med(r["device_reads"] for r in sel),
                         med(r["graph_reads"] for r in sel), med(r["live_writes"] for r in sel),
                         med(r["rejected_writes"] for r in sel)])
    out += table(["model", "sut", "episodes", "n", "seconds", "first write s", "tokens k", "output k", "LLM calls",
                  "operations", "device reads", "graph reads", "live writes", "rejected writes"], cost)

    out += ["", "## Agent errors", "",
            "Episodes with at least one, and the total. An unsupported tool is a name the agent does not have, a text "
            "turn a tool call written as text.", ""]
    out += table(["model", "sut", "unsupported tool episodes", "total", "tool call as text episodes", "total",
                  "no action turn episodes", "total", "compile rejection episodes", "total"],
                 [[m, s] + [v for c in ("unsupported_tool_calls", "tool_call_as_text_turns", "no_action_turns",
                                        "compile_rejections")
                            for v in (sum(r[c] > 0 for r in by[(m, s)]), sum(r[c] for r in by[(m, s)]))]
                  for m, s in keys])

    out += ["", "## Trajectories", "",
            "Each episode's ANI operations, those the agent called itself, in order, one letter per phase. "
            "Consecutive operations of the same phase make one letter, however many there are, so `ECEWCS` reads "
            "explore, check, explore, write, check, submit.", ""]
    out += table(["letter", "phase", "operations"], [
        ["`E`", "explore", "`get_topology`, the device reads `get_running_config`, `get_state` and `get_object`, the "
         "graph build `build_knowledge_graph` and the graph reads `get_node`, `get_neighbors` and `lookup_ontology`"],
        ["`M`", "graph edit and compile", "the graph edits `create_node`, `create_relationship`, `delete_node`, "
         "`delete_relationship`, `edit_predicate` and `update_node`, and an `apply_graph_to_network` that sent "
         "nothing: a dry run, which compiles the edits and previews them, or an apply the compiler refused. "
         "LangChain, which has no graph, never has one"],
        ["`W`", "live write", "`update_config` and `update_object` for LangChain, an `apply_graph_to_network` that "
         "reached the network, its compiled edits sent as an `update_config`, for kg_constraint, and "
         "`rollback_config` for both"],
        ["`C`", "public check", "`execute_validation`, the agent running the intent's public success criteria"],
        ["`S`", "submit", "`submit_result`, the agent's conclusion"]])
    out += ["", "A failed operation keeps its letter: a compile the compiler rejected stays an `M`, a write the ANI "
            "refused a `W`, a failing check a `C`. A call to a tool the agent does not have is left out, and so are "
            "the reads the agent did not call (the harness's before the first turn, the running configuration "
            "`apply_graph_to_network` reads). A sequence without `S` is an episode in which the agent never called "
            "`submit_result`. A `C` before the "
            "first `W` is a check run before anything was changed on the network. For kg_constraint, `ECEMEMWCS` "
            "reads explore, check, explore, edit the graph and compile, explore, edit and compile again, apply to "
            "the network, check, submit.", "",
            "Below, per model and agent, the six most frequent sequences, the episodes that followed each and, among "
            "them, the judge's successes.", ""]
    for m, s in keys:
        count = Counter(r["phases"] for r in by[(m, s)])
        ok = Counter(r["phases"] for r in by[(m, s)] if r["success"])
        out += [f"**{m}, {s}**, {len(count)} distinct sequences", ""]
        out += table(["phases", "episodes", "successes"], [[f"`{p}`", n, ok[p]] for p, n in count.most_common(6)])
        out += [""]

    if figures:
        out += ["## Figures", "", "The numbers behind each figure are in the tables above. Each is also a PDF.", ""]
        out += [f"![{Path(f).stem}](figures/{f})" for f in figures]
        out += [""]

    def listing(title: str, note: str, selected: list[dict]) -> list[str]:
        lines = [f"## {title}", "", note, ""]
        lines += table(["model", "topology", "sut", "intent", "scenario", "outcome", "network left", "devices changed"],
                       [[r["model"], r["topology"], r["sut"], r["intent"], f"`{r['scenario']}`", r["outcome"],
                         r["network_left"], r["devices_changed"] or "none"] for r in selected[:LISTED]])
        if len(selected) > LISTED:
            lines += ["", f"and {len(selected) - LISTED} more in `episodes.csv`."]
        return lines + [""]

    out += listing("Concluded completed, the judge disagrees",
                   "The agent submitted `completed` and the judge's success is false.",
                   [r for r in rows if r["sut_conclusion"] == "completed" and not r["success"]])
    out += listing("Repaired, not concluded",
                   "The judge found the network repaired, but the agent gave up, ran out of budget or did not verify.",
                   [r for r in rows if not r["success"] and r["network_left"] == "repaired"])
    unchanged = [r for r in rows if r["network_left"] == "passed_without_change"]
    out += listing("Repair phase passed without a change",
                   "The judge's repair and preservation phases passed although the agent changed no device (the "
                   "judge's `repair_without_change`). Why, after the list.", unchanged)
    client = [r for r in rows if r["client_fault_replay"]]
    if client:
        out += renewal_lines(unchanged, client, keys, by)
    return "\n".join(out)


def renewal_lines(unchanged: list[dict], client: list[dict], keys: list, by: dict) -> list[str]:
    """The end of "Repair phase passed without a change": the lease renewal, and the replay of the faults on DHCP
    clients that tells the agent's repair from the renewal's."""
    on_client = [r for r in unchanged if r["client_fault_replay"]]
    held = [r for r in on_client if r["public_checks"] and r["public_checks"] == r["public_checks_failed"]]
    own, renewed = ("restored", "restored_extra_address"), ("not_restored", "no_write_on_fault_device")

    def share(n: int, total: int) -> str:
        return f"all {total}" if n == total else f"{n} of {total}"

    lines = [
        "### The judge's lease renewal", "",
        f"{share(len(on_client), len(unchanged)).capitalize()} of these episodes have their fault on a DHCP client, a "
        "device that takes "
        "its address, default route and resolver from a lease. Before it scores the repair, the judge renews the "
        "lease of every DHCP client (`wait_for_convergence`, `benchmarks/platforms/containerlab/platform.py`): a "
        "release, which flushes the client's IPv4 addresses, then a new lease, which sets the address, brings the "
        "link up and replaces the default route (the testbed's `udhcpc.script`). A fault on a client's address, link "
        "or default route does not survive it. The `after_sut` snapshot is taken before the renewal and still shows "
        f"the fault, so the judge sets `repair_without_change`. In {share(len(held), len(on_client))} the agent ran "
        "public checks and every one failed: the fault held until the end of the episode, and the renewal is what "
        "cleared it.", "",
        "The same renewal runs during the episode. Once a change has settled, the ANI renews every DHCP client before "
        "the agent's next `execute_validation` (`_settle_after_change`, `benchmarks/platforms/containerlab/ani.py`), "
        "so that a repair on the DHCP server shows on the desks. A write on any device is then enough to clear a "
        "fault on a client before the agent's own check. The `after_sut` snapshot follows these renewals, so on "
        "these faults `located` and `devices changed` count the renewal's change as the agent's.", "",
        "To tell the agent's repair from the renewal's, each episode whose fault sits only on DHCP clients is "
        "replayed (`client_fault_replay` and `client_fault_missing` in `episodes.csv`): the commands the agent "
        "applied to the faulty devices, in order, on their `before_sut` snapshot, with no renewal, compared with "
        "their `healthy` snapshot. The replay keeps the data interface's IPv4 addresses, default route, link state "
        "and MTU, and the kernel's rules that matter here: removing the last address or setting the link down drops "
        "the routes out of the interface, and a gateway must be in a connected subnet. It models the kernel and was "
        "not run on a lab. In the campus labs the repair oracle's paths start on the desks (10.0.0.0/8) and the "
        "firewall masquerades only toward the Internet, so a server left without its default route cannot answer "
        "them.", ""]
    body = []
    for m, s in keys:
        cell = [r for r in by[(m, s)] if r["client_fault_replay"]]
        if not cell:
            continue
        won = [r for r in cell if r["success"]]
        count = lambda *labels: sum(r["client_fault_replay"] in labels for r in won)  # noqa: E731
        total, ok = len(by[(m, s)]), sum(r["success"] for r in by[(m, s)])
        body.append([m, s, len(cell), len(won), count(*own), count("restored_extra_address"), count("not_restored"),
                     count("no_write_on_fault_device"), f"{ok} of {total}", f"{ok - count(*renewed)} of {total}"])
    lines += table(["model", "sut", "client-fault episodes", "successes", "restored by the agent's writes",
                    "of which an address left over", "not restored by them", "no write on the fault device",
                    "successes in the cell", "without the renewal's"], body)
    unparsed = sum(r["client_fault_replay"] == "unparsed" for r in client)
    lines += ["", "A success restored by the agent's writes may keep an address the fault added beside the right one. "
              "The last column takes out the successes not restored by them and those with no write on the fault "
              "device." + (f" {unparsed} episodes hold a command the replay does not model and are left in."
                           if unparsed else ""), "",
              "What the agent's writes leave out, in the successes they do not restore.", ""]
    gaps = Counter((r["family"], r["variant"], r["client_fault_missing"]) for r in client
                   if r["success"] and r["client_fault_replay"] == "not_restored")
    lines += table(["family", "method", "left out", "successes"],
                   [[f, v, ", ".join(gap.replace("_", " ") for gap in g.split()), n]
                    for (f, v, g), n in sorted(gaps.items())])
    lines += ["", "The last column of the first table is a lower bound, not the agent's rate. Without the renewal its "
              "own check would have failed, and it might have gone on to add what was missing. Only a run whose "
              "renewals follow a change to the DHCP server, and nothing else, gives that rate.", ""]
    return lines


# --- main --------------------------------------------------------------------------------------------------------

def draw(episodes_csv: Path, out: Path, pair: tuple[str, str] | None = None) -> list[str]:
    """The figures, when pandas and matplotlib are installed (requirements.txt at the repository root)."""
    try:
        spec = importlib.util.spec_from_file_location("intent_translation_figures", HERE / "figures.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules["intent_translation_figures"] = module
        spec.loader.exec_module(module)
    except ImportError as e:
        print(f"figures not drawn ({e}), see requirements.txt at the repository root", file=sys.stderr)
        return []
    return module.draw(episodes_csv, out, pair)


STEP_FIELDS = ["model", "topology", "sut", "intent", "scenario", "step", "elapsed_seconds", "called_by_agent",
               "symbol", "phase", "category", "operation", "ok", "targets", "error"]


def write_csv(path: Path, rows: list[dict], opener=open, fields: list[str] | None = None) -> None:
    with opener(path, "wt", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields or list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--campaign", required=True, help="a folder of reports/campaigns/, for example main08")
    parser.add_argument("--model", nargs="+")
    parser.add_argument("--topology", nargs="+")
    parser.add_argument("--sut", nargs="+")
    parser.add_argument("--pair", nargs=2, action="append", metavar=("SUT_A", "SUT_B"),
                        help="two subjects compared on the same episodes, repeatable (default: kg_constraint_graph_only "
                             "and langchain when both are there, else every two subjects of the campaign); the "
                             "retries figure compares the first pair")
    parser.add_argument("--no-figures", action="store_true")
    parser.add_argument("--out", type=Path, help="default: analysis/intent_translation/<campaign>/")
    args = parser.parse_args(argv)
    campaign = CAMPAIGNS / args.campaign
    rows, steps = [], []
    for row, episode_steps in episodes(campaign, args.model, args.topology, args.sut):
        rows.append(row)
        steps.extend(episode_steps)
    if not rows:
        parser.error(f"no records under {campaign}")
    data = args.out or HERE / args.campaign
    data.mkdir(parents=True, exist_ok=True)
    write_csv(data / "episodes.csv", rows)
    # no timestamp in the gzip header, so the same records give the same file
    write_csv(data / "steps.csv.gz", steps, lambda path, mode, newline: io.TextIOWrapper(
        gzip.GzipFile(path, "wb", mtime=0), encoding="utf-8", newline=newline), STEP_FIELDS)
    pairs = pairs_of(list(dict.fromkeys(r["sut"] for r in rows)), args.pair)
    figures = [] if args.no_figures else draw(data / "episodes.csv", data / "figures", pairs[0] if pairs else None)
    (data / "bilan_intent_translation.md").write_text(bilan(rows, args.campaign, figures, pairs) + "\n")
    print(f"{len(rows)} episodes, {len(steps)} operations, {len(figures)} figures -> "
          f"{data / 'bilan_intent_translation.md'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
