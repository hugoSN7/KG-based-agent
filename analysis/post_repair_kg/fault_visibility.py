#!/usr/bin/env python
"""kgfv on the fault alone, and what each agent did to what kgfv saw of it.

    fault_visibility.py run    --campaign main09 --topology campus_small [--intent low] [--verify-workers 2]
    fault_visibility.py report --campaign main09 --topology campus_small
                               [--sut S ...] [--out analysis/post_repair_kg/main09]

`run` builds, for every fault of a campaign, the graph of the judge's `before_sut` read (every device after
the fault was injected, before the agent started: `logs/devices/<plate>/<device>/before_sut.json.gz`) with
the same pipeline and `build_moment` as the post-repair graphs, and runs `kgfv verify` on it. Every subject
of a model received the same fault when its scenario seed is the same, so one graph per fault is built, from
the first cell's reads; an episode of another cell whose seed differs is left out of the report. When a cell
holds repeats of the same scenarios (<intent>/r1/, r2/, …), the fault is built once, from the first repeat, and
every repeat is read against it.

`report` compares three kgfv runs per episode, rule by rule (status and number of findings, as
validate_post_repair_kg.compare_to_baseline does): the healthy baseline the post-repair runs use, the fault
alone, and the network the agent left.

- The fault is *visible* to kgfv when a rule is worse with the fault than at healthy.
- A rule the fault made worse is *cleared* when it is no longer worse after the agent, *remaining* otherwise.
- A rule worse after the agent but not with the fault alone was *introduced* by the agent.

The comparison is per rule, not per finding: an agent that cleared the fault and broke the same rule
elsewhere reads as *remaining*.

Outputs: reports/manual/post_repair_kg/<campaign>/<model>/<topology>/before_sut/<intent>/<plate>/
(devices, kg, kgfv), and analysis/post_repair_kg/<campaign>/fault_visibility.md and fault_visibility.csv (--out
names another folder). --sut keeps to the cells of some subjects: the faults are then read from the first of them,
and the report covers only them.
"""
from __future__ import annotations

import argparse
import csv
import shutil
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Mapping

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import campaign as campaign_module  # noqa: E402  (loads validate_post_repair_kg as its `validate`)

validate = campaign_module.validate
MOMENT = "before_sut"

CATEGORIES = {
    "invisible_clean": "fault invisible to kgfv, nothing worse after the agent",
    "invisible_introduced": "fault invisible to kgfv, the agent made a rule worse",
    "cleared": "fault visible, every rule it made worse cleared, nothing introduced",
    "cleared_introduced": "fault visible and cleared, but the agent made another rule worse",
    "remaining": "fault visible, at least one of its rules still worse",
    "undecided": "a rule Z3 did not decide on one of the three graphs, nothing else to say",
}
CSV_FIELDS = ["model", "topology", "sut", "intent", "repeat", "scenario", "family", "seed", "judge_success",
              "fault_visible", "fault_rules", "post_repair_rules", "cleared", "remaining", "introduced", "undecided", "category"]


# --------------------------------------------------------------------------- the comparison

def worse_rules(comparison: Mapping[str, Any] | None) -> set[str]:
    """The rules a compare_to_baseline result calls worse: a worse status or more findings."""
    if not comparison:
        return set()
    return ({e["rule_id"] for e in comparison.get("rules_worse") or []}
            | {e["rule_id"] for e in comparison.get("more_findings") or []})


def undecided_rules(comparison: Mapping[str, Any] | None) -> set[str]:
    return {e["rule_id"] for e in (comparison or {}).get("undecided") or []}


def classify(fault: set[str], post_repair: set[str], undecided: set[str] = frozenset()) -> dict[str, Any]:
    """What the agent did to the rules the fault made worse, from the two sets of rules worse than healthy."""
    cleared, remaining, introduced = fault - post_repair, fault & post_repair, post_repair - fault
    if not fault:
        category = "invisible_introduced" if introduced else ("undecided" if undecided else "invisible_clean")
    elif remaining:
        category = "remaining"
    elif introduced:
        category = "cleared_introduced"
    else:
        category = "undecided" if undecided else "cleared"
    return {"cleared": sorted(cleared), "remaining": sorted(remaining), "introduced": sorted(introduced),
            "category": category}


# --------------------------------------------------------------------------- the faults

def fault_dir(campaign: str, model: str, topology: str, episode: Any) -> Path:
    return validate.DEFAULT_OUT / campaign / model / topology / MOMENT / episode.intent / episode.plate


def _seed(episode: Any) -> Any:
    return (episode.record.get("provenance") or {}).get("scenario_seed")


