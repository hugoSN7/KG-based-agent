#!/usr/bin/env python3
"""Rebuild on Containerlab the network an agent left behind, regenerate its knowledge graph and run the
verifier of formal-verification/ (`kgfv verify`) on it, for every episode of one campaign cell.

    analysis/post_repair_kg/validate_post_repair_kg.py --campaign main09 --model qwen35-9b-think \\
        --topology campus_small --sut KG_full_context
        [--intent high ...] [--scenario GLOB ...] [--successes-only] [--list]
        [--out DIR] [--pipeline KG_full_context] [--kgfv-repo DIR] [--rule-timeout S]
        [--no-explain] [--verify-workers N] [--replace-running-lab] [--keep-lab] [--no-resume]
        [--summarize-only]

The cell is reports/campaigns/<campaign>/<model>/<topology>/<sut>/<intent>/ (the campaign-first layout of main08 and main09) or, for the
earlier campaigns, reports/campaigns/<model>/<campaign>/<sut>/<intent>/, whose records are then kept when the
testbed they ran on (the lab name the judge observed, lane suffix dropped) is --topology. An intent folder may
hold repeats of the same scenarios instead of records (<intent>/r1/records/, <intent>/r2/records/, … as main09
lays them out): each repeat's record is then an episode of its own, <intent>/<repeat>/<plate>.

For each episode (records/<plate>.json):

1. The scenario is compiled again from its id and recorded seed (`provenance.scenario_seed`), with the
   experiment suite of benchmarks/configs/experiments that runs that domain on that testbed, as the judge
   compiled it.
2. The lab is deployed fresh and the testbed's reference state applied (the judge's deploy_reset_testbed and
   apply_reference_state), then the fault is injected, unless the episode was a no-fault one.
3. The agent's device writes are replayed in their order: every entry of `sut_result.device_changes`
   (update_config, update_object, rollback_config, and the graph subjects' apply_graph_to_network, which
   reach the devices through update_config), through the ANI's own write path
   (`ContainerLabANI._execute_native_commands`). The failed ones are replayed too: a write that failed in the
   episode fails the same way here, and the agent's later writes were made on the network it left.
4. Every device's text configuration is read at the judge's three moments (healthy, before_sut, after_sut)
   with the judge's `DeviceSnapshots`. The replay's fidelity is the record's change against the replay's, per
   device: healthy -> before_sut (the fault) and healthy -> after_sut (the fault and the agent). Changes are
   compared, not texts, because a fresh deployment gives the containers new interface indexes, MAC and
   link-local addresses; those, the altnames, netns ids and address lifetimes are dropped from Linux lines.
5. The judge's convergence step runs (DHCP clients renewed, healthy wait), the Linux nodes are primed (a ping
   to their gateway, a DNS query to their resolver: benchmarks/platforms/containerlab/priming.py) so that the switches have
   learnt the MAC addresses the generator cables them from, and every device is read as
   get_running_config(format=json) answers it, kept as devices/<device>/post_repair.json.gz.
6. The graph is built from those records by the subject pipeline's parse and kg stages
   (scripts/build_graph_from_snapshots.py `build_moment`). No GraphDB is needed.
7. `kgfv verify` runs on the graph, in the background while the next episode's lab is prepared.

Once per output directory the same read, build and verification run at the reference state, in the first
episode's lab before its fault (healthy/): the campus labs already fail three kgfv rules at healthy, and a
finding only says something about the agent when the healthy network does not have it.

Output (default reports/manual/post_repair_kg/<campaign>/<model>/<topology>/<sut>/, git-ignored):
    run.json                      the parameters and versions of the last invocation
    healthy/                      devices/, kg/healthy/*.ttl, kgfv/ (the baseline)
    <intent>/<plate>/episode.json the episode's replay, fidelity, graph and timings (<intent>/<repeat>/<plate>/
                                  for an intent folder of repeats, here and below)
    <intent>/<plate>/devices/     text snapshots and diffs as the judge lays them out, post_repair.json.gz
    <intent>/<plate>/kg/post_repair/*.ttl, kgfv/ (kgfv's own reports: summary.md, checks.json, findings.json)
    episodes.json, summary.md     one row per episode, with the kgfv rules worse or better than at healthy

An episode whose episode.json says ok and whose kgfv run succeeded is not run again (--no-resume runs it
again; the baseline is rebuilt only when healthy/ is removed). The lab of the testbed is destroyed and redeployed for every episode and destroyed at the end
(--keep-lab leaves the last one up); a lab already deployed is refused unless --replace-running-lab.
Neither the records nor the lab's reference files are changed.

--from-snapshots does without a lab (2026-11-18). An episode's graph is built from the judge's own read of
the network it ended with, logs/devices/<plate>/<device>/post_repair.json.gz (recorded for every subject
since 2026-11-10), then verified as above: no deployment, no fault, no replay, so nothing to check for
fidelity -- the graph is that of the network the agent left, not of a rebuild. The healthy baseline is not
built (it needs the lab at its reference state): without one the summary compares no rule. A later run of
this script without --from-snapshots on the same output builds the baseline alone, since every episode is
then done, and the summary compares them all.
"""
from __future__ import annotations

import argparse
import fnmatch
import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import tomllib
from collections import Counter, defaultdict
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping

ROOT = Path(__file__).resolve().parents[2]
for _path in (ROOT, ROOT / "scripts"):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import build_graph_from_snapshots as snapshot_graphs  # noqa: E402  (standard library only at import)

CAMPAIGNS = ROOT / "reports" / "campaigns"
EXPERIMENTS = ROOT / "benchmarks" / "configs" / "experiments"
TESTBEDS = ROOT / "benchmarks" / "configs" / "testbeds"
DEFAULT_OUT = ROOT / "reports" / "manual" / "post_repair_kg"
#: The folder of the kgfv package (formal-verification/, copied from kg-network-validation-containerlab): kgfv
#: is run from it (`Verifier`). KGFV_REPO or --kgfv-repo name another folder that holds the package.
DEFAULT_KGFV_REPO = Path(os.environ.get("KGFV_REPO") or ROOT / "formal-verification")
#: The subjects that carry the graph pipeline. Until 2026-11-30 the default was tool_kg_based_agentic_ai's
#: copy, identical to the one left (KG_full_context's), from which kg-network-validation-containerlab's
#: campus reports were made.
PIPELINES = snapshot_graphs.SUBJECTS
DEFAULT_PIPELINE = "KG_full_context"

LAYOUT_CAMPAIGN_FIRST = "<campaign>/<model>/<topology>/<sut>"
LAYOUT_MODEL_FIRST = "<model>/<campaign>/<sut>"
#: Seconds per Z3 query, on every topology. kgfv's default (300 s) is short for campus_large, whose
#: DHCP_DNS_UNREACHABLE takes about eight minutes (formal-verification/README.md), and for campus_medium beside a lab: on 2026-11-05, with a deployment and two verifications
#: sharing the host, HLD_DZF_USER_TO_DMZ_BOTH_FW and DHCP_DNS_UNREACHABLE ran past 300 s in 4 of 60
#: episodes. A longer timeout costs nothing on a rule Z3 decides sooner.
DEFAULT_RULE_TIMEOUT = 1800
#: kgfv's status for a rule Z3 could not decide (timeout or unknown): neither better nor worse than another.
UNDECIDED = "error"
#: The wall clock allowed one kgfv run; a run past it is a failed verification, not a pass.
KGFV_PROCESS_TIMEOUT = 6 * 3600
#: Lab failures in a row after which the run stops instead of burning hours on a broken host.
MAX_CONSECUTIVE_LAB_FAILURES = 3
#: Lines kept per device and direction when a replay's change differs from the record's.
MISMATCH_LINES = 20

#: kgfv statuses from best to worst; a rule moving right is worse than at healthy.
SEVERITY_RANK = {"absent": 0, "pass": 0, "info": 1, "warn": 2, "unknown": 3, "fail": 4, "error": 5}

