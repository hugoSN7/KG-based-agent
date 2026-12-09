"""KG_sparql_full's graph: KG_full_context's build, through this subject's own pipeline, written in baseV2.

The evidence is KG_full_context's (`collect.collect_evidence`: one `get_running_config` in JSON for every node the
graph describes, after the priming of the learned tables, each call filed as the subject's own read). The pipeline is
this subject's copy (`graph_management/generation`), whose parsers and RML mappings write the graph in the terms of
the baseV2 ontology (`ontology/ontologyMultiLayers.ttl`, 2.0.0).

baseV2 asks the graph for three facts no device states, which the build hands the pipeline beside the evidence
(`build.write_evidence`):

- the lab's cables (`:isWiredTo`), from the links of its declared topology, the containerlab file the lab is
  deployed from (`declared_topology`): the inventory states them, and LLDP or a neighbour's MAC table only observes
  some of them;
- the lab's nodes the graph does not otherwise describe (the user endpoints), each a `:Device` with its
  `:PhysicalChassis` and the ports its cables plug into, marked `:factKind "inventory"`;
- the instant the devices were read, the `:observedAt` of each ARP and MAC table.

`build_snapshot` builds the same graph from a recorded read of the devices (`devices/<node>/<moment>.json.gz`, as
an episode's report keeps them): it is how `examples/campus_small_healthy` is written.
"""
from __future__ import annotations

import argparse
import datetime
import gzip
import json
import re
import shutil
import tempfile
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import yaml

from sut.KG_full_context import graph as _full_graph
from sut.KG_sparql_full.graph_management.generation import build, collect

#: The pipeline's stages this subject runs: up to the Turtle, which `load_graph` sends to GraphDB.
GRAPH_STAGES = ("parse", "kg")
#: The repository's root, against which a relative topology path is read.
REPOSITORY = Path(__file__).resolve().parents[2]

graph_nodes = _full_graph.graph_nodes
cable_count = _full_graph.cable_count
nodes_outside_graph = _full_graph.nodes_outside_graph

#: How containerlab names a port of each kind (`eth3`), and how the device names it (`Ethernet3`): the graph keeps
#: the device's spelling, the one its interface nodes carry.
_INTERFACE_SPELLING = {
    "arista_ceos": ((r"^eth(\d+)$", r"Ethernet\1"), (r"^eth(\d+)_(\d+)$", r"Ethernet\1/\2")),
    "ceos": ((r"^eth(\d+)$", r"Ethernet\1"), (r"^eth(\d+)_(\d+)$", r"Ethernet\1/\2")),
    "nokia_srlinux": ((r"^e(\d+)-(\d+)$", r"ethernet-\1/\2"),),
    "srl": ((r"^e(\d+)-(\d+)$", r"ethernet-\1/\2"),),
}


def device_interface(kind: str | None, name: str) -> str:
    """The name the device gives the port containerlab calls `name` (`arista_ceos`, `eth3` -> `Ethernet3`)."""
    for pattern, spelling in _INTERFACE_SPELLING.get(str(kind or ""), ()):
        if re.match(pattern, name):
            return re.sub(pattern, spelling, name)
    return name


def _endpoint(end: Any) -> tuple[str, str] | None:
    if isinstance(end, str) and ":" in end:
        node, interface = end.split(":", 1)
        return node.strip(), interface.strip()
    if isinstance(end, Mapping) and end.get("node") and end.get("interface"):
        return str(end["node"]), str(end["interface"])
    return None


def declared_topology(topology_path: str | Path) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """The cables of a containerlab topology, each end spelled as its device spells the port, and the kind of each
    of its nodes. A link that is not a cable between two ports (one end, or a bridge) is left out."""
    path = Path(topology_path)
    if not path.is_absolute() and not path.exists():
        path = REPOSITORY / path
    document = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    topology = document.get("topology") or {}
    default_kind = (topology.get("defaults") or {}).get("kind")
    kinds = {str(name): str((node or {}).get("kind") or default_kind or "")
             for name, node in (topology.get("nodes") or {}).items()}
    links: list[dict[str, Any]] = []
    for link in topology.get("links") or []:
        ends = [_endpoint(end) for end in (link or {}).get("endpoints") or []]
        if len(ends) != 2 or None in ends or any(node not in kinds for node, _ in ends):
            continue
        (node_a, port_a), (node_b, port_b) = ends
        links.append({"a": {"node": node_a, "interface": device_interface(kinds[node_a], port_a)},
                      "b": {"node": node_b, "interface": device_interface(kinds[node_b], port_b)}})
    return links, kinds


def inventory_facts(topology_path: str | Path | None, graphed: list[str]) -> tuple[list[dict[str, Any]],
                                                                                   list[dict[str, Any]]]:
    """The declared cables and the nodes only the inventory knows (every node of the topology the evidence does not
    cover), or none when the lab has no topology file."""
    if not topology_path:
        return [], []
    links, kinds = declared_topology(topology_path)
    endpoints = [{"name": name, "kind": kind} for name, kind in sorted(kinds.items()) if name not in set(graphed)]
    return links, endpoints


