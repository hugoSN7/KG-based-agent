#!/usr/bin/env python
"""Replay offline the repair KG_sparql_full would make of each recorded fault, and compare it with the fault's restore.

    check_graph_repairs_offline.py RESULT [RESULT ...] [--healthy-graph DIR] [--no-shacl] [--json OUT]

RESULT is a judge result (`reports/.../<experiment>-<hash>.json`), or a directory searched for them. No lab, model or
GraphDB is needed. For each episode the script does the following:

1. It replays the fault the judge injected from the record (scenario, seed, topology digest), as
   `evaluation_parameters.compiled_instance` does, and materialises it as the judge did
   (`CompiledContainerLabTopology.materialize`). Its restore commands are the reference repair.
2. It builds the graph the subject builds before its first turn from the judge's `before_sut` read of the devices
   (`sut.KG_sparql_full.graph.build_snapshot`, with the lab's declared topology).
3. It writes the perfect edit, as one `DELETE DATA` / `INSERT DATA` update: the difference, in configuration
   facts, between that graph and the healthy graph. The healthy graph is built from the directory's own `healthy`
   read when it has one. Otherwise it is the healthy graph of the topology (`HEALTHY_GRAPHS`, or
   `--healthy-graph`). That graph comes from another deployment of the lab, so the identity of each interface's
   MAC address differs (`DEPLOYMENT_IDENTITY`). No fault changes it, so those nodes are set aside and counted
   (`identity_triples_set_aside`).
4. It runs the update through the checks of `execute_sparql_update`, in their order: syntax
   (`sparql.check_update`), trial on a copy of the graph, write policy, then the structural gate (SHACL and the
   axioms; `--no-shacl` skips it).
5. It compiles the edited graph against the `before_sut` records, as `apply_graph_to_network` does
   (`apply_graph.prepare`).
6. It compares the plan with the restore, device by device.

Each episode gets an outcome:
- `unreplayable`: the fault binding cannot be replayed on this checkout;
- `no_snapshot`: no `before_sut` read;
- `invisible`: the graph does not show the fault, so the perfect edit is empty;
- `write_refused`: a check of the write refused the edit;
- `compiler_refused`: the compiler refused it, or another outcome of `apply_feedback.APPLY_OUTCOMES`;
- `compiled`.

A compiled plan also gets a match:
- `exact`: the same commands on the same devices;
- `equivalent`: the same once the forms in `EQUIVALENT_FORMS` are read as one;
- `same_devices`: other commands on the same devices;
- `different`.

The table groups the episodes by fault family (the scenario id without its method), and `--json` writes every
episode in full.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import tempfile
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
for _path in (str(ROOT), str(ROOT / "scripts")):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import rdflib  # noqa: E402

from benchmarks.platforms.containerlab.compiled_topology import CompiledContainerLabTopology  # noqa: E402
from scenarios.access import CompiledScenarioSuite  # noqa: E402
from scenarios.compiler.compiler import ScenarioCompiler  # noqa: E402
from sut.KG_sparql_full import graph as kg_graph  # noqa: E402
from sut.KG_sparql_full import sparql  # noqa: E402
from sut.KG_sparql_full.graph_management import apply_feedback, apply_graph  # noqa: E402
from sut.KG_sparql_full.graph_management import working_graph as wg  # noqa: E402
from sut.KG_sparql_full.graph_management import write_policy  # noqa: E402
from sut.KG_sparql_full.verifications.structural.gate import StructuralGate  # noqa: E402

import evaluation_parameters  # noqa: E402

#: The healthy graph of each topology (descriptor stem), built from a read of the healthy lab.
HEALTHY_GRAPHS = {"campus_small": ROOT / "sut" / "KG_sparql_full" / "examples" / "campus_small_healthy"}
#: The classes whose nodes name what a deployment draws anew. containerlab gives every interface a MAC address of
#: its own at each deployment, and the graph keeps it as a configuration fact. A healthy graph from another
#: deployment differs there, and no fault touches it.
DEPLOYMENT_IDENTITY = ("MACAddress",)
#: The instant stamped on the observed tables of the graphs built here. Observed facts are never edited.
OBSERVED_AT = "2026-01-01T00:00:00Z"
#: Native forms that do the same thing on a device that lacks what they set: `replace` adds what is absent.
EQUIVALENT_FORMS = ((re.compile(r"^ip (address|addr|route) add "), r"ip \1 replace "),)


# --- the fault -----------------------------------------------------------------------------------------------------

def replay_fault(document: Mapping[str, Any]) -> tuple[Any, Path] | None:
    """The fault the judge injected (`LabFault`) and the topology descriptor, replayed from the record; None when
    this checkout cannot replay it."""
    scenario = document.get("scenario") or {}
    provenance = document.get("provenance") or {}
    scenario_id, seed = str(scenario.get("id") or ""), provenance.get("scenario_seed")
    descriptor = evaluation_parameters.topology_by_digest(ROOT).get(str(provenance.get("topology_sha256") or ""))
    if not scenario_id or not isinstance(seed, int) or descriptor is None:
        return None
    # As the judge's loader compiles it (benchmarks/configs/loader.py): its methods expanded, one sample each.
    compiler = ScenarioCompiler.from_topology_file(descriptor, seed=seed)
    compiled = CompiledScenarioSuite(compiler.compile_scenarios(
        ROOT / "scenarios", domains={scenario_id.split(".", 1)[0]}, expand_methods=True, samples_per_scenario=1))
    try:
        selected = compiled.select([scenario_id])[0]
    except (KeyError, IndexError, ValueError):
        return None
    return CompiledContainerLabTopology.from_file(descriptor).materialize(selected), descriptor


def declared_topology(descriptor: Path) -> Path:
    """The containerlab file the lab of `descriptor` is deployed from."""
    document = CompiledContainerLabTopology.from_file(descriptor).document
    path = Path(document["topology"]["environment"]["topology_path"])
    return path if path.is_absolute() else ROOT / path


def restore_by_device(fault: Any) -> dict[str, list[str]]:
    restore: dict[str, list[str]] = defaultdict(list)
    for command in fault.restore_commands:
        restore[str(command.target)].append(str(command.command))
    return dict(restore)


# --- the graphs ----------------------------------------------------------------------------------------------------

def load_graph(directory: Path) -> rdflib.Graph:
    graph = rdflib.Graph()
    for path in sorted(Path(directory).glob("*.ttl")):
        graph.parse(path, format="turtle")
    return graph


def perfect_edit(faulty: rdflib.Graph, healthy: rdflib.Graph) -> tuple[set[tuple], set[tuple], int]:
    """The configuration facts the faulty graph holds and the healthy one does not (removed), and the reverse
    (added), the deployment's identity set aside; and how many triples were set aside."""
    ns = rdflib.Namespace(sparql.FULL.namespace)
    configuration = rdflib.Literal("configuration")
    subjects = {s for graph in (faulty, healthy) for s in graph.subjects(ns.factKind, configuration)}
    identity = {s for graph in (faulty, healthy) for name in DEPLOYMENT_IDENTITY
                for s in graph.subjects(rdflib.RDF.type, ns[name])}
    removed = {t for t in faulty if t[0] in subjects and t not in healthy}
    added = {t for t in healthy if t[0] in subjects and t not in faulty}
    aside = {t for t in removed | added if t[0] in identity}
    return removed - aside, added - aside, len(aside)