#: What a fresh deployment changes in a Linux snapshot without anyone configuring it.
_LINUX_NOISE = (
    (re.compile(r"^\d+: "), ""),                          # interface index
    (re.compile(r"@if\d+"), ""),                          # the veth peer's index
    (re.compile(r"link/ether \S+ brd \S+"), "link/ether"),
    (re.compile(r" link-netnsid \d+"), ""),
    (re.compile(r"altname \S+"), "altname"),
    (re.compile(r"inet6 fe80::\S+"), "inet6 fe80::"),     # link-local, derived from the MAC address
)
#: Post-repair findings kept per episode for the rules worse than at healthy or with more findings.
FLAGGED_FINDINGS = 40

REPLAY_NOTE = ("replayed by analysis/post_repair_kg/validate_post_repair_kg.py: running configuration per device at "
               "healthy (after the reference state), before_sut (after the fault) and after_sut (after the agent's "
               "writes replayed, before convergence), read as the judge reads them; post_repair.json.gz is every "
               "device's get_running_config(format=json) record after convergence and priming, the graph's input")


SNAPSHOT_NOTE = ("built by analysis/post_repair_kg/validate_post_repair_kg.py --from-snapshots: no lab; the graph's "
                 "input is the judge's own post_repair.json.gz of every device, read at the end of the episode")

# --------------------------------------------------------------------------- the campaign cell and its episodes

@dataclass
class Episode:
    """One record of the cell and the judge's device snapshots beside it."""

    intent: str
    plate: str
    record_path: Path
    record: dict[str, Any]
    devices_dir: Path
    #: The repeat folder (r1, r2, …) when the intent folder holds repeats of the same scenarios, else None.
    repeat: str | None = None

    @property
    def key(self) -> str:
        return "/".join(filter(None, (self.intent, self.repeat, self.plate)))

    @property
    def scenario_id(self) -> str:
        return str(self.record["scenario"]["id"])

    @property
    def domain(self) -> str:
        return str(self.record["scenario"].get("domain") or self.scenario_id.split(".", 1)[0])

    @property
    def seed(self) -> int | None:
        seed = (self.record.get("provenance") or {}).get("scenario_seed")
        return int(seed) if seed is not None else None

    @property
    def success(self) -> bool:
        return bool((self.record.get("metrics") or {}).get("success"))

    @property
    def fault_applicable(self) -> bool:
        return (self.record.get("metrics") or {}).get("fault_applicable", True) is not False

    @property
    def device_changes(self) -> list[dict[str, Any]]:
        return [change for change in (self.record.get("sut_result") or {}).get("device_changes") or []
                if isinstance(change, Mapping)]


def _read_toml(path: Path) -> dict[str, Any]:
    with Path(path).open("rb") as stream:
        return tomllib.load(stream)


def _read_json(path: Path) -> Any:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write_json(path: Path, document: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(document, indent=1, ensure_ascii=False, default=str) + "\n", encoding="utf-8")


def _sha256(path: Path | str | None) -> str | None:
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest() if path else None
    except OSError:
        return None


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _relative(path: Path | str) -> str:
    """`path` from the repository root when it is under it."""
    try:
        return str(Path(path).resolve().relative_to(ROOT))
    except ValueError:
        return str(path)


def known_testbeds(directory: Path = TESTBEDS) -> dict[str, Path]:
    """Testbed id -> its TOML, for every testbed configuration of the repository."""
    testbeds = {}
    for path in sorted(Path(directory).glob("*.toml")):
        identifier = _read_toml(path).get("id")
        if identifier:
            testbeds[str(identifier)] = path
    return testbeds


def find_cell(campaign: str, model: str, topology: str, sut: str,
              campaigns: Path = CAMPAIGNS) -> tuple[Path, str]:
    """The cell directory and its layout; an error naming what exists when there is none."""
    campaign_first = campaigns / campaign / model / topology / sut
    if campaign_first.is_dir():
        return campaign_first, LAYOUT_CAMPAIGN_FIRST
    model_first = campaigns / model / campaign / sut
    if model_first.is_dir():
        return model_first, LAYOUT_MODEL_FIRST
    hints = []
    for parent in (campaigns / campaign / model / topology, campaigns / campaign / model, campaigns / campaign,
                   campaigns / model / campaign, campaigns / model):
        if parent.is_dir():
            hints.append(f"{parent.relative_to(campaigns)}/ holds: "
                         + ", ".join(sorted(p.name for p in parent.iterdir() if p.is_dir())))
            break
    raise LookupError(f"no cell {campaign_first} nor {model_first}" + (f"; {hints[0]}" if hints else ""))


def record_testbed(record: Mapping[str, Any], testbeds: Mapping[str, Any]) -> str | None:
    """The testbed an episode ran on: the lab the judge observed, a lane's suffix dropped (campus_small-b is
    campus_small), else the testbed id the experiment id starts with."""
    observation = ((record.get("convergence_result") or {}).get("observation") or {})
    lab = str(observation.get("lab_name") or "")
    for candidate in (lab, re.sub(r"-[a-z]$", "", lab)):
        if candidate in testbeds:
            return candidate
    experiment = str(record.get("experiment_id") or "")
    for testbed in sorted(testbeds, key=len, reverse=True):
        if experiment == testbed or experiment.startswith(f"{testbed}-"):
            return testbed
    return None


def _natural(name: str) -> list[Any]:
    """r2 before r10."""
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", name)]


def record_folders(intent_dir: Path) -> list[tuple[str | None, Path]]:
    """(repeat, folder) for every folder of an intent folder that holds records: the intent folder itself, or
    its repeats (r1/records/, r2/records/, …) in their order, with None as the repeat for the former."""
    if not intent_dir.is_dir():
        return []
    if (intent_dir / "records").is_dir():
        return [(None, intent_dir)]
    return [(p.name, p) for p in sorted(intent_dir.iterdir(), key=lambda p: _natural(p.name))
            if (p / "records").is_dir()]


def cell_records(cell: Path) -> list[Path]:
    """Every record of a cell, of its intent folders or of their repeats."""
    return [path for intent_dir in sorted(cell.iterdir()) for _repeat, folder in record_folders(intent_dir)
            for path in sorted((folder / "records").glob("*.json"))]


def select_episodes(cell: Path, layout: str, topology: str, *, intents: list[str] | None = None,
                    patterns: list[str] | None = None, successes_only: bool = False,
                    testbeds: Mapping[str, Any] | None = None) -> list[Episode]:
    """The cell's episodes the filters keep, intent folder by intent folder, then repeat by repeat when the
    intent folder holds repeats, plates in name order."""
    testbeds = known_testbeds() if testbeds is None else testbeds
    episodes = []
    for intent_dir in sorted(p for p in cell.iterdir() if record_folders(p)):
        if intents and intent_dir.name not in intents:
            continue
        for repeat, folder in record_folders(intent_dir):
            for record_path in sorted((folder / "records").glob("*.json")):
                record = _read_json(record_path)
                if not isinstance(record, dict) or not isinstance(record.get("scenario"), Mapping):
                    continue
                testbed = record_testbed(record, testbeds)
                if testbed != topology and (testbed is not None or layout == LAYOUT_MODEL_FIRST):
                    continue
                episode = Episode(intent_dir.name, record_path.stem, record_path, record,
                                  folder / "logs" / "devices" / record_path.stem, repeat)
                if patterns and not any(fnmatch.fnmatchcase(episode.scenario_id, pattern)
                                        or fnmatch.fnmatchcase(episode.plate, pattern) for pattern in patterns):
                    continue
                if successes_only and not episode.success:
                    continue
                episodes.append(episode)
    return episodes


