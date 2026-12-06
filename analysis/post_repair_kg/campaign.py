#!/usr/bin/env python
"""Run validate_post_repair_kg.py over a whole campaign, and keep its bilan up to date.

    campaign.py run   --campaign main09 --topology campus_small [--model M ...] [--sut S ...]
                      [--intent high medium low] [--no-explain] [--verify-workers 2]
    campaign.py bilan --campaign main09 [--watch 60] [--out analysis/post_repair_kg/main09] [--no-figures]
                      [--sut S ...]

`run` is one lane: the cells of one topology, one after the other, since each episode destroys and
redeploys that topology's lab. It goes intent by intent (every cell's `high` episodes, then `medium`,
then `low`), so the bilan covers every model and subject early. A lane can be stopped and started
again: validate_post_repair_kg.py resumes where it stopped. Lanes of different topologies use
different labs and can run at the same time.

`bilan` writes the campaign's bilan from every cell's output directory
(reports/manual/post_repair_kg/<campaign>/<model>/<topology>/<sut>/), in English, into
analysis/post_repair_kg/<campaign>/ unless --out names another folder:

- bilan_kgfv.md, the report,
- episodes.csv, one row per episode of the campaign, verified or not,
- figures/, with pandas and matplotlib when they are installed (requirements.txt at the repository root).

With `--watch S` it rewrites them every S seconds when something changed, and stops once no lane is running.
`run` rewrites them after every cell.
"""
from __future__ import annotations

import argparse
import csv
import importlib.util
import os
import signal
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from statistics import median
from typing import Any, Mapping

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("validate_post_repair_kg", HERE / "validate_post_repair_kg.py")
validate = importlib.util.module_from_spec(_spec)
sys.modules["validate_post_repair_kg"] = validate
_spec.loader.exec_module(validate)

ROOT = validate.ROOT
INTENTS = ("high", "medium", "low")
LISTED = 40  # episodes listed per section of the bilan


# --------------------------------------------------------------------------- cells

def cells(campaign: str, topology: str | None = None) -> list[dict[str, Any]]:
    """Every (model, topology, sut) cell of a campaign, with the layout it is in.

    <campaign>/<model>/<topology>/<sut> (main08, main09) names the topology. <model>/<campaign>/<sut>, the
    layout the web interface exports a campaign in (scripts/export_results.py), does not: a cell there is
    one of the testbeds its records ran on, as validate_post_repair_kg.py selects them. In either, the
    records are in <intent>/records/ or, for repeats of the same scenarios (main09), <intent>/<repeat>/records/.
    """
    root = validate.CAMPAIGNS / campaign
    found = []
    if root.is_dir():
        for model in sorted(p for p in root.iterdir() if p.is_dir()):
            for top in sorted(p for p in model.iterdir() if p.is_dir()):
                if topology and top.name != topology:
                    continue
                for sut in sorted(p for p in top.iterdir() if p.is_dir()):
                    if validate.cell_records(sut):
                        found.append({"model": model.name, "topology": top.name, "sut": sut.name, "cell": sut,
                                      "layout": validate.LAYOUT_CAMPAIGN_FIRST})
    if found:
        return found
    testbeds = validate.known_testbeds()
    for model in sorted(p for p in validate.CAMPAIGNS.iterdir() if (p / campaign).is_dir()):
        for sut in sorted(p for p in (model / campaign).iterdir() if p.is_dir()):
            ran_on = {validate.record_testbed(record, testbeds)
                      for record in map(validate._read_json, validate.cell_records(sut))
                      if isinstance(record, dict)}
            for top in sorted(name for name in ran_on if name and (not topology or name == topology)):
                found.append({"model": model.name, "topology": top, "sut": sut.name, "cell": sut,
                              "layout": validate.LAYOUT_MODEL_FIRST})
    return found


def out_dir(campaign: str, cell: Mapping[str, Any]) -> Path:
    return validate.DEFAULT_OUT / campaign / cell["model"] / cell["topology"] / cell["sut"]


def lanes_dir(campaign: str) -> Path:
    return validate.DEFAULT_OUT / campaign / "lanes"


def _write_lane(campaign: str, topology: str, **fields: Any) -> None:
    path = lanes_dir(campaign) / f"{topology}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    state = validate._read_json(path) if path.exists() else {}
    state = state if isinstance(state, dict) else {}
    state.update(fields, updated_at=validate._now())
    validate._write_json(path, state)


def _alive(pid: Any) -> bool:
    try:
        os.kill(int(pid), 0)
    except (TypeError, ValueError, ProcessLookupError):
        return False
    except PermissionError:
        return True
    return True


_STOP = {"requested": False}


def _request_stop(signum: int, _frame: Any) -> None:
    """SIGINT or SIGTERM: stop the lane. validate_post_repair_kg.py catches the KeyboardInterrupt,
    stops its episode loop and destroys the lab; the lane then sees the request and goes no further."""
    _STOP["requested"] = True
    raise KeyboardInterrupt