def _faults(episodes: list[Any]) -> list[Any]:
    """One episode per fault: the first of each (intent, plate), so that the repeats of a scenario, which
    received the same fault, build one graph."""
    first = {}
    for episode in episodes:
        first.setdefault((episode.intent, episode.plate), episode)
    return list(first.values())


def _groups(campaign: str, topology: str, intents: list[str] | None,
            suts: list[str] | None = None) -> dict[str, list[dict[str, Any]]]:
    """model -> its cells on `topology` (of `suts` when given), each with its selected episodes; the first cell's
    reads build the faults."""
    testbeds = validate.known_testbeds()
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for cell in campaign_module.cells(campaign, topology):
        if suts and cell["sut"] not in suts:
            continue
        episodes = validate.select_episodes(cell["cell"], cell["layout"], topology,
                                            intents=intents, testbeds=testbeds)
        groups[cell["model"]].append({**cell, "episodes": episodes})
    return groups


def _baseline(campaign: str, cells: list[Mapping[str, Any]]) -> Path | None:
    for cell in cells:
        directory = campaign_module.out_dir(campaign, cell) / "healthy" / "kgfv"
        if validate.kgfv_ok(directory):
            return directory
    return None


def build_fault(campaign: str, cell: Mapping[str, Any], episode: Any, pipeline: str) -> Path:
    """Copy the episode's before_sut reads and build their graph; returns the graph directory."""
    out = fault_dir(campaign, cell["model"], cell["topology"], episode)
    devices = out / "devices"
    if devices.exists():
        shutil.rmtree(devices)
    for read in sorted(episode.devices_dir.glob(f"*/{MOMENT}.json.gz")):
        (devices / read.parent.name).mkdir(parents=True, exist_ok=True)
        shutil.copy2(read, devices / read.parent.name / read.name)
    manifest = validate.snapshot_graphs.build_moment(devices, MOMENT, out / "kg", pipeline)
    validate._write_json(out / "fault.json", {
        "campaign": campaign, "model": cell["model"], "topology": cell["topology"], "read_from": cell["sut"],
        "plate": episode.plate, "seed": _seed(episode), "built_at": validate._now(), "pipeline": pipeline,
        "triples": manifest.get("triples"), "nodes_not_graphed": manifest.get("nodes_not_graphed")})
    return out / "kg" / MOMENT


def run(args: argparse.Namespace) -> int:
    verifier = validate.Verifier(args.kgfv_repo, workers=args.verify_workers, rule_timeout=args.rule_timeout,
                                 explain=False)
    verifier.check()
    failed = 0
    try:
        for model, cells in sorted(_groups(args.campaign, args.topology, args.intent, args.sut).items()):
            source = cells[0]
            faults = _faults(source["episodes"])
            todo = [e for e in faults
                    if not validate.verified(fault_dir(args.campaign, model, args.topology, e) / "kgfv",
                                             args.rule_timeout)]
            print(f"{model}/{args.topology}: {len(faults)} faults read from {source['sut']}, "
                  f"{len(todo)} to verify", flush=True)
            for number, episode in enumerate(todo, 1):
                out = fault_dir(args.campaign, model, args.topology, episode)
                try:
                    graph = build_fault(args.campaign, source, episode, args.pipeline)
                except Exception as exc:  # one unreadable fault must not stop the others
                    failed += 1
                    print(f"[{number}/{len(todo)}] {episode.key}: FAILED {type(exc).__name__}: {exc}", flush=True)
                    continue
                print(f"[{number}/{len(todo)}] {episode.key}: graph built", flush=True)
                verifier.submit(f"{MOMENT}/{episode.key}", graph, out / "kgfv")
    finally:
        verifier.shutdown()
    write_report(args.campaign, args.topology, args.intent, args.out, args.sut)
    return 1 if failed else 0


# --------------------------------------------------------------------------- the report

