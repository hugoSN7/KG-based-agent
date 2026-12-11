#!/usr/bin/env python
"""Build the knowledge graph of a network from the judge's device snapshots, after the run.

    build_graph_from_snapshots.py DEVICES [DEVICES ...] [--snapshot post_repair] [--out OUT]
                                  [--subject KG_full_context]

DEVICES is a judge snapshot directory: the `device_configurations.directory` of a record
(`reports/manual/results/devices/<run>/`) or a campaign cell's `logs/devices/<plate>/`. It
holds every device's `get_running_config(format=json)` record, `<device>/<moment>.json.gz`
(`DeviceSnapshots` in benchmarks/core/lifecycle.py): the read a graph subject builds its graph
from. From 2026-10-27 on, for a LangChain subject, at before_sut and after_sut. From 2026-11-10
on, for every subject, also at post_repair: after convergence, the oracles and priming, the
read to verify the network an episode ended with. An after_sut graph can miss the cables of
Linux nodes that had sent no recent traffic.

For each moment the script keeps the devices the subject's pipeline graphs (`is_graphable`:
the switches, the firewalls, and the Linux nodes whose roles put them in the network), lays
them out with that subject's own `write_evidence` and runs its `parse` and `kg` stages, which
write the layered Turtle to OUT/<moment>/ with a manifest.json. Same evidence, same pipeline
as an episode's build: the before_sut graph is the one a graph subject builds first. No
GraphDB is needed.

The pipeline runs in a temporary copy of the subject's `main.py` and `src/`: its staging
directories are fixed paths that a running episode of that subject writes and reads. All or
nothing, as an episode build is: a graphable device with no usable read fails the moment.
OUT defaults to DEVICES/graphs; given with several DEVICES, each gets OUT/<DEVICES name>/.
"""
from __future__ import annotations

import argparse
import gzip
import importlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

#: The subjects that carry the pipeline, and the record names the one that ran. Until
#: 2026-11-30 four graph subjects carried identical copies (tool_kg_based_agentic_ai first);
#: the one left is KG_full_context's, which KG_simple_context also builds with. KG_sparql_full's
#: baseV2 graph is not built here: it needs the lab's declared cables and endpoints beside the
#: evidence, which its own snapshot build takes (`python -m sut.KG_sparql_full.graph DEVICES OUT
#: --moment before_sut --topology <containerlab file>`).
SUBJECTS = ("KG_full_context",)
MOMENTS = ("before_sut", "after_sut", "post_repair")
#: The stages that write the graph. `populate` loads it into GraphDB and is left out.
STAGES = ("parse", "kg")
STAGE_TIMEOUT_SECONDS = 600


class SnapshotGraphError(RuntimeError):
    """A moment of a snapshot directory could not be turned into a graph."""


def read_moment(devices: Path, moment: str) -> dict[str, dict[str, Any]]:
    """Every device's structured record at `moment`, by device name."""
    return {path.parent.name: json.loads(gzip.decompress(path.read_bytes()))
            for path in sorted(Path(devices).glob(f"*/{moment}.json.gz"))}


def moments_of(devices: Path) -> list[str]:
    """The moments `devices` holds a structured read of."""
    return [moment for moment in MOMENTS if any(Path(devices).glob(f"*/{moment}.json.gz"))]


def evidence_from(records: Mapping[str, Mapping[str, Any]], build: Any) -> tuple[dict[str, dict[str, Any]], list[dict[str, str]]]:
    """The graphable devices as `write_evidence` takes them, and those whose read is
    unusable, with the acceptance test of an episode build (`collect_evidence`): a
    successful read with a `running` object; `state` and `documents` objects if any."""
    evidence: dict[str, dict[str, Any]] = {}
    failures: list[dict[str, str]] = []
    for name, record in sorted(records.items()):
        if not build.is_graphable(record.get("kind"), record.get("roles")):
            continue
        running, state, documents = record.get("running"), record.get("state"), record.get("documents")
        if (record.get("ok") is not True or not isinstance(running, Mapping)
                or not (state is None or isinstance(state, Mapping))
                or not (documents is None or isinstance(documents, Mapping))):
            failures.append({"node": name, "error": str(record.get("error") or "malformed structured read")})
            continue
        evidence[name] = {"kind": record["kind"], "host": record.get("host") or name,
                          "roles": list(record.get("roles") or []), "state": dict(state or {}),
                          "running": dict(running), "documents": dict(documents or {})}
    return evidence, failures


def _pipeline_copy(build: Any, workdir: Path) -> Path:
    """The subject's pipeline, runnable away from its own staging directories."""
    root = workdir / "generation"
    root.mkdir()
    shutil.copy2(build.KG_ROOT / "main.py", root / "main.py")
    shutil.copytree(build.KG_ROOT / "src", root / "src", ignore=shutil.ignore_patterns("__pycache__"))
    return root