def update_text(removed: set[tuple], added: set[tuple]) -> str:
    namespace = sparql.FULL.namespace
    parts = []
    if removed:
        parts.append(f"DELETE DATA {{ {wg.triples_text(removed, namespace)} }}")
    if added:
        parts.append(f"INSERT DATA {{ {wg.triples_text(added, namespace)} }}")
    return " ;\n".join(parts)


# --- the subject's checks and compiler -----------------------------------------------------------------------------

def checked_write(faulty: rdflib.Graph, update: str, *, shacl: bool) -> tuple[rdflib.Graph | None, dict[str, Any]]:
    """The graph the update leaves, as `execute_sparql_update` would keep it, or None and why it refused it."""
    vocabulary = sparql.FULL
    checked = sparql.check_update(update, sparql.schema_for_validation(faulty, vocabulary), vocabulary)
    if checked.refusal is not None:
        return None, {"kind": checked.kind or "syntax", "refusal": checked.refusal}
    after = wg.copy_graph(faulty)
    after.update(checked.prepared)
    delta = wg.delta_between(faulty, after)
    if delta.empty:
        return None, {"kind": "no_change", "refusal": "the update changes nothing"}
    problems = write_policy.check_delta(
        faulty, after, set(delta.added), set(delta.removed),
        write_policy.policy_terms(vocabulary.ontology, sparql.ontology_terms(vocabulary)))
    if problems:
        return None, {"kind": problems[0].kind, "refusal": " ".join(problem.message for problem in problems)}
    record: dict[str, Any] = {"added": len(delta.added), "removed": len(delta.removed), "shacl": None}
    if shacl:
        gate = StructuralGate(True)
        gate.prime(faulty, background=False)
        verdict = gate.judge(after)
        record["shacl"] = {"new": len(verdict.new), "fixed": len(verdict.fixed), "remaining": verdict.remaining}
        if verdict.blocked:
            return None, {"kind": "shacl", "refusal": "; ".join(f"{item.focus} {item.message}"
                                                                for item in verdict.new[:5])}
    return after, record


