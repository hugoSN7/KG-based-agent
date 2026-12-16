"""Carry the graph the model edited to the network: one compilation of the difference, one transaction.

The two graphs of an application:

    the initial graph    the graph the model's copy started from, sealed when it was loaded (`WorkingGraph.initial_seal`)
                         and never changed: built before the first turn (`first_directory`), the network with the
                         fault the judge injected; or, after an application that changed the network, the graph
                         rebuilt from the devices (`<first_directory>.after_change_N/`);
    the edited graph     the model's working copy after its last kept write (`<initial>.edit_NNN/`), sealed when it
                         was written (`WorkingGraph.seals`).

`prepare` reads both from their sealed bytes, diffs them (`kg2network.diff`: configuration facts only), reads the
devices afresh (the caller's `read_evidence`, `apply_evidence.refresh_apply_evidence`), compiles the difference
against that evidence (`kg2network.prepare.compile_graphs`: ordered native changes per device, each with its exact
rollback) and checks the payload is a legal ANI request. Fail-closed: a difference the compiler refuses refuses the
whole plan, since applying the rest would leave the network in a state neither graph describes. The refusal names
each problem in the graph's terms (`apply_feedback`), without saying what to do instead.

`dispatch` sends the prepared payload, exactly, as one `update_config`: the graphs' seals are checked again just
before, so a payload is never attributed to a graph that changed after it was compiled. A transaction that fails on
a device after some changes landed is rolled back at once (`compensate`), when the ANI holds a complete
compensation for a determinate outcome. The ANI's own result is returned, not wrapped: `sut/common/ani_report.py`
keys on `operation == "update_config"` and its `changes` to count the device changes, and files the call as a
mutation. The compiler's account of what it sent rides beside it under `graph_plan`, the compensation under
`rollback`.

Ported from ibn-agentic-ai-eval (`graph_management/apply_graph.py`: `prepare_resolved_graph`,
`dispatch_prepared_graph`, `_compensate_failed_apply`), without its snapshot directories. The reference moves as its
did, but to the graph rebuilt from the devices after an application rather than to the graph the application sent:
what the devices took is what the next one is compared with (the subject's `load_graph`).
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping

from rdflib import Graph

from . import apply_feedback as feedback
from .apply_evidence import ApplyEvidenceRefreshError
from .kg2network import ANIError, validate
from .kg2network.diff import diff
from .kg2network.model import CompilePurpose
from .kg2network.prepare import compile_graphs

#: The tool's name, the operation of every answer that sent nothing.
APPLY_OPERATION = "apply_graph_to_network"
#: What the record names as the origin of the rollback a failed apply performs on itself.
APPLY_COMPENSATION_SOURCE = "apply_compensation_rollback"
#: What the edited graph is compared with, as the answers name it: before any application that changed the network,
#: then after one.
COMPARED_WITH = "the graph built before your first turn"
COMPARED_WITH_REBUILT = "the graph rebuilt from the devices after your last application"
#: How many of the compiler's refusals an answer carries in its own words.
UNREPRESENTABLE_SHOWN = 10


class ApplyError(RuntimeError):
    """The graphs are not in a state an apply can act on: a sealed file changed or is missing."""


def _sha256(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def _canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


@dataclass(frozen=True)
class SealedGraph:
    """The exact bytes of one graph directory's Turtle files, checked against their seal."""

    directory: str
    files: tuple[tuple[str, bytes], ...]

    def digests(self) -> dict[str, str]:
        return {name: _sha256(payload) for name, payload in self.files}

    def graph(self) -> Graph:
        graph = Graph()
        for name, payload in self.files:
            graph.parse(data=payload.decode("utf-8"), format="turtle",
                        publicID=(Path(self.directory) / name).resolve().as_uri())
        return graph


def sealed_graph(directory: Path | str, seal: Mapping[str, str]) -> SealedGraph:
    """The Turtle files of `directory`, read once, which must be exactly the files `seal` names with its digests."""
    directory = Path(directory)
    if not seal:
        raise ApplyError(f"{directory} has no seal: no Turtle file was sealed there")
    names = sorted(path.name for path in directory.glob("*.ttl") if path.is_file())
    if names != sorted(seal):
        raise ApplyError(f"the Turtle files of {directory} are not the ones sealed: "
                         f"{', '.join(sorted(set(names) ^ set(seal))) or 'none'} differ")
    files = []
    for name in names:
        try:
            payload = (directory / name).read_bytes()
        except OSError as exc:
            raise ApplyError(f"{directory / name} cannot be read: {exc}") from exc
        if _sha256(payload) != seal[name]:
            raise ApplyError(f"{directory / name} changed after it was sealed")
        files.append((name, payload))
    return SealedGraph(str(directory), tuple(files))


def assert_unchanged(sealed: SealedGraph) -> None:
    """The directory still holds exactly the bytes it was read with."""
    sealed_graph(sealed.directory, sealed.digests())


