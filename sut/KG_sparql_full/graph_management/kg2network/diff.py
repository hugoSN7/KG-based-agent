"""Individual-level diff between two knowledge graphs.

Knows nothing about networking. It loads two graphs, groups triples by subject, and
reports which individuals were added, removed or modified. Which classes are worth
comparing is decided by `fact_kind`, which is Hugo's marker, not ours.
"""
from __future__ import annotations

from pathlib import Path

from rdflib import Graph, RDF, URIRef

from .model import BoundaryIssue, Change, ChangeKind, Delta, Individual

BASE_IRI = "http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#"
FACT_KIND = URIRef(BASE_IRI + "factKind")

#: Only `configuration` facts are compared. `observed` covers MAC and ARP tables, which
#: legitimately differ between two reads of the same network: a MAC table depends on the
#: traffic that went through, an ARP entry on a lease that expires. `deployment-default`
#: covers the OS and its version, which follow from how the lab was instantiated.
#: The marker is written by kg_generator/fact_kind.py; this reads it rather than
#: re-deriving the distinction from class names.
COMPARED_FACT_KINDS = frozenset({"configuration"})


def _short(iri: str) -> str:
    return iri.replace(BASE_IRI, ":") if iri.startswith(BASE_IRI) else iri


def load(source: Path) -> Graph:
    """Load a .ttl file, or every .ttl in a directory."""
    graph = Graph()
    if source.is_dir():
        files = sorted(source.glob("*.ttl"))
        if not files:
            raise ValueError(f"no .ttl file under {source}")
        for path in files:
            graph.parse(path, format="turtle")
    else:
        graph.parse(source, format="turtle")
    return graph


def _individuals(
        graph: Graph,
) -> tuple[dict[str, Individual], dict[str, tuple[str, frozenset[str]]]]:
    """Index the graph by subject. Returns (compared, ignored iri -> (reason, classes)).

    The ignored record carries the class set too: an ignored subject that keeps
    its reason but changes type (ARPEntry -> MACTableEntry, both observed) is a
    semantic transition the reason string alone would hide."""
    compared: dict[str, Individual] = {}
    ignored: dict[str, tuple[str, frozenset[str]]] = {}

    subjects = {s for s in graph.subjects() if isinstance(s, URIRef)}
    for subject in subjects:
        properties: dict[str, list[str]] = {}
        classes: set[str] = set()
        fact_kind: str | None = None

        for predicate, obj in graph.predicate_objects(subject):
            if predicate == RDF.type:
                classes.add(_short(str(obj)))
                continue
            key = _short(str(predicate))
            properties.setdefault(key, []).append(str(obj))
            if predicate == FACT_KIND:
                fact_kind = str(obj)

        if not classes:
            # A bare resource, not an individual -- but its exclusion must be
            # visible: an edit that dropped a node's types would otherwise vanish
            # from the comparison with no trace.
            ignored[_short(str(subject))] = ("no rdf:type", frozenset())
            continue

        # A node with no marker is compared: absence of the marker is a generator gap,
        # and silently skipping such nodes would hide exactly the facts it forgot to tag.
        if fact_kind is not None and fact_kind not in COMPARED_FACT_KINDS:
            ignored[_short(str(subject))] = (
                f"factKind {fact_kind!r}", frozenset(classes))
            continue

        compared[_short(str(subject))] = Individual(
            iri=_short(str(subject)),
            classes=frozenset(classes),
            properties={k: tuple(sorted(v)) for k, v in properties.items()},
        )
    return compared, ignored