def compile_edit(faulty_directory: Path, after: rdflib.Graph, work: Path,
                 evidence: Mapping[str, Any]) -> tuple[str, dict[str, Any]]:
    """The apply's outcome and its answer, from the sealed graphs, as `apply_graph_to_network` compiles them."""
    edited_directory = work / "edited"
    edited_directory.mkdir()
    (edited_directory / "graph.ttl").write_text(after.serialize(format="turtle"), encoding="utf-8")
    initial = apply_graph.sealed_graph(faulty_directory, wg.seal(faulty_directory))
    edited = apply_graph.sealed_graph(edited_directory, wg.seal(edited_directory))
    kinds = {name: record["kind"] for name, record in evidence.items()}
    prepared = apply_graph.prepare(initial, edited, lambda: (kinds, dict(evidence)))
    if isinstance(prepared, apply_graph.Refusal):
        return prepared.outcome, prepared.result
    return "compiled", prepared.preview()


def normalised(command: str) -> str:
    for pattern, form in EQUIVALENT_FORMS:
        command = pattern.sub(form, command)
    return command


def match(plan: Mapping[str, list[str]], restore: Mapping[str, list[str]]) -> str:
    def by_device(commands: Mapping[str, list[str]], read=lambda line: line) -> dict[str, Counter]:
        return {device: Counter(read(line) for line in lines) for device, lines in commands.items() if lines}
    if by_device(plan) == by_device(restore):
        return "exact"
    if by_device(plan, normalised) == by_device(restore, normalised):
        return "equivalent"
    if set(by_device(plan)) == set(by_device(restore)):
        return "same_devices"
    return "different"


# --- one episode ---------------------------------------------------------------------------------------------------

def check_episode(result: Path, *, healthy_graph: Path | None, shacl: bool) -> dict[str, Any]:
    document = json.loads(result.read_text(encoding="utf-8"))
    scenario_id = str((document.get("scenario") or {}).get("id") or "")
    entry: dict[str, Any] = {"result": str(result), "scenario": scenario_id,
                             "family": scenario_id.rsplit(".", 1)[0] if scenario_id.count(".") >= 2 else scenario_id,
                             "seed": (document.get("provenance") or {}).get("scenario_seed")}
    replayed = replay_fault(document)
    if replayed is None:
        return {**entry, "outcome": "unreplayable"}
    fault, descriptor = replayed
    entry["restore"] = restore_by_device(fault)
    directory = (document.get("device_configurations") or {}).get("directory")
    devices = (ROOT / directory) if directory else None
    if devices is None or not any(devices.glob("*/before_sut.json.gz")):
        return {**entry, "outcome": "no_snapshot"}
    topology = declared_topology(descriptor)
    with tempfile.TemporaryDirectory(prefix="graph-repair-") as temporary:
        work = Path(temporary)
        faulty_directory = work / "faulty"
        kg_graph.build_snapshot(devices, "before_sut", faulty_directory, topology, OBSERVED_AT)
        if any(devices.glob("*/healthy.json.gz")):
            healthy_directory = work / "healthy"
            kg_graph.build_snapshot(devices, "healthy", healthy_directory, topology, OBSERVED_AT)
            entry["healthy_graph"] = "healthy read of the same deployment"
        else:
            healthy_directory = healthy_graph or HEALTHY_GRAPHS.get(descriptor.stem)
            if healthy_directory is None:
                return {**entry, "outcome": "no_snapshot", "detail": f"no healthy graph for {descriptor.stem}"}
            entry["healthy_graph"] = str(Path(healthy_directory).resolve().relative_to(ROOT)) \
                if Path(healthy_directory).resolve().is_relative_to(ROOT) else str(healthy_directory)
        faulty = load_graph(faulty_directory)
        removed, added, aside = perfect_edit(faulty, load_graph(healthy_directory))
        entry.update(identity_triples_set_aside=aside, edit_removed=len(removed), edit_added=len(added))
        if not removed and not added:
            return {**entry, "outcome": "invisible"}
        update = update_text(removed, added)
        entry["update"] = update
        after, write = checked_write(faulty, update, shacl=shacl)
        entry["write"] = write
        if after is None:
            return {**entry, "outcome": "write_refused"}
        outcome, answer = compile_edit(faulty_directory, after, work, kg_graph.snapshot_evidence(devices, "before_sut"))
    if outcome != "compiled":
        record = apply_feedback.apply_call_record(outcome, True, answer)
        return {**entry, "outcome": "compiler_refused" if outcome == "compiler_refused" else outcome,
                "kinds": record["kinds"], "error": answer.get("error"),
                "problems": [problem.get("problem") for problem in answer.get("problems") or []]}
    plan: dict[str, list[str]] = defaultdict(list)
    rollback: dict[str, list[str]] = defaultdict(list)
    for change in answer["payload"]["changes"]:
        plan[change["target"]].extend(change["commands"])
        rollback[change["target"]].extend(change.get("rollback_commands") or [])
    return {**entry, "outcome": "compiled", "plan": dict(plan), "plan_rollback": dict(rollback),
            "match": match(plan, entry["restore"])}