def suite_for(topology: str, domain: str, experiments: Path = EXPERIMENTS) -> Path:
    """The experiment suite that runs `domain` on `topology` with a fault, from the active scenarios: the one
    named after the testbed when several do (campus_small-connectivity.toml)."""
    candidates = []
    for path in sorted(Path(experiments).glob("*.toml")):
        suite = _read_toml(path)
        if suite.get("fault_applicable", True) is False:
            continue
        if str(suite.get("scenarios_root", "scenarios")) != "scenarios":
            continue
        if str(suite.get("scenario_id", "")).split(".", 1)[0] != domain:
            continue
        testbed_path = ROOT / str(suite.get("testbed_config", ""))
        if not testbed_path.is_file() or _read_toml(testbed_path).get("id") != topology:
            continue
        candidates.append(path)
    if not candidates:
        raise LookupError(f"no experiment suite under {experiments} runs the {domain} domain on {topology}")
    candidates.sort(key=lambda p: (not p.stem.startswith(f"{topology}-"), p.name))
    return candidates[0]


# --------------------------------------------------------------------------- replay fidelity

def comparable_lines(kind: str, text: str) -> list[str]:
    """The lines a change is made of: the judge's (Linux address lifetimes dropped), and on Linux without
    what a fresh deployment changes on its own."""
    lines = [line.rstrip() for line in text.splitlines()]
    if kind == "linux":
        lines = [line for line in lines if "valid_lft" not in line]
        for pattern, replacement in _LINUX_NOISE:
            lines = [pattern.sub(replacement, line) for line in lines]
    return lines


def change_delta(kind: str, before: str, after: str) -> tuple[Counter, Counter]:
    """(lines added, lines removed) from `before` to `after`, as multisets: a reordering is no change."""
    old, new = Counter(comparable_lines(kind, before)), Counter(comparable_lines(kind, after))
    return new - old, old - new


def snapshot_kinds(devices: Path) -> dict[str, str]:
    """Device -> kind, from a snapshot directory's manifest (the healthy read)."""
    manifest = _read_json(Path(devices) / "manifest.json") or {}
    healthy = ((manifest.get("snapshots") or {}).get("healthy") or {}).get("devices") or {}
    return {str(name): str(entry.get("kind") or "") for name, entry in healthy.items() if isinstance(entry, Mapping)}


def compare_snapshots(recorded: Path, replayed: Path, moments: tuple[str, ...] = ("before_sut", "after_sut"),
                      ) -> dict[str, Any]:
    """Per moment, the devices whose change from healthy is the same in the replay as in the record."""
    kinds = snapshot_kinds(recorded)
    if not kinds:
        return {"available": False, "why": "the record keeps no device snapshots"}
    comparison: dict[str, Any] = {"available": True}
    for moment in moments:
        matching, unchecked, mismatched = [], [], {}
        for name, kind in sorted(kinds.items()):
            paths = (recorded / name / "healthy.txt", recorded / name / f"{moment}.txt",
                     replayed / name / "healthy.txt", replayed / name / f"{moment}.txt")
            if not all(path.is_file() for path in paths):
                unchecked.append(name)
                continue
            texts = [path.read_text(encoding="utf-8", errors="replace") for path in paths]
            recorded_added, recorded_removed = change_delta(kind, texts[0], texts[1])
            replayed_added, replayed_removed = change_delta(kind, texts[2], texts[3])
            if (recorded_added, recorded_removed) == (replayed_added, replayed_removed):
                matching.append(name)
                continue
            mismatched[name] = {
                "added_only_in_record": sorted((recorded_added - replayed_added).elements())[:MISMATCH_LINES],
                "added_only_in_replay": sorted((replayed_added - recorded_added).elements())[:MISMATCH_LINES],
                "removed_only_in_record": sorted((recorded_removed - replayed_removed).elements())[:MISMATCH_LINES],
                "removed_only_in_replay": sorted((replayed_removed - recorded_removed).elements())[:MISMATCH_LINES],
            }
        comparison[moment] = {"devices": len(matching) + len(mismatched), "matching": len(matching),
                              "unchecked": unchecked, "mismatched": mismatched}
    return comparison


# --------------------------------------------------------------------------- kgfv results

def read_verification(directory: Path) -> dict[str, Any] | None:
    """kgfv's checks (by rule id) and findings in `directory`, None when it holds no finished run."""
    checks = _read_json(Path(directory) / "checks.json")
    if not isinstance(checks, list):
        return None
    findings = _read_json(Path(directory) / "findings.json")
    return {"checks": {str(c.get("rule_id")): c for c in checks if isinstance(c, Mapping)},
            "findings": [f for f in findings or [] if isinstance(f, Mapping)]}


def verification_summary(directory: Path) -> dict[str, Any] | None:
    verification = read_verification(directory)
    if verification is None:
        return None
    statuses = {rule: str(check.get("status")) for rule, check in verification["checks"].items()}
    return {
        "rules": dict(sorted(Counter(statuses.values()).items())),
        "failing": sorted(rule for rule, status in statuses.items() if status in ("fail", "error")),
        "warning": sorted(rule for rule, status in statuses.items() if status == "warn"),
        "findings": dict(sorted(Counter(str(f.get("severity")) for f in verification["findings"]).items())),
    }


def z3_seconds(directory: Path) -> dict[str, Any] | None:
    """The seconds the run in `directory` spent deciding the rules (`fol_results.json`: `seconds.rules`, the Z3
    queries of every rule), in all and per rule; None when the run does not record them. A rule that does not
    apply to the graph sends no query and takes 0 s."""
    fol = _read_json(Path(directory) / "fol_results.json")
    if not isinstance(fol, Mapping) or not isinstance(fol.get("seconds"), Mapping):
        return None
    total = fol["seconds"].get("rules")
    if not isinstance(total, (int, float)):
        return None
    per_rule = {str(rule): float(check["seconds"]) for rule, check in (fol.get("rules") or {}).items()
                if isinstance(check, Mapping) and isinstance(check.get("seconds"), (int, float))}
    return {"rules": float(total), "per_rule": per_rule}


def compare_to_baseline(baseline: Path, post_repair: Path) -> dict[str, Any] | None:
    """The rules whose status, or number of findings, moved from the healthy graph to the post-repair one,
    with the post-repair findings of those that moved the wrong way.

    Rules and counts, not findings one by one: a finding's message and evidence carry an example (the pair of
    devices a cut disconnects, the witness packet Z3 found), which two runs on graphs stating the same defect
    may pick differently, so a message-by-message difference would report defects that did not change.

    A rule Z3 did not decide on either graph is `undecided`, and in no other list: its status says nothing
    about the network, and its error finding is not one more defect."""
    before, after = read_verification(baseline), read_verification(post_repair)
    if before is None or after is None:
        return None
    worse, better, more, fewer, undecided = [], [], [], [], []
    for rule in sorted(set(before["checks"]) | set(after["checks"])):
        old_check, new_check = before["checks"].get(rule) or {}, after["checks"].get(rule) or {}
        old, new = str(old_check.get("status", "absent")), str(new_check.get("status", "absent"))
        if UNDECIDED in (old, new):
            undecided.append({"rule_id": rule, "healthy": old, "post_repair": new})
            continue
        if old != new:
            entry = {"rule_id": rule, "healthy": old, "post_repair": new}
            (worse if SEVERITY_RANK.get(new, 0) > SEVERITY_RANK.get(old, 0) else better).append(entry)
        old_count, new_count = int(old_check.get("finding_count") or 0), int(new_check.get("finding_count") or 0)
        if old_count != new_count:
            entry = {"rule_id": rule, "healthy": old_count, "post_repair": new_count}
            (more if new_count > old_count else fewer).append(entry)
    flagged = {entry["rule_id"] for entry in worse + more}
    findings = [{"rule_id": f.get("rule_id"), "severity": f.get("severity"), "message": f.get("message")}
                for f in after["findings"] if f.get("rule_id") in flagged]
    return {"rules_worse": worse, "rules_better": better, "more_findings": more, "fewer_findings": fewer,
            "undecided": undecided, "findings_of_flagged_rules": findings[:FLAGGED_FINDINGS]}