def collect(campaign: str, topology: str, intents: list[str] | None,
            suts: list[str] | None = None) -> tuple[list[dict], list[dict], list[str]]:
    """(faults, episodes, notes): one row per fault, one per subject's episode of it."""
    faults, episodes, notes = [], [], []
    for model, cells in sorted(_groups(campaign, topology, intents, suts).items()):
        baseline = _baseline(campaign, cells)
        if baseline is None:
            notes.append(f"{model}/{topology}: no healthy baseline verified, nothing compared")
            continue
        source = cells[0]
        by_plate = {}
        for episode in _faults(source["episodes"]):
            directory = fault_dir(campaign, model, topology, episode) / "kgfv"
            comparison = validate.compare_to_baseline(baseline, directory) if validate.kgfv_ok(directory) else None
            fault = {"model": model, "topology": topology, "intent": episode.intent, "scenario": episode.plate,
                     "family": ".".join(episode.plate.split(".")[:2]), "seed": _seed(episode),
                     "verified": comparison is not None, "rules": sorted(worse_rules(comparison)),
                     "undecided": sorted(undecided_rules(comparison)), "comparison": comparison}
            faults.append(fault)
            by_plate[(episode.intent, episode.plate)] = fault
        for cell in cells:
            out = campaign_module.out_dir(campaign, cell)
            for episode in cell["episodes"]:
                fault = by_plate.get((episode.intent, episode.plate))
                if fault is None or not fault["verified"]:
                    continue
                if fault["seed"] != _seed(episode):
                    notes.append(f"{model}/{cell['sut']} {episode.key}: seed {_seed(episode)}, the fault read "
                                 f"was seed {fault['seed']}: another fault, left out")
                    continue
                directory = validate.episode_dir(out, episode) / "kgfv"
                if not validate.kgfv_ok(directory):
                    continue
                post = validate.compare_to_baseline(baseline, directory)
                undecided = set(fault["undecided"]) | undecided_rules(post)
                episodes.append({
                    "model": model, "topology": topology, "sut": cell["sut"], "intent": episode.intent,
                    "repeat": episode.repeat, "scenario": episode.plate, "family": fault["family"],
                    "seed": fault["seed"],
                    "judge_success": episode.success, "fault_visible": bool(fault["rules"]),
                    "fault_rules": fault["rules"], "post_repair_rules": sorted(worse_rules(post)),
                    "undecided": sorted(undecided),
                    **classify(set(fault["rules"]), worse_rules(post), undecided)})
    return faults, episodes, notes


def _rules(rules: list[str]) -> str:
    return ", ".join(f"`{r}`" for r in rules) or "–"


def _scenario(row: Mapping[str, Any]) -> str:
    """The episode's plate, and its repeat when its cell holds repeats of the same scenario."""
    return f"`{row['scenario']}`" + (f" ({row['repeat']})" if row.get("repeat") else "")


def _judge(success: Any) -> str:
    return "success" if success else "failure" if success is False else "?"


