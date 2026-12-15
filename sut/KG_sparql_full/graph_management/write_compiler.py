"""What the compiler of the network would refuse of a write, said at the write rather than at the apply.

`apply_graph_to_network` compiles the graph built before the first turn against the model's last edit (`kg2network`)
once the repair is written. A fact the compiler cannot write was kept by every check of the write and refused only
there: in the campaign test_full_sparql_kg-20261211T133209Z (qwen3.5-9b) the model created a :MACAddress with
:attachTo, a fact the registry grants no class: six of the episode's seven applies were refused for it (the first for
a pool with no reservation), and the episode ended with nothing applied. The structural gate did not see it, rightly:
the ontology's shapes allow :attachTo on a :MACAddress. What the compiler can write is not a rule of the ontology.

What the compiler refuses without reading a device comes in two kinds, checked at each write:

- a CHANGE the compiler cannot account for: a changed fact the registry (`kg2network/registry.py`) neither represents,
  derives nor holds for metadata, and a subject the diff cannot judge (a factKind flip, a class changed). The registry
  says what an edit of a (class, predicate) becomes, so it judges a difference between two graphs, which no shape of
  one graph states (a fact deleted, a node re-keyed with its facts preserved): `audit` runs the compiler's own audit
  (`compile.audit_facts`) on the difference between the graph built before the first turn and the graph the write
  leaves, as the apply will;
- a GRAPH the compiler cannot write whatever the change (a DHCP pool with no reservation): a rule of one graph, in the
  compiler's shapes (`verifications/structural/shapes/compiler_baseV2.ttl`), which the structural gate checks with
  the ontology's.

The check is differential, as the gate is: a write is refused for the problems it adds to those of the graph before it
(`WriteCompiler.problems`). A problem the graph already had is not this write's to answer for. What depends on the
devices (a seat already occupied, a value the device no longer holds) is judged at the apply only.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from rdflib import Graph

from . import apply_feedback
from .kg2network.compile import audit_facts
from .kg2network.context import GraphContext
from .kg2network.diff import diff
from .write_policy import PolicyProblem

#: The kind a refused write is filed under, beside the write policy's.
KIND = "compiler"
#: Why a problem the compiler would raise at the apply refuses the write now.
WHY = ("Kept, this write would make apply_graph_to_network refuse the whole graph, and no device would get any of "
       "your changes.")


@dataclass(frozen=True)
class Audit:
    """What the compiler refuses of one graph against the graph built before the first turn, and the changes it read."""

    refused: tuple[Any, ...]
    changes: tuple[Any, ...]

    def keys(self) -> set[tuple[str, str]]:
        """What a refusal is the same as before by: its node and its reason."""
        return {(str(item.iri), str(item.why)) for item in self.refused}


def audit(initial: Graph, graph: Graph) -> Audit:
    """The compiler's audit of `graph` against `initial` (`compile.audit_facts`), without the devices: their kinds are
    unknown, which no fact the audit reads depends on."""
    delta = diff(initial, graph)
    return Audit(tuple(audit_facts(delta, GraphContext(graph, kinds={}))), tuple(delta.changes))


class WriteCompiler:
    """The audit of the graph the writes start from, and what each write adds to it."""

    def __init__(self, initial: Graph) -> None:
        self.initial = initial
        #: The last graphs audited, by identity: the graph a kept write leaves is the next write's graph before.
        self._audits: list[tuple[Graph, Audit]] = []
        #: Why the last audit could not be made, or None: a write is not refused for the audit's own failure.
        self.error: str | None = None

    def audit(self, graph: Graph) -> Audit:
        for known, result in self._audits:
            if known is graph:
                return result
        result = audit(self.initial, graph)
        self._audits = [*self._audits[-1:], (graph, result)]
        return result

    def problems(self, before: Graph, after: Graph) -> list[PolicyProblem]:
        """The problems the compiler would raise of `after` that it does not raise of `before`, stated as the apply
        states them (`apply_feedback.explain_unrepresentable`). Empty when the audit itself fails (`error`)."""
        try:
            known = self.audit(before).keys()
            found = self.audit(after)
            new = [item for item in found.refused if (str(item.iri), str(item.why)) not in known]
            if not new:
                self.error = None
                return []
            explained = apply_feedback.explain_unrepresentable(new, found.changes)
        except Exception as exc:  # noqa: BLE001 - the audit may fail; the write is not refused for it
            self.error = f"{type(exc).__name__}: {exc}"[:300]
            return []
        self.error = None
        problems = []
        for problem in explained:
            nodes = tuple(problem["nodes"])
            shown = ", ".join(nodes[:4]) + (" ..." if len(nodes) > 4 else "")
            problems.append(PolicyProblem(KIND, f"{shown}: {problem['problem']}", nodes))
        last = problems[-1]
        problems[-1] = PolicyProblem(last.kind, f"{last.message} {WHY}", last.nodes)
        return problems