class Verifier:
    """`kgfv verify` run from the package in `repository` (formal-verification/), a few runs at a time beside the
    lab work.

    The package is run from its folder (`python -m kgfv`, the folder first on PYTHONPATH), so the code verified
    with is the folder's, never an installed copy. The interpreter is the folder's own virtualenv when it has
    one (`formal-verification/.venv`), else the one running this script, with kgfv's requirements (rdflib,
    PyYAML and z3-solver, in requirements.txt at the repository root).
    """

    def __init__(self, repository: Path, *, workers: int, rule_timeout: int, explain: bool) -> None:
        self.repository = Path(repository).resolve()
        own = self.repository / ".venv" / "bin" / "python"
        self.python = own if own.exists() else Path(sys.executable)
        self.rule_timeout = int(rule_timeout)
        self.explain = explain
        self._pool = ThreadPoolExecutor(max_workers=max(1, int(workers)), thread_name_prefix="kgfv")
        self._futures: list[Future] = []

    def check(self) -> None:
        if not (self.repository / "kgfv" / "__main__.py").is_file():
            raise SystemExit(f"no kgfv package in {self.repository}: pass --kgfv-repo the folder that holds it "
                             f"(default {ROOT / 'formal-verification'})")
        probe = subprocess.run([str(self.python), "-c", "import rdflib, yaml, z3"], capture_output=True, text=True,
                               check=False)
        if probe.returncode != 0:
            missing = (probe.stderr.strip().splitlines() or ["?"])[-1]
            raise SystemExit(f"{self.python} cannot run kgfv ({missing}): "
                             f"{self.python} -m pip install -r {ROOT / 'requirements.txt'}")

    def _env(self) -> dict[str, str]:
        # A fixed hash seed: the structural checks iterate over sets, and the example a finding
        # names should not change from one run to the next.
        path = os.pathsep.join(p for p in (str(self.repository), os.environ.get("PYTHONPATH")) if p)
        return {**os.environ, "PYTHONHASHSEED": "0", "PYTHONPATH": path}

    def commit(self) -> str | None:
        return _git_commit(self.repository)

    def submit(self, label: str, kg_dir: Path, out_dir: Path) -> Future:
        future = self._pool.submit(self._run, label, Path(kg_dir), Path(out_dir))
        self._futures.append(future)
        return future

    def _run(self, label: str, kg_dir: Path, out_dir: Path) -> dict[str, Any]:
        # A rerun that dies must not leave the previous run's checks.json to be read as its own.
        if out_dir.exists():
            shutil.rmtree(out_dir)
        out_dir.mkdir(parents=True)
        command = [str(self.python), "-m", "kgfv", "verify", "--kg-dir", str(kg_dir.resolve()),
                   "--out", str(out_dir.resolve()), "--rule-timeout", str(self.rule_timeout)]
        if not self.explain:
            command.append("--no-explain")
        started = time.monotonic()
        try:
            completed = subprocess.run(command, cwd=self.repository, capture_output=True, text=True,
                                       env=self._env(), timeout=KGFV_PROCESS_TIMEOUT)
            output, returncode = completed.stdout + completed.stderr, completed.returncode
        except subprocess.TimeoutExpired:
            output, returncode = f"kgfv did not finish within {KGFV_PROCESS_TIMEOUT} s", None
        except OSError as exc:
            output, returncode = f"{type(exc).__name__}: {exc}", None
        (out_dir / "kgfv.log").write_text(output, encoding="utf-8")
        run = {"label": label, "command": command, "returncode": returncode, "finished_at": _now(),
               "seconds": round(time.monotonic() - started, 1),
               "ok": returncode == 0 and (out_dir / "checks.json").is_file()}
        if not run["ok"]:
            run["error"] = output.strip()[-800:]
        _write_json(out_dir / "run.json", run)
        summary = verification_summary(out_dir) if run["ok"] else None
        counts = ", ".join(f"{n} {s}" for s, n in (summary or {}).get("rules", {}).items() if s != "pass")
        print(f"   kgfv {label}: {'ok, ' + counts if run['ok'] else 'FAILED'} ({run['seconds']:.0f} s)", flush=True)
        return run

    def wait(self) -> None:
        for future in self._futures:
            future.result()

    def shutdown(self, *, cancel: bool = False) -> None:
        self._pool.shutdown(wait=True, cancel_futures=cancel)


def kgfv_ok(directory: Path) -> bool:
    run = _read_json(Path(directory) / "run.json")
    return bool(isinstance(run, Mapping) and run.get("ok") and (Path(directory) / "checks.json").is_file())


def run_rule_timeout(directory: Path) -> int | None:
    """The Z3 timeout per query the kgfv run in `directory` was given, None when it does not say."""
    run = _read_json(Path(directory) / "run.json")
    command = run.get("command") if isinstance(run, Mapping) else None
    if not isinstance(command, list) or "--rule-timeout" not in command[:-1]:
        return None
    try:
        return int(command[command.index("--rule-timeout") + 1])
    except ValueError:
        return None


def verified(directory: Path, rule_timeout: int | None = None) -> bool:
    """A finished kgfv run that need not run again: with `rule_timeout`, one that left no rule undecided
    under a shorter timeout than that (a longer one may decide it; the same one would not)."""
    if not kgfv_ok(directory):
        return False
    if rule_timeout is None:
        return True
    verification = read_verification(directory) or {"checks": {}}
    if not any(str(c.get("status")) == UNDECIDED for c in verification["checks"].values()):
        return True
    used = run_rule_timeout(directory)
    return used is not None and used >= rule_timeout


# --------------------------------------------------------------------------- the lab

@dataclass
class Context:
    out: Path
    topology: str
    pipeline: str
    verifier: Verifier
    platform: Any = None

    @property
    def baseline_dir(self) -> Path:
        return self.out / "healthy"

    def baseline_built(self) -> bool:
        return (self.baseline_dir / "kg" / "healthy" / "manifest.json").is_file()


def _require(outcome: Mapping[str, Any], what: str) -> Mapping[str, Any]:
    if not outcome.get("ok"):
        raise RuntimeError(f"{what} failed: {outcome.get('error') or 'no error given'}")
    return outcome


def lab_containers(suite: Path) -> tuple[str, list[str]]:
    """The lab a suite deploys and those of its containers that exist on this host now."""
    from benchmarks.configs import load_experiment
    from benchmarks.platforms.containerlab.compiled_topology import CompiledContainerLabTopology

    testbed = load_experiment(suite).testbed
    topology = CompiledContainerLabTopology.from_file(str(testbed["topology_descriptor"]))
    config = topology.env_config(healthy_state_path=str(testbed["reference_state"]))
    names = {node.container_name for node in config.nodes.values()}
    listed = subprocess.run(["docker", "ps", "-a", "--format", "{{.Names}}"], capture_output=True, text=True)
    if listed.returncode != 0:
        raise SystemExit(f"docker ps failed: {listed.stderr.strip()}")
    return config.lab_name, sorted(names & set(listed.stdout.split()))


def replay_changes(platform: Any, changes: list[Mapping[str, Any]]) -> dict[str, Any]:
    """Every recorded device write, in order, through the ANI's write path; each outcome against the
    record's."""
    from benchmarks.platforms.containerlab import ContainerLabANI

    ani = ContainerLabANI(platform.env, topology_document=dict(platform.topology_document or {}))
    rows = []
    for index, change in enumerate(changes):
        action = change.get("action") or {}
        recorded = change.get("result") or {}
        machine, command = str(action.get("machine") or ""), str(action.get("command") or "")
        row: dict[str, Any] = {"index": index, "operation": change.get("operation"),
                               "transaction_id": change.get("transaction_id"), "machine": machine,
                               "recorded_ok": recorded.get("ok") is True}
        node = platform.env.config.nodes.get(machine)
        if node is None or not command.strip():
            row.update(replayed=False, same_outcome=False,
                       error=f"no node {machine!r} in the lab" if node is None else "no command recorded")
            rows.append(row)
            continue
        # update_config joined a change's commands with newlines; a Linux change is exactly one command.
        commands = [command] if node.kind == "linux" else [line for line in command.split("\n") if line.strip()]
        execution = ani._execute_native_commands(node, commands)
        result = execution.result
        row.update(replayed=True, commands=commands, replayed_ok=result.ok, noop=execution.noop,
                   indeterminate=execution.indeterminate, same_outcome=result.ok == row["recorded_ok"])
        if not result.ok:
            row["stderr"] = (result.stderr or result.reason or "")[-400:]
        if not row["recorded_ok"]:
            row["recorded_stderr"] = str(recorded.get("stderr") or recorded.get("reason") or "")[-400:]
        rows.append(row)
    return {"changes": len(rows), "replayed": sum(1 for r in rows if r.get("replayed")),
            "recorded_ok": sum(1 for r in rows if r["recorded_ok"]),
            "replayed_ok": sum(1 for r in rows if r.get("replayed_ok")),
            "same_outcome": sum(1 for r in rows if r.get("same_outcome")),
            "divergent": [r["index"] for r in rows if not r.get("same_outcome")], "rows": rows}