def diff(before: Graph, after: Graph) -> Delta:
    """What changed from `before` to `after`, at the granularity of an individual."""
    old, ignored_old = _individuals(before)
    new, ignored_new = _individuals(after)

    # An individual tagged `observed` in one graph and untagged in the other lands in
    # `compared` on one side and `ignored` on the other. It is kept out of the changes
    # -- a marker that appears or disappears is not a network change an emitter should
    # realise -- but it must not vanish: the rest of the delta would dispatch while
    # this subject's edit evaporates. It is recorded as a boundary issue, which a
    # delta-apply compilation turns into a named refusal. Only a subject ignored on
    # BOTH sides (stable observed churn) is silently omitted.
    boundary: list[BoundaryIssue] = []
    for iri in sorted((set(old) & set(ignored_new))
                      | (set(new) & set(ignored_old))):
        before_state = ignored_old.get(iri, ("compared", frozenset()))[0]
        after_state = ignored_new.get(iri, ("compared", frozenset()))[0]
        boundary.append(BoundaryIssue(
            iri=iri, kind="disposition",
            detail=f"before: {before_state}; after: {after_state}"))
    # A subject ignored on BOTH sides is neutral only while its REASON held:
    # observed value churn stays silent, but `observed -> deployment-default`
    # (or losing every rdf:type while ignored) is a semantic transition the
    # comparison cannot judge and must not swallow.
    for iri in sorted(set(ignored_old) & set(ignored_new)):
        if ignored_old[iri] != ignored_new[iri]:
            old_reason, old_classes = ignored_old[iri]
            new_reason, new_classes = ignored_new[iri]
            what = (f"before: {old_reason} {sorted(old_classes)}; "
                    f"after: {new_reason} {sorted(new_classes)} (both ignored)")
            boundary.append(BoundaryIssue(
                iri=iri, kind="disposition", detail=what))

    ignored = set(ignored_old) | set(ignored_new)
    for iri in ignored:
        old.pop(iri, None)
        new.pop(iri, None)

    # rdf:type is not a property, so the property comparison below is blind to a
    # class transition -- yet the class set decides which emitter owns the subject,
    # whether it is structural, and how ownership resolves. Fail closed instead.
    for iri in sorted(set(old) & set(new)):
        if old[iri].classes != new[iri].classes:
            boundary.append(BoundaryIssue(
                iri=iri, kind="class",
                detail=(f"rdf:type changed: "
                        f"{sorted(old[iri].classes)} -> {sorted(new[iri].classes)}")))

    delta = Delta(ignored=sorted(ignored), boundary=boundary)

    # Removals are emitted before additions. The shipped generator embeds the next hop
    # in a route's IRI (`:Route_fw_default_10_0_0_0_16_10_255_255_2`), so repairing that
    # next hop re-keys the individual and shows up as one removal plus one addition of
    # the *same* underlying resource. Emitting the addition first would install the
    # repaired route and then delete it by prefix, leaving no route at all: a state worse
    # than the fault, reported as success. Deleting first costs a transient gap and ends
    # in the intended state.
    for iri in sorted(set(old) - set(new)):
        delta.changes.append(Change(ChangeKind.REMOVED, old[iri], None))
    for iri in sorted(set(new) - set(old)):
        delta.changes.append(Change(ChangeKind.ADDED, None, new[iri]))
    changed_iris = set()
    for iri in sorted(set(old) & set(new)):
        if old[iri].properties != new[iri].properties:
            delta.changes.append(Change(ChangeKind.MODIFIED, old[iri], new[iri]))
            changed_iris.add(iri)
    changed_iris |= (set(old) ^ set(new))

    # An individual whose own properties are identical can still render differently: a
    # firewall rule names its address object and the command carries the `:addr_prefix`
    # behind it, so changing that prefix changes the rule's configuration while leaving
    # the rule's triples untouched. Diffing individuals in isolation is blind to it, and
    # the delta path silently emitted nothing where the render path saw the difference.
    #
    # So a referent that changed pulls its referrers in. One hop is enough for the
    # ontology's shape (a command reads a literal one relation away, never a chain), and
    # a full transitive closure would drag in every route on a device whose chassis label
    # was corrected.
    already = {c.subject.iri for c in delta.changes}
    for iri in sorted(set(old) & set(new)):
        if iri in already:
            continue
        # Property values keep the full IRI while the index is keyed on the short form,
        # so both sides are shortened before they are compared.
        referents = {_short(v) for values in new[iri].properties.values() for v in values}
        if referents & changed_iris:
            delta.changes.append(Change(ChangeKind.MODIFIED, old[iri], new[iri]))

    return delta