@dataclass(frozen=True)
class Refusal:
    """An apply that sends nothing: its outcome (`apply_feedback.APPLY_OUTCOMES`) and the answer."""

    outcome: str
    result: dict[str, Any]


@dataclass(frozen=True)
class PreparedApply:
    """A compiled payload whose dispatch path has no compiler access: its JSON bytes are the authority, the preview
    and the ANI request are both decoded from them, and both graphs are checked again before the send."""

    payload_bytes: bytes
    payload_sha256: str
    summary_bytes: bytes
    summary_sha256: str
    initial: SealedGraph
    edited: SealedGraph

    @property
    def fingerprint(self) -> str:
        return self.payload_sha256

    def payload(self) -> dict[str, Any]:
        return _decoded(self.payload_bytes, self.payload_sha256, "prepared payload")

    def summary(self) -> dict[str, Any]:
        return _decoded(self.summary_bytes, self.summary_sha256, "prepared summary")

    def preview(self) -> dict[str, Any]:
        """What a dry run answers: the ordered changes, each with its commands and their rollback."""
        return {"ok": True, "operation": APPLY_OPERATION, "applied": False, "dry_run": True,
                "payload": self.payload(), **self.summary()}


def _decoded(payload: bytes, digest: str, label: str) -> Any:
    if _sha256(payload) != digest:
        raise ApplyError(f"the {label} changed after it was compiled")
    return json.loads(payload)


def _refused(outcome: str, error: str, **extra: Any) -> Refusal:
    return Refusal(outcome, {"ok": False, "operation": APPLY_OPERATION, "applied": False, "dispatched": False,
                             "error": error, **extra})


def _explained(fallback: str, head: str, explain: Callable[[], list[dict[str, Any]]]) -> dict[str, Any]:
    """The refusal the model reads: each problem stated (`apply_feedback`), or the compiler's own words when the
    explanation fails or finds nothing."""
    try:
        problems = explain()
    except Exception:  # noqa: BLE001 - an explanation never costs the refusal
        problems = []
    if not problems:
        return {"error": fallback}
    return {"error": feedback.refusal_text(head, problems), "problems": problems}


def prepare(initial: SealedGraph, edited: SealedGraph,
            read_evidence: Callable[[], tuple[Mapping[str, str], Mapping[str, Any]]], *,
            compared_with: str = COMPARED_WITH) -> PreparedApply | Refusal:
    """Compile initial -> edited without changing a device. `read_evidence` reads the devices and returns
    `(kinds, device_data)`; it is called only when the graphs differ in a configuration fact. `compared_with` is how
    the answers name the initial graph."""
    before, after = initial.graph(), edited.graph()
    difference = diff(before, after)
    if not difference.changes and not difference.boundary:
        return _refused("nothing_new", f"Nothing was sent: your graph differs from {compared_with} in no "
                                       "configuration fact, and only configuration facts become device commands.",
                        change_count=0, compared_with=compared_with)
    try:
        kinds, device_data = read_evidence()
    except ApplyEvidenceRefreshError as exc:
        return _refused("evidence_failed", f"Nothing was sent: the devices could not be read just before the "
                                           f"compilation: {exc}", compared_with=compared_with)
    compiled = compile_graphs(before, after, kinds=kinds, device_data=device_data,
                              purpose=CompilePurpose.DELTA_APPLY)
    delta, plan = compiled.delta, compiled.plan
    payload = plan.to_ani()
    summary = {
        # Not "changes": the ANI's result has a `changes` list, and this rides in the same object once sent.
        "change_count": len(delta.changes),
        "commands": sum(len(change["commands"]) for change in payload["changes"]),
        "devices": sorted({change["target"] for change in payload["changes"]}),
        "unrepresentable": [{"iri": feedback.short(item.iri), "why": feedback.plain(feedback.reason_text(item.why))}
                            for item in plan.unrepresentable[:UNREPRESENTABLE_SHOWN]],
        "compared_with": compared_with,
    }
    unrepresented = feedback.unsupported_predicates(delta.changes)
    extra = {"unrepresented_changed_predicates": unrepresented} if unrepresented else {}
    note = (f" The predicates {', '.join(unrepresented[:10])} changed in the graph, and the compiler writes no "
            "command for them." if unrepresented else "")

    def refused_edits() -> list[dict[str, Any]]:
        return feedback.explain_unrepresentable(plan.unrepresentable, delta.changes)

    if plan.unrepresentable and not payload["changes"]:
        return Refusal("compiler_refused", {"ok": False, "operation": APPLY_OPERATION, "applied": False,
                                            "dispatched": False, **_explained(
            f"Nothing was sent: every difference between the two graphs ({len(plan.unrepresentable)}) is one the "
            f"compiler cannot write as a device command.{note}",
            f"Nothing was sent: the compiler cannot turn your graph edits into device commands.{note} The problems:",
            refused_edits), **summary, **extra})
    if plan.unrepresentable:
        return Refusal("compiler_refused", {"ok": False, "operation": APPLY_OPERATION, "applied": False,
                                            "dispatched": False, **_explained(
            f"Nothing was sent: {len(plan.unrepresentable)} difference(s) cannot be written as device commands, and "
            "applying the rest would leave the network in a state neither graph describes.",
            "Nothing was sent: part of your graph edits cannot become device commands, and applying only the rest "
            "would leave the network in a state neither graph describes. The problems:",
            refused_edits), **summary, **extra})
    if not payload["changes"]:
        interfaces = feedback.interface_records(compiled.after)
        return Refusal("compiler_refused", {"ok": False, "operation": APPLY_OPERATION, "applied": False,
                                            "dispatched": False, **_explained(
            f"Nothing was sent: your graph differs from {compared_with} in nothing the compiler writes as a device "
            f"command.{note}",
            f"Nothing was sent: your graph edits compile to no device command.{note} Edit by edit:",
            lambda: feedback.explain_no_command(
                delta.changes, admin_evidence=compiled.evidence.get("admin_evidence"),
                mtu_evidence=compiled.evidence.get("mtu_evidence"), interfaces=interfaces)), **summary, **extra})
    try:
        # Before a dry run returns too: a preview the real call then rejects is worse than none.
        validate(payload)
    except ANIError as exc:
        return _refused("error", f"Nothing was sent: the compiled plan is not a legal ANI request: {exc}", **summary)
    assert_unchanged(initial)
    assert_unchanged(edited)
    payload_bytes, summary_bytes = _canonical(payload), _canonical(summary)
    return PreparedApply(payload_bytes, _sha256(payload_bytes), summary_bytes, _sha256(summary_bytes),
                         initial, edited)