def renewed_after_last_write(record: Mapping[str, Any]) -> bool:
    """Whether the agent validated after its last device write, in which case the ANI renewed the DHCP
    clients' leases then (`ContainerLabANI._settle_after_change`): a repaired DHCP server shows on the desks
    only after a renewal, and the judge's after_sut snapshot was taken after that one."""
    operations = [op for op in (record.get("sut_result") or {}).get("ani_operations") or [] if isinstance(op, Mapping)]
    writes = [index for index, op in enumerate(operations) if op.get("category") == "mutation"]
    return bool(writes) and any(op.get("operation") == "execute_validation" for op in operations[writes[-1] + 1:])


def read_and_build(platform: Any, devices: Path, moment: str, kg_root: Path, pipeline: str) -> dict[str, Any]:
    """Prime the Linux nodes, keep every device's structured read as devices/<device>/<moment>.json.gz, and
    build the graph of those reads into kg_root/<moment>/."""
    from benchmarks.platforms.containerlab.platform import prime_linux_nodes, prime_resolvers

    primed = prime_linux_nodes(platform)
    queried = prime_resolvers(platform)
    collected = platform.collect_structured_device_data()
    reads = {}
    for name, record in sorted((collected.get("devices") or {}).items()):
        record = dict(record) if isinstance(record, Mapping) else {"ok": False, "error": "malformed record"}
        path = devices / str(name) / f"{moment}.json.gz"
        path.parent.mkdir(parents=True, exist_ok=True)
        # As the judge keeps them (DeviceSnapshots._take_structured), so build_graph_from_snapshots.py reads
        # these directories too.
        path.write_bytes(gzip.compress(json.dumps(record, ensure_ascii=False, sort_keys=True).encode("utf-8"),
                                       mtime=0))
        reads[str(name)] = {"kind": record.get("kind"), "ok": record.get("ok") is True, "roles": record.get("roles"),
                            "file": str(path.relative_to(devices)),
                            **({} if record.get("ok") is True else {"error": str(record.get("error"))})}
    manifest = snapshot_graphs.build_moment(devices, moment, kg_root, pipeline)
    return {"primed_gateway_pings": primed, "resolver_queries": queried, "read_ok": collected.get("ok") is True,
            "reads": reads, "graph_dir": str(kg_root / moment), "triples": manifest.get("triples"),
            "nodes": manifest.get("nodes"), "nodes_not_graphed": manifest.get("nodes_not_graphed"),
            "stages_seconds": manifest.get("stages_seconds")}


def prepare_lab(ctx: Context, episode: Episode) -> tuple[Any, Any, Path, dict[str, float]]:
    """Deploy the episode's testbed fresh and apply its reference state."""
    from benchmarks.configs import load_experiment, load_scenario

    suite = suite_for(ctx.topology, episode.domain)
    config = load_experiment(suite)
    scenario = load_scenario(config.scenario_path, scenario_id=episode.scenario_id, seed=episode.seed)
    phases: dict[str, float] = {}
    _timed(phases, "deploy", lambda: _require(ctx.platform.deploy_or_reset(config.testbed), "testbed deployment"))
    _timed(phases, "reference_state",
           lambda: _require(ctx.platform.apply_reference_state(scenario.reference_state), "reference state"))
    return config, scenario, suite, phases


def build_baseline(ctx: Context, suite: Path, scenario: Any) -> None:
    """The graph of the reference state and its verification, once per output directory."""
    base = ctx.baseline_dir
    if base.exists():
        shutil.rmtree(base)
    print("   healthy baseline: reading and building the reference state's graph", flush=True)
    started = time.monotonic()
    graph = read_and_build(ctx.platform, base / "devices", "healthy", base / "kg", ctx.pipeline)
    _write_json(base / "baseline.json", {
        "topology": ctx.topology, "suite": _relative(suite), "built_at": _now(),
        "reference_state": str(scenario.reference_state), "reference_state_sha256": _sha256(scenario.reference_state),
        "topology_descriptor": str(scenario.topology), "topology_sha256": _sha256(scenario.topology),
        "pipeline": ctx.pipeline, "graph": graph, "seconds": round(time.monotonic() - started, 1),
    })
    ctx.verifier.submit("healthy", base / "kg" / "healthy", base / "kgfv")


def _timed(phases: dict[str, float], name: str, step: Callable[[], Any]) -> Any:
    started = time.monotonic()
    try:
        return step()
    finally:
        phases[name] = round(time.monotonic() - started, 1)


def episode_dir(out: Path, episode: Episode) -> Path:
    return out.joinpath(*filter(None, (episode.intent, episode.repeat, episode.plate)))


def episode_row(episode: Episode) -> dict[str, Any]:
    """What the record says about the episode, before anything is replayed."""
    metrics, result = episode.record.get("metrics") or {}, episode.record.get("sut_result") or {}
    return {"episode": episode.key, "intent": episode.intent, "repeat": episode.repeat, "plate": episode.plate,
            "scenario_id": episode.scenario_id, "record": _relative(episode.record_path),
            "judge": {"success": episode.success, "status": episode.record.get("status"),
                      "sut_status": result.get("status"),
                      "phase_passed": metrics.get("phase_passed")},
            "device_changes": len(episode.device_changes)}


def run_episode(ctx: Context, episode: Episode) -> dict[str, Any]:
    from benchmarks.core.lifecycle import DeviceSnapshots

    out = episode_dir(ctx.out, episode)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    started = time.monotonic()
    row = {**episode_row(episode), "ok": False, "started_at": _now()}
    phases: dict[str, float] = {}
    try:
        config, scenario, suite, lab_phases = prepare_lab(ctx, episode)
        phases.update(lab_phases)
        recorded_version = episode.record["scenario"].get("version")
        provenance = episode.record.get("provenance") or {}
        row["scenario"] = {
            "suite": _relative(suite), "seed": scenario.seed, "version": scenario.version,
            "recorded_version": recorded_version, "same_version": scenario.version == recorded_version,
            "fault_applicable": episode.fault_applicable, "fault_commands": len(scenario.fault.get("commands") or []),
            "topology_sha256": _sha256(scenario.topology),
            "recorded_topology_sha256": provenance.get("topology_sha256"),
            "reference_state_sha256": _sha256(scenario.reference_state),
            "recorded_reference_state_sha256": provenance.get("reference_state_sha256"),
        }
        snapshots = DeviceSnapshots(ctx.platform, out / "devices", structured=False)
        snapshots.take("healthy")
        if not ctx.baseline_built():
            _timed(phases, "healthy_baseline", lambda: build_baseline(ctx, suite, scenario))
        if episode.fault_applicable:
            _timed(phases, "inject_fault",
                   lambda: _require(ctx.platform.inject_fault(scenario.fault), "fault injection"))
        snapshots.take("before_sut")
        row["replay"] = _timed(phases, "replay", lambda: replay_changes(ctx.platform, episode.device_changes))
        if renewed_after_last_write(episode.record):
            renewal = _timed(phases, "lease_renewal", ctx.platform._renew_dhcp_clients) or {}
            row["replay"]["lease_renewal"] = {"clients": len(renewal.get("clients") or [])}
        snapshots.take("after_sut")
        manifest = snapshots.manifest() or {}
        convergence = _timed(phases, "convergence", ctx.platform.wait_for_convergence)
        row["convergence"] = {"converged": convergence.get("converged") is True,
                              "timeout_seconds": convergence.get("timeout_seconds")}
        row["graph"] = _timed(phases, "graph", lambda: read_and_build(
            ctx.platform, out / "devices", "post_repair", out / "kg", ctx.pipeline))
        manifest.update(note=REPLAY_NOTE, structured={"post_repair": row["graph"]["reads"]})
        _write_json(out / "devices" / "manifest.json", manifest)
        row["fidelity"] = compare_snapshots(episode.devices_dir, out / "devices")
        row["ok"] = True
    except Exception as exc:  # noqa: BLE001 - one episode failing must not stop the others
        row["error"] = f"{type(exc).__name__}: {exc}"
    row["phases_seconds"], row["seconds"] = phases, round(time.monotonic() - started, 1)
    _write_json(out / "episode.json", row)
    if row["ok"]:
        ctx.verifier.submit(episode.key, out / "kg" / "post_repair", out / "kgfv")
    return row