def read_instant() -> str:
    """Now, as the `:observedAt` of the tables read now: UTC, to the second."""
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_from_evidence(evidence: dict[str, dict[str, Any]], destination: Path, *, topology_path: Any = None,
                        observed_at: str | None = None) -> tuple[list[str], dict[str, float]]:
    """Write the evidence and the inventory's facts, run the pipeline into `destination`, under the staging lock."""
    links, endpoints = inventory_facts(topology_path, sorted(evidence))
    with build.staging_lock():
        written = build.write_evidence(evidence, links=links, endpoints=endpoints,
                                       observed_at=observed_at or read_instant())
        build.snapshot_evidence(destination, written)
        stages = build.run_pipeline(destination, stages_to_run=GRAPH_STAGES)
    return written, stages


def _topology_path(ani: Any) -> Any:
    return getattr(getattr(getattr(ani, "env", None), "config", None), "topology_path", None)


def build_graph(adapter: Any, destination: Path, source: str) -> tuple[list[dict[str, Any]] | None, dict[str, Any]]:
    """KG_full_context's `build_graph` through this subject's pipeline: prime the learned tables, read every
    graphable node through the ANI, build the baseV2 Turtle into `destination` and return the graph's nodes, or
    None, with what happened."""
    started = time.monotonic()
    destination = Path(destination).resolve()
    recorded = _full_graph._RecordedANI(adapter, source)
    priming = collect.prime_learned_tables(recorded)
    expected = collect.graphable_nodes(adapter.ani)
    observed_at = read_instant()
    evidence, failures = collect.collect_evidence(recorded, expected)
    report: dict[str, Any] = {"priming": priming, "nodes_expected": expected, "observed_at": observed_at,
                              "nodes_collected": sorted(evidence), "directory": str(destination)}
    if not expected or failures or sorted(evidence) != sorted(expected):
        reason = failures[0].get("error") if failures else "no node the pipeline can parse answered"
        return None, {**report, "ok": False, "error": f"the device collection failed: {reason}",
                      "seconds": round(time.monotonic() - started, 3)}
    try:
        _, stages = build_from_evidence(evidence, destination, topology_path=_topology_path(adapter.ani),
                                        observed_at=observed_at)
        nodes, triples = graph_nodes(destination)
    except Exception as exc:  # noqa: BLE001 - the episode goes on, and the message says why
        return None, {**report, "ok": False, "error": f"{type(exc).__name__}: {exc}"[:400],
                      "seconds": round(time.monotonic() - started, 3)}
    if not nodes:
        return None, {**report, "ok": False, "stages_seconds": stages, "triples": triples,
                      "error": f"the pipeline wrote no Turtle node in {destination}",
                      "seconds": round(time.monotonic() - started, 3)}
    return nodes, {**report, "ok": True, "graph_nodes": len(nodes), "triples": triples,
                   "cables": cable_count(nodes), "stages_seconds": stages,
                   "seconds": round(time.monotonic() - started, 3)}


# --- a graph from a recorded read ------------------------------------------------------------------------------

def snapshot_evidence(devices: Path, moment: str) -> dict[str, dict[str, Any]]:
    """The graphable devices' records of `moment` under `devices` (`<node>/<moment>.json.gz`), as
    `write_evidence` takes them."""
    evidence: dict[str, dict[str, Any]] = {}
    for path in sorted(Path(devices).glob(f"*/{moment}.json.gz")):
        record = json.loads(gzip.decompress(path.read_bytes()))
        if not build.is_graphable(record.get("kind"), record.get("roles")):
            continue
        if record.get("ok") is not True or not isinstance(record.get("running"), Mapping):
            raise ValueError(f"{path}: no usable structured read ({record.get('error')})")
        evidence[path.parent.name] = {
            "kind": record["kind"], "host": record.get("host") or path.parent.name,
            "roles": list(record.get("roles") or []), "state": dict(record.get("state") or {}),
            "running": dict(record["running"]), "documents": dict(record.get("documents") or {})}
    if not evidence:
        raise ValueError(f"no graphable device read at {moment} under {devices}")
    return evidence


def build_snapshot(devices: Path, moment: str, destination: Path, topology_path: Any,
                   observed_at: str) -> list[Path]:
    """Build the graph of a recorded read into `destination` (its Turtle files only) and return them."""
    evidence = snapshot_evidence(devices, moment)
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="kg-sparql-full-") as temporary:
        build_from_evidence(evidence, Path(temporary), topology_path=topology_path, observed_at=observed_at)
        for stale in destination.glob("instances_*.ttl"):
            stale.unlink()
        written = []
        for turtle in sorted(Path(temporary).glob("*.ttl")):
            shutil.copy2(turtle, destination / turtle.name)
            written.append(destination / turtle.name)
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=build_snapshot.__doc__)
    parser.add_argument("devices", type=Path, help="the directory of the recorded reads, one folder per node")
    parser.add_argument("destination", type=Path, help="where the Turtle files are written")
    parser.add_argument("--moment", default="healthy", help="which read of each node (default: healthy)")
    parser.add_argument("--topology", required=True, help="the lab's containerlab topology file")
    parser.add_argument("--observed-at", default=None, help="the read's instant (default: now)")
    arguments = parser.parse_args(argv)
    written = build_snapshot(arguments.devices, arguments.moment, arguments.destination, arguments.topology,
                             arguments.observed_at or read_instant())
    print("\n".join(str(path) for path in written))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
