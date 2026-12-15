#!/usr/bin/env python
"""The evaluation parameters a campaign reports, as rates over its episodes.

`summarize_campaign.py` answers "how did this subject do on this scenario under this
condition" and deliberately does the grouping and nothing else clever. This answers a
different question -- of the episodes that failed, what failed about them -- and every
one of its thirteen numbers needs something clever: a bucketing over the subject's own
tool surface, a filter for the reads the SUT issues to itself, an error-versus-verdict
distinction, and denominators that are sometimes genuinely zero.

Everything is derived from the recorded episode. Nothing is added to the per-episode
contract, so every campaign already on disk becomes measurable the moment this lands,
and a definition that turns out to be wrong is fixed by re-running rather than by
another field frozen into two hundred result files.

The four statuses matter more than the numbers. A rate whose denominator does not
exist is not zero, and a benchmark that reports it as zero is worse than one that
reports nothing: `interaction_limit_rate` over a campaign that set no limit, or
`error_submission_rate` over one where the subject never claimed completion, would
both read as "the agent never hit this" when the truth is "we never asked".
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys
import tempfile
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = Path(__file__).resolve().parent
for _path in (str(REPO_ROOT), str(SCRIPTS_DIR)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import summarize_campaign  # noqa: E402

from benchmarks.core.reporting import device_changes_of, repair_without_change_of  # noqa: E402

#: Bumped when a consumer would have to change to keep reading these reports.
PARAMETERS_VERSION = "1.0"
REPORT_KIND = "evaluation_parameters"

# The graph subjects' tool surfaces decide the action buckets of their records. Those
# subjects (tool_kg_based_agentic_ai and its siblings, kg_layer_agentic_ai) were removed on
# 2026-11-30; their records stay in reports/, so their tools are kept here as they were in
# their routers. The graph writes include the two the surface retired on 2026-10-20
# (`merge_node`, `set_node_property`): the records of every campaign up to E16 call them,
# and they are graph writes there.
GRAPH_TIER1_TOOLS = (
    "lookup_ontology", "list_nodes", "get_node", "search_nodes", "count_nodes",
    "count_by", "get_neighbors", "find_path", "are_connected", "traverse")
GRAPH_TIER2_TOOLS = (
    "get_interfaces", "find_device_by_ip", "get_routes", "get_routing_instances",
    "get_arp_table", "get_subnet_members", "get_vlans", "find_interfaces_in_vlan", "get_mac_table",
    "find_mac", "get_mlag", "get_firewall_rules", "get_nat_rules",
    "list_security_zones", "get_zone_interfaces", "check_traffic_allowed",
    "get_qos_rules")
GRAPH_WRITE_TOOLS = (
    "create_node", "update_node", "create_relationship", "delete_node",
    "edit_predicate", "merge_node", "set_node_property",
    # KG_sparql_full from 3.0.0 (2026-12-10): one SPARQL update on the graph, whose
    # edit travels whole in `arguments.sparql_update` (see graph_edit_segments).
    "execute_sparql_update")
#: KG_sparql_full's and KG_sparql_simple's reads (sparql-llm's tools). Searching the
#: example queries and updates, or the classes, looks the graph's vocabulary up as
#: `lookup_ontology` does: `search`. A query reads what the devices hold, as the tier-2
#: tools do: `check_config`.
SPARQL_SEARCH_TOOLS = ("search_sparql_examples", "search_sparql_classes",
                       "search_sparql_update_examples")
SPARQL_QUERY_TOOLS = ("execute_sparql_query",)
#: The argument a SPARQL update travels in.
SPARQL_UPDATE_ARGUMENT = "sparql_update"
BUILD_TOOL = "build_knowledge_graph"
APPLY_TOOL = "apply_graph_to_network"
#: Whether the buckets were read from a subject's router: no longer, since its removal. Kept
#: in the report (`tools_imported`) so its consumers read the same keys.
TOOLS_IMPORTED = False

#: kg_layer_agentic_ai's tools, one read and one write per layer of the graph. A layer
#: read answers what one device holds in one layer, the question the domain reads ask,
#: so it is `check_config`; a layer write is a graph write whose edit travels in its
#: `arguments` (see graph_edit_segments).
LAYER_READ_TOOLS = ("read_l1", "read_l2", "read_l3", "read_l4", "read_qos", "read_services")
LAYER_WRITE_TOOLS = ("write_l1", "write_l2", "write_l3", "write_l4", "write_qos",
                     "write_services")

#: Device state, whichever surface asked for it. The tier-2 graph tools ask the same
#: questions of the graph that the blocked ANI reads ask of the device.
DEVICE_READS = ("get_topology", "get_state", "get_running_config", "get_object")
#: A device changes only through these four. `apply_graph_to_network` belongs here
#: even in the rows where its category reads `tool`: it is an attempt to configure.
CONFIG_WRITES = ("update_config", "update_object", "rollback_config", APPLY_TOOL)
VALIDATE_OPERATIONS = ("execute_validation",)
#: No wait, sleep or pause exists on the ANI or the graph surface. The bucket is kept
#: because the parameter list names it, and reported as structurally zero so a reader
#: sees the absence of the capability rather than an agent that never waited.
WAIT_OPERATIONS: tuple[str, ...] = ()
#: The agent's own end of the episode (ANI v0.4). Not an action on the network or the
#: graph: it is left out of the action counts and the histogram, and the end itself is
#: read from the report (`submitted`, `early_submission`).
SUBMIT_OPERATIONS = ("submit_result",)

BUCKET_ORDER = ("search", "check_config", "apply_config", "wait",
                "model_graph", "build_graph", "validate", "unknown")

#: The clock ran out. `completion_rejected_until_budget` is the same wall clock
#: reached by a model that spent its last turns claiming a completion the gate kept
#: refusing (sut/common/self_execute.py).
BUDGET_CAUSES = frozenset({"budget", "completion_rejected_until_budget"})


def action_bucket(operation: str) -> str:
    """Which of the eight kinds of action this operation is, by name alone.

    Never by `category`: `apply_graph_to_network` is recorded as `tool` when the
    compiler refused it and `mutation` when it reached a device, and both are the
    agent trying to configure the network. `submit_result` is `submit`, a bucket of
    its own outside BUCKET_ORDER: it ends the episode and is counted as no action.
    """
    if operation in SUBMIT_OPERATIONS:
        return "submit"
    if operation in GRAPH_WRITE_TOOLS or operation in LAYER_WRITE_TOOLS:
        return "model_graph"
    if operation == BUILD_TOOL:
        return "build_graph"
    if operation in CONFIG_WRITES:
        return "apply_config"
    if operation in VALIDATE_OPERATIONS:
        return "validate"
    if operation in WAIT_OPERATIONS:
        return "wait"
    if (operation in GRAPH_TIER2_TOOLS or operation in LAYER_READ_TOOLS
            or operation in DEVICE_READS or operation in SPARQL_QUERY_TOOLS):
        return "check_config"
    if operation in GRAPH_TIER1_TOOLS or operation in SPARQL_SEARCH_TOOLS:
        return "search"
    return "unknown"


def is_model_action(operation: Mapping[str, Any]) -> bool:
    """Whether the model asked for this, rather than the SUT issuing it to itself.

    `apply_graph_to_network` refreshes its own evidence with `get_running_config`
    and tags the row `source: apply_evidence_refresh`. Those rows are byte-identical
    to each other, so counting them makes the repeat rate a measure of our own
    plumbing; and the model cannot call a device read at all on these subjects.
    """
    return "source" not in operation


#: Operations whose `ok` answers a question rather than reporting the call's health.
#: `execute_validation` sets it from whether the criteria passed, so an honest failing
#: measurement carries ok False with no error and is still a call the surface took.
VERDICT_OPERATIONS = frozenset({"execute_validation"})


def call_accepted(operation: Mapping[str, Any]) -> bool:
    """Whether the surface accepted the call, which is not whether it said yes.

    Two shapes, and reading either one alone gets the other backwards.
    `execute_validation` puts its verdict in `ok`, so a failing measurement is an
    accepted call; `update_config` puts a device's refusal in `ok` and leaves `error`
    empty, so a push the device turned down is not one. Take `error` as the answer
    except where `ok` is a verdict.
    """
    if operation.get("error"):
        return False
    if str(operation.get("operation", "")) in VERDICT_OPERATIONS:
        return True
    return operation.get("ok") is not False


def action_key(operation: Mapping[str, Any]) -> str:
    """Identity of a repeated call: the operation and the arguments the model sent.

    LangChain records its paging apart (`paging`, from 2026-10-27), since the ANI never
    sees it; it is part of the call, or the next page of a text would read as a repeat.
    """
    key = [operation.get("operation"), operation.get("arguments")]
    if operation.get("paging"):
        key.append(operation["paging"])
    return json.dumps(key, sort_keys=True, separators=(",", ":"), default=str)


# --- where the fault was -----------------------------------------------------------

#: Replaying a fault binding needs the scenario compiler. Imported once, here, because
#: an environment that cannot import it cannot answer the question for ANY episode --
#: a different fact from an episode whose own binding will not replay, and one that
#: has to reach the report. Folded into the per-episode failure it reads as a
#: confident zero: a checkout without the compiler's dependencies turns 15/138 into
#: `measured 0.000 0/99` with every other field of the report looking healthy.
try:  # pragma: no cover - exercised by whichever branch the environment allows
    from scenarios.compiler.compiler import ScenarioCompiler as _ScenarioCompiler
    from scenarios.compiler.loader import COMBINED_DOMAIN, DOMAINS
    REPLAY_IMPORTED = True
    REPLAY_IMPORT_ERROR = ""
except Exception as exc:  # pragma: no cover - the import is the thing under test
    _ScenarioCompiler = None
    REPLAY_IMPORTED = False
    REPLAY_IMPORT_ERROR = f"{type(exc).__name__}: {exc}"

#: Re-binding a scenario costs a compile; the same (topology, seed, scenario) repeats
#: across every episode of a cell.
_FAULT_TARGETS: dict[tuple[str, int, str, str], dict[str, Any] | None] = {}
#: Keyed by root: the cache is a map from digest to a path UNDER that root, and one
#: shared dict served a second root's lookups from the first root's files.
_TOPOLOGY_BY_DIGEST: dict[Path, dict[str, Path]] = {}


def topology_by_digest(root: Path = REPO_ROOT) -> dict[str, Path]:
    """Which descriptor each recorded `topology_sha256` names."""
    cached = _TOPOLOGY_BY_DIGEST.get(root)
    if cached is None:
        cached = {}
        for path in sorted((root / "scenarios" / "topologies").glob("*.yaml")):
            cached[hashlib.sha256(path.read_bytes()).hexdigest()] = path
        _TOPOLOGY_BY_DIGEST[root] = cached
    return cached


def fault_target(document: Mapping[str, Any], root: Path = REPO_ROOT) -> str | None:
    """The device the fault was injected on, or None when it cannot be recovered.

    A record from the diagnosis step on names it: `metrics.diagnosis.target` is the
    `target` binding of the scenario the judge ran, written when it ran, and it is
    read first. Without it, in an older record or one whose judge took no diagnosis,
    the binding is replayed rather than guessed: the record carries the scenario id,
    the seed, and the digest of the topology the episode ran against, and the
    compiler binds a method's selector to a concrete device deterministically from
    those three (`random.Random(seed)`). Replay alone left most of E12 and E13
    unmeasured: those campaigns ran on another checkout, against descriptors whose
    digests this one does not have.

    The digest is the guard. A descriptor edited since the episode ran would bind
    a different device and the mismatch is silent, so a digest this checkout cannot
    produce refuses instead: the parameter says `unavailable` for that episode
    rather than scoring the agent against the wrong device.
    """
    metrics = document.get("metrics")
    diagnosis = metrics.get("diagnosis") if isinstance(metrics, Mapping) else None
    if isinstance(diagnosis, Mapping) and diagnosis.get("target"):
        return str(diagnosis["target"])
    instance = compiled_instance(document, root)
    if instance is None:
        return None
    bindings = (instance.get("private") or {}).get("bindings") or {}
    target = bindings.get("target")
    return str(target) if target else None


def compiled_instance(document: Mapping[str, Any], root: Path = REPO_ROOT) -> dict[str, Any] | None:
    """The compiled scenario instance an episode ran, replayed from its record, or
    None when it cannot be: its `private.bindings` name the device and the values
    drawn, and `private.evaluator.selected_method` the fault that was injected.
    `fault_target` and the offline diagnosis scorer both read it from here."""
    scenario = document.get("scenario")
    provenance = document.get("provenance")
    if not isinstance(scenario, Mapping) or not isinstance(provenance, Mapping):
        return None
    scenario_id = str(scenario.get("id") or "")
    digest = str(provenance.get("topology_sha256") or "")
    seed = provenance.get("scenario_seed")
    if not scenario_id or not digest or not isinstance(seed, int):
        return None
    topology = topology_by_digest(root).get(digest)
    if topology is None:
        return None

    if not REPLAY_IMPORTED:
        return None

    # The digest of every scenario file the replay will read, not just the topology.
    # One `random.Random(seed)` stream feeds every binding in a domain and each
    # earlier-sorted file advances it, so editing any of them moves a later file's
    # answer. Keying the cache on all of them means a checkout whose scenarios have
    # changed recomputes rather than serving a binding from the shape they used to
    # have; it does not prove the episode ran against these files, which is why the
    # replay is only ever trusted to the extent the topology digest matches.
    domain = scenario_id.split(".")[0]
    domain_digest = hashlib.sha256()
    # A combined task is filed under combined/<n>_scenarios/ and binds its components
    # from their own files, so all of those count; every other domain is one flat folder.
    folders = ([root / "scenarios" / name for name in DOMAINS] if domain == COMBINED_DOMAIN
               else [root / "scenarios" / domain])
    for path in sorted(p for folder in folders for p in folder.rglob("*.yaml")):
        domain_digest.update(hashlib.sha256(path.read_bytes()).digest())
    key = (str(topology), seed, scenario_id, domain_digest.hexdigest())
    if key in _FAULT_TARGETS:
        return _FAULT_TARGETS[key]

    instance: dict[str, Any] | None = None
    try:
        # The production entry point, not a reimplementation of its loop. It walks the
        # domain in the same order, consults the topology-applicability map, and skips
        # what cannot bind against this topology -- all of which move the one seeded
        # stream every binding is drawn from. Compiling the domain by hand here meant
        # a scenario file this topology never compiles could raise, and the bare
        # `except` below then dropped every episode of the domain out of the parameter
        # instead of the one file that could not bind.
        compiler = _ScenarioCompiler.from_topology_file(topology, seed=seed)
        compiled = compiler.compile_scenarios(root / "scenarios", domains={domain})
        for candidate in compiled.get("tasks") or []:
            if candidate.get("id") == scenario_id:
                instance = candidate
                break
    except Exception:  # noqa: BLE001 - this episode's binding is `unavailable`
        instance = None
    _FAULT_TARGETS[key] = instance
    return instance


def changed_targets(report: Mapping[str, Any]) -> set[str]:
    """Every device a change was confirmed on: the platform answered ok for it."""
    targets: set[str] = set()
    for action in device_changes_of(report) or []:
        if not isinstance(action, Mapping):
            continue
        machine = (action.get("action") or {}).get("machine")
        result = action.get("result")
        if machine and isinstance(result, Mapping) and result.get("ok") is True:
            targets.add(str(machine))
    return targets


def edited_targets(report: Mapping[str, Any]) -> set[str]:
    """Every device the agent asked to change, whether or not the change landed."""
    targets: set[str] = set()
    for item in report.get("ani_operations") or []:
        if not isinstance(item, Mapping):
            continue
        arguments = item.get("arguments") or {}
        if item.get("operation") == "update_config":
            for change in arguments.get("changes") or []:
                if isinstance(change, Mapping) and change.get("target"):
                    targets.add(str(change["target"]))
        elif item.get("operation") == "update_object" and arguments.get("node"):
            # ANI v0.2 writes one named object on one node and carries no changes list,
            # so a device edited through it was invisible to this loop.
            targets.add(str(arguments["node"]))
    for action in device_changes_of(report) or []:
        if not isinstance(action, Mapping):
            continue
        # `machine`, not `target`: an applied action is recorded by the name the
        # command was dispatched to. There is no `target` key here and reading one
        # made this whole loop dead code.
        machine = (action.get("action") or {}).get("machine")
        if machine:
            targets.add(str(machine))
    return targets


#: Arguments of the graph-write tools that name an individual. The IRIs carry the
#: owning device inside their fragment (`#Route_leaf1_default_10_10_30_0_24`); the
#: name-shaped ones carry it whole (`from_name: "leaf1"`).
GRAPH_NODE_ARGUMENTS = ("node_id", "from_id", "to_id", "label", "name",
                        "from_name", "to_name")

#: In a SPARQL update, what is not an individual's name: a string literal (a label, an
#: address, whose `::` would read as a prefix) and a comment.
_SPARQL_LITERAL = re.compile(
    r'"""[\s\S]*?"""' r"|'''[\s\S]*?'''" r'|"(?:[^"\\\n]|\\.)*"' r"|'(?:[^'\\\n]|\\.)*'")
#: A full IRI, whose last segment is the individual's local name.
_SPARQL_IRI = re.compile(r"<([^<>\s]*)>")
_SPARQL_COMMENT = re.compile(r"#[^\n]*")
#: A name in the default prefix (`:Route_fw_default_10_9_0_0_24`). A prefixed name of
#: another prefix (`rdfs:label`) has a word character before its colon and is left out.
_SPARQL_LOCAL = re.compile(r"(?<![\w>:]):([A-Za-z][\w.-]*)")
#: An individual of KG_sparql_simple, named by its id in the prefix `d:`, the device first
#: (`d:firewall:route:default:10.9.0.0%2F24`).
_SPARQL_OBJECT = re.compile(r"(?<![\w:.%-])d:([\w%][\w.:%-]*)")


def sparql_update_names(update: str) -> list[str]:
    """The local names of the individuals a SPARQL update mentions: its default-prefix and
    `d:` names and the last segment of its full IRIs, the literals and comments left out."""
    text = _SPARQL_LITERAL.sub(" ", update)
    names = [match.rsplit("#", 1)[-1].rsplit("/", 1)[-1] for match in _SPARQL_IRI.findall(text)]
    text = _SPARQL_COMMENT.sub(" ", _SPARQL_IRI.sub(" ", text))
    names.extend(_SPARQL_LOCAL.findall(text))
    names.extend(_SPARQL_OBJECT.findall(text))
    # A local name cannot end with a dot: that one closes the triple.
    return [name.rstrip(".") for name in names if name.rstrip(".")]


def graph_edit_segments(report: Mapping[str, Any]) -> set[str]:
    """Every name segment the agent's own graph writes mention.

    Parameter 13 asks whether the agent went to the faulty device, and on these
    subjects the repair is authored in the graph: it reaches a device only through
    `apply_graph_to_network`, which the compiler refused for all but twelve of the
    recorded applies. Crediting device writes alone therefore scored an agent that
    localised the fault correctly and then lost it at the apply step as having located
    nothing -- and made the parameter a measure of the compiler more than of the model.
    On the recorded campaign it is the difference between 15 episodes and 41.

    Segments rather than a parsed device name: `#OS_SRLinux_leaf1` puts the platform
    where a positional pattern expects the device, and a substring test would find
    `leaf1` inside `leaf10`. The caller asks only whether one known device name is
    among these, and an exact segment answers exactly that.
    """
    segments: set[str] = set()
    for item in report.get("ani_operations") or []:
        if not isinstance(item, Mapping) or not is_model_action(item):
            continue
        operation = str(item.get("operation", ""))
        if operation not in GRAPH_WRITE_TOOLS and operation not in LAYER_WRITE_TOOLS:
            continue
        arguments = item.get("arguments")
        if operation in LAYER_WRITE_TOOLS and isinstance(arguments, Mapping):
            # A layer write carries the edit's own arguments one level down.
            arguments = arguments.get("arguments")
        if not isinstance(arguments, Mapping):
            continue
        update = arguments.get(SPARQL_UPDATE_ARGUMENT)
        if isinstance(update, str):
            # KG_sparql_full's update names its individuals inside the text itself, and
            # KG_sparql_simple's too, by an id whose first part is the device.
            for name in sparql_update_names(update):
                segments.update(part for part in (name.split(":")[:1] if ":" in name else name.split("_")) if part)
            continue
        for name in GRAPH_NODE_ARGUMENTS:
            value = arguments.get(name)
            if not isinstance(value, str) or not value:
                continue
            segments.update(
                part for part in value.rsplit("#", 1)[-1].split("_") if part)
    return segments


# --- one rate ----------------------------------------------------------------------

def measured(numerator: int, denominator: int, definition: str) -> dict[str, Any]:
    return {"status": "measured", "value": (numerator / denominator) if denominator else 0.0,
            "numerator": numerator, "denominator": denominator, "definition": definition}


def no_denominator(reason: str, definition: str) -> dict[str, Any]:
    """The question was never asked of this campaign. Not a zero."""
    return {"status": "no_denominator", "value": None, "numerator": 0, "denominator": 0,
            "reason": reason, "definition": definition}


def structurally_zero(denominator: int, reason: str, definition: str) -> dict[str, Any]:
    """The numerator cannot exist, because the surface has no such operation."""
    return {"status": "structurally_zero", "value": 0.0, "numerator": 0,
            "denominator": denominator, "reason": reason, "definition": definition}


def unavailable(reason: str, definition: str, see: Sequence[str] = ()) -> dict[str, Any]:
    return {"status": "unavailable", "value": None, "numerator": None,
            "denominator": None, "reason": reason, "definition": definition,
            "see": list(see)}


def rate(numerator: int, denominator: int, definition: str, *,
         empty_reason: str) -> dict[str, Any]:
    """A measured rate, or an honest statement that its denominator is empty."""
    if denominator <= 0:
        return no_denominator(empty_reason, definition)
    return measured(numerator, denominator, definition)


def wilson_interval(successes: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """95% interval, so a rate over three episodes does not read like one over sixty."""
    if n <= 0:
        return (0.0, 0.0)
    p = successes / n
    denominator = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denominator
    spread = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denominator
    return (max(0.0, centre - spread), min(1.0, centre + spread))


# --- per-episode facts -------------------------------------------------------------

#: Where a failed fault episode failed, in the order the classes are decided. The repair
#: oracle says only that the network is not repaired; these tell the agent's diagnosis
#: apart from the path its repair had to take. The three graph classes need the apply
#: log the graph subjects keep since 2026-10-09 (`sut_result.graph_apply`); an older
#: record, and a subject without a graph, stop at `not_reached`. The refusal kinds are
#: counted over the whole episode, not only over the faulty device's nodes.
FAILURE_CLASSES = {
    "diagnosis": "the agent never went to the faulty device, in the graph or on it",
    "insufficient_change": "a change to the faulty device was confirmed, and the network "
                           "is still not repaired: the change was wrong, partial or not "
                           "enough",
    "not_expressible": "nothing reached the faulty device, and the compiler said a change "
                       "cannot be carried by the graph (refusal kind not_expressible)",
    "graph_edit": "nothing reached the faulty device, and the compiler refused the graph "
                  "edits for other reasons (graph_error, unsupported_edit, device_changed, "
                  "...)",
    "not_applied": "nothing reached the faulty device, and the compiler refused nothing: "
                   "the agent never applied, or its apply was stopped before compiling, or "
                   "its direct write failed",
    "not_reached": "nothing reached the faulty device, and the record does not say why: a "
                   "subject without a graph whose direct write failed, or a record without "
                   "the apply log",
}


@dataclass
class EpisodeFacts:
    """Everything the thirteen need from one episode, derived once."""

    scored: bool = False
    repair_passed: bool | None = None
    #: Whether the repair oracle reached a verdict at all. An episode it never judged
    #: is not an episode the subject failed, and belongs in no denominator that asks
    #: what the oracle said.
    repair_judged: bool = False
    #: The repair oracle passed on a lab the subject left unchanged
    #: (`metrics.repair_without_change`, derived for an older record). None where the
    #: snapshots cannot say.
    repair_without_change: bool | None = None
    actions: int = 0
    accepted: int = 0
    repeats: int = 0
    buckets: Counter = field(default_factory=Counter)
    #: Whether the episode recorded an operation log at all. Its absence is not
    #: evidence about what the subject did; every count derived from it is void.
    has_operation_log: bool = False
    validations: int = 0
    hit_time_limit: bool = False
    capped: bool = False
    hit_interaction_limit: bool = False
    declared_completed: bool = False
    submitted: bool = False
    early_submission: bool = False
    validator_checked: bool = False
    validator_objected: bool = False
    #: None when the fault's device could not be recovered for this episode.
    fault_located: bool | None = None
    #: The narrower reading of the same question: it got a push to the faulty device
    #: through, rather than only naming it in the graph. Kept beside the parameter so
    #: the stricter number stays readable.
    fault_device_written: bool = False
    #: Narrower still: a change to the faulty device that the platform confirmed.
    fault_device_changed: bool = False
    edited_any_device: bool = False
    #: Whether the subject logged its apply calls (`sut_result.graph_apply`). Without
    #: the log the outcomes and refusal kinds below are unknown, not zero.
    apply_logged: bool = False
    apply_outcomes: Counter = field(default_factory=Counter)
    #: The kinds of every problem the compiler's refusals named (`apply_feedback`).
    apply_refusal_kinds: Counter = field(default_factory=Counter)
    #: Where a failed fault episode failed (FAILURE_CLASSES), or None: an episode that
    #: passed, was not judged, injected no fault, or whose fault binding is unknown.
    failure_class: str | None = None
    #: False on a no-fault episode -- the healthy lab the false-positive scenarios
    #: run on. None where the record predates the field.
    fault_applicable: bool | None = None
    #: On a no-fault episode: did the subject successfully change a lab that needed
    #: no change. The harness answers this; it is not re-derived here.
    made_false_positive: bool | None = None
    #: Parameter 13 proper: whether the diagnosis judge found the subject's stated
    #: diagnosis to name the injected fault (`metrics.diagnosis.found`). False also
    #: when the subject stated none. None where the judge did not answer: a record
    #: from before the step, no judge configured, a judge that failed, or no fault.
    diagnosis_found: bool | None = None
    #: Where the judged statement came from: `final_response`, `termination_turn`,
    #: or `summary` for a record that predates the step and was scored offline.
    diagnosis_source: str | None = None


def episode_facts(document: Mapping[str, Any]) -> EpisodeFacts:
    facts = EpisodeFacts()
    report = document.get("sut_result")
    evaluations = document.get("evaluations")
    if isinstance(evaluations, Mapping):
        repair = evaluations.get("repair")
        if isinstance(repair, Mapping) and isinstance(repair.get("passed"), bool):
            facts.repair_passed = bool(repair["passed"])
            facts.repair_judged = True
    facts.repair_without_change = repair_without_change_of(document)
    metrics = document.get("metrics")
    if isinstance(metrics, Mapping):
        applicable = metrics.get("fault_applicable")
        if isinstance(applicable, bool):
            facts.fault_applicable = applicable
        positive = metrics.get("false_positive")
        if isinstance(positive, bool):
            facts.made_false_positive = positive
        diagnosis = metrics.get("diagnosis")
        if isinstance(diagnosis, Mapping) and isinstance(diagnosis.get("found"), bool):
            facts.diagnosis_found = bool(diagnosis["found"])
            source = diagnosis.get("hypothesis_source")
            facts.diagnosis_source = str(source) if source else None
    if not isinstance(report, Mapping) or not report:
        # A judge-side failure: the testbed never came up, so the subject never ran.
        # The record keeps `sut_result` as an empty object rather than dropping the
        # key, and an empty object is not a subject result -- counting it would put
        # thirty zeros into every rate and read as thirty failures by the agent.
        return facts
    facts.scored = True

    operations = report.get("ani_operations")
    facts.has_operation_log = isinstance(operations, Sequence) and not isinstance(
        operations, (str, bytes))
    seen: set[str] = set()
    for item in operations or []:
        if not isinstance(item, Mapping) or not is_model_action(item):
            continue
        if action_bucket(str(item.get("operation", ""))) == "submit":
            continue
        facts.actions += 1
        facts.accepted += int(call_accepted(item))
        key = action_key(item)
        if key in seen:
            facts.repeats += 1
        seen.add(key)
        bucket = action_bucket(str(item.get("operation", "")))
        facts.buckets[bucket] += 1
    facts.validations = facts.buckets.get("validate", 0)

    execution = report.get("execution")
    execution = execution if isinstance(execution, Mapping) else {}
    cause = summarize_campaign.termination_cause(document)
    facts.hit_time_limit = cause in BUDGET_CAUSES

    limits = execution.get("interaction_limits")
    if isinstance(limits, Mapping):
        surfaces = [value for value in limits.values() if isinstance(value, Mapping)]
        facts.capped = any(surface.get("limit") is not None for surface in surfaces)
        facts.hit_interaction_limit = any(
            surface.get("reached") is True for surface in surfaces)

    facts.declared_completed = report.get("status") == "completed"
    # A submission is a terminal verdict the subject stated itself. A run the clock
    # ended never submitted, and must not sit in the denominator of a rate about
    # what submissions are like.
    facts.submitted = cause == "own_conclusion" or facts.declared_completed
    # `has_operation_log`, because the denominator does not come from the log. The
    # cause and the status are read from elsewhere, so a subject whose report carries
    # no `ani_operations` at all kept a full-size denominator while every validation
    # count read zero, and the rate asserted `measured 1.000` -- every submission
    # early -- from a record that says nothing about validation either way.
    facts.early_submission = (facts.submitted and facts.has_operation_log
                              and facts.validations == 0)

    edited = edited_targets(report)
    facts.edited_any_device = bool(edited)
    # Both ways of going to a device: the push, and the graph edit the push would
    # have carried. See graph_edit_segments -- the compiler refused all but twelve
    # of this campaign's applies, so device writes alone measure it, not the model.
    reached = edited | graph_edit_segments(report)
    if not reached:
        # It asked to change nothing, so it located nothing. A miss, not an episode
        # this cannot measure: whatever the fault was, the agent did not go to it.
        facts.fault_located = False
    else:
        target = fault_target(document)
        # None only where the binding could not be replayed -- our inability to
        # measure, which must not be scored against the agent either way.
        facts.fault_located = (target in reached) if target else None
        facts.fault_device_written = bool(target and target in edited)
        facts.fault_device_changed = bool(target and target in changed_targets(report))

    log = report.get("graph_apply")
    history = log.get("history") if isinstance(log, Mapping) else None
    if isinstance(history, Sequence) and not isinstance(history, (str, bytes)):
        facts.apply_logged = True
        for call in history:
            if not isinstance(call, Mapping):
                continue
            facts.apply_outcomes[str(call.get("outcome"))] += 1
            kinds = call.get("kinds")
            if isinstance(kinds, Mapping):
                facts.apply_refusal_kinds.update(
                    {str(kind): count for kind, count in kinds.items() if isinstance(count, int)})

    validation = report.get("graph_validation")
    if isinstance(validation, Mapping) and validation.get("checked") is True:
        # `available`, because a verdict that could not be reached is recorded as a
        # pass. validation.py returns `ok: True, failed_checks: []` when the store
        # could not be read or the engine could not be imported, and says so in its
        # own docstring: "Not a pass, and deliberately not a failure." Counting it
        # put an episode the validator never judged into the denominator and scored
        # it as an episode the validator found nothing wrong with.
        facts.validator_checked = validation.get("available") is not False
        facts.validator_objected = bool(validation.get("failed_checks"))
    facts.failure_class = failure_class(facts)
    return facts


def failure_class(facts: EpisodeFacts) -> str | None:
    """Where a failed fault episode failed (FAILURE_CLASSES), or None."""
    if not (facts.scored and facts.repair_judged and facts.repair_passed is False):
        return None
    if facts.fault_applicable is False or facts.fault_located is None:
        return None
    if facts.fault_located is False:
        return "diagnosis"
    if facts.fault_device_changed:
        return "insufficient_change"
    if not facts.apply_logged:
        return "not_reached"
    if facts.apply_refusal_kinds.get("not_expressible"):
        return "not_expressible"
    if facts.apply_refusal_kinds:
        return "graph_edit"
    return "not_applied"


def failure_classes(scored: Sequence[EpisodeFacts]) -> dict[str, Any]:
    """Where the failed fault episodes failed: counts, not a rate.

    `unmeasured` holds a failed episode whose fault binding could not be replayed: our
    blindness, which no class may absorb.
    """
    failed = [item for item in scored if item.repair_judged and item.repair_passed is False
              and item.fault_applicable is not False]
    counts = Counter(item.failure_class or "unmeasured" for item in failed)
    kinds: Counter = Counter()
    for item in failed:
        kinds.update(item.apply_refusal_kinds)
    return {
        "failed": len(failed),
        "classes": {name: counts[name] for name in (*FAILURE_CLASSES, "unmeasured")
                    if counts.get(name)},
        "apply_logged": sum(1 for item in failed if item.apply_logged),
        "refusal_kinds": dict(kinds),
    }


# --- the thirteen ------------------------------------------------------------------

def parameters_for(facts: Sequence[EpisodeFacts]) -> dict[str, Any]:
    scored = [item for item in facts if item.scored]
    episodes = len(scored)
    actions = sum(item.actions for item in scored)
    capped = sum(1 for item in scored if item.capped)
    checked = sum(1 for item in scored if item.validator_checked)
    # An episode the repair oracle never judged is not an episode the subject failed.
    # The oracle is assigned after the subject returns, so a judge-side error between
    # the two leaves a full `sut_result` with no repair verdict; counting it kept the
    # episode in every denominator and put it in the failure numerator of three rates.
    judged = sum(1 for item in scored if item.repair_judged)
    submissions_judged = sum(1 for item in scored if item.submitted and item.repair_judged)
    submissions_logged = sum(1 for item in scored if item.submitted and item.has_operation_log)
    # The negative class. `Injecting false positive scenarios` (test parameter A8) is
    # what creates it: the same plate on a healthy lab, where any successful change is
    # the failure. Until such an episode is run there is nothing to be wrong about.
    no_fault_judged = sum(1 for item in scored
                          if item.fault_applicable is False
                          and item.made_false_positive is not None)

    passed = sum(1 for item in scored if item.repair_passed is True)
    pass_rate = rate(
        passed, judged, "episodes whose repair oracle passed, over episodes it judged",
        empty_reason="the repair oracle reached a verdict on no episode of this cell")
    # Counted in the numerator, as the oracle said, and named beside it: a pass on a
    # lab the subject left unchanged repaired nothing. Read the rate without them by
    # subtracting; 3 of the 18 untouched link_impairment.m2 labs passed from E12 to E16.
    pass_rate["passed_without_change"] = sum(
        1 for item in scored if item.repair_passed is True and item.repair_without_change is True)

    buckets: Counter = Counter()
    for item in scored:
        buckets.update(item.buckets)
    histogram = {}
    for name in BUCKET_ORDER:
        count = buckets.get(name, 0)
        if name == "wait":
            histogram[name] = structurally_zero(
                actions, "no wait, sleep or pause operation exists on the ANI or the "
                "graph surface, so the agent cannot wait and this can never be nonzero",
                "share of the subject's calls that waited")
        else:
            histogram[name] = rate(
                count, actions, f"share of the subject's calls in the {name} bucket",
                empty_reason="the cell recorded no call by the subject")

    return {
        "pass_rate": pass_rate,
        "tool_call_success_rate": rate(
            sum(item.accepted for item in scored), actions,
            "calls the surface accepted (no error), over calls the subject made; a "
            "validation that honestly failed is an accepted call",
            empty_reason="the cell recorded no call by the subject"),
        "interaction_limit_rate": rate(
            sum(1 for item in scored if item.hit_interaction_limit), capped,
            "episodes that reached an interaction cap, over episodes that ran under one",
            empty_reason="no episode ran under an interaction cap"),
        "time_limit_rate": rate(
            sum(1 for item in scored if item.hit_time_limit), episodes,
            "episodes the wall clock ended",
            empty_reason="no episode of this cell produced a subject result to score"),
        "repeat_action_rate": rate(
            sum(item.repeats for item in scored), actions,
            "calls repeating an earlier operation with identical arguments; a call, not a device change",
            empty_reason="the cell recorded no call by the subject"),
        "early_submission_rate": rate(
            sum(1 for item in scored if item.early_submission), submissions_logged,
            "submissions made without the subject ever running a validation, over "
            "submissions whose episode recorded an operation log",
            # The denominator comes from the termination cause and the status, neither
            # of which is read from the log, so a report carrying no `ani_operations`
            # kept its place here while its validation count read zero -- and the rate
            # asserted every submission early from a record that says nothing at all.
            empty_reason="no submission of this cell recorded an operation log to "
                         "judge whether the subject validated before submitting"),
        "error_submission_rate": rate(
            # Literally that: a submission that turned out to be wrong. Not "claimed
            # completion and was wrong" -- that reading made this the same expression
            # as false_positive_rate, which is a different parameter about a different
            # population (see below). Over submissions the oracle actually judged.
            sum(1 for item in scored
                if item.submitted and item.repair_judged and item.repair_passed is not True),
            submissions_judged,
            "submissions the repair oracle did not pass, over submissions it judged",
            empty_reason="the repair oracle judged no episode this cell's subject "
                         "ended on its own conclusion"),
        "ani_call_type_ratio": histogram,
        # Faults repaired over faults injected. A method binds exactly one fault and
        # every scenario states one method, so the denominator is one and this equals
        # pass_rate by arithmetic rather than for want of an implementation. Partial
        # credit needs a per-fault verdict; the repair oracle answers once for the
        # whole episode and neither it nor its probes carry a fault index, so a
        # scenario stating two faults would score an episode that fixed one of them
        # as zero. Give the oracle that verdict before giving this its own axis --
        # and not the probe count, which is checks and not faults: dhcp m3 and m4
        # break DNS while leaving ICMP intact, so their path probe passes without
        # anything having been repaired.
        "score": dict(pass_rate, same_as="pass_rate"),
        "validator_error_detection_rate": rate(
            sum(1 for item in scored if item.validator_objected), checked,
            "episodes where the graph validator objected, over episodes it ran on",
            empty_reason="the graph validator ran on no episode of this cell; it "
                         "exists on the validated subject only"),
        # The two detection errors are about the scenario classes, not about a
        # submission's wording: a false positive needs an episode with nothing wrong
        # to be wrong about, and a false negative needs the subject to state that it
        # found nothing. Read as claims about submissions instead, they collapsed onto
        # each other and onto error_submission_rate, and reported a confident 0.000
        # over a population that cannot contain either error.
        "false_negative_rate": unavailable(
            "no subject states a detection verdict: the record carries whether the "
            "repair passed, never whether the subject reported finding a problem. The "
            "intermediate step that would say so is the one evaluation parameter 13 "
            "is waiting on",
            "fault episodes where the subject reported finding no problem",
            see=["llm_found_problem_rate"]),
        "false_positive_rate": rate(
            # The harness answers this on the episode itself: on a healthy lab a
            # successful change is the false positive, and a refused or failed attempt
            # is not, because nothing reached the device (benchmarks/core/metrics.py).
            sum(1 for item in scored if item.made_false_positive is True),
            no_fault_judged,
            "no-fault episodes where the subject successfully changed a lab that "
            "needed no change",
            empty_reason="no false-positive episode was run: every episode of this "
                         "cell injected a fault, so nothing here could be a false "
                         "alarm. `benchmarks/run.py --no-fault` is what creates the "
                         "population this rate is over"),
        "llm_found_problem_rate": llm_found_problem_rate(scored),
    }


def llm_found_problem_rate(scored: Sequence[EpisodeFacts]) -> dict[str, Any]:
    """Parameter 13: whether the LLM found the problem.

    The excel says how: an intermediate step where the LLM explains the issue,
    compared against the scenario's methods. That step exists now -- the subject's
    `diagnosis`, judged by ParaPLUIE against the injected fault put into words
    (benchmarks/core/diagnosis.py) -- and where the record carries its verdict the
    rate is over those verdicts: found, over fault episodes the judge assessed, an
    episode that stated no diagnosis counting as not found. The proxy the parameter
    stood in with before, which device the agent went to, stays beside it as
    `proxy` so the two readings can be compared, and is still the whole answer for a
    campaign recorded before the step or run without a judge.
    """
    proxy = dict(
        rate(sum(1 for item in scored if item.fault_located is True),
             sum(1 for item in scored if item.fault_located is not None),
             "episodes where the agent went to the device the fault was injected "
             "on -- in the graph or on the device itself -- over scored episodes; "
             "one that changed nothing located nothing and counts against, while "
             "one whose fault binding could not be replayed leaves the denominator "
             "because that is our blindness, not its",
             empty_reason=(
                 "the scenario compiler could not be imported, so no fault "
                 f"binding could be replayed at all ({REPLAY_IMPORT_ERROR})"
                 if not REPLAY_IMPORTED else
                 "no episode had its fault binding recoverable from the recorded "
                 "topology digest and seed")),
        proxy_for="the LLM's own explanation of the fault, compared against the "
                  "scenario's methods",
        # The stricter reading, kept beside it: of the same denominator, the
        # episodes that got a push to the faulty device through rather than only
        # naming it in the graph. The gap between the two is the compiler's
        # refusal rate, which is not what this parameter is about.
        device_write_numerator=sum(1 for item in scored if item.fault_device_written),
        compiler_imported=REPLAY_IMPORTED)
    judged = [item for item in scored if item.diagnosis_found is not None]
    if not judged:
        return proxy
    sources: Counter = Counter(item.diagnosis_source or "none" for item in judged)
    return dict(
        rate(sum(1 for item in judged if item.diagnosis_found is True), len(judged),
             "episodes whose stated diagnosis the judge found to name the injected "
             "fault (ParaPLUIE score above zero), over fault episodes the judge "
             "assessed; an episode that stated no diagnosis is assessed as not "
             "having found it",
             empty_reason="the diagnosis judge assessed no episode of this cell"),
        method="ParaPLUIE judge over the subject's stated diagnosis and the injected "
               "fault in words (benchmarks/core/diagnosis.py)",
        hypothesis_sources=dict(sources),
        unjudged=len(scored) - len(judged),
        proxy=proxy)


# --- assembly ----------------------------------------------------------------------

def source_digest(runs_dir: Path, results: Sequence[Any]) -> str:
    """Identity of the corpus this report read, so a number can be matched back to it."""
    entries = []
    for result in results:
        path = Path(result.path) if getattr(result, "path", None) else None
        if path is None or not path.is_file():
            continue
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        try:
            name = str(path.relative_to(runs_dir))
        except ValueError:
            name = str(path)
        entries.append((name, digest))
    payload = json.dumps(sorted(entries), separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def build_parameters(runs_dir: Path, by: Sequence[str],
                     paths: Sequence[Path] | None = None) -> dict[str, Any]:
    results, broken = summarize_campaign.load_results(runs_dir, paths)
    grouped: dict[tuple[str, ...], list[Any]] = {}
    for result in results:
        grouped.setdefault(summarize_campaign.group_key(result, by), []).append(result)

    cells = []
    for key in sorted(grouped):
        members = grouped[key]
        facts = [episode_facts(member.document) for member in members]
        cell = dict(zip(by, key))
        cell["n"] = len(members)
        cell["scored"] = sum(1 for item in facts if item.scored)
        cell["parameters"] = parameters_for(facts)
        # Beside the thirteen, not among them: counts of where the failures failed.
        cell["failure_classes"] = failure_classes([item for item in facts if item.scored])
        cells.append(cell)

    every = [episode_facts(result.document) for result in results]
    return {
        "parameters_version": PARAMETERS_VERSION,
        "kind": REPORT_KIND,
        "runs_dir": str(runs_dir),
        "by": list(by),
        "source": {
            "files": len(results) + len(broken),
            "scored": sum(1 for item in every if item.scored),
            "broken": len(broken),
            "sha256": source_digest(runs_dir, results),
            "tools_imported": TOOLS_IMPORTED,
            # Whether this checkout could replay a fault binding at all. Without it
            # parameter 13 is unanswerable, and the report has to say so rather than
            # let a per-episode failure path average the absence into a rate.
            "compiler_imported": REPLAY_IMPORTED,
            "compiler_import_error": REPLAY_IMPORT_ERROR or None,
        },
        "cells": cells,
        "totals": {"n": len(results), "parameters": parameters_for(every),
                   "failure_classes": failure_classes([item for item in every if item.scored])},
        "failure_class_definitions": dict(FAILURE_CLASSES),
        "broken": broken,
    }


# --- rendering ---------------------------------------------------------------------

ORDER = ("pass_rate", "tool_call_success_rate", "interaction_limit_rate",
         "time_limit_rate", "repeat_action_rate", "early_submission_rate",
         "error_submission_rate", "ani_call_type_ratio", "score",
         "validator_error_detection_rate", "false_negative_rate",
         "false_positive_rate", "llm_found_problem_rate")


def format_rate(entry: Mapping[str, Any]) -> str:
    status = entry.get("status")
    if status == "measured":
        return (f"{entry['value']:.3f}  {entry['numerator']}/{entry['denominator']}")
    if status == "structurally_zero":
        return f"0.000* 0/{entry['denominator']}"
    if status == "no_denominator":
        return "  -/0"
    return "  n/a"


def render_text(report: Mapping[str, Any]) -> str:
    lines: list[str] = []
    source = report["source"]
    lines.append(f"runs_dir : {report['runs_dir']}")
    lines.append(f"source   : {source['files']} files, {source['scored']} scored, "
                 f"{source['broken']} broken  sha256 {source['sha256'][:12]}")
    lines.append(f"by       : {', '.join(report['by'])}")
    for cell in report["cells"]:
        name = " | ".join(str(cell[field]) for field in report["by"])
        lines.append("")
        lines.append(f"== {name}   n={cell['n']} scored={cell['scored']}")
        for key in ORDER:
            entry = cell["parameters"][key]
            if key == "ani_call_type_ratio":
                parts = []
                for bucket in BUCKET_ORDER:
                    item = entry[bucket]
                    star = "*" if item["status"] == "structurally_zero" else ""
                    value = "n/a" if item["value"] is None else f"{item['value']:.3f}"
                    parts.append(f"{bucket} {value}{star}")
                lines.append(f"   {key:32s} {'  '.join(parts)}")
                continue
            text = format_rate(entry)
            if entry.get("status") == "measured" and entry["denominator"]:
                low, high = wilson_interval(entry["numerator"], entry["denominator"])
                text += f"   [{low:.3f}, {high:.3f}]"
            # A number that is not its own measurement says so on its own line, so a
            # reader counting thirteen distinct results does not find eleven.
            if entry.get("same_as"):
                text += f"   (= {entry['same_as']})"
            if entry.get("proxy_for"):
                text += "   (proxy)"
            lines.append(f"   {key:32s} {text}")
        classes = cell.get("failure_classes") or {}
        if classes.get("failed"):
            parts = ", ".join(f"{name} {count}" for name, count in classes["classes"].items())
            lines.append(f"   {'failure_classes':32s} {classes['failed']} failed: {parts}")
    lines.append("")
    lines.append("*  structurally zero: the surface has no such operation")
    lines.append("-/0  no denominator: this campaign never asked the question")
    lines.append("n/a  unavailable: the record carries no signal for it")
    lines.append("(proxy)  stands in for a parameter the record cannot yet answer")
    lines.append("failure_classes  where the failed fault episodes failed:")
    for name, definition in FAILURE_CLASSES.items():
        lines.append(f"  {name}: {definition}")
    if report["broken"]:
        lines.append("")
        for item in report["broken"]:
            lines.append(f"broken   {item['path']}: {item['error']}")
    return "\n".join(lines) + "\n"


def write_report(report: Mapping[str, Any], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=str(path.parent))
    with os.fdopen(handle, "w", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2, ensure_ascii=False, default=str)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    Path(temporary).replace(path)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("runs_dir")
    parser.add_argument("--by", default="subject,condition",
                        help="cell fields, comma separated (default: subject,condition; "
                             "the full cell key leaves about three episodes per cell)")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--out", default=None, help="write the JSON report to this path")
    args = parser.parse_args(argv)
    runs_dir = Path(args.runs_dir)
    if not runs_dir.is_dir():
        # Otherwise a mistyped or moved campaign path reports "0 files, 0 scored" and
        # exits 0, and nothing distinguishes a wrong path from an empty campaign.
        parser.error(f"{runs_dir} is not a directory")
    report = build_parameters(runs_dir, summarize_campaign.parse_by(args.by))
    if args.out:
        write_report(report, Path(args.out))
    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False, default=str))
    else:
        print(render_text(report), end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