def run_snapshot_episode(ctx: Context, episode: Episode) -> dict[str, Any]:
    """The episode's graph from the judge's post_repair read of every device, and its verification: no lab.

    The network the graph describes is the one the episode ended with, read by the judge after its
    convergence, oracles and priming (`DeviceSnapshots.take_post_repair`). The reads are copied beside the
    graph, as the lab mode keeps its own.
    """
    out = episode_dir(ctx.out, episode)
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    started = time.monotonic()
    row = {**episode_row(episode), "ok": False, "started_at": _now(), "source": "post_repair_snapshot"}
    try:
        reads = sorted(Path(episode.devices_dir).glob("*/post_repair.json.gz"))
        if not reads:
            raise FileNotFoundError(f"no post_repair.json.gz under {_relative(episode.devices_dir)}: an episode "
                                    "recorded before 2026-11-10, which this mode cannot read")
        for read in reads:
            target = out / "devices" / read.parent.name / read.name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(read, target)
        manifest = snapshot_graphs.build_moment(out / "devices", "post_repair", out / "kg", ctx.pipeline)
        row["graph"] = {"snapshots": _relative(episode.devices_dir), "reads": [read.parent.name for read in reads],
                        "graph_dir": str(out / "kg" / "post_repair"), "triples": manifest.get("triples"),
                        "nodes": manifest.get("nodes"), "nodes_not_graphed": manifest.get("nodes_not_graphed"),
                        "stages_seconds": manifest.get("stages_seconds")}
        _write_json(out / "devices" / "manifest.json", {"note": SNAPSHOT_NOTE, "copied_from": row["graph"]["snapshots"]})
        row["ok"] = True
    except Exception as exc:  # noqa: BLE001 - one episode failing must not stop the others
        row["error"] = f"{type(exc).__name__}: {exc}"
    row["seconds"] = round(time.monotonic() - started, 1)
    _write_json(out / "episode.json", row)
    if row["ok"]:
        ctx.verifier.submit(episode.key, out / "kg" / "post_repair", out / "kgfv")
    return row


def episode_state(out: Path, episode: Episode, rule_timeout: int | None = None) -> str:
    """'done' (graph and verification), 'graph' (graph only, or a verification `rule_timeout` may complete:
    see `verified`) or 'new'."""
    directory = episode_dir(out, episode)
    row = _read_json(directory / "episode.json")
    if not isinstance(row, Mapping) or not row.get("ok"):
        return "new"
    return "done" if verified(directory / "kgfv", rule_timeout) else "graph"


# --------------------------------------------------------------------------- the summary

def collect_rows(out: Path, episodes: list[Episode]) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    baseline = out / "healthy" / "kgfv"
    rows = []
    for episode in episodes:
        directory = episode_dir(out, episode)
        row = _read_json(directory / "episode.json")
        if not isinstance(row, dict):
            row = {**episode_row(episode), "ok": False, "error": "not run"}
        run = _read_json(directory / "kgfv" / "run.json")
        row["kgfv"] = verification_summary(directory / "kgfv") if kgfv_ok(directory / "kgfv") else None
        if isinstance(run, Mapping) and not run.get("ok"):
            row["kgfv_error"] = run.get("error")
        if isinstance(run, Mapping) and isinstance(run.get("seconds"), (int, float)):
            row["kgfv_seconds"] = run["seconds"]
        row["z3"] = z3_seconds(directory / "kgfv") if row["kgfv"] is not None else None
        row["against_healthy"] = (compare_to_baseline(baseline, directory / "kgfv")
                                  if row["kgfv"] is not None and kgfv_ok(baseline) else None)
        rows.append(row)
    return (verification_summary(baseline) if kgfv_ok(baseline) else None), rows


def _fraction(part: Any, whole: Any) -> str:
    return "–" if part is None or whole is None else f"{part}/{whole}"


def _fidelity_cell(row: Mapping[str, Any], moment: str) -> str:
    fidelity = row.get("fidelity") or {}
    if not fidelity:
        return "–"
    if not fidelity.get("available"):
        return "n/a"
    entry = fidelity.get(moment) or {}
    return _fraction(entry.get("matching"), entry.get("devices"))


def _rules(entries: list[Mapping[str, Any]]) -> str:
    return ", ".join(f"`{e['rule_id']}` {e['healthy']}→{e['post_repair']}" for e in entries) or "–"


