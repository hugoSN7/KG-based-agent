"""The working copy of the graph the model edits, and the graph it started from.

The graph built before the first turn (`first_directory`) shows the network with the fault the judge injected. It
is sealed (`seal`: the digest of each Turtle file) and never changed: it is what the compiler of the network compares
the model's graph with (`apply_graph`). The model's updates run on a copy in rdflib (`WorkingGraph`), the only place
an update is evaluated:

1. `trial` runs the parsed update on a copy and gives the graph it would leave and the triples it would add and
   remove (`Delta`); nothing is kept yet;
2. the subject checks that delta (`write_policy`, the structural gate);
3. `commit` keeps it: the graph is written to `<first_directory>.edit_NNN/graph.ttl` with the update (`update.rq`),
   the triples it added and removed (`delta.nt`) and a manifest, and GraphDB is loaded from that directory (the
   caller's `load`, `GraphDB.load`: emptied, sent, its size checked). When the load fails, the previous directory is
   loaded again and nothing is kept.

What the model's graph says that the first one does not is `pending`, node by node. Once an application changed the
network, the copy is sealed too (`sealed`): it takes no update, and the graph rebuilt from the devices becomes the
model's next copy, a new `WorkingGraph` whose first graph it is (the subject's `load_graph`).
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping

from rdflib import Graph, Literal, URIRef
from rdflib.namespace import OWL, RDF, RDFS, XSD

#: The namespaces an update writes by prefix: the graph's own, for `:`, or each prefix's (KG_sparql_simple's `d:`).
Names = str | Mapping[str, str]
#: A local name a prefixed name holds as it is (SPARQL's PN_LOCAL, in ASCII).
_LOCAL = re.compile(r"[A-Za-z0-9_:](?:(?:[A-Za-z0-9_.:-]|%[0-9A-Fa-f]{2})*(?:[A-Za-z0-9_:-]|%[0-9A-Fa-f]{2}))?")


def seal(directory: Path) -> dict[str, str]:
    """The digest of each Turtle file of `directory`, by name."""
    return {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in sorted(Path(directory).glob("*.ttl"))}


class SealBroken(RuntimeError):
    """A graph directory changed after it was sealed."""


def assert_sealed(directory: Path, expected: dict[str, str]) -> None:
    found = seal(directory)
    if found != expected:
        changed = sorted(set(found) ^ set(expected) | {name for name in found if expected.get(name) != found[name]})
        raise SealBroken(f"{directory} changed after it was sealed: {', '.join(changed)}")


def copy_graph(graph: Graph) -> Graph:
    copied = Graph()
    for prefix, namespace in graph.namespaces():
        copied.bind(prefix, namespace, override=True, replace=True)
    copied += graph
    return copied


@dataclass(frozen=True)
class Delta:
    """The triples a write adds and removes."""

    added: frozenset[tuple]
    removed: frozenset[tuple]

    @property
    def empty(self) -> bool:
        return not self.added and not self.removed

    @property
    def subjects(self) -> set[Any]:
        return {triple[0] for triple in self.added | self.removed}

    def size(self) -> int:
        return len(self.added) + len(self.removed)


def delta_between(before: Graph, after: Graph) -> Delta:
    old, new = set(before), set(after)
    return Delta(frozenset(new - old), frozenset(old - new))


def _term(term: Any, names: Names) -> str:
    if isinstance(term, URIRef):
        text = str(term)
        own = {"": names} if isinstance(names, str) else dict(names)
        for prefix, base in {**own, "rdf": str(RDF), "rdfs": str(RDFS), "owl": str(OWL), "xsd": str(XSD)}.items():
            if text.startswith(base) and _LOCAL.fullmatch(text[len(base):]):
                return f"{prefix}:{text[len(base):]}"
        return f"<{text}>"
    if isinstance(term, Literal) and term.datatype is not None:
        datatype = str(term.datatype)
        if datatype.startswith(str(XSD)):
            return f'"{term}"^^xsd:{datatype[len(str(XSD)):]}' if datatype != str(XSD.string) else Literal(str(term)).n3()
    return term.n3()


def triple_lines(triples: set[tuple] | frozenset[tuple], namespace: Names) -> list[str]:
    """Triples as an update writes them, one per line: `:node :predicate value .`, sorted."""
    return [f"{_term(s, namespace)} {_term(p, namespace)} {_term(o, namespace)} ." for s, p, o in sorted(triples)]


def triples_text(triples: set[tuple] | frozenset[tuple], namespace: Names) -> str:
    """Triples as an update writes them in a DATA block, sorted."""
    return " ".join(triple_lines(triples, namespace))


def undo_text(delta: Delta, namespace: Names) -> str:
    """The update that puts back what a write changed."""
    parts = []
    if delta.added:
        parts.append(f"DELETE DATA {{ {triples_text(delta.added, namespace)} }}")
    if delta.removed:
        parts.append(f"INSERT DATA {{ {triples_text(delta.removed, namespace)} }}")
    return " ;\n".join(parts)


def pending(initial: Graph, current: Graph, namespace: Names) -> list[dict[str, Any]]:
    """How the current graph differs from the first one, node by node: each node added, removed or modified, with
    the predicates that changed."""
    changes: dict[Any, dict[str, Any]] = {}
    for triple, side in [(triple, "added") for triple in set(current) - set(initial)] + \
                        [(triple, "removed") for triple in set(initial) - set(current)]:
        subject, predicate, _ = triple
        item = changes.setdefault(subject, {"predicates": set()})
        item["predicates"].add(predicate)
    rows = []
    for subject, item in sorted(changes.items(), key=lambda pair: str(pair[0])):
        in_before, in_after = (subject, None, None) in initial, (subject, None, None) in current
        change = "modified" if in_before and in_after else "added" if in_after else "removed"
        rows.append({"node": _term(subject, namespace), "change": change,
                     "predicates": sorted(_term(predicate, namespace) for predicate in item["predicates"])})
    return rows


def no_change_reason(prepared: Any, graph: Graph, namespace: Names) -> str:
    """Why an update that parsed changed nothing: its WHERE matched no solution, it matched some but each triple to
    insert was there and each to delete was not, or a DATA triple to delete is not in the graph (a value of another
    datatype is named)."""
    reasons = []
    for operation in prepared.algebra:
        if operation.name == "Modify":
            try:
                from rdflib.plugins.sparql.evaluate import evalPart
                from rdflib.plugins.sparql.sparql import QueryContext
                context = QueryContext(graph, initBindings={})  # as rdflib's evalUpdate sets it up
                context.prologue = operation.prologue
                solutions = sum(1 for _ in evalPart(context, operation.where))
            except Exception:  # noqa: BLE001 - rdflib's internal evaluation: the reason stays general
                solutions = None
            if solutions == 0:
                reasons.append("its WHERE matches nothing in the graph: check each pattern with execute_sparql_query "
                               "(an IRI, a label, a value's datatype)")
            elif solutions:
                reasons.append(f"its WHERE matches {solutions} solution(s), but each triple to insert is already in "
                               "the graph and each to delete is not")
        elif operation.name in ("DeleteData", "DeleteWhere"):
            for subject, predicate, obj in operation.triples:
                if operation.name == "DeleteData" and (subject, predicate, obj) not in graph:
                    near = [value for value in graph.objects(subject, predicate)
                            if isinstance(obj, Literal) and str(value) == str(obj)]
                    hint = (f": the graph holds {_term(subject, namespace)} {_term(predicate, namespace)} "
                            f"{_term(near[0], namespace)}, with its datatype" if near else "")
                    reasons.append(f"{_term(subject, namespace)} {_term(predicate, namespace)} {_term(obj, namespace)} "
                                   f"is not in the graph{hint}")
            if operation.name == "DeleteWhere":
                reasons.append("its pattern matches nothing in the graph")
        elif operation.name == "InsertData":
            reasons.append("each triple it inserts is already in the graph")
    return "; ".join(dict.fromkeys(reasons)) or "it changes no triple"


def _load(load: Callable[[Path, int], dict[str, Any]], directory: Path, expected: int) -> dict[str, Any]:
    """The store's record of loading `directory`; an exception becomes a failed load, so that the copy and the store
    never part."""
    try:
        record = load(directory, expected)
    except Exception as exc:  # noqa: BLE001 - the write is refused and the previous graph loaded again
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:400]}
    return record if isinstance(record, dict) else {"ok": False, "error": "the store gave no record of the load"}


@dataclass
class WorkingGraph:
    """The graph the episode started from (`initial`, in `initial_directory`, sealed) and the model's copy of it."""

    initial: Graph
    initial_directory: Path
    namespace: Names
    graph: Graph = field(init=False)
    directory: Path = field(init=False)
    version: int = 0
    sealed: bool = False
    initial_seal: dict[str, str] = field(default_factory=dict)
    seals: dict[int, dict[str, str]] = field(default_factory=dict)
    history: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.graph = copy_graph(self.initial)
        self.directory = Path(self.initial_directory)
        self.initial_seal = seal(self.initial_directory)

    def trial(self, prepared: Any) -> tuple[Graph, Delta]:
        """The graph the update would leave, and what it would add and remove. Nothing is kept."""
        after = copy_graph(self.graph)
        after.update(prepared)
        return after, delta_between(self.graph, after)

    def edit_directory(self, edit: int) -> Path:
        first = Path(self.initial_directory)
        return first.with_name(f"{first.name}.edit_{edit:03d}")

    def commit(self, after: Graph, delta: Delta, update: str, load: Callable[[Path, int], dict[str, Any]],
               metadata: dict[str, Any] | None = None) -> dict[str, Any]:
        """Keep a checked write: written to its edit directory, loaded into the store, and made the copy. When the
        load fails, the previous graph is loaded again and the write is not kept. Returns the load's record."""
        edit = self.version + 1
        directory = self.edit_directory(edit)
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "graph.ttl").write_text(after.serialize(format="turtle"), encoding="utf-8")
        (directory / "update.rq").write_text(update.rstrip() + "\n", encoding="utf-8")
        lines = [f"# added\n{triples_text(delta.added, self.namespace)}",
                 f"# removed\n{triples_text(delta.removed, self.namespace)}"]
        (directory / "delta.nt").write_text("\n".join(lines) + "\n", encoding="utf-8")
        (directory / "manifest.json").write_text(json.dumps({
            "role": "edited", "edit": edit, "parent": str(self.directory), "initial": str(self.initial_directory),
            "triples": len(after), "added": len(delta.added), "removed": len(delta.removed),
            "written_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), **(metadata or {})},
            indent=2) + "\n", encoding="utf-8")
        loaded = _load(load, directory, len(after))
        if not loaded.get("ok"):
            restored = _load(load, self.directory, len(self.graph))
            return {**loaded, "restored": restored.get("ok") is True, "directory": str(directory)}
        self.graph, self.directory, self.version = after, directory, edit
        self.seals[edit] = seal(directory)
        self.history.append({"edit": edit, "directory": str(directory), "triples": len(after),
                             "added": len(delta.added), "removed": len(delta.removed),
                             "nodes": len(delta.subjects), **(metadata or {})})
        return {**loaded, "directory": str(directory)}

    def pending(self) -> list[dict[str, Any]]:
        return pending(self.initial, self.graph, self.namespace)

    def check_seals(self) -> None:
        """The graph the episode started from and the model's last edit, unchanged since they were written."""
        assert_sealed(self.initial_directory, self.initial_seal)
        if self.version:
            assert_sealed(self.directory, self.seals[self.version])