def run_lane(args: argparse.Namespace, topology: str) -> int:
    selected = [c for c in cells(args.campaign, topology)
                if (not args.model or c["model"] in args.model) and (not args.sut or c["sut"] in args.sut)]
    if not selected:
        print(f"no cell of {args.campaign} on {topology}", flush=True)
        return 0
    _write_lane(args.campaign, topology, pid=os.getpid(), status="running", started_at=validate._now(),
                cells=[f"{c['model']}/{c['sut']}" for c in selected], intents=args.intent, error=None)
    for attempt in range(1, args.passes + 1):
        # A pass after the first redoes only what is not verified yet: the episodes a lab failure
        # stopped (validate_post_repair_kg.py resumes everything else).
        for intent in args.intent:
            for cell in selected:
                label = f"{cell['model']}/{cell['topology']}/{cell['sut']} {intent}" \
                    + (f" (pass {attempt})" if attempt > 1 else "")
                print(f"#### {validate._now()} {label}", flush=True)
                _write_lane(args.campaign, topology, current=label)
                argv = ["--campaign", args.campaign, "--model", cell["model"], "--topology", cell["topology"],
                        "--sut", cell["sut"], "--intent", intent, "--verify-workers", str(args.verify_workers)]
                if args.no_explain:
                    argv.append("--no-explain")
                if args.replace_running_lab:
                    argv.append("--replace-running-lab")
                if args.from_snapshots:
                    argv.append("--from-snapshots")
                try:
                    validate.main(argv)
                except SystemExit as exc:  # a refusal (a lab deployed by someone else) stops the lane
                    print(f"   stopped: {exc}", flush=True)
                    _write_lane(args.campaign, topology, status="stopped", error=str(exc))
                    return 2
                except KeyboardInterrupt:
                    _STOP["requested"] = True
                if _STOP["requested"]:
                    _write_lane(args.campaign, topology, status="interrupted", current=None)
                    write_bilan(args.campaign, args.out, not args.no_figures)
                    return 130
                write_bilan(args.campaign, args.out, not args.no_figures)
    _write_lane(args.campaign, topology, status="finished", current=None, finished_at=validate._now())
    write_bilan(args.campaign, args.out, not args.no_figures)
    return 0


def run(args: argparse.Namespace) -> int:
    """The lanes of the given topologies, one after the other: two campus labs deploying at once
    (their cEOS switches) overload an 8-core host until VyOS commits time out."""
    signal.signal(signal.SIGINT, _request_stop)
    signal.signal(signal.SIGTERM, _request_stop)
    for topology in args.topology:
        _write_lane(args.campaign, topology, pid=os.getpid(), status="queued", current=None)
    for topology in args.topology:
        code = run_lane(args, topology)
        if code == 130:
            for later in args.topology[args.topology.index(topology) + 1:]:
                _write_lane(args.campaign, later, status="interrupted")
            return code
    return 0


# --------------------------------------------------------------------------- the bilan

def _rows(campaign: str) -> list[dict[str, Any]]:
    testbeds = validate.known_testbeds()
    rows = []
    for cell in cells(campaign):
        out = out_dir(campaign, cell)
        episodes = validate.select_episodes(cell["cell"], cell["layout"], cell["topology"], testbeds=testbeds)
        baseline, collected = validate.collect_rows(out, episodes)
        for episode, row in zip(episodes, collected):
            directory = validate.episode_dir(out, episode)
            row["cell"] = {k: cell[k] for k in ("model", "topology", "sut")}
            row["repeat"] = episode.repeat
            row["out"] = out
            # A kgfv run that stopped is a failure until it runs again (its output directory is
            # removed when it starts), not an episode waiting for its verification.
            row["state"] = ("done" if row.get("kgfv") is not None
                            else "failed" if row.get("kgfv_error")
                            else "graph" if (directory / "kg" / "post_repair").is_dir() and row.get("ok")
                            else "failed" if (directory / "episode.json").exists() and not row.get("ok")
                            else "pending")
            row["baseline"] = baseline
            # `connectivity.disable_routing.high.m2` -> `connectivity.disable_routing`.
            row["family"] = ".".join(str(row.get("plate") or episode.plate).split(".")[:2])
            rows.append(row)
    return rows


def _worse(row: Mapping[str, Any]) -> list[str]:
    against = row.get("against_healthy") or {}
    return sorted({entry["rule_id"] for entry in against.get("rules_worse") or []}
                  | {entry["rule_id"] for entry in against.get("more_findings") or []})


def _success(row: Mapping[str, Any]) -> bool | None:
    judge = row.get("judge") or {}
    return judge.get("success")


def _faithful(row: Mapping[str, Any]) -> bool:
    replay, fidelity = row.get("replay") or {}, row.get("fidelity") or {}
    writes_ok = replay.get("same_outcome") == replay.get("changes")
    after = fidelity.get("after_sut") or {}
    devices_ok = (not fidelity.get("available")) or after.get("matching") == after.get("devices")
    return writes_ok and devices_ok


def _undecided(row: Mapping[str, Any]) -> list[str]:
    """The rules Z3 did not decide, on the post-repair graph or the healthy one: compared neither way."""
    return sorted({entry["rule_id"] for entry in (row.get("against_healthy") or {}).get("undecided") or []})


def _compared(row: Mapping[str, Any]) -> bool:
    """Whether the episode's kgfv run was compared with a healthy baseline: without one, no rule can be
    called worse, and none clean either."""
    return row.get("against_healthy") is not None


def _snapshot(row: Mapping[str, Any]) -> bool:
    """Whether the episode's graph came from the judge's post_repair reads (--from-snapshots), not a rebuild."""
    return row.get("source") == "post_repair_snapshot"


def _kgfv_verdict(row: Mapping[str, Any]) -> str:
    """'worse' (a rule worse than at healthy), 'undecided' (none worse, but one Z3 did not decide, which
    might have been), 'clean', or 'uncompared' when there is no healthy baseline to compare with."""
    if not _compared(row):
        return "uncompared"
    return "worse" if _worse(row) else "undecided" if _undecided(row) else "clean"