def report_markdown(campaign: str, topology: str, faults: list[dict], episodes: list[dict], notes: list[str]) -> str:
    verified = [f for f in faults if f["verified"]]
    visible = [f for f in verified if f["rules"]]
    lines = [f"# kgfv on the fault alone — campaign {campaign}, {topology}", "",
             f"Updated {validate._now()}. Written by `analysis/post_repair_kg/fault_visibility.py`.", "",
             "For every fault of the campaign, the knowledge graph of the judge's `before_sut` read (every device "
             "after the fault was injected, before the agent started) is built with the same pipeline as the "
             "post-repair graphs and verified with `kgfv verify`. Each episode is then read through three kgfv "
             "runs: the healthy baseline, the fault alone, and the network the agent left (the post-repair run of "
             "`bilan_kgfv.md`). A rule is *worse* than at healthy when its status is worse or it has more findings.",
             "",
             "- The fault is **visible** to kgfv when at least one rule is worse with the fault than at healthy.",
             "- A rule the fault made worse is **cleared** when it is no longer worse after the agent, "
             "**remaining** otherwise.",
             "- A rule worse after the agent but not with the fault alone was **introduced** by the agent.",
             "",
             "Rules are compared, not findings: an agent that cleared the fault and broke the same rule elsewhere "
             "reads as *remaining*. Every subject of a model received the same fault (same scenario seed), so one "
             "graph per fault is built, from the first cell's reads.", ""]
    if notes:
        lines += ["Notes:", ""] + [f"- {n}" for n in notes] + [""]
    lines += ["## Which faults kgfv sees", "",
              f"**{len(visible)} of {len(verified)} faults are visible to kgfv** "
              f"({len(faults) - len(verified)} not verified).", "",
              "| scenario family | faults | visible | rules the faults make worse (faults) |", "|---|---|---|---|"]
    by_family: dict[str, list[dict]] = defaultdict(list)
    for fault in verified:
        by_family[fault["family"]].append(fault)
    for family, items in sorted(by_family.items()):
        rules = Counter(r for f in items for r in f["rules"])
        listed = ", ".join(f"`{r}` ({n})" for r, n in rules.most_common()) or "–"
        lines.append(f"| `{family}` | {len(items)} | {sum(1 for f in items if f['rules'])} | {listed} |")
    lines += ["", "| model | fault | rules worse than at healthy | undecided |", "|---|---|---|---|"]
    for fault in sorted(verified, key=lambda f: (f["model"], f["scenario"])):
        lines.append(f"| {fault['model']} | `{fault['scenario']}` | {_rules(fault['rules'])} "
                     f"| {_rules(fault['undecided'])} |")

    lines += ["", "## What each agent did to what kgfv saw", "",
              "| sut | judge | " + " | ".join(CATEGORIES) + " |", "|---|---|" + "---|" * len(CATEGORIES)]
    by_sut: dict[str, list[dict]] = defaultdict(list)
    for row in episodes:
        by_sut[f"{row['model']} / {row['sut']}"].append(row)
    for sut, rows in sorted(by_sut.items()):
        for verdict in (True, False):
            subset = [r for r in rows if r["judge_success"] is verdict]
            counts = Counter(r["category"] for r in subset)
            lines.append(f"| {sut} | {_judge(verdict)} ({len(subset)}) | "
                         + " | ".join(str(counts.get(c, 0)) for c in CATEGORIES) + " |")
    lines += [""] + [f"- `{key}`: {text}." for key, text in CATEGORIES.items()]

    lines += ["", "## Where kgfv and the judge agree on the faults kgfv sees", "",
              "Only the episodes whose fault is visible to kgfv: there, kgfv can say whether the fault is gone.", "",
              "| sut | judge success, kgfv: cleared | judge success, kgfv: remaining | judge failure, kgfv: cleared "
              "| judge failure, kgfv: remaining |", "|---|---|---|---|---|"]
    for sut, rows in sorted(by_sut.items()):
        seen = [r for r in rows if r["fault_visible"]]
        cell = lambda verdict, gone: sum(1 for r in seen if r["judge_success"] is verdict
                                         and (not r["remaining"]) is gone)
        lines.append(f"| {sut} | {cell(True, True)} | {cell(True, False)} | {cell(False, True)} | {cell(False, False)} |")

    sections = [
        ("Judge success, a fault rule remaining for kgfv",
         lambda r: r["judge_success"] and r["remaining"], "remaining"),
        ("Judge failure, the fault cleared for kgfv",
         lambda r: r["judge_success"] is False and r["fault_visible"] and not r["remaining"], "cleared"),
        ("Rules the agent introduced", lambda r: r["introduced"], "introduced"),
    ]
    for title, keep, field in sections:
        rows = sorted((r for r in episodes if keep(r)),
                      key=lambda r: (r["model"], r["sut"], r["scenario"], validate._natural(r.get("repeat") or "")))
        lines += ["", f"## {title} ({len(rows)})", ""]
        if not rows:
            lines.append("None.")
            continue
        lines += ["| model | sut | scenario | judge | fault rules | " + field + " |", "|---|---|---|---|---|---|"]
        lines += [f"| {r['model']} | {r['sut']} | {_scenario(r)} | {_judge(r['judge_success'])} "
                  f"| {_rules(r['fault_rules'])} | {_rules(r[field])} |" for r in rows]
    return "\n".join(lines) + "\n"


def write_report(campaign: str, topology: str, intents: list[str] | None, out: Path | None = None,
                 suts: list[str] | None = None) -> Path:
    faults, episodes, notes = collect(campaign, topology, intents, suts)
    out = out or HERE / campaign
    out.mkdir(parents=True, exist_ok=True)
    path = out / "fault_visibility.md"
    path.write_text(report_markdown(campaign, topology, faults, episodes, notes), encoding="utf-8")
    with (out / "fault_visibility.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
        writer.writeheader()
        for row in episodes:
            writer.writerow({k: (" ".join(v) if isinstance(v, list) else v) for k, v in row.items() if k in CSV_FIELDS})
    print(path, flush=True)
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=("run", "report"))
    parser.add_argument("--campaign", required=True)
    parser.add_argument("--topology", required=True)
    parser.add_argument("--intent", nargs="+", choices=campaign_module.INTENTS)
    parser.add_argument("--verify-workers", type=int, default=2)
    parser.add_argument("--rule-timeout", type=int, default=validate.DEFAULT_RULE_TIMEOUT)
    parser.add_argument("--pipeline", default=validate.DEFAULT_PIPELINE, choices=validate.PIPELINES)
    parser.add_argument("--kgfv-repo", type=Path, default=validate.DEFAULT_KGFV_REPO)
    parser.add_argument("--sut", nargs="+", help="keep to the cells of these subjects (the faults are read from the first)")
    parser.add_argument("--out", type=Path, help="folder of the report (default analysis/post_repair_kg/<campaign>)")
    args = parser.parse_args(argv)
    if args.command == "run":
        return run(args)
    write_report(args.campaign, args.topology, args.intent, args.out, args.sut)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