def _write_evidence(build: Any, evidence: dict[str, dict[str, Any]], root: Path) -> tuple[list[str], Path]:
    """`write_evidence` stages into the pipeline's own `data/`, which the parsers read
    relative to their tree: pointed at the copy's for the call."""
    saved = build.CONFIG_DIR, build.INVENTORY
    build.CONFIG_DIR, build.INVENTORY = root / "data" / "network_configs", root / "data" / "machines.ani.json"
    try:
        build.INVENTORY.parent.mkdir(parents=True, exist_ok=True)
        return build.write_evidence(evidence), build.INVENTORY
    finally:
        build.CONFIG_DIR, build.INVENTORY = saved


def _count_triples(destination: Path) -> int | None:
    """Distinct triples over every layer, the basis of an episode build's `triples`."""
    try:
        import rdflib
    except ImportError:
        return None
    graph = rdflib.Graph()
    for turtle in sorted(destination.glob("*.ttl")):
        graph.parse(turtle, format="turtle")
    return len(graph)


def _git_commit() -> str | None:
    completed = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"],
                               capture_output=True, text=True, check=False)
    return completed.stdout.strip() or None


def build_moment(devices: Path, moment: str, out: Path, subject: str) -> dict[str, Any]:
    """Build the graph of `moment` into OUT/<moment>/ and return its manifest."""
    generation = f"sut.{subject}.graph_management.generation"
    build = importlib.import_module(f"{generation}.build")
    snapshot = importlib.import_module(f"{generation}.snapshot")
    records = read_moment(devices, moment)
    if not records:
        since = "2026-11-10" if moment == "post_repair" else "2026-10-27"
        raise SnapshotGraphError(f"no {moment}.json.gz under {devices}: a record from before {since}, "
                                 "or a platform without the structured read")
    evidence, failures = evidence_from(records, build)
    if failures:
        raise SnapshotGraphError("unusable read for " + "; ".join(f"{f['node']}: {f['error']}" for f in failures)
                                 + "; no graph was built")
    if not evidence:
        raise SnapshotGraphError(f"no device of {devices} is one the graph holds")

    destination = out / moment
    destination.mkdir(parents=True, exist_ok=True)
    # The manifest says the directory holds a finished graph; a build that dies below
    # leaves none. The `kg` stage clears the Turtle itself.
    (destination / snapshot.MANIFEST_NAME).unlink(missing_ok=True)
    started = time.monotonic()
    stages: dict[str, float] = {}
    with tempfile.TemporaryDirectory(prefix="kg-snapshot-") as temporary:
        root = _pipeline_copy(build, Path(temporary))
        written, inventory = _write_evidence(build, evidence, root)
        environment = {**os.environ, "KG_OUTPUT_DIR": str(destination.resolve()), "MACHINES_JSON": str(inventory)}
        for stage in STAGES:
            stage_started = time.monotonic()
            completed = subprocess.run(
                [sys.executable, "main.py", "--only", stage, "--config", str(inventory)],
                cwd=root, capture_output=True, text=True, timeout=STAGE_TIMEOUT_SECONDS, env=environment)
            stages[stage] = round(time.monotonic() - stage_started, 1)
            if completed.returncode != 0:
                tail = (completed.stdout + completed.stderr).strip()[-400:]
                raise SnapshotGraphError(f"stage {stage} failed: {tail}")
    recorded = snapshot.write_manifest(destination, {
        "role": moment,
        "built_after_the_run": True,
        "source": str(devices),
        "evidence": {name: f"{name}/{moment}.json.gz" for name in written},
        "nodes": written,
        "nodes_not_graphed": sorted(set(records) - set(written)),
        "subject_pipeline": f"sut/{subject}/graph_management/generation",
        "git_commit": _git_commit(),
        "triples": _count_triples(destination),
        "stages_seconds": stages,
        "elapsed_seconds": round(time.monotonic() - started, 1),
    })
    return recorded["manifest"]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("devices", type=Path, nargs="+", help="judge snapshot directories")
    parser.add_argument("--snapshot", action="append", choices=MOMENTS, help="default: every moment the directory holds")
    parser.add_argument("--out", type=Path, default=None, help="default: DEVICES/graphs")
    parser.add_argument("--subject", choices=SUBJECTS, default=SUBJECTS[0], help="whose pipeline builds it")
    args = parser.parse_args(argv)
    failed = 0
    for devices in args.devices:
        if args.out is None:
            out = devices / "graphs"
        else:
            out = args.out / devices.name if len(args.devices) > 1 else args.out
        for moment in args.snapshot or moments_of(devices) or MOMENTS:
            try:
                manifest = build_moment(devices, moment, out, args.subject)
            except (SnapshotGraphError, OSError, subprocess.TimeoutExpired) as exc:
                failed += 1
                print(f"FAILED {devices} {moment}: {exc}", flush=True)
                continue
            print(f"{devices} {moment}: {len(manifest['nodes'])} devices, {manifest['triples']} triples "
                  f"-> {out / moment} ({manifest['elapsed_seconds']:.0f}s)", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