def _quadrant(row: Mapping[str, Any]) -> str:
    return f"{'success' if _success(row) else 'failure'}_{_kgfv_verdict(row)}"


def _repeat(row: Mapping[str, Any]) -> str:
    """' (r3)' after an episode's plate when its cell holds repeats of the same scenario, else ''."""
    return TEXT["repeat"].format(repeat=row["repeat"]) if row.get("repeat") else ""


# --------------------------------------------------------------------------- bilan

# Every sentence of the bilan.
TEXT: dict[str, str] = {
    "title": "# kgfv report — campaign {campaign}",
    "updated": "Updated {when}: **{done} of {total} episodes verified**.",
    "method": (
        "For each episode, `analysis/post_repair_kg/validate_post_repair_kg.py` rebuilds on Containerlab the "
        "network the agent left: a fresh lab, the reference state, the scenario's fault, then the agent's writes "
        "replayed in order. It then regenerates the knowledge graph from the devices and verifies it with "
        "`kgfv verify` (formal-verification/), which checks that the network complies with the "
        "HLD standards and the generic rules."),
    "method_snapshots": (
        "For each episode, `analysis/post_repair_kg/validate_post_repair_kg.py --from-snapshots` builds the "
        "knowledge graph, without a lab, from the judge's own read of every device at the end of the episode "
        "(`logs/devices/<plate>/<device>/post_repair.json.gz`: the network the agent left, after convergence), "
        "and verifies it with `kgfv verify` (formal-verification/), which checks that the network "
        "complies with the HLD standards and the generic rules. Nothing is rebuilt or replayed, so the graph is "
        "the network the agent left, not a reconstruction of it."),
    "no_baseline": (
        "**No healthy baseline yet.** It needs the lab at its reference state, which this report did not deploy, "
        "so no rule is compared and no episode is called worse or clean: the counts below are absolute. On the "
        "campus labs three rules already fail at the healthy state, so a failing rule here is not by itself "
        "something the agent caused. Running `validate_post_repair_kg.py` without `--from-snapshots` on each "
        "cell, once the lab is free, builds the baseline alone (every episode is done) and this report then "
        "compares them."),
    "absolute_head": "| sut | verified | judge successes | episodes with a failing rule | failing rules (episodes) |",
    "absolute_rules": "## Failing rules, absolute",
    "absolute_rules_head": "| rule | episodes | of which judge successes | of which judge failures |",
    "absolute_episodes": "## Per episode",
    "absolute_episodes_head": "| sut | scenario | judge | kgfv fail / warn / undecided | failing rules |",
    "duration_snapshots": ("Graph build: {minutes:.1f} min per episode on average ({n} episodes), no lab. "
                           "kgfv verify runs beside it: {kgfv}."),
    "duration_kgfv": "{minutes:.1f} min per graph on average ({n} graphs)",
    "duration_kgfv_unknown": "its time is not recorded",
    "worse": (
        "A rule is *worse* when its status on the post-repair graph is worse than on the healthy-state graph, or "
        "when it has more findings there. A rule Z3 did not decide within the timeout (status `error`) is "
        "counted neither worse nor clean, but *undecided*. kgfv is not the judge's oracle, whose verdict is shown alongside. The "
        "two answer different questions: the judge measures whether the requested service is restored, kgfv "
        "whether the configuration complies with the standards."),
    "kgfv_at": "- kgfv: `{repo}` at `{commit}`",
    "repo_at": "- this repository: `{commit}`; graph built by the pipeline of `sut/{pipeline}`",
    "details": "- per-cell details: `summary.md` in "
               "`reports/manual/post_repair_kg/{campaign}/<model>/<topology>/<sut>/`",
    "data": "- beside this report, one row per episode in `episodes.csv`, the figures in `figures/`",
    "progress": "## Progress",
    "progress_head": "| lab | state | current cell | started |",
    "gone": "stopped (process gone)",
    "cells": "## Per cell",
    "cells_head": "| model | topology | sut | verified | judge successes | success / kgfv clean "
                  "| success / kgfv worse | failure / kgfv worse | failure / kgfv clean | kgfv undecided "
                  "| unfaithful replay | not verified (error) |",
    "none_verified": "No episode is verified yet.",
    "verdicts": "## Judge verdict and kgfv verdict",
    "verdicts_head": "| sut | judge | kgfv: no rule worse | kgfv: at least one rule worse | kgfv: undecided |",
    "success": "success ({n})",
    "failure": "failure ({n})",
    "all": "**all**",
    "percent": "{part} ({pct:.0f}%)",
    "verdicts_caveat": (
        "While the campaign runs, the subjects need not have the same number of verified episodes or the same "
        "scenarios: compare subjects only on finished cells (see *Per cell*)."),
    "success_worse": (
        "- *Success / kgfv worse*: the service is restored, but the configuration left behind breaks a standard "
        "the healthy state met (or kgfv is wrong: read case by case below)."),
    "failure_clean": (
        "- *Failure / kgfv clean*: kgfv does not see what remains broken. That is expected when the fault is not "
        "a matter of standards (an interface shut down, a QoS hierarchy) or when no rule covers it."),
    "undecided_def": (
        "- *kgfv undecided*: no rule is worse, but Z3 did not decide at least one rule within the timeout: it "
        "might have been. These episodes are verified again when the timeout grows."),
    "rules": "## Rules worse than at the healthy state",
    "rules_head": "| rule | episodes | of which judge successes | of which judge failures |",
    "families": "## Per scenario",
    "families_head": "| scenario | verified | judge successes | kgfv worse | success / kgfv worse "
                     "| failure / kgfv clean | kgfv undecided |",
    "repeats": "## Repeat by repeat",
    "repeats_note": (
        "The same scenario run several times by the same subject and model, one letter per repeat in their "
        "order. Judge: S success, F failure. kgfv: C no rule worse than at healthy, W at least one rule worse, "
        "U undecided, · not verified. The judge and kgfv *agree* on a repeat when a success is clean or a "
        "failure worse. The last column counts, for each rule worse than at healthy, the repeats it is worse in."),
    "repeats_head": "| model | scenario | sut | judge | kgfv | judge and kgfv agree | rules worse (repeats) |",
    "undecided": "## Rules Z3 did not decide",
    "undecided_note": "Counted neither worse nor clean: the timeout per rule (`--rule-timeout`) was not enough.",
    "episode": "- {model} / {topology} / {sut} — `{plate}`{repeat}: {what}",
    "repeat": " ({repeat})",
    "disagreements": "## Judge success, rule worse for kgfv ({n})",
    "more": "- … and {n} more (see the `summary.md` files).",
    "misses": "## Judge failure, nothing new for kgfv ({n})",
    "misses_head": "| scenario | episodes |",
    "unfaithful": "## Replays that differ from the record ({n})",
    "unfaithful_note": "The graph of these episodes may not be exactly the network the agent left.",
    "fidelity": "writes {same}/{changes}, devices {matching}/{devices}",
    "failed": "## Episodes not verified ({n})",
    "figures": "## Figures",
    "figures_note": "Over the verified episodes. The numbers behind each figure are in the tables above. Each is "
                    "also a PDF.",
    "duration": "## Duration",
    "duration_text": "Lab part: {minutes:.1f} min per episode on average ({n} episodes).",
    "z3": "### Z3",
    "z3_note": (
        "The time Z3 spends deciding the rules of one graph (`seconds.rules` in its `kgfv/fol_results.json`), "
        "against the whole `kgfv verify` run (`kgfv/run.json`: the translation, the roles and the theory checks "
        "besides the rules, and the process). Several verifications ran at a time (`--verify-workers`), so a time "
        "measures the graph and the host's load together."),
    "z3_head": "| topology | graphs | triples, median | Z3, median (min–max) | Z3, mean | kgfv verify, median "
               "| Z3 share of kgfv verify |",
    "z3_rules": ("Per rule, the median over the graphs, and the rule's share of Z3's time. A rule that does not apply "
                 "to a graph takes 0 s there."),
    "z3_others": "the {n} other rules",
}
Z3_RULES = 6  # rules named in the Z3 table, the slowest over the campaign; the others are summed


