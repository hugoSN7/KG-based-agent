#!/usr/bin/env python3
"""
Knowledge-graph pipeline: parsing → Knowledge Graph (Turtle).

Stages (in order):
  1. parse     src/parser/parser_all.py                          → export_csv/*
  2. kg        src/knowledge_graph_generation/generate_kg_layers.py → $KG_OUTPUT_DIR/instances_L*.ttl (one per layer)

`KG_OUTPUT_DIR` names where the graph is written and read back from. `build.py` sets
it to the episode's snapshot directory; a hand-run without it falls back to
`current_graph/`. See `src/knowledge_graph_generation/kg_paths.py`.

Each stage runs in an isolated subprocess: a missing dependency (morph-kgc for the
KG…) only breaks its own stage, not the others.

Vendored from the `containerlab2kg` project, reduced to what this SUT runs and
maintained here. Three stages of the original are gone:

  - **collect** opened its own NETCONF/REST/JSON-RPC sessions to every device. This
    SUT must not have a second channel to the network: the benchmark counts what
    goes through the ANI, and a hidden collector would make that count a fiction.
    `build.py` writes `data/network_configs/` from what the agent read instead.
  - **Neo4j** and **GraphDB** loading: the subjects read the Turtle themselves. (The
    GraphDB `populate` stage served the graph subjects removed on 2026-11-30.)

Examples:
  python main.py                       # everything, end to end
  python main.py --only kg             # a single stage
  python main.py --config data/machines.ani.json   # alternative inventory
  python main.py --keep-going          # carry on even if a stage fails
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent

# The driver cleans this directory before the `kg` stage, so it has to be exactly
# the one the generation writes to — imported rather than recomputed, otherwise the
# two expressions drift and the clean-up empties the wrong place.
sys.path.insert(0, str(REPO_ROOT / "src" / "knowledge_graph_generation"))
from kg_paths import KG_DIR  # noqa: E402

# (key, label, script relative to the repo root)
STAGES = [
    ("parse",    "Parsing of the ANI evidence → export CSVs",               "src/parser/parser_all.py"),
    ("kg",       "Knowledge Graph generation (instances_L*.ttl per layer)", "src/knowledge_graph_generation/generate_kg_layers.py"),
]
STAGE_KEYS = [s[0] for s in STAGES]


def _stage_args(key: str, cli: argparse.Namespace) -> list[str]:
    """Stage-specific arguments passed to a stage script."""
    # `parse` reads the inventory for the `device_type` of each machine. An
    # alternative inventory has to reach it, or the parsing would dispatch on the
    # machines of the default one.
    if key == "parse" and cli.config:
        return [cli.config]
    return []


def clean_kg_dir() -> None:
    """Delete the existing TTL files before regenerating the KG, so that no stale
    instances_*.ttl is left beside the fresh ones."""
    if not KG_DIR.exists():
        return
    removed = [ttl for ttl in KG_DIR.glob("*.ttl")]
    for ttl in removed:
        ttl.unlink()
    if removed:
        # KG_DIR now points at a directory outside this one, so it cannot be shown
        # relative to it.
        print(f"🧹 Cleaning {KG_DIR}/: "
              f"{len(removed)} TTL file(s) removed before regeneration.")


def run_stage(script: str, extra: list[str]) -> bool:
    path = REPO_ROOT / script
    if not path.exists():
        print(f"❌ Script introuvable : {path}")
        return False
    result = subprocess.run([sys.executable, str(path), *extra], cwd=REPO_ROOT)
    return result.returncode == 0


def select_stages(cli: argparse.Namespace) -> list[tuple[str, str, str]]:
    """Apply --from / --only / --skip to work out which stages to run."""
    stages = STAGES
    if cli.from_stage:
        start = STAGE_KEYS.index(cli.from_stage)
        stages = [s for s in stages if STAGE_KEYS.index(s[0]) >= start]
    if cli.only:
        stages = [s for s in stages if s[0] in set(cli.only)]
    if cli.skip:
        stages = [s for s in stages if s[0] not in set(cli.skip)]
    return stages


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Knowledge-graph pipeline (parse → kg).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("--from", dest="from_stage", choices=STAGE_KEYS,
                   help="start from this stage (included).")
    p.add_argument("--only", nargs="+", choices=STAGE_KEYS,
                   help="run only these stages.")
    p.add_argument("--skip", nargs="+", choices=STAGE_KEYS,
                   help="skip these stages.")
    p.add_argument("--config", help="machine inventory (default: data/machines.ani.json).")
    p.add_argument("--keep-going", action="store_true", help="carry on with the pipeline even if a stage fails.")
    return p.parse_args()


def main() -> int:
    cli = parse_args()
    stages = select_stages(cli)
    # The `kg` stage reads the inventory too (which nodes are Linux servers whose
    # cable is derived rather than announced by LLDP). The variable reaches every
    # stage subprocess, so that none of them falls back to the default one.
    if cli.config:
        os.environ["MACHINES_JSON"] = str(Path(cli.config).resolve())

    print("=" * 70)
    print("  Knowledge-graph pipeline")
    print(f"  Stages: {', '.join(s[0] for s in stages) or '(none)'}")
    print("=" * 70)

    results: dict[str, str] = {}
    aborted = False

    for key, label, script in stages:
        print(f"\n{'─' * 70}\n▶  {key.upper()} — {label}\n{'─' * 70}")
        if key == "kg":
            clean_kg_dir()
        ok = run_stage(script, _stage_args(key, cli))
        results[key] = "✅ OK" if ok else "❌ FAILED"
        if not ok and not cli.keep_going:
            aborted = True
            break

    print(f"\n{'=' * 70}\n  Summary")
    for key, _, _ in stages:
        print(f"    {key:<10} {results.get(key, '⏭️  not run')}")
    if aborted:
        print("\n  ⛔ Stopped (a stage failed). Use --keep-going to attempt everything.")
    print("=" * 70)

    return 0 if all(v == "✅ OK" for v in results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