def summary_markdown(parameters: Mapping[str, Any], baseline: Mapping[str, Any] | None,
                     rows: list[Mapping[str, Any]]) -> str:
    p = parameters
    from_snapshots = "Each episode's knowledge graph built, without a lab, from the judge's own read of every device " \
        "at the end of the episode (`post_repair.json.gz`: the network the agent left, after convergence), and " \
        "verified with `kgfv verify` (formal-verification/). Nothing is replayed, so the replay and " \
        "fidelity columns are empty."
    rebuilt = "Each episode's network rebuilt on Containerlab (reference state, the scenario's fault, the agent's " \
        "device writes replayed in order), its knowledge graph regenerated from the devices and verified with " \
        "`kgfv verify` (formal-verification/)."
    # Where the episodes' graphs came from, not how this script was last run: a lab run that only builds
    # the healthy baseline leaves the episodes built from snapshots.
    snapshot_rows = sum(1 for r in rows if r.get("source") == "post_repair_snapshot")
    lab_rows = sum(1 for r in rows if r.get("replay") is not None)
    if snapshot_rows and lab_rows:
        origin = (f"{snapshot_rows} episodes built from snapshots, {lab_rows} rebuilt on a lab. "
                  f"From snapshots: {from_snapshots} Rebuilt: {rebuilt}")
    elif snapshot_rows or (not lab_rows and p.get("source") == "snapshots"):
        origin = from_snapshots
    else:
        origin = rebuilt
    lines = [f"# Post-repair KG validation: {p['campaign']} / {p['model']} / {p['topology']} / {p['sut']}", "",
             origin + " Not a judge oracle: the judge's verdict is in the "
             "`judge` column. A rule *worse* than at healthy is one whose status on the post-repair graph is worse "
             "than on the reference state's graph (pass < info < warn < unknown < fail); *more findings* "
             "counts a rule's findings on both. A rule Z3 did not decide within the rule timeout (status `error`) "
             "is *undecided*: it is compared neither way. Findings are not compared one by one: their messages name an "
             "example (a device pair, a witness packet) two runs may pick differently.", "",
             f"- Cell: `{p['cell']}` ({p['layout']}), {len(rows)} episodes selected"
             + (f", filters: {p['filters']}" if p.get("filters") else ""),
             f"- Graph pipeline: `sut/{p['pipeline']}/graph_management/generation` (parse, kg)",
             f"- kgfv: `{p['kgfv_repo']}` at `{p.get('kgfv_commit') or '?'}`, rule timeout {p['rule_timeout']} s"
             + ("" if p.get("explain") else ", without explanations"),
             f"- This repository at `{p.get('git_commit') or '?'}`", ""]
    if baseline:
        counts = ", ".join(f"{n} {s}" for s, n in baseline["rules"].items())
        lines += [f"Healthy baseline (reference state): {counts}. Failing: "
                  + (", ".join(f"`{r}`" for r in baseline["failing"]) or "none") + "; warning: "
                  + (", ".join(f"`{r}`" for r in baseline["warning"]) or "none") + ".", ""]
    else:
        lines += ["Healthy baseline: not verified yet, so no rule is compared.", ""]
    lines += ["| intent | scenario | judge | writes (replayed as recorded) | fault devices as recorded | "
              "after_sut devices as recorded | converged | KG triples | kgfv fail / warn / undecided "
              "| rules worse than healthy | more findings than healthy | rules better | undecided |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for row in rows:
        replay = row.get("replay") or {}
        kgfv = row.get("kgfv") or {}
        rules = kgfv.get("rules") or {}
        against = row.get("against_healthy") or {}
        judge = "success" if (row.get("judge") or {}).get("success") else "failure"
        decided = (f"{rules.get('fail', 0)} / {rules.get('warn', 0)} / {rules.get(UNDECIDED, 0)}" if kgfv
                   else ("error" if row.get("kgfv_error") else "–"))
        lines.append(
            f"| {'/'.join(filter(None, (row.get('intent'), row.get('repeat'))))} | `{row.get('scenario_id')}` | {judge} | "
            f"{_fraction(replay.get('same_outcome'), replay.get('changes')) if replay else '–'} | "
            f"{_fidelity_cell(row, 'before_sut')} | {_fidelity_cell(row, 'after_sut')} | "
            f"{'yes' if (row.get('convergence') or {}).get('converged') else ('no' if row.get('convergence') else '–')} | "
            f"{(row.get('graph') or {}).get('triples') or '–'} | {decided} | "
            f"{_rules(against.get('rules_worse') or []) if against else '–'} | "
            f"{_rules(against.get('more_findings') or []) if against else '–'} | "
            f"{_rules(against.get('rules_better') or []) if against else '–'} | "
            f"{_rules(against.get('undecided') or []) if against else '–'} |")
    for key, title in (("rules_worse", "Rules worse than at the healthy state"),
                       ("more_findings", "Rules with more findings than at the healthy state"),
                       ("undecided", "Rules Z3 did not decide (verified again under a longer --rule-timeout)")):
        affected_by: dict[str, list[Mapping[str, Any]]] = defaultdict(list)
        for row in rows:
            for entry in (row.get("against_healthy") or {}).get(key) or []:
                affected_by[entry["rule_id"]].append(row)
        if not affected_by:
            continue
        lines += ["", f"## {title}", "",
                  "| rule | episodes | of which the judge's successes | episodes |", "|---|---|---|---|"]
        for rule, affected in sorted(affected_by.items(), key=lambda item: (-len(item[1]), item[0])):
            successes = sum(1 for r in affected if (r.get("judge") or {}).get("success"))
            names = ", ".join(f"`{r['episode']}`" for r in affected[:6]) + (" …" if len(affected) > 6 else "")
            lines.append(f"| `{rule}` | {len(affected)} | {successes} | {names} |")
    unfaithful = [row for row in rows if row.get("ok") and (
        (row.get("replay") or {}).get("divergent")
        or any(((row.get("fidelity") or {}).get(m) or {}).get("mismatched") for m in ("before_sut", "after_sut")))]
    if unfaithful:
        lines += ["", "## Replays that differ from the record", "",
                  "Their graph may not be the network the agent left: see `replay.rows` and `fidelity` in their "
                  "episode.json.", ""]
        for row in unfaithful:
            fidelity = row.get("fidelity") or {}
            devices = sorted(set((fidelity.get("before_sut") or {}).get("mismatched") or {})
                             | set((fidelity.get("after_sut") or {}).get("mismatched") or {}))
            divergent = (row.get("replay") or {}).get("divergent") or []
            lines.append(f"- `{row['episode']}`: " + "; ".join(filter(None, [
                f"writes {divergent} did not end as recorded" if divergent else "",
                f"devices {', '.join(devices)} differ" if devices else ""])))
    failed = [row for row in rows if not row.get("ok") or row.get("kgfv_error")]
    if failed:
        lines += ["", "## Episodes not checked", ""]
        lines += [f"- `{row['episode']}`: {row.get('error') or 'kgfv: ' + str(row.get('kgfv_error'))[-300:]}"
                  for row in failed]
    return "\n".join(lines) + "\n"


def write_summary(out: Path, parameters: Mapping[str, Any], episodes: list[Episode]) -> list[dict[str, Any]]:
    baseline, rows = collect_rows(out, episodes)
    _write_json(out / "episodes.json", {"parameters": parameters, "healthy_baseline": baseline, "episodes": rows})
    (out / "summary.md").write_text(summary_markdown(parameters, baseline, rows), encoding="utf-8")
    return rows


# --------------------------------------------------------------------------- the command

def _git_commit(repository: Path) -> str | None:
    head = subprocess.run(["git", "-C", str(repository), "rev-parse", "--short=9", "HEAD"],
                          capture_output=True, text=True, check=False).stdout.strip()
    if not head:
        return None
    dirty = subprocess.run(["git", "-C", str(repository), "status", "--porcelain", "--untracked-files=no", "--", "."],
                           capture_output=True, text=True, check=False).stdout.strip()
    return head + ("-dirty" if dirty else "")


def parse_arguments(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--campaign", required=True, help="campaign folder under reports/campaigns, e.g. main09")
    parser.add_argument("--model", required=True, help="model folder, e.g. gpt-6-luna")
    parser.add_argument("--topology", required=True, help="testbed id, e.g. campus_small")
    parser.add_argument("--sut", required=True, help="subject folder, e.g. langchain or kg_constraint_graph_only")
    parser.add_argument("--intent", nargs="+", help="intent folders to keep (default: all)")
    parser.add_argument("--scenario", nargs="+", metavar="GLOB",
                        help="scenario ids or plates to keep, shell patterns, e.g. 'qos.*' '*.m1'")
    parser.add_argument("--successes-only", action="store_true", help="only the episodes the judge scored a success")
    parser.add_argument("--list", action="store_true", help="list the selected episodes and exit (no lab)")
    parser.add_argument("--summarize-only", action="store_true",
                        help="rewrite summary.md and episodes.json from what is already in --out (no lab)")
    parser.add_argument("--out", type=Path,
                        help="output directory (default reports/manual/post_repair_kg/<campaign>/<model>/<topology>/<sut>)")
    parser.add_argument("--pipeline", choices=PIPELINES, default=DEFAULT_PIPELINE, help="whose pipeline builds the graph")
    parser.add_argument("--kgfv-repo", type=Path, default=DEFAULT_KGFV_REPO,
                        help="folder of the kgfv package (default: %(default)s, or KGFV_REPO)")
    parser.add_argument("--rule-timeout", type=int,
                        help=f"Z3 seconds per query (default {DEFAULT_RULE_TIMEOUT}); an episode a shorter one "
                             "left with an undecided rule is verified again")
    parser.add_argument("--no-explain", action="store_true", help="kgfv without the unsat cores (faster)")
    parser.add_argument("--verify-workers", type=int, default=2, help="kgfv runs at once (default %(default)s)")
    parser.add_argument("--replace-running-lab", action="store_true",
                        help="destroy the testbed's lab if it is already deployed on this host")
    parser.add_argument("--keep-lab", action="store_true", help="leave the last episode's lab deployed")
    parser.add_argument("--from-snapshots", action="store_true",
                        help="no lab: build each episode's graph from the judge's post_repair.json.gz reads and verify "
                             "it; the healthy baseline is left to a later run with the lab")
    parser.add_argument("--no-resume", action="store_true",
                        help="run again the selected episodes already done in --out (the healthy baseline is kept: "
                             "remove --out/healthy to rebuild it)")
    return parser.parse_args(argv)


def _run_from_snapshots(ctx: Context, out: Path, parameters: Mapping[str, Any], episodes: list[Episode],
                        states: Mapping[str, str], todo: list[Episode], rule_timeout: int) -> int:
    """--from-snapshots: every selected episode built from its post_repair reads and verified; no lab touched."""
    verifier = ctx.verifier
    for episode in episodes:
        if states[episode.key] == "graph":
            verifier.submit(episode.key, episode_dir(out, episode) / "kg" / "post_repair",
                            episode_dir(out, episode) / "kgfv")
    if ctx.baseline_built() and not verified(ctx.baseline_dir / "kgfv", rule_timeout):
        verifier.submit("healthy", ctx.baseline_dir / "kg" / "healthy", ctx.baseline_dir / "kgfv")
    print(f"{len(episodes)} episodes selected, {len(todo)} to build from their post_repair reads (no lab); "
          f"output {out}", flush=True)
    interrupted = False
    try:
        for number, episode in enumerate(todo, 1):
            row = run_snapshot_episode(ctx, episode)
            print(f"[{number}/{len(todo)}] {episode.key}: "
                  + (f"{row['graph']['triples']} triples ({row['seconds']:.0f} s)" if row["ok"]
                     else f"FAILED: {row['error']}"), flush=True)
    except KeyboardInterrupt:
        interrupted = True
        print("interrupted", flush=True)
    finally:
        verifier.shutdown(cancel=interrupted)
    rows = write_summary(out, parameters, episodes)
    checked = sum(1 for row in rows if row.get("kgfv") is not None)
    print(f"{checked}/{len(rows)} episodes verified"
          + ("" if ctx.baseline_built() else ", no healthy baseline yet (no rule compared)")
          + f"; summary: {out / 'summary.md'}", flush=True)
    return 0 if checked == len(rows) and not interrupted else 1


def main(argv: list[str] | None = None) -> int:
    args = parse_arguments(argv)
    # The testbed and topology paths of the configurations are relative to the repository.
    os.chdir(ROOT)
    testbeds = known_testbeds()
    if args.topology not in testbeds:
        raise SystemExit(f"unknown testbed {args.topology!r}; known: {', '.join(sorted(testbeds))}")
    try:
        cell, layout = find_cell(args.campaign, args.model, args.topology, args.sut)
    except LookupError as exc:
        raise SystemExit(str(exc)) from None
    episodes = select_episodes(cell, layout, args.topology, intents=args.intent, patterns=args.scenario,
                               successes_only=args.successes_only, testbeds=testbeds)
    out = (args.out or DEFAULT_OUT / args.campaign / args.model / args.topology / args.sut).resolve()
    rule_timeout = args.rule_timeout or DEFAULT_RULE_TIMEOUT
    if args.list:
        for episode in episodes:
            state = episode_state(out, episode, rule_timeout)
            print(f"{'/'.join(filter(None, (episode.intent, episode.repeat))):8} {episode.plate:52} "
                  f"{'success' if episode.success else 'failure':8} "
                  f"{len(episode.device_changes):3} writes  {state}")
        print(f"{len(episodes)} episodes in {_relative(cell)} ({layout}); output {out}")
        return 0
    if not episodes:
        print(f"no episode of {_relative(cell)} passes the filters", flush=True)
        return 1

    verifier = Verifier(args.kgfv_repo, workers=args.verify_workers, rule_timeout=rule_timeout,
                        explain=not args.no_explain)
    filters = " ".join(filter(None, [
        f"--intent {' '.join(args.intent)}" if args.intent else "",
        f"--scenario {' '.join(args.scenario)}" if args.scenario else "",
        "--successes-only" if args.successes_only else ""]))
    parameters = {"campaign": args.campaign, "model": args.model, "topology": args.topology, "sut": args.sut,
                  "cell": _relative(cell), "layout": layout, "filters": filters,
                  "pipeline": args.pipeline, "kgfv_repo": str(verifier.repository), "rule_timeout": rule_timeout,
                  "explain": not args.no_explain, "git_commit": _git_commit(ROOT), "kgfv_commit": verifier.commit(),
                  "source": "snapshots" if args.from_snapshots else "lab", "started_at": _now()}
    out.mkdir(parents=True, exist_ok=True)
    if args.summarize_only:
        write_summary(out, parameters, episodes)
        print(f"summary: {out / 'summary.md'}")
        return 0
    verifier.check()
    _write_json(out / "run.json", parameters)

    ctx = Context(out=out, topology=args.topology, pipeline=args.pipeline, verifier=verifier)
    states = {episode.key: "new" if args.no_resume else episode_state(out, episode, rule_timeout)
              for episode in episodes}
    todo = [episode for episode in episodes if states[episode.key] == "new"]
    if args.from_snapshots:
        return _run_from_snapshots(ctx, out, parameters, episodes, states, todo, rule_timeout)
    needs_lab = bool(todo) or not ctx.baseline_built()
    if needs_lab:
        # Before anything starts: a refusal here leaves nothing running.
        first = todo[0] if todo else episodes[0]
        lab, existing = lab_containers(suite_for(args.topology, first.domain))
        if existing and not args.replace_running_lab:
            raise SystemExit(f"the lab {lab} is deployed on this host ({len(existing)} containers, e.g. "
                             f"{existing[0]}): each episode destroys and redeploys it. Pass "
                             "--replace-running-lab if nothing uses it.")
    for episode in episodes:
        if states[episode.key] == "graph":
            verifier.submit(episode.key, episode_dir(out, episode) / "kg" / "post_repair",
                            episode_dir(out, episode) / "kgfv")
    if ctx.baseline_built() and not verified(ctx.baseline_dir / "kgfv", rule_timeout):
        verifier.submit("healthy", ctx.baseline_dir / "kg" / "healthy", ctx.baseline_dir / "kgfv")
    print(f"{len(episodes)} episodes selected in {_relative(cell)}, {len(todo)} to rebuild; output {out}",
          flush=True)

    interrupted = False
    try:
        if needs_lab:
            from benchmarks.platforms.containerlab import ContainerlabPlatform

            ctx.platform = ContainerlabPlatform()
            if not todo:
                _config, scenario, suite, _phases = prepare_lab(ctx, first)
                build_baseline(ctx, suite, scenario)
            failures_in_a_row = 0
            for number, episode in enumerate(todo, 1):
                print(f"[{number}/{len(todo)}] {episode.key} ({len(episode.device_changes)} writes)", flush=True)
                row = run_episode(ctx, episode)
                if row["ok"]:
                    failures_in_a_row = 0
                    replay, fidelity = row["replay"], row["fidelity"]
                    after = fidelity.get("after_sut") or {}
                    print(f"   writes replayed as recorded {replay['same_outcome']}/{replay['changes']}, "
                          + (f"after_sut devices as recorded {after.get('matching')}/{after.get('devices')}, "
                             if fidelity.get("available") else "no recorded snapshots, ")
                          + f"{row['graph']['triples']} triples ({row['seconds']:.0f} s)", flush=True)
                else:
                    failures_in_a_row += 1
                    print(f"   FAILED: {row['error']}", flush=True)
                    if failures_in_a_row >= MAX_CONSECUTIVE_LAB_FAILURES:
                        print(f"   {failures_in_a_row} episodes failed in a row: stopping", flush=True)
                        break
    except KeyboardInterrupt:
        interrupted = True
        print("interrupted", flush=True)
    finally:
        if ctx.platform is not None and not args.keep_lab:
            ctx.platform.restore_or_destroy("destroy")
        verifier.shutdown(cancel=interrupted)

    rows = write_summary(out, parameters, episodes)
    checked = sum(1 for row in rows if row.get("kgfv") is not None)
    print(f"{checked}/{len(rows)} episodes verified; summary: {out / 'summary.md'}", flush=True)
    return 0 if checked == len(rows) and not interrupted else 1


if __name__ == "__main__":
    raise SystemExit(main())