def _pct(part: int, whole: int) -> str:
    return TEXT["percent"].format(part=part, pct=100 * part / whole) if whole else str(part)


def _verdict_rows(label: str, rows: list[dict[str, Any]]) -> list[str]:
    """The judge's verdict crossed with kgfv's over `rows`: one table row for successes, one for failures."""
    quadrants = Counter(_quadrant(r) for r in rows)
    successes = sum(1 for r in rows if _success(r))
    failures = len(rows) - successes
    return [
        f"| {label} | {TEXT[judge].format(n=n)} | "
        + " | ".join(_pct(quadrants[f"{judge}_{verdict}"], n) for verdict in ("clean", "worse", "undecided"))
        + " |"
        for judge, n in (("success", successes), ("failure", failures))
    ]


def bilan_markdown(campaign: str, rows: list[dict[str, Any]], figures: list[str] = ()) -> str:
    done = [r for r in rows if r["state"] == "done"]
    lanes = {}
    if lanes_dir(campaign).is_dir():
        for path in sorted(lanes_dir(campaign).glob("*.json")):
            lanes[path.stem] = validate._read_json(path) or {}
    lines = [
        TEXT["title"].format(campaign=campaign),
        "",
        TEXT["updated"].format(when=datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d %H:%M %Z"),
                            done=len(done), total=len(rows)),
        "",
        TEXT["method_snapshots"] if done and all(_snapshot(r) for r in done) else TEXT["method"],
        "",
        TEXT["worse"],
        "",
        TEXT["kgfv_at"].format(repo=validate.DEFAULT_KGFV_REPO, commit=validate._git_commit(validate.DEFAULT_KGFV_REPO)),
        TEXT["repo_at"].format(commit=validate._git_commit(ROOT), pipeline=validate.DEFAULT_PIPELINE),
        TEXT["details"].format(campaign=campaign),
        TEXT["data"],
        "",
    ]
    if lanes:
        lines += [TEXT["progress"], "", TEXT["progress_head"], "|---|---|---|---|"]
        for topology, lane in sorted(lanes.items()):
            status = lane.get("status", "?")
            if status == "running" and not _alive(lane.get("pid")):
                status = TEXT["gone"]
            lines.append(f"| {topology} | {status} | {lane.get('current') or '–'} | {lane.get('started_at', '–')} |")
        lines.append("")

    if done and not any(_compared(r) for r in done):
        return "\n".join(lines + _absolute_report(done, rows))

    # Per cell.
    lines += [TEXT["cells"], "", TEXT["cells_head"], "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    by_cell: dict[tuple, list] = defaultdict(list)
    for row in rows:
        cell = row["cell"]
        by_cell[(cell["model"], cell["topology"], cell["sut"])].append(row)
    for key, cell_rows in sorted(by_cell.items()):
        verified = [r for r in cell_rows if r["state"] == "done"]
        quadrants = Counter(_quadrant(r) for r in verified)
        lines.append(
            f"| {key[0]} | {key[1]} | {key[2]} | {len(verified)}/{len(cell_rows)} "
            f"| {sum(1 for r in verified if _success(r))} | {quadrants['success_clean']} "
            f"| {quadrants['success_worse']} | {quadrants['failure_worse']} | {quadrants['failure_clean']} "
            f"| {quadrants['success_undecided'] + quadrants['failure_undecided']} "
            f"| {sum(1 for r in verified if not _faithful(r))} "
            f"| {sum(1 for r in cell_rows if r['state'] == 'failed')} |")
    lines.append("")

    if not done:
        lines += [TEXT["none_verified"], ""]
        return "\n".join(lines)

    # Judge against kgfv, per subject.
    by_sut: dict[str, list] = defaultdict(list)
    for row in done:
        by_sut[row["cell"]["sut"]].append(row)
    lines += [TEXT["verdicts"], "", TEXT["verdicts_head"], "|---|---|---|---|---|"]
    for sut in sorted({row["cell"]["sut"] for row in rows}):
        lines += _verdict_rows(sut, by_sut[sut])
    lines += _verdict_rows(TEXT["all"], done)
    lines += ["", TEXT["verdicts_caveat"], "", TEXT["success_worse"], TEXT["failure_clean"], TEXT["undecided_def"], ""]

    # Rules.
    rule_rows: dict[str, Counter] = defaultdict(Counter)
    for row in done:
        for rule in _worse(row):
            rule_rows[rule]["all"] += 1
            rule_rows[rule]["success" if _success(row) else "failure"] += 1
    if rule_rows:
        lines += [TEXT["rules"], "", TEXT["rules_head"], "|---|---|---|---|"]
        for rule, counts in sorted(rule_rows.items(), key=lambda item: (-item[1]["all"], item[0])):
            lines.append(f"| `{rule}` | {counts['all']} | {counts['success']} | {counts['failure']} |")
        lines.append("")
    undecided_rows: dict[str, Counter] = defaultdict(Counter)
    for row in done:
        for rule in _undecided(row):
            undecided_rows[rule]["all"] += 1
            undecided_rows[rule]["success" if _success(row) else "failure"] += 1
    if undecided_rows:
        lines += [TEXT["undecided"], "", TEXT["undecided_note"], "", TEXT["rules_head"], "|---|---|---|---|"]
        for rule, counts in sorted(undecided_rows.items(), key=lambda item: (-item[1]["all"], item[0])):
            lines.append(f"| `{rule}` | {counts['all']} | {counts['success']} | {counts['failure']} |")
        lines.append("")

    # Families.
    families: dict[str, list] = defaultdict(list)
    for row in done:
        families[row["family"]].append(row)
    lines += [TEXT["families"], "", TEXT["families_head"], "|---|---|---|---|---|---|---|"]
    for family, family_rows in sorted(families.items()):
        q = Counter(_quadrant(r) for r in family_rows)
        lines.append(f"| `{family}` | {len(family_rows)} | {sum(1 for r in family_rows if _success(r))} "
                     f"| {q['success_worse'] + q['failure_worse']} | {q['success_worse']} | {q['failure_clean']} "
                     f"| {q['success_undecided'] + q['failure_undecided']} |")
    lines.append("")
    lines += _repeats(rows)

    if figures:
        lines += [TEXT["figures"], "", TEXT["figures_note"], ""]
        lines += [f"![{Path(f).stem}](figures/{f})" for f in figures]
        lines.append("")

    def episode_line(row: Mapping[str, Any], what: str) -> str:
        cell = row["cell"]
        return TEXT["episode"].format(model=cell["model"], topology=cell["topology"], sut=cell["sut"],
                                   plate=row["plate"], repeat=_repeat(row), what=what)

    disagreements = [r for r in done if _quadrant(r) == "success_worse"]
    if disagreements:
        lines += [TEXT["disagreements"].format(n=len(disagreements)), ""]
        for row in disagreements[:LISTED]:
            text = episode_line(row, ", ".join(f"`{rule}`" for rule in _worse(row)) or "–")
            findings = (row.get("against_healthy") or {}).get("findings_of_flagged_rules") or []
            if findings:
                message = str(findings[0].get("message") or "").replace("\n", " ")
                text += f"  \n  > {message[:300]}"
            lines.append(text)
        if len(disagreements) > LISTED:
            lines.append(TEXT["more"].format(n=len(disagreements) - LISTED))
        lines.append("")
    misses = [r for r in done if _quadrant(r) == "failure_clean"]
    if misses:
        by_family = Counter(r["family"] for r in misses)
        lines += [TEXT["misses"].format(n=len(misses)), "", TEXT["misses_head"], "|---|---|"]
        lines += [f"| `{family}` | {count} |" for family, count in by_family.most_common()]
        lines.append("")
    unfaithful = [r for r in done if not _faithful(r)]
    if unfaithful:
        lines += [TEXT["unfaithful"].format(n=len(unfaithful)), "", TEXT["unfaithful_note"], ""]
        for row in unfaithful[:LISTED]:
            replay, after = row.get("replay") or {}, (row.get("fidelity") or {}).get("after_sut") or {}
            lines.append(episode_line(row, TEXT["fidelity"].format(
                same=replay.get("same_outcome"), changes=replay.get("changes"),
                matching=after.get("matching"), devices=after.get("devices"))))
        lines.append("")
    failed = [r for r in rows if r["state"] == "failed"]
    if failed:
        lines += [TEXT["failed"].format(n=len(failed)), ""]
        for row in failed[:LISTED]:
            why = (str(row["error"])[:200] if row.get("error")
                   else "kgfv: " + str(row["kgfv_error"]).strip().splitlines()[-1][-200:] if row.get("kgfv_error")
                   else "?")
            lines.append(episode_line(row, why))
        lines.append("")
    lines += _duration(done)
    return "\n".join(lines)


KGFV_LETTERS = {"clean": "C", "worse": "W", "undecided": "U", "uncompared": "?"}


def _repeats(rows: list[dict[str, Any]]) -> list[str]:
    """One row per scenario a subject and a model ran several times: the verdicts repeat by repeat."""
    groups: dict[tuple, list] = defaultdict(list)
    for row in rows:
        if row.get("repeat"):
            cell = row["cell"]
            groups[(cell["model"], cell["topology"], row.get("intent"), str(row.get("plate")), cell["sut"])].append(row)
    if not groups:
        return []
    lines = [TEXT["repeats"], "", TEXT["repeats_note"], "", TEXT["repeats_head"], "|---|---|---|---|---|---|---|"]
    for (model, _topology, _intent, plate, sut), group in sorted(groups.items()):
        group = sorted(group, key=lambda r: validate._natural(str(r["repeat"])))
        done = [r for r in group if r["state"] == "done"]
        judge = " ".join("S" if _success(r) else "F" for r in group)
        kgfv = " ".join(KGFV_LETTERS[_kgfv_verdict(r)] if r["state"] == "done" else "·" for r in group)
        agree = sum(1 for r in done if _quadrant(r) in ("success_clean", "failure_worse"))
        rules = Counter(rule for r in done for rule in _worse(r))
        listed = ", ".join(f"`{rule}` ({n})" for rule, n in sorted(rules.items(), key=lambda i: (-i[1], i[0]))) or "–"
        lines.append(f"| {model} | `{plate}` | {sut} | {judge} | {kgfv} | {agree}/{len(done)} | {listed} |")
    return lines + [""]


def _duration(done: list[dict[str, Any]]) -> list[str]:
    lines = []
    seconds = [r["seconds"] for r in done if isinstance(r.get("seconds"), (int, float))]
    if seconds:
        minutes = sum(seconds) / len(seconds) / 60
        if not all(_snapshot(r) for r in done):
            lines = [TEXT["duration"], "", TEXT["duration_text"].format(minutes=minutes, n=len(seconds)), ""]
        else:
            # The graph is built here; kgfv runs in its own process, its time is in kgfv/run.json.
            verify = [r["kgfv_seconds"] for r in done if isinstance(r.get("kgfv_seconds"), (int, float))]
            kgfv = (TEXT["duration_kgfv"].format(minutes=sum(verify) / len(verify) / 60, n=len(verify)) if verify
                    else TEXT["duration_kgfv_unknown"])
            lines = [TEXT["duration"], "",
                     TEXT["duration_snapshots"].format(minutes=minutes, n=len(seconds), kgfv=kgfv), ""]
    z3 = _z3(done)
    return (lines or [TEXT["duration"], ""]) + z3 if z3 else lines


def _z3(done: list[dict[str, Any]]) -> list[str]:
    """Z3's time per graph, one row per topology from the smallest graph to the largest, then per rule."""
    timed = [r for r in done if isinstance((r.get("z3") or {}).get("rules"), (int, float))]
    if not timed:
        return []
    by_topology: dict[str, list] = defaultdict(list)
    for row in timed:
        by_topology[row["cell"]["topology"]].append(row)

    def triples(rows: list[dict[str, Any]]) -> list[int]:
        return [t for t in ((r.get("graph") or {}).get("triples") for r in rows) if isinstance(t, int)]

    topologies = sorted(by_topology, key=lambda t: (median(triples(by_topology[t]) or [0]), t))
    lines = [TEXT["z3"], "", TEXT["z3_note"], "", TEXT["z3_head"], "|---|---:|---:|---:|---:|---:|---:|"]
    for topology in topologies:
        rows = by_topology[topology]
        z3 = [r["z3"]["rules"] for r in rows]
        sizes = triples(rows)
        paired = [(r["z3"]["rules"], r["kgfv_seconds"]) for r in rows if isinstance(r.get("kgfv_seconds"), (int, float))]
        share = (f"{100 * sum(a for a, _ in paired) / sum(b for _, b in paired):.0f}%"
                 if paired and sum(b for _, b in paired) else "–")
        lines.append(
            f"| {topology} | {len(rows)} | {f'{median(sizes):,.0f}' if sizes else '–'} "
            f"| {median(z3):.0f} s ({min(z3):.0f}–{max(z3):.0f}) | {sum(z3) / len(z3):.0f} s "
            f"| {f'{median([b for _, b in paired]):.0f} s' if paired else '–'} | {share} |")

    totals: Counter = Counter()
    for row in timed:
        totals.update(row["z3"]["per_rule"])
    named = [rule for rule, _ in totals.most_common(Z3_RULES)]
    others = sorted(set(totals) - set(named))

    def cell(topology: str, rules: list[str]) -> str:
        rows = by_topology[topology]
        spent = [sum(r["z3"]["per_rule"].get(rule, 0.0) for rule in rules) for r in rows]
        whole = sum(r["z3"]["rules"] for r in rows)
        return f"{median(spent):.1f} s ({100 * sum(spent) / whole:.0f}%)" if whole else f"{median(spent):.1f} s"

    lines += ["", TEXT["z3_rules"], "", "| rule | " + " | ".join(topologies) + " |",
              "|---|" + "---:|" * len(topologies)]
    for rule in named:
        lines.append(f"| `{rule}` | " + " | ".join(cell(t, [rule]) for t in topologies) + " |")
    if others:
        lines.append(f"| {TEXT['z3_others'].format(n=len(others))} | "
                     + " | ".join(cell(t, others) for t in topologies) + " |")
    lines.append("")
    return lines


def _failing(row: Mapping[str, Any]) -> list[str]:
    return list((row.get("kgfv") or {}).get("failing") or [])


def _absolute_report(done: list[dict[str, Any]], rows: list[dict[str, Any]]) -> list[str]:
    """The report before any healthy baseline: kgfv's absolute counts, no rule called worse or clean."""
    lines = [TEXT["no_baseline"], "", TEXT["cells"], "", TEXT["absolute_head"], "|---|---|---|---|---|"]
    by_sut: dict[str, list] = defaultdict(list)
    for row in done:
        by_sut[row["cell"]["sut"]].append(row)
    for sut, sut_rows in sorted(by_sut.items()):
        rules = Counter(rule for row in sut_rows for rule in _failing(row))
        listed = ", ".join(f"`{rule}` ({n})" for rule, n in rules.most_common()) or "–"
        lines.append(f"| {sut} | {len(sut_rows)}/{sum(1 for r in rows if r['cell']['sut'] == sut)} "
                     f"| {sum(1 for r in sut_rows if _success(r))} "
                     f"| {sum(1 for r in sut_rows if _failing(r))} | {listed} |")
    lines += ["", TEXT["absolute_rules"], "", TEXT["absolute_rules_head"], "|---|---|---|---|"]
    rules: dict[str, list] = defaultdict(list)
    for row in done:
        for rule in _failing(row):
            rules[rule].append(row)
    for rule, rule_rows in sorted(rules.items(), key=lambda item: (-len(item[1]), item[0])):
        successes = sum(1 for r in rule_rows if _success(r))
        lines.append(f"| `{rule}` | {len(rule_rows)} | {successes} | {len(rule_rows) - successes} |")
    lines += ["", TEXT["absolute_episodes"], "", TEXT["absolute_episodes_head"], "|---|---|---|---|---|"]
    for row in sorted(done, key=lambda r: (r["cell"]["sut"], str(r.get("plate")),
                                           validate._natural(str(r.get("repeat") or "")))):
        counts = (row.get("kgfv") or {}).get("rules") or {}
        lines.append(f"| {row['cell']['sut']} | `{row.get('plate')}`{_repeat(row)} "
                     f"| {'success' if _success(row) else 'failure'} "
                     f"| {counts.get('fail', 0)} / {counts.get('warn', 0)} / {counts.get(validate.UNDECIDED, 0)} "
                     f"| {', '.join(f'`{r}`' for r in _failing(row)) or '–'} |")
    failed = [r for r in rows if r["state"] == "failed"]
    if failed:
        lines += ["", TEXT["failed"].format(n=len(failed)), ""]
        for row in failed[:LISTED]:
            lines.append(f"- {row['cell']['sut']} — `{row.get('plate')}`{_repeat(row)}: "
                         + str(row.get("error") or row.get("kgfv_error") or "?").strip()[-200:])
    lines.append("")
    return lines + _duration(done)


# --------------------------------------------------------------------------- the files

KGFV_STATUSES = ("pass", "info", "warn", "unknown", "fail", "error")
EPISODE_FIELDS = ["model", "topology", "sut", "intent", "repeat", "scenario", "family", "variant", "state",
                  "judge_success", "judge_repair", "judge_preservation", "kgfv_verdict", "quadrant", "rules_worse",
                  "rules_better", "rules_undecided", "faithful", "writes", "writes_same_outcome", "devices",
                  "devices_matching", *(f"kgfv_{s}" for s in KGFV_STATUSES), "triples", "lab_seconds", "kgfv_seconds",
                  "z3_seconds", "error"]


def episode_row(row: Mapping[str, Any]) -> dict[str, Any]:
    """One episode as a CSV row; the kgfv columns are empty until it is verified."""
    done = row["state"] == "done"
    phases = (row.get("judge") or {}).get("phase_passed") or {}
    replay, after = row.get("replay") or {}, (row.get("fidelity") or {}).get("after_sut") or {}
    against, rules = row.get("against_healthy") or {}, (row.get("kgfv") or {}).get("rules") or {}
    plate = str(row.get("plate") or "")
    better = sorted({e["rule_id"] for e in (against.get("rules_better") or []) + (against.get("fewer_findings") or [])})
    error = ""  # why a failed episode was not verified, as the bilan's last section says it
    if row["state"] == "failed":
        kgfv_lines = str(row.get("kgfv_error") or "").strip().splitlines()
        error = str(row.get("error") or "") or ("kgfv: " + kgfv_lines[-1] if kgfv_lines else "")
    values = {
        **{k: row["cell"][k] for k in ("model", "topology", "sut")},
        "intent": row.get("intent"), "repeat": row.get("repeat"), "scenario": plate, "family": row["family"], "variant": plate.rsplit(".", 1)[-1],
        "state": row["state"], "judge_success": bool(_success(row)), "judge_repair": phases.get("repair"),
        "judge_preservation": phases.get("preservation"),
        "kgfv_verdict": _kgfv_verdict(row) if done else None, "quadrant": _quadrant(row) if done else None,
        "rules_worse": " ".join(_worse(row)) if done else None, "rules_better": " ".join(better) if done else None,
        "rules_undecided": " ".join(_undecided(row)) if done else None, "faithful": _faithful(row) if done else None,
        "writes": replay.get("changes"), "writes_same_outcome": replay.get("same_outcome"),
        "devices": after.get("devices"), "devices_matching": after.get("matching"),
        **{f"kgfv_{s}": rules.get(s, 0) if done else None for s in KGFV_STATUSES},
        "triples": (row.get("graph") or {}).get("triples"), "lab_seconds": row.get("seconds"),
        "kgfv_seconds": row.get("kgfv_seconds"), "z3_seconds": (row.get("z3") or {}).get("rules"),
        "error": error[:300],
    }
    return {k: "" if v is None else v for k, v in values.items()}


def draw(episodes_csv: Path, out: Path) -> list[str]:
    """The figures, when pandas and matplotlib are installed (requirements.txt at the repository root)."""
    try:
        spec = importlib.util.spec_from_file_location("post_repair_kg_figures", HERE / "figures.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules["post_repair_kg_figures"] = module
        spec.loader.exec_module(module)
    except ImportError as e:
        print(f"figures not drawn ({e}), see requirements.txt at the repository root", file=sys.stderr)
        return []
    return module.draw(episodes_csv, out)


def default_out(campaign: str) -> Path:
    return HERE / campaign


def _replace(path: Path, write) -> None:
    """Write next to `path`, then move it in place: a reader never sees half a file."""
    temporary = path.with_name(path.name + ".tmp")
    with open(temporary, "w", encoding="utf-8", newline="") as f:
        write(f)
    temporary.replace(path)


def write_bilan(campaign: str, out: Path | None = None, figures: bool = True,
                suts: list[str] | None = None) -> Path:
    """The bilan, episodes.csv and the figures, into `out` (default analysis/post_repair_kg/<campaign>/),
    over the cells of `suts` when it names some."""
    out = out or default_out(campaign)
    out.mkdir(parents=True, exist_ok=True)
    rows = [r for r in _rows(campaign) if not suts or r["cell"]["sut"] in suts]

    def write_csv(f):
        writer = csv.DictWriter(f, fieldnames=EPISODE_FIELDS)
        writer.writeheader()
        writer.writerows(episode_row(r) for r in rows)

    _replace(out / "episodes.csv", write_csv)
    # The figures cross the judge's verdict with kgfv's, which needs the healthy baseline.
    compared = any(_compared(r) for r in rows if r["state"] == "done")
    names = draw(out / "episodes.csv", out / "figures") if figures and compared else []
    _replace(out / "bilan_kgfv.md", lambda f: f.write(bilan_markdown(campaign, rows, names) + "\n"))
    return out / "bilan_kgfv.md"


def _signature(campaign: str) -> tuple:
    root = validate.DEFAULT_OUT / campaign
    if not root.is_dir():
        return ()
    marks = []
    # <model>/<topology>/<sut>/<intent>/[<repeat>/]<plate>/
    for pattern in ("*/*/*/*/*/episode.json", "*/*/*/*/*/kgfv/run.json", "*/*/*/*/*/*/episode.json",
                    "*/*/*/*/*/*/kgfv/run.json", "*/*/*/healthy/kgfv/run.json", "lanes/*.json"):
        for path in root.glob(pattern):
            stat = path.stat()
            marks.append((str(path), stat.st_mtime_ns, stat.st_size))
    return tuple(sorted(marks))


def bilan(args: argparse.Namespace) -> int:
    def write():
        return write_bilan(args.campaign, args.out, not args.no_figures, args.sut)

    if not args.watch:
        print(write())
        return 0
    last = None
    while True:
        signature = _signature(args.campaign)
        if signature != last:
            write()
            last = signature
        lanes = [validate._read_json(p) or {} for p in lanes_dir(args.campaign).glob("*.json")] \
            if lanes_dir(args.campaign).is_dir() else []
        if lanes and not any(l.get("status") in ("running", "queued") and _alive(l.get("pid")) for l in lanes):
            write()
            return 0
        time.sleep(args.watch)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    lane = sub.add_parser("run", help="verify the cells of some topologies, one topology after the other")
    lane.add_argument("--campaign", required=True)
    lane.add_argument("--topology", nargs="+", required=True)
    lane.add_argument("--passes", type=int, default=2,
                      help="passes over the cells; the later ones redo the episodes a lab failure stopped")
    lane.add_argument("--model", nargs="+")
    lane.add_argument("--sut", nargs="+")
    lane.add_argument("--intent", nargs="+", default=list(INTENTS))
    lane.add_argument("--no-explain", action="store_true")
    lane.add_argument("--verify-workers", type=int, default=2)
    lane.add_argument("--replace-running-lab", action="store_true")
    lane.add_argument("--from-snapshots", action="store_true",
                      help="no lab: each episode's graph from the judge's post_repair reads (see validate_post_repair_kg.py)")
    lane.add_argument("--out", type=Path, help="the bilan's folder (default analysis/post_repair_kg/<campaign>/)")
    lane.add_argument("--no-figures", action="store_true")
    report = sub.add_parser("bilan", help="write the campaign's bilan")
    report.add_argument("--campaign", required=True)
    report.add_argument("--watch", type=int, help="rewrite it every N seconds while a lane runs")
    report.add_argument("--out", type=Path, help="default analysis/post_repair_kg/<campaign>/")
    report.add_argument("--no-figures", action="store_true")
    report.add_argument("--sut", nargs="+", help="only the cells of these subjects")
    args = parser.parse_args(argv)
    os.chdir(ROOT)
    return run(args) if args.command == "run" else bilan(args)


if __name__ == "__main__":
    raise SystemExit(main())