def dispatch(prepared: PreparedApply, ani: Any, *, task: dict[str, Any] | None = None) -> dict[str, Any]:
    """Send exactly the prepared payload as one `update_config`, after checking both graphs again, and roll a
    half-applied transaction back. Returns the ANI's result with `graph_plan` (and `rollback`)."""
    payload, summary = prepared.payload(), prepared.summary()
    assert_unchanged(prepared.initial)
    assert_unchanged(prepared.edited)
    try:
        result = dict(ani.dispatch("update_config", payload, task=task or {}))
    except Exception as exc:  # noqa: BLE001 - answered as the ANI's failure; nothing says no device changed
        result = {"ok": False, "operation": "update_config", "changes": [], "indeterminate": True,
                  "error": f"{type(exc).__name__}: {exc}"[:600]}
    result["graph_plan"] = {"applied": result.get("ok") is True, **summary}
    if result.get("ok") is not True and result.get("dispatched") is not False:
        compensate(result, ani, task=task or {})
    return result


def compensate(result: dict[str, Any], ani: Any, *, task: dict[str, Any]) -> None:
    """Roll a half-applied plan back at once, so a failed apply leaves no third state.

    The ANI applies changes in order and stops at the first failure, keeping the compensation of those that landed.
    It is replayed only when the ANI holds a complete one for a determinate outcome: replaying compensation over a
    state nobody has read is worse than saying so. The rollback's result rides on the same answer (`rollback`).
    """
    plan = result.setdefault("graph_plan", {})
    changes = [change for change in result.get("changes") or [] if isinstance(change, dict)]
    failed = next((change for change in changes if (change.get("result") or {}).get("ok") is not True), None)
    if failed is not None and not result.get("error"):
        outcome = failed.get("result") or {}
        detail = str(outcome.get("stderr") or outcome.get("reason") or "no output").strip()
        result["error"] = (f"update_config failed on {failed.get('target')}: "
                           f"{' ; '.join(failed.get('commands') or [])!r}: {detail}"[:800])
    landed = sum(1 for change in changes if (change.get("result") or {}).get("ok") is True)
    transaction = result.get("transaction_id")
    skipped = ("no_transaction" if not transaction else "indeterminate" if result.get("indeterminate") else
               None if result.get("rollback_available") else
               "nothing_landed" if landed == 0 else "incomplete_compensation")
    if skipped is not None:
        plan.update(rolled_back=False, rollback_skipped=skipped)
        return
    try:
        rollback = dict(ani.dispatch("rollback_config", {"transaction_id": transaction}, task=task))
    except Exception as exc:  # noqa: BLE001 - the answer says the compensation failed
        rollback = {"ok": False, "operation": "rollback_config", "transaction_id": transaction, "changes": [],
                    "error": f"{type(exc).__name__}: {exc}"[:600]}
    result["rollback"] = rollback
    plan["rolled_back"] = rollback.get("ok") is True


__all__ = ["APPLY_COMPENSATION_SOURCE", "APPLY_OPERATION", "COMPARED_WITH", "COMPARED_WITH_REBUILT", "ApplyError",
           "PreparedApply", "Refusal", "SealedGraph", "assert_unchanged", "compensate", "dispatch", "prepare",
           "sealed_graph"]