# --- the table -----------------------------------------------------------------------------------------------------

COLUMNS = ("episodes", "invisible", "write_refused", "compiler_refused", "compiled", "exact", "equivalent",
           "same_devices", "different", "unreplayable", "no_snapshot")


def family_table(episodes: Iterable[Mapping[str, Any]]) -> dict[str, Counter]:
    table: dict[str, Counter] = defaultdict(Counter)
    for episode in episodes:
        row = table[episode["family"] or "?"]
        row["episodes"] += 1
        row[episode["outcome"]] += 1
        if episode.get("match"):
            row[episode["match"]] += 1
    return dict(sorted(table.items()))


def markdown(table: Mapping[str, Counter]) -> str:
    lines = ["| family | " + " | ".join(COLUMNS) + " |", "|---|" + "---|" * len(COLUMNS)]
    lines += [f"| {family} | " + " | ".join(str(row.get(column, 0)) for column in COLUMNS) + " |"
              for family, row in table.items()]
    return "\n".join(lines)


#: A judge result's name: its experiment, then the first 12 hex digits of the run's digest.
RESULT_NAME = re.compile(r"-[0-9a-f]{12}\.json$")


def results_in(paths: Iterable[Path]) -> list[Path]:
    """The judge results named, and those found under the directories named (by their name, `RESULT_NAME`)."""
    found: list[Path] = []
    for path in paths:
        if path.is_dir():
            found.extend(candidate for candidate in sorted(path.rglob("*.json")) if RESULT_NAME.search(candidate.name))
        else:
            found.append(path)
    return found


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("results", type=Path, nargs="+", help="judge results, or directories holding them")
    parser.add_argument("--healthy-graph", type=Path, default=None,
                        help="the healthy graph's directory, for a topology HEALTHY_GRAPHS does not name")
    parser.add_argument("--no-shacl", action="store_true", help="skip the structural gate (about 4 s an episode)")
    parser.add_argument("--json", type=Path, default=None, help="write every episode in full")
    args = parser.parse_args(argv)
    results = results_in(args.results)
    if not results:
        parser.error("no judge result found")
    episodes = []
    for result in results:
        try:
            episode = check_episode(result, healthy_graph=args.healthy_graph, shacl=not args.no_shacl)
        except Exception as exc:  # noqa: BLE001 - one record that cannot be read stops no other
            episode = {"result": str(result), "scenario": "?", "family": "?", "outcome": "error",
                       "error": f"{type(exc).__name__}: {exc}"[:400]}
        episodes.append(episode)
        detail = episode.get("match") or episode.get("kinds") or (episode.get("write") or {}).get("kind") \
            or episode.get("error") or ""
        print(f"{episode['scenario']} seed {episode.get('seed')}: {episode['outcome']} {detail}", flush=True)
    table = family_table(episodes)
    print()
    print(markdown(table))
    if args.json is not None:
        args.json.write_text(json.dumps({"episodes": episodes, "families": table}, indent=2, default=str),
                             encoding="utf-8")
    return 1 if any(episode["outcome"] == "error" for episode in episodes) else 0


if __name__ == "__main__":
    raise SystemExit(main())
