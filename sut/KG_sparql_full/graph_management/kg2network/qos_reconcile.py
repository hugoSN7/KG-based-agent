"""Reconcile Linux HTB classes by complete native-seat projections.

The RDF individual is provenance, not native identity.  Several individuals may name
one ``tc class`` and an agent may re-key an unchanged rule, so both complete graphs are
projected to ``(target, interface, classid)`` before any command is rendered.

Leaf and derived root-class seats have usable identities. A Discriminant proves
``(interface, prefix, flowid)`` but does not carry the u32 filter preference or handle
needed for a general exact delete and rollback. Classifier changes are therefore
refused except for one bounded lifecycle: adding exactly one classifier to a proven-
empty complete filter inventory. In particular ``:setPriority`` is the HTB *class*
``prio`` value; it is never borrowed as a filter preference.
"""
from __future__ import annotations

import ipaddress
import re
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from rdflib import Literal, RDF, RDFS, URIRef

from .backends import backend_for
from .context import GraphContext, _expand, _short
from .diff import _individuals
from .emitters.qos import (ACTIVATED_L2, ACTIVATED_L3, CIRCUIT,
                           CIRCUIT_CEILING, CLASS as QOS_CLASS,
                           CLASS_CEILING, DISCRIMINANT, PRIORITY,
                           TRANSMIT_RATE)
from .model import (Change, ChangeKind, Delta, NativeCommit, NativeMutation,
                    NativeSeat, Unrepresentable)
from .order import QOS

L2_INTERFACE = ":L2Interface"
L3_INTERFACE = ":L3Interface"
TRANSMIT_RATE_CLASS = ":TransmitRate"
SHAPING_RATE_CLASS = ":ShapingRate"
PRIORITY_CLASS = ":Priority"
DISCRIMINANT_CLASS = ":Discriminant"
RATE_VALUE = ":rateValue"
DISC_PREFIX = ":disc_source_prefix"
DISC_DSCP = ":disc_dscp"
DISC_APPLICATION = ":disc_application"
DISC_PREFERENCE = ":disc_filter_preference"

# A source class must remain until its target class has landed.  Reversing ANI change
# groups then restores the source before withdrawing the target.
QOS_RELEASE = QOS + 1

_CLASSID = re.compile(r"[0-9a-fA-F]+:[0-9a-fA-F]+\Z")
_RATE = re.compile(
    r"(?P<number>(?:0|[1-9][0-9]*)(?:\.[0-9]+)?)(?P<unit>[KMGTkmgt]?[Bb]it)\Z")
_PRIORITY = re.compile(r"[0-9]+\Z")
_RATE_MULTIPLIER = {
    "bit": Decimal(1),
    "kbit": Decimal(1000),
    "mbit": Decimal(1000) ** 2,
    "gbit": Decimal(1000) ** 3,
    "tbit": Decimal(1000) ** 4,
}

# A filter preference is native identity, not the HTB class priority carried by
# ``:setPriority``.  In the one lifecycle this module can currently prove safe -- one
# classifier added to an interface whose complete filter inventory is empty -- the
# compiler allocates the first preference band itself.  It can then undo the add by
# deleting that band without touching pre-existing state, because the evidence proved
# there was none.
_FIRST_FILTER_PREFERENCE = "1"


@dataclass(frozen=True, order=True)
class QoSSeat:
    target: str
    interface: str
    classid: str


@dataclass(frozen=True)
class QoSValue:
    parent: str
    rate: str
    ceil: str
    priority: str | None


@dataclass(frozen=True, order=True)
class QoSInterfaceSeat:
    target: str
    interface: str


@dataclass(frozen=True)
class QoSClassNativeValue:
    """One complete row from ``tc class show``.

    ``effective_options`` is the observed token sequence, including output-only
    metadata. ``carried_options`` is the replay-safe subset which must accompany a
    modelled class replacement (notably HTB burst/cburst). ``exact`` is false when
    the row proves occupancy but cannot be reconstructed without guessing.
    """

    classid: str
    kind: str
    parent: str | None
    value: QoSValue | None
    root_value: RootValue | None = None
    effective_options: tuple[str, ...] = ()
    carried_options: tuple[str, ...] = ()
    exact: bool = False
    raw: str = ""
    ordinal: int = 0


@dataclass(frozen=True)
class QoSQdiscNativeValue:
    kind: str
    handle: str
    parent: str | None
    default_classid: str | None
    effective_options: tuple[str, ...]
    raw: str
    ordinal: int


@dataclass(frozen=True)
class QoSFilterNativeValue:
    parent: str | None
    protocol: str | None
    preference: str | None
    #: The tc chain the row was printed under.  Two chains carry independent
    #: preference numbering, so a band is only identified with it.
    chain: str | None
    handle: str | None
    order: str | None
    flowid: str | None
    lines: tuple[str, ...]
    ordinal: int
    #: The IPv4 source prefix a u32 `match <value>/<mask> at 12` line encodes, None
    #: when the filter matches on something else: what the graph's
    #: :disc_source_prefix states, read back from the device.
    source_prefix: str | None = None


@dataclass(frozen=True)
class QoSInterfaceNativeValue:
    """Complete ordered tc snapshot for one Linux interface."""

    qdiscs: tuple[QoSQdiscNativeValue, ...]
    classes: tuple[QoSClassNativeValue, ...]
    filters: tuple[QoSFilterNativeValue, ...]


@dataclass(frozen=True)
class QoSNativeEvidence:
    """Authoritative candidate seats; an absent key means unknown, not vacant."""

    classes: dict[QoSSeat, QoSClassNativeValue | None]
    roots: dict[RootSeat, QoSClassNativeValue | None]
    interfaces: dict[QoSInterfaceSeat, QoSInterfaceNativeValue]

    def __init__(
            self,
            classes: dict[QoSSeat, QoSClassNativeValue | None] | None = None,
            roots: dict[RootSeat, QoSClassNativeValue | None] | None = None,
            interfaces: dict[QoSInterfaceSeat, QoSInterfaceNativeValue] | None = None,
            ) -> None:
        object.__setattr__(self, "classes", classes or {})
        object.__setattr__(self, "roots", roots or {})
        object.__setattr__(self, "interfaces", interfaces or {})


@dataclass(frozen=True, order=True)
class Classifier:
    # Target scopes the otherwise native (interface, prefix, flowid) tuple.  Two
    # endpoints may use the same interface spelling; moving between them still moves
    # a filter and cannot be mistaken for an unchanged classifier.
    target: str
    interface: str
    prefix: str
    flowid: str
    #: The u32 preference band the graph names for this filter, "" when it names
    #: none. A named band is the filter's native seat: it is what `tc filter del ...
    #: pref N` addresses, so the graph carrying it is what makes an exact rollback
    #: of one classifier possible beside other filters.
    preference: str = ""


@dataclass(frozen=True, order=True)
class RootSeat:
    target: str
    interface: str
    classid: str


@dataclass(frozen=True)
class RootValue:
    rate: str
    ceiling: str | None


@dataclass(frozen=True)
class QoSRecord:
    owner: str
    classes: tuple[str, ...]
    seat: QoSSeat
    value: QoSValue
    classifier: Classifier | None
    root_seat: RootSeat
    root_value: RootValue


@dataclass(frozen=True)
class ProjectionIssue:
    owner: str
    classes: tuple[str, ...]
    why: str


@dataclass
class Projection:
    records: dict[str, QoSRecord]
    issues: list[ProjectionIssue]


@dataclass(frozen=True)
class MergedClass:
    seat: QoSSeat
    value: QoSValue
    owners: frozenset[str]


@dataclass(frozen=True)
class MergedRoot:
    seat: RootSeat
    value: RootValue
    owners: frozenset[str]


@dataclass(frozen=True)
class ProjectionConflict:
    seat: QoSSeat | RootSeat
    claims: tuple[QoSRecord, ...]


@dataclass
class QoSReconciliation:
    handled: set[str]
    mutations: list[NativeMutation]
    commits: list[NativeCommit]
    unrepresentable: list[Unrepresentable]


def _terms(ctx: GraphContext, owner: str, predicate: str) -> tuple:
    return tuple(sorted(
        ctx.graph.objects(_expand(owner), _expand(predicate)),
        key=lambda term: (str(term), type(term).__name__),
    ))


def _one_term(ctx: GraphContext, owner: str, predicate: str, *,
              required: bool) -> object | None:
    values = _terms(ctx, owner, predicate)
    minimum = "exactly one" if required else "at most one"
    if len(values) > 1 or (required and not values):
        raise ValueError(
            f"{owner} states {len(values)} {predicate} values; one HTB leaf "
            f"requires {minimum}")
    return values[0] if values else None


def _one_label(resource: URIRef, owner: str, what: str,
               ctx: GraphContext) -> str:
    labels = tuple(ctx.graph.objects(resource, RDFS.label))
    if len(labels) != 1 or not isinstance(labels[0], Literal):
        raise ValueError(
            f"{_short(str(resource))} states {len(labels)} literal labels; its "
            f"{what} is ambiguous")
    return str(labels[0])


def _typed_resource(term: object, owner: str, predicate: str,
                    expected_class: str, ctx: GraphContext) -> URIRef:
    if not isinstance(term, URIRef):
        raise ValueError(
            f"{owner} carries a non-resource {predicate} reference")
    if (term, RDF.type, _expand(expected_class)) not in ctx.graph:
        raise ValueError(
            f"{owner} points {predicate} at {_short(str(term))}, which is not a "
            f"{expected_class}")
    return term


def _normal_rate(text: str, owner: str, what: str) -> tuple[str, Decimal]:
    match = _RATE.fullmatch(text)
    if match is None:
        raise ValueError(
            f"{owner} carries {text!r} as {what}; expected a positive tc rate")
    try:
        number = Decimal(match.group("number"))
    except InvalidOperation as exc:  # defensive; the regular expression is narrower
        raise ValueError(f"{owner} carries invalid {what} {text!r}") from exc
    if number <= 0:
        raise ValueError(f"{owner} carries non-positive {what} {text!r}")
    unit = match.group("unit").lower()
    canonical_number = format(number.normalize(), "f")
    return f"{canonical_number}{unit}", number * _RATE_MULTIPLIER[unit]


def _normal_priority(text: str, owner: str) -> str | None:
    if text.upper() == "N/A":
        return None
    if _PRIORITY.fullmatch(text) is None:
        raise ValueError(
            f"{owner} carries {text!r} as class priority; expected an unsigned "
            "integer")
    return str(int(text, 10))


def _referenced_text(term: object, owner: str, predicate: str,
                     expected_class: str, ctx: GraphContext, *,
                     rate: bool) -> str:
    if isinstance(term, Literal):
        return str(term)
    resource = _typed_resource(term, owner, predicate, expected_class, ctx)
    if rate:
        values = tuple(ctx.graph.objects(resource, _expand(RATE_VALUE)))
        if len(values) > 1:
            raise ValueError(
                f"{_short(str(resource))} states {len(values)} {RATE_VALUE} values; "
                "the enforced rate is ambiguous")
        if values:
            if not isinstance(values[0], Literal):
                raise ValueError(
                    f"{_short(str(resource))} carries a non-literal {RATE_VALUE}")
            return str(values[0])
    return _one_label(resource, owner, "value", ctx)


def _rate_value(ctx: GraphContext, owner: str, predicate: str,
                expected_class: str, *, required: bool) -> tuple[str, Decimal] | None:
    term = _one_term(ctx, owner, predicate, required=required)
    if term is None:
        return None
    text = _referenced_text(
        term, owner, predicate, expected_class, ctx, rate=True)
    if text.upper() == "N/A":
        if required:
            raise ValueError(f"{owner} states no usable {predicate} value")
        return None
    return _normal_rate(text, owner, predicate)


def _priority_value(ctx: GraphContext, owner: str) -> str | None:
    term = _one_term(ctx, owner, PRIORITY, required=False)
    if term is None:
        return None
    text = _referenced_text(
        term, owner, PRIORITY, PRIORITY_CLASS, ctx, rate=False)
    return _normal_priority(text, owner)


def _classid(owner: str, ctx: GraphContext) -> str:
    resource = _expand(owner)
    text = _one_label(resource, owner, "classid", ctx)
    if _CLASSID.fullmatch(text) is None:
        raise ValueError(
            f"{owner} label {text!r} is not a hexadecimal tc classid")
    major, minor = (int(part, 16) for part in text.split(":", 1))
    if not (1 <= major <= 0xffff and 1 <= minor <= 0xffff):
        raise ValueError(
            f"{owner} classid {text!r} is outside the non-zero 16-bit tc "
            "major/minor range")
    canonical = f"{major:x}:{minor:x}"
    if minor == 1:
        raise ValueError(
            f"{owner} names root class {canonical}; this reconciler handles leaf "
            "classes only")
    return canonical


def _attachment(owner: str, ctx: GraphContext) -> tuple[str, str]:
    links: list[tuple[str, object, str]] = []
    for predicate, expected in (
            (ACTIVATED_L2, L2_INTERFACE), (ACTIVATED_L3, L3_INTERFACE)):
        links.extend((predicate, term, expected)
                     for term in _terms(ctx, owner, predicate))
    if len(links) != 1:
        raise ValueError(
            f"{owner} states {len(links)} L2/L3 activation targets; one tc class "
            "requires exactly one")
    predicate, term, expected = links[0]
    interface = _typed_resource(term, owner, predicate, expected, ctx)
    label = _one_label(interface, owner, "native interface name", ctx)
    if not ctx.is_interface_name(label):
        raise ValueError(
            f"{_short(str(interface))} is named unsafe interface {label!r}")
    target = ctx.device_of(_short(str(interface)))
    if target is None:
        raise ValueError(f"no device owns {_short(str(interface))}")
    owner_target = ctx.device_of(owner)
    if owner_target != target:
        raise ValueError(
            f"{owner} resolves to {owner_target or 'no device'}, but its activation "
            f"interface belongs to {target}")
    kind = ctx.kind_of(target)
    if kind != "linux":
        raise ValueError(
            f"HTB class reconciliation is supported only on Linux, not {kind!r}")
    if backend_for(kind) is None:
        raise ValueError(f"no backend for platform {kind!r}")
    return target, label


def _classifier(owner: str, target: str, interface: str, classid: str,
                ctx: GraphContext) -> Classifier | None:
    term = _one_term(ctx, owner, DISCRIMINANT, required=False)
    if term is None:
        return None
    resource = _typed_resource(
        term, owner, DISCRIMINANT, DISCRIMINANT_CLASS, ctx)
    for predicate in (DISC_DSCP, DISC_APPLICATION):
        values = tuple(ctx.graph.objects(resource, _expand(predicate)))
        if len(values) > 1:
            raise ValueError(
                f"{_short(str(resource))} states {len(values)} {predicate} values")
        if values and str(values[0]).upper() != "N/A":
            raise ValueError(
                f"{owner} uses unsupported classifier field {predicate}; the Linux "
                "backend models only an IPv4 source prefix")
    values = tuple(ctx.graph.objects(resource, _expand(DISC_PREFIX)))
    if len(values) > 1:
        raise ValueError(
            f"{_short(str(resource))} states {len(values)} {DISC_PREFIX} values; "
            "the classifier match is ambiguous")
    if not values:
        return None
    if not isinstance(values[0], Literal):
        raise ValueError(
            f"{_short(str(resource))} carries a non-literal {DISC_PREFIX}")
    text = str(values[0])
    if text.upper() in {"N/A", "DEFAULT"}:
        return None
    try:
        prefix = ipaddress.ip_network(text, strict=False)
    except ValueError as exc:
        raise ValueError(
            f"{owner} carries invalid classifier prefix {text!r}") from exc
    if prefix.version != 4:
        raise ValueError(
            f"{owner} classifier {prefix} is not an IPv4 source prefix")
    bands = tuple(ctx.graph.objects(resource, _expand(DISC_PREFERENCE)))
    if len(bands) > 1:
        raise ValueError(
            f"{_short(str(resource))} states {len(bands)} {DISC_PREFERENCE} values")
    preference = ""
    if bands and str(bands[0]).upper() != "N/A":
        text = str(bands[0])
        # A tc preference is a 16-bit band, exactly like the classid fields
        # ``_classid`` bounds.  Above it iproute2 refuses the command outright
        # ("invalid priority value"), so a band this compiler could never write is
        # named here rather than compiled into a line the device rejects.
        if not text.isdecimal() or not 1 <= int(text) <= 0xffff:
            raise ValueError(
                f"{owner} carries a tc filter preference {text!r} outside the "
                "1..65535 band range tc accepts")
        preference = str(int(text))
    return Classifier(target, interface, str(prefix), classid, preference)


def _record(individual, ctx: GraphContext) -> QoSRecord:
    owner = individual.iri
    classes = tuple(sorted(individual.classes))
    target, interface = _attachment(owner, ctx)
    classid = _classid(owner, ctx)
    major = classid.split(":", 1)[0]
    parent = f"{major}:1"

    rate = _rate_value(
        ctx, owner, TRANSMIT_RATE, TRANSMIT_RATE_CLASS, required=True)
    assert rate is not None
    circuit = _rate_value(
        ctx, owner, CIRCUIT, SHAPING_RATE_CLASS, required=True)
    assert circuit is not None
    class_ceiling = _rate_value(
        ctx, owner, CLASS_CEILING, SHAPING_RATE_CLASS, required=False)
    ceiling = class_ceiling or circuit
    if rate[1] > ceiling[1]:
        raise ValueError(
            f"{owner} guarantee {rate[0]} exceeds its class ceiling {ceiling[0]}")
    circuit_ceiling = _rate_value(
        ctx, owner, CIRCUIT_CEILING, SHAPING_RATE_CLASS, required=False)
    root_ceiling = circuit_ceiling or circuit
    if circuit[1] > root_ceiling[1]:
        raise ValueError(
            f"{owner} circuit rate {circuit[0]} exceeds its circuit ceiling "
            f"{root_ceiling[0]}")
    if ceiling[1] > root_ceiling[1]:
        raise ValueError(
            f"{owner} class ceiling {ceiling[0]} exceeds its root ceiling "
            f"{root_ceiling[0]}")
    priority = _priority_value(ctx, owner)

    return QoSRecord(
        owner=owner,
        classes=classes,
        seat=QoSSeat(target, interface, classid),
        value=QoSValue(parent, rate[0], ceiling[0], priority),
        classifier=_classifier(owner, target, interface, classid, ctx),
        root_seat=RootSeat(target, interface, parent),
        root_value=RootValue(
            circuit[0], circuit_ceiling[0] if circuit_ceiling else None),
    )


def _issue_devices(issue: ProjectionIssue, *contexts: GraphContext) -> set[str | None]:
    """Every device a rule that failed to project could sit on: its own and those of
    the interfaces it activates on. None stands for one no context can say, including
    an inventory that names more than one device."""
    devices: set[str | None] = set()
    for ctx in contexts:
        try:
            devices.add(ctx.device_of(issue.owner))
        except ValueError:
            devices.add(None)
        for predicate in (ACTIVATED_L2, ACTIVATED_L3):
            for term in _terms(ctx, issue.owner, predicate):
                try:
                    devices.add(ctx.device_of(_short(str(term))))
                except ValueError:
                    devices.add(None)
    return devices or {None}


def _project(ctx: GraphContext) -> Projection:
    individuals, _ignored = _individuals(ctx.graph)
    records: dict[str, QoSRecord] = {}
    issues: list[ProjectionIssue] = []
    for iri, individual in sorted(individuals.items()):
        if QOS_CLASS not in individual.classes:
            continue
        try:
            records[iri] = _record(individual, ctx)
        except Exception as exc:
            issues.append(ProjectionIssue(
                iri, tuple(sorted(individual.classes)),
                f"{type(exc).__name__}: {exc}"))
    return Projection(records, issues)


def _effective_records(old: Projection, new: Projection,
                       handled: set[str]) -> dict[str, QoSRecord]:
    records = dict(new.records)
    # An observed/class-projection transition is outside the delta authority.  Its
    # source native claimant remains active even if the target projection lost it.
    for owner, record in old.records.items():
        if owner not in handled:
            records[owner] = record
    return records


def _reduce_classes(records: dict[str, QoSRecord]) -> tuple[
        dict[QoSSeat, MergedClass], list[ProjectionConflict]]:
    grouped: dict[QoSSeat, list[QoSRecord]] = defaultdict(list)
    for record in records.values():
        grouped[record.seat].append(record)
    merged: dict[QoSSeat, MergedClass] = {}
    conflicts: list[ProjectionConflict] = []
    for seat, claims in sorted(grouped.items()):
        values = {claim.value for claim in claims}
        if len(values) != 1:
            conflicts.append(ProjectionConflict(seat, tuple(claims)))
            continue
        merged[seat] = MergedClass(
            seat, next(iter(values)),
            frozenset(claim.owner for claim in claims))
    return merged, conflicts


def _reduce_roots(records: dict[str, QoSRecord]) -> tuple[
        dict[RootSeat, MergedRoot], list[ProjectionConflict]]:
    grouped: dict[RootSeat, list[QoSRecord]] = defaultdict(list)
    for record in records.values():
        grouped[record.root_seat].append(record)
    merged: dict[RootSeat, MergedRoot] = {}
    conflicts: list[ProjectionConflict] = []
    for seat, claims in sorted(grouped.items()):
        values = {claim.root_value for claim in claims}
        if len(values) != 1:
            conflicts.append(ProjectionConflict(seat, tuple(claims)))
            continue
        merged[seat] = MergedRoot(
            seat, next(iter(values)),
            frozenset(claim.owner for claim in claims))
    return merged, conflicts


def _classifiers(records: dict[str, QoSRecord]) -> dict[
        Classifier, frozenset[str]]:
    grouped: dict[Classifier, set[str]] = defaultdict(set)
    for record in records.values():
        if record.classifier is not None:
            grouped[record.classifier].add(record.owner)
    return {classifier: frozenset(owners)
            for classifier, owners in sorted(grouped.items())}


def _unrepresentable(change_by_iri: dict[str, Change], owner: str,
                     classes: tuple[str, ...], why: str) -> Unrepresentable:
    change = change_by_iri.get(owner)
    return Unrepresentable(
        iri=owner,
        classes=(tuple(sorted(change.subject.classes)) if change else classes),
        kind=(change.kind.value if change else "modified"),
        why=why,
    )


def _owner_native_noop(owner: str, old: Projection,
                       effective: dict[str, QoSRecord],
                       before: dict[QoSSeat, MergedClass],
                       after: dict[QoSSeat, MergedClass]) -> bool:
    seats = set()
    for record in (old.records.get(owner), effective.get(owner)):
        if record is not None:
            seats.add(record.seat)
    return all(
        seat in before and seat in after
        and before[seat].value == after[seat].value
        for seat in seats
    )


def _mutation(seat: QoSSeat, old: MergedClass | None,
              new: MergedClass | None, ctx: GraphContext,
              native: QoSClassNativeValue | None = None) -> NativeMutation:
    backend = backend_for(ctx.kind_of(seat.target))
    if backend is None or ctx.kind_of(seat.target) != "linux":
        raise ValueError(f"no Linux QoS backend for {seat.target}")

    def install(value: QoSValue, preserve: QoSClassNativeValue | None = None
                ) -> str:
        line = backend.qos_class(
            interface=seat.interface, classid=seat.classid,
            parent=value.parent, rate=value.rate, ceil=value.ceil,
            priority=value.priority)
        if preserve is not None and preserve.carried_options:
            line += " " + " ".join(preserve.carried_options)
        return line

    delete = backend.delete_qos_class(
        interface=seat.interface, classid=seat.classid)
    if old is None:
        assert new is not None
        forward, rollback = install(new.value), delete
        owners = new.owners
        reason = f"install HTB leaf class {seat.classid} on {seat.interface}"
        order = QOS
    elif new is None:
        assert native is not None and native.value is not None
        forward, rollback = delete, install(native.value, native)
        owners = old.owners
        reason = f"release HTB leaf class {seat.classid} on {seat.interface}"
        order = QOS_RELEASE
    else:
        assert native is not None and native.value is not None
        forward = install(new.value, native)
        rollback = install(native.value, native)
        owners = old.owners | new.owners
        reason = f"replace the complete HTB leaf class {seat.classid} on {seat.interface}"
        order = QOS
    return NativeMutation(
        target=seat.target,
        seat=NativeSeat("qos-class", (seat.interface, seat.classid)),
        forward=(forward,), rollback=(rollback,), reason=reason, order=order,
        provenance=owners,
    )


def _effective_root(value: RootValue) -> RootValue:
    return RootValue(value.rate, value.ceiling or value.rate)


def _root_mutation(seat: RootSeat, old: MergedRoot, new: MergedRoot,
                   native: QoSClassNativeValue,
                   ctx: GraphContext) -> NativeMutation:
    backend = backend_for(ctx.kind_of(seat.target))
    if backend is None or ctx.kind_of(seat.target) != "linux":
        raise ValueError(f"no Linux QoS backend for {seat.target}")
    assert native.root_value is not None
    parent = seat.classid.split(":", 1)[0] + ":"

    def install(value: RootValue) -> str:
        effective = _effective_root(value)
        line = backend.qos_class(
            interface=seat.interface, classid=seat.classid,
            parent=parent, rate=effective.rate, ceil=effective.ceiling,
            priority=None)
        if native.carried_options:
            line += " " + " ".join(native.carried_options)
        return line

    return NativeMutation(
        target=seat.target,
        seat=NativeSeat("qos-root-class", (seat.interface, seat.classid)),
        forward=(install(new.value),),
        rollback=(install(native.root_value),),
        reason=(f"replace the complete HTB root class {seat.classid} on "
                f"{seat.interface}"),
        order=QOS,
        provenance=old.owners | new.owners,
    )


def _classifier_addition_mutation(
        classifier: Classifier, owners: frozenset[str], ctx: GraphContext,
        ) -> NativeMutation:
    """Install one u32 classifier in a compiler-owned, previously empty band."""
    backend = backend_for(ctx.kind_of(classifier.target))
    if backend is None or ctx.kind_of(classifier.target) != "linux":
        raise ValueError(f"no Linux QoS backend for {classifier.target}")
    major = classifier.flowid.split(":", 1)[0]
    parent = f"{major}:"
    preference = _FIRST_FILTER_PREFERENCE
    return NativeMutation(
        target=classifier.target,
        # The rollback command addresses the whole preference band, so that band --
        # rather than the RDF discriminant or the auto-assigned u32 handle -- is the
        # indivisible native seat.
        seat=NativeSeat(
            "qos-filter-band",
            (classifier.interface, parent, "ip", preference, "u32"),
        ),
        forward=(backend.qos_filter(
            interface=classifier.interface, handle=major,
            priority=preference, prefix=classifier.prefix,
            classid=classifier.flowid),),
        rollback=(backend.delete_qos_filter(
            interface=classifier.interface, handle=major,
            priority=preference, classid=classifier.flowid),),
        reason=(f"install IPv4 source classifier for {classifier.flowid} on "
                f"{classifier.interface} in proven-empty filter preference band "
                f"{preference}"),
        order=QOS,
        provenance=owners,
    )


#: What an individual a QoS rule points at may change without touching the rule:
#: an interface's administrative state is part of no shaping configuration.
#: Interface facts a tc class does not depend on: the class hangs off the interface's
#: NAME, so its admin state, its MTU, its address and the subnet restating it, its zone
#: and its VLAN membership and mode can all move under an unchanged rule without
#: reaching it.
_SHAPING_NEUTRAL_PREDICATES = frozenset({
    ":interfaceAdminStatus", ":interfaceMtu", ":interfaceAddress", ":interfaceInSubnet",
    ":interfacePartOfZone", ":accessVlan", ":trunkAllowedVlan", ":interfaceMode",
})
_VYOS_KINDS = frozenset({"vyos", "vyosnetworks_vyos"})


def _shaping_neutral(change_by_iri: dict[str, Change], owner: str,
                     ctx: GraphContext | None = None) -> bool:
    """Whether ``diff`` pulled this rule in for a referent's change that shapes nothing.

    The rule's own triples are identical on both sides, and every individual it
    points at that changed is an interface whose administrative state alone moved --
    the referrer pull-in of ``diff`` at work, nothing to render. A QoS rule of a vif
    whose admin state an agent restores is the case: on VyOS this reconciler cannot
    write QoS at all, and refusing the rule refused the interface's repair with it.

    On VyOS (given ``ctx``, the target graph) the vif itself may appear or go: a shaper
    class matches the VLAN tag (`match CORP vif 200`), so it holds whether the vif
    exists or not, and the generator names the vif from the class either way. Creating
    the vif of a VLAN whose class is already there refused the vif with the rule.
    """
    change = change_by_iri[owner]
    if (change.kind is not ChangeKind.MODIFIED or change.before is None
            or change.after is None
            or change.before.properties != change.after.properties
            or change.before.classes != change.after.classes):
        return False
    referents = {_short(value) for values in change.after.properties.values()
                 for value in values}
    moved = [change_by_iri[iri] for iri in sorted(referents) if iri in change_by_iri]

    def vif_lifecycle(referent: Change) -> bool:
        side = referent.after or referent.before
        if (ctx is None or referent.kind is ChangeKind.MODIFIED or side is None
                or L3_INTERFACE not in side.classes):
            return False
        labels = side.values(str(RDFS.label))
        target = ctx.device_of(owner)
        return (len(labels) == 1 and "." in str(labels[0]) and target is not None
                and ctx.kind_of(target) in _VYOS_KINDS)

    return bool(moved) and all(
        (referent.kind is ChangeKind.MODIFIED
         and referent.changed_predicates <= _SHAPING_NEUTRAL_PREDICATES)
        or vif_lifecycle(referent)
        for referent in moved)


def reconcile_qos(delta: Delta, ctx_before: GraphContext,
                  ctx_after: GraphContext,
                  evidence: QoSNativeEvidence | None = None,
                  ) -> QoSReconciliation:
    """Return exact Linux leaf/root-class mutations for a real graph pair."""
    evidence = evidence or QoSNativeEvidence()
    change_by_iri = {change.subject.iri: change for change in delta.changes}
    handled = {
        iri for iri, change in change_by_iri.items()
        if QOS_CLASS in ((change.before.classes if change.before else frozenset())
                         | (change.after.classes if change.after else frozenset()))
    }
    # Claimed with nothing to emit: see _shaping_neutral.
    neutral = {owner for owner in handled
               if _shaping_neutral(change_by_iri, owner, ctx_after)}
    handled -= neutral
    if not handled or ctx_before is ctx_after:
        return QoSReconciliation(neutral, [], [], [])

    old, new = _project(ctx_before), _project(ctx_after)
    effective = _effective_records(old, new, handled)
    before, old_conflicts = _reduce_classes(old.records)
    after, new_conflicts = _reduce_classes(effective)
    old_roots, old_root_conflicts = _reduce_roots(old.records)
    new_roots, new_root_conflicts = _reduce_roots(effective)
    old_classifiers = _classifiers(old.records)
    new_classifiers = _classifiers(effective)

    def discriminant_only_addition(
            owner: str, classifier: Classifier) -> str | None:
        """Whether only an existing Discriminant gained ``disc_source_prefix``.

        ``diff`` pulls an unchanged QoSRule in as the one-hop referrer of its changed
        Discriminant.  Claim that closure change here, but do not widen the new filter
        lifecycle to a rule creation, attachment move, class change, or classifier
        replacement.
        """
        source = old.records.get(owner)
        target = new.records.get(owner)
        if source is None or target is None:
            return None
        if (source.seat != target.seat or source.value != target.value
                or source.root_seat != target.root_seat
                or source.root_value != target.root_value
                or source.classifier is not None
                or target.classifier != classifier):
            return None

        rule_change = change_by_iri.get(owner)
        if (rule_change is None or rule_change.kind is not ChangeKind.MODIFIED
                or rule_change.before is None or rule_change.after is None
                or rule_change.before.properties != rule_change.after.properties):
            return None

        old_disc = _terms(ctx_before, owner, DISCRIMINANT)
        new_disc = _terms(ctx_after, owner, DISCRIMINANT)
        if len(old_disc) != 1 or old_disc != new_disc:
            return None
        discriminant = _short(str(old_disc[0]))
        disc_change = change_by_iri.get(discriminant)
        if (disc_change is None
                or disc_change.kind is not ChangeKind.MODIFIED
                or disc_change.changed_predicates != frozenset({DISC_PREFIX})):
            return None
        return discriminant

    diagnostics: list[Unrepresentable] = []
    diagnosed: set[str] = set()
    seen: set[tuple[str, str]] = set()

    def record_for(owner: str) -> QoSRecord | None:
        return effective.get(owner) or old.records.get(owner)

    def report(owner: str, classes: tuple[str, ...], why: str) -> None:
        key = owner, why
        if key in seen:
            return
        seen.add(key)
        diagnosed.add(owner)
        diagnostics.append(_unrepresentable(
            change_by_iri, owner, classes, why))

    for issue in old.issues + new.issues:
        if issue.owner in handled:
            report(issue.owner, issue.classes, issue.why)

    for conflict in old_conflicts + new_conflicts:
        owners = frozenset(claim.owner for claim in conflict.claims)
        if not owners & handled:
            continue
        values = ", ".join(sorted(
            f"rate={claim.value.rate},ceil={claim.value.ceil},prio="
            f"{claim.value.priority or '-'}" for claim in conflict.claims))
        why = (f"native QoS class seat {conflict.seat} has conflicting occupants "
               f"({values}); one tc class cannot enforce both")
        for claim in conflict.claims:
            report(claim.owner, claim.classes, why)

    for conflict in old_root_conflicts + new_root_conflicts:
        owners = frozenset(claim.owner for claim in conflict.claims)
        if not owners & handled:
            continue
        why = (f"HTB root {conflict.seat} has conflicting circuit rate/ceiling "
               "claims; one native root class cannot enforce both")
        for claim in conflict.claims:
            report(claim.owner, claim.classes, why)

    root_replacements: list[RootSeat] = []
    for seat in sorted(set(old_roots) & set(new_roots)):
        source, target = old_roots[seat], new_roots[seat]
        owners = source.owners | target.owners
        if source.value == target.value or not owners & handled:
            continue
        root_replacements.append(seat)

    classifier_additions: list[Classifier] = []
    claimed_discriminants: set[str] = set()
    # Filters the graph names by their band: added into a band the evidence proves
    # empty, removed from a band the evidence proves holds exactly this filter.
    band_additions: list[tuple[Classifier, frozenset[str]]] = []
    band_removals: list[tuple[Classifier, frozenset[str]]] = []
    for classifier in sorted(set(old_classifiers) ^ set(new_classifiers)):
        owners = (old_classifiers.get(classifier, frozenset())
                  | new_classifiers.get(classifier, frozenset()))
        if not owners & handled:
            continue
        active_new_owners = new_classifiers.get(classifier, frozenset()) & handled
        active_old_owners = old_classifiers.get(classifier, frozenset()) & handled
        if classifier.preference:
            if classifier not in old_classifiers and active_new_owners:
                band_additions.append((classifier, active_new_owners))
                claimed_discriminants.update(
                    discriminant for discriminant in (
                        discriminant_only_addition(owner, classifier)
                        for owner in active_new_owners)
                    if discriminant is not None)
                continue
            if classifier not in new_classifiers and active_old_owners:
                band_removals.append((classifier, active_old_owners))
                continue
        discriminants = {
            discriminant_only_addition(owner, classifier)
            for owner in active_new_owners
        }
        if (classifier not in old_classifiers and active_new_owners
                and None not in discriminants):
            classifier_additions.append(classifier)
            claimed_discriminants.update(discriminants)
            continue
        why = (f"classifier ({classifier.interface}, {classifier.prefix}, "
               f"flowid {classifier.flowid}) changes, but the graph carries no "
               f"distinct tc filter preference/handle identity for exact rollback "
               f"on target {classifier.target}; "
               ":setPriority is HTB class priority and cannot be used as filter pref")
        for owner in sorted(owners):
            record = record_for(owner)
            report(owner, record.classes if record else (), why)

    evidence_native_noop_owners: set[str] = set()

    def withhold() -> QoSReconciliation:
        roots = ", ".join(sorted(diagnosed)) or "another QoS planning failure"
        for owner in sorted(handled - diagnosed):
            if (owner in evidence_native_noop_owners
                    or _owner_native_noop(owner, old, effective, before, after)):
                continue
            record = record_for(owner)
            change = change_by_iri[owner]
            report(
                owner,
                record.classes if record else tuple(sorted(change.subject.classes)),
                f"QoS transaction is withheld because {roots} failed preflight; "
                "this native class transition was not emitted",
            )
        return QoSReconciliation(
            handled | claimed_discriminants | neutral, [], [], diagnostics)

    if diagnostics:
        return withhold()

    additions = [
        seat for seat in sorted(set(after) - set(before))
        if after[seat].owners & handled
    ]
    replacements = [
        seat for seat in sorted(set(before) & set(after))
        if (before[seat].value != after[seat].value
            and (before[seat].owners | after[seat].owners) & handled)
    ]
    removals = [
        seat for seat in sorted(set(before) - set(after))
        if (before[seat].owners & handled and before[seat].owners <= handled)
    ]
    root_additions = [
        seat for seat in sorted(set(new_roots) - set(old_roots))
        if new_roots[seat].owners & handled
    ]
    root_removals = [
        seat for seat in sorted(set(old_roots) - set(new_roots))
        if old_roots[seat].owners & handled
    ]

    native_preimages: dict[QoSSeat, QoSClassNativeValue] = {}
    native_root_preimages: dict[RootSeat, QoSClassNativeValue] = {}
    evidence_native_noop_seats: set[QoSSeat] = set()

    def evidence_owners(seat: QoSSeat) -> frozenset[str]:
        old_owners = before.get(seat)
        new_owners = after.get(seat)
        return ((old_owners.owners if old_owners else frozenset())
                | (new_owners.owners if new_owners else frozenset())) & handled

    def evidence_report(seat: QoSSeat, why: str) -> None:
        for owner in sorted(evidence_owners(seat)):
            record = record_for(owner)
            change = change_by_iri[owner]
            report(
                owner,
                record.classes if record else tuple(sorted(change.subject.classes)),
                why,
            )

    def root_owners(seat: RootSeat) -> frozenset[str]:
        old_value = old_roots.get(seat)
        new_value = new_roots.get(seat)
        return ((old_value.owners if old_value else frozenset())
                | (new_value.owners if new_value else frozenset())) & handled

    def root_report(seat: RootSeat, why: str) -> None:
        for owner in sorted(root_owners(seat)):
            record = record_for(owner)
            change = change_by_iri[owner]
            report(
                owner,
                record.classes if record else tuple(sorted(change.subject.classes)),
                why,
            )

    def observation(seat: QoSSeat):
        interface_seat = QoSInterfaceSeat(seat.target, seat.interface)
        snapshot = evidence.interfaces.get(interface_seat)
        if snapshot is None:
            return None, (
                f"complete qdisc/class/filter evidence is missing for Linux QoS "
                f"interface {seat.target}/{seat.interface}; native vacancy and "
                "rollback preimage are unknown")
        if seat not in evidence.classes:
            return None, (
                f"native class evidence is missing for {seat.target}/"
                f"{seat.interface}/{seat.classid}; absence is not proven vacancy")
        rows = tuple(row for row in snapshot.classes
                     if row.classid == seat.classid)
        mapped = evidence.classes[seat]
        if mapped is None:
            if rows:
                return None, (
                    f"native QoS evidence contradicts itself for {seat.target}/"
                    f"{seat.interface}/{seat.classid}; the candidate is marked vacant "
                    "but the complete class rows contain an occupant")
        elif len(rows) != 1 or rows[0] != mapped:
            return None, (
                f"native QoS evidence contradicts itself for {seat.target}/"
                f"{seat.interface}/{seat.classid}; its candidate occupant does not "
                "match the complete ordered interface snapshot")
        return mapped, None

    def root_observation(seat: RootSeat):
        interface_seat = QoSInterfaceSeat(seat.target, seat.interface)
        snapshot = evidence.interfaces.get(interface_seat)
        if snapshot is None:
            return None, (
                f"complete qdisc/class/filter evidence is missing for HTB root "
                f"{seat.target}/{seat.interface}/{seat.classid}")
        if seat not in evidence.roots:
            return None, (
                f"native root-class evidence is missing for {seat.target}/"
                f"{seat.interface}/{seat.classid}")
        rows = tuple(row for row in snapshot.classes
                     if row.classid == seat.classid)
        mapped = evidence.roots[seat]
        if mapped is None:
            if rows:
                return None, (
                    f"native root evidence contradicts the complete class rows for "
                    f"{seat.target}/{seat.interface}/{seat.classid}")
        elif len(rows) != 1 or rows[0] != mapped:
            return None, (
                f"native root occupant does not match the complete class rows for "
                f"{seat.target}/{seat.interface}/{seat.classid}")
        handle = seat.classid.split(":", 1)[0] + ":"
        root_qdiscs = tuple(
            qdisc for qdisc in snapshot.qdiscs if qdisc.parent is None)
        if (len(root_qdiscs) != 1 or root_qdiscs[0].kind != "htb"
                or root_qdiscs[0].handle != handle):
            return None, (
                f"exactly one matching HTB root qdisc {handle} is required on "
                f"{seat.target}/{seat.interface}; qdisc creation or replacement is "
                "outside graph ownership")
        return mapped, None

    def require_root(seat: RootSeat, expected: RootValue, *,
                     lifecycle: str) -> QoSClassNativeValue | None:
        occupant, problem = root_observation(seat)
        if problem is not None:
            root_report(seat, problem)
            return None
        if occupant is None:
            root_report(
                seat,
                f"HTB root class {seat.classid} is vacant on {seat.target}/"
                f"{seat.interface}; {lifecycle} would require an unmodelled root "
                "qdisc/class lifecycle",
            )
            return None
        if (not occupant.exact or occupant.root_value is None
                or _effective_root(occupant.root_value)
                != _effective_root(expected)):
            root_report(
                seat,
                f"native HTB root preimage for {seat.target}/{seat.interface}/"
                f"{seat.classid} is different, malformed, or non-replayable; "
                "opaque options cannot be preserved exactly",
            )
            return None
        return occupant

    # A first graph leaf may use an already-provisioned matching hierarchy, but this
    # compiler never invents the root qdisc/class. A last leaf removal deliberately
    # preserves that matching native hierarchy instead of deleting operator state.
    for seat in root_additions:
        require_root(seat, new_roots[seat].value, lifecycle="creation")
    for seat in root_removals:
        require_root(seat, old_roots[seat].value, lifecycle="deletion")
    for seat in root_replacements:
        native = require_root(
            seat, old_roots[seat].value, lifecycle="replacement")
        if native is not None:
            native_root_preimages[seat] = native

    root_of = {record.seat: record.root_seat for record in new.records.values()}
    for seat in additions:
        occupant, problem = observation(seat)
        if problem is not None:
            evidence_report(seat, problem)
        elif occupant is None and root_of.get(seat) and root_of[seat] not in root_additions:
            # A class installs under its root, which must already be on the device:
            # the root here is unchanged in the graph, so nothing above provisions it,
            # and `tc class replace ... parent 1:1` under a missing hierarchy fails on
            # the device instead of here.
            root_occupant, root_problem = root_observation(root_of[seat])
            if root_problem is not None:
                evidence_report(seat, root_problem)
            elif root_occupant is None:
                evidence_report(
                    seat,
                    f"cannot install HTB class {seat.classid} on {seat.target}/"
                    f"{seat.interface}: its root class {root_of[seat].classid} is not "
                    "on the device, and the root qdisc/class lifecycle is outside "
                    "graph ownership")
        elif occupant is not None:
            if occupant.exact and occupant.value == after[seat].value:
                # The graph discovered an already-present native class.  Replacing it
                # would perturb opaque effective options/references, and compensating
                # that invented install with delete would destroy operator state.
                evidence_native_noop_seats.add(seat)
                evidence_native_noop_owners.update(
                    after[seat].owners & handled)
            else:
                evidence_report(
                    seat,
                    f"cannot install HTB class {seat.classid} on {seat.target}/"
                    f"{seat.interface}: the target-only native seat is occupied by "
                    f"different or non-replayable {occupant.kind} state "
                    f"{occupant.raw!r}",
                )

    for seat in replacements + removals:
        occupant, problem = observation(seat)
        if problem is not None:
            evidence_report(seat, problem)
            continue
        if occupant is None:
            evidence_report(
                seat,
                f"native preimage for HTB class {seat.classid} on {seat.target}/"
                f"{seat.interface} is vacant, but the before graph claims an occupant",
            )
            continue
        expected = before[seat].value
        if not occupant.exact or occupant.value is None:
            evidence_report(
                seat,
                f"native preimage for HTB class {seat.classid} on {seat.target}/"
                f"{seat.interface} contains malformed, unknown, or non-replayable "
                "effective options; exact rollback is unavailable",
            )
            continue
        if occupant.value != expected:
            evidence_report(
                seat,
                f"native preimage for HTB class {seat.classid} on {seat.target}/"
                f"{seat.interface} does not match the before graph: observed "
                f"{occupant.value!r}, expected {expected!r}",
            )
            continue
        native_preimages[seat] = occupant

    def band_of(snapshot, classifier: Classifier):
        """The rows the emitted whole-band command addresses, and only those.

        A band is the (parent, protocol, pref, chain) slot one ``tcf_proto``
        occupies.  Both emitted commands name no chain -- ``tc filter add`` and
        ``tc filter del dev <if> parent <h>: protocol ip prio <n> u32`` -- and tc
        reads an unnamed chain as chain 0, so a row printed under any other chain
        is neither installed beside the classifier nor removed with it.  Chains
        number their preferences independently, so without this test a pref 5
        filter in chain 5 counted as an occupant of chain 0's band and refused an
        exact removal or addition that would not have touched it.  A row tc
        printed without a chain field is chain 0 (older iproute2 prints none).
        """
        major = classifier.flowid.split(":", 1)[0]
        return [item for item in snapshot.filters
                if item.parent is not None and item.parent.split(":", 1)[0] == major
                and item.preference == classifier.preference
                and item.protocol in (None, "ip")
                and item.chain in (None, "0")]

    def band_report(classifier: Classifier, owners: frozenset[str], why: str) -> None:
        for owner in sorted(owners):
            record = record_for(owner)
            change = change_by_iri[owner]
            report(owner, record.classes if record else tuple(sorted(change.subject.classes)), why)

    band_removal_mutations: list[NativeMutation] = []
    # Keyed exactly as the emitted delete addresses a band -- interface, parent
    # handle, protocol, preference.  A key any coarser than the command would let a
    # filter the command does not touch count as already removed.
    removed_bands: set[tuple[str, str, str, str, str]] = set()
    for classifier, owners in band_removals:
        interface_seat = QoSInterfaceSeat(classifier.target, classifier.interface)
        snapshot = evidence.interfaces.get(interface_seat)
        if snapshot is None:
            band_report(classifier, owners,
                        f"complete qdisc/class/filter evidence is missing for Linux QoS "
                        f"interface {interface_seat.target}/{interface_seat.interface}; "
                        f"the contents of filter band {classifier.preference} are unknown")
            continue
        band = band_of(snapshot, classifier)
        if len(band) != 1 or band[0].flowid != classifier.flowid \
                or band[0].source_prefix != classifier.prefix:
            occupants = "; ".join(
                f"fh {item.handle or '?'} flowid {item.flowid or '?'} "
                f"src {item.source_prefix or '?'}" for item in band) or "nothing"
            band_report(classifier, owners,
                        f"filter band {classifier.preference} on {interface_seat.target}/"
                        f"{interface_seat.interface} holds {occupants}, not exactly the "
                        f"classifier ({classifier.prefix} -> {classifier.flowid}) the graph "
                        "removes; deleting the band would not be an exact rollback")
            continue
        backend = backend_for(ctx_before.kind_of(classifier.target))
        if backend is None or ctx_before.kind_of(classifier.target) != "linux":
            band_report(classifier, owners, f"no Linux QoS backend for {classifier.target}")
            continue
        major = classifier.flowid.split(":", 1)[0]
        parent = f"{major}:"
        band_removal_mutations.append(NativeMutation(
            target=classifier.target,
            seat=NativeSeat("qos-filter-band",
                            (classifier.interface, parent, "ip", classifier.preference, "u32")),
            forward=(backend.delete_qos_filter(
                interface=classifier.interface, handle=major,
                priority=classifier.preference, classid=classifier.flowid),),
            rollback=(backend.qos_filter(
                interface=classifier.interface, handle=major,
                priority=classifier.preference, prefix=classifier.prefix,
                classid=classifier.flowid),),
            reason=(f"remove the IPv4 source classifier for {classifier.flowid} on "
                    f"{classifier.interface} from filter band {classifier.preference}, "
                    "which the evidence proves holds exactly it"),
            order=QOS,
            provenance=owners,
        ))
        removed_bands.add((classifier.target, classifier.interface, parent, "ip",
                           classifier.preference))

    for seat in removals:
        if seat not in native_preimages:
            continue
        snapshot = evidence.interfaces[
            QoSInterfaceSeat(seat.target, seat.interface)]
        dependencies: list[str] = []
        for qdisc in snapshot.qdiscs:
            if qdisc.default_classid == seat.classid:
                dependencies.append(
                    f"root qdisc {qdisc.handle} default {seat.classid}")
            if qdisc.parent == seat.classid:
                dependencies.append(
                    f"child qdisc {qdisc.handle} ({qdisc.kind})")
        # Keep the collector's priority-band and within-band observation order.
        for native_filter in snapshot.filters:
            if native_filter.flowid != seat.classid:
                continue
            if (seat.target, seat.interface, native_filter.parent or "",
                    native_filter.protocol or "ip",
                    native_filter.preference or "") in removed_bands:
                # Removed by this transaction, ahead of the class.  `band_of` and
                # the delete both pin `protocol ip` on the band's own parent, so a
                # filter of another protocol -- or on another parent -- survives
                # that command and still holds the class.
                continue
            identity = [
                f"pref {native_filter.preference or '?'}",
                f"fh {native_filter.handle or '?'}",
                f"order {native_filter.order or '?'}",
            ]
            dependencies.append("filter " + " ".join(identity))
        if dependencies:
            evidence_report(
                seat,
                f"cannot delete HTB class {seat.classid} on {seat.target}/"
                f"{seat.interface}: it is referenced by {'; '.join(dependencies)}. "
                "The dependent qdisc/filter lifecycle is not represented in the "
                "same atomic native mutation",
            )

    classifier_mutations: list[NativeMutation] = []

    def classifier_report(classifier: Classifier, why: str) -> None:
        for owner in sorted(new_classifiers[classifier] & handled):
            record = record_for(owner)
            change = change_by_iri[owner]
            report(
                owner,
                record.classes if record else tuple(sorted(change.subject.classes)),
                why,
            )

    additions_by_interface: dict[QoSInterfaceSeat, list[Classifier]] = defaultdict(list)
    for classifier in classifier_additions:
        additions_by_interface[
            QoSInterfaceSeat(classifier.target, classifier.interface)
        ].append(classifier)

    for interface_seat, candidates in sorted(additions_by_interface.items()):
        if len(candidates) != 1:
            why = (f"{len(candidates)} classifiers would be added to "
                   f"{interface_seat.target}/{interface_seat.interface}; the bounded "
                   "lifecycle permits exactly one addition to a proven-empty filter "
                   "inventory")
            for classifier in candidates:
                classifier_report(classifier, why)
            continue

        classifier = candidates[0]
        # ``old_classifiers``/``new_classifiers`` are complete inventories only when
        # every QoSRule projected successfully.  An unchanged malformed rule is not in
        # ``handled`` and therefore cannot be reported by the ordinary delta preflight,
        # but it may still carry a classifier on this interface.  Do not allocate the
        # whole preference band while any such graph occupant is hidden.
        # Only a rule on this interface's device can hide an occupant of its filter
        # inventory, so a rule on another device is no evidence about this one. On the
        # campus labs the firewall's VyOS shaper rules fail to project (HTB
        # reconciliation is Linux only) and refused the WAN-edge classifier (E20
        # wan_shaping m3). A rule that could sit on this device, or whose device the
        # graph does not say, still counts.
        projection_issues = [
            issue for issue in old.issues + new.issues
            if _issue_devices(issue, ctx_before, ctx_after) & {None, classifier.target}]
        if projection_issues:
            owners = ", ".join(sorted({issue.owner for issue in projection_issues}))
            classifier_report(
                classifier,
                "graph classifier inventory is not provably complete because QoS "
                f"projection failed for {owners}",
            )
            continue
        before_on_interface = {
            item for item in old_classifiers
            if (item.target, item.interface)
            == (interface_seat.target, interface_seat.interface)
        }
        after_on_interface = {
            item for item in new_classifiers
            if (item.target, item.interface)
            == (interface_seat.target, interface_seat.interface)
        }
        if before_on_interface or after_on_interface != {classifier}:
            classifier_report(
                classifier,
                f"classifier restoration on {interface_seat.target}/"
                f"{interface_seat.interface} requires an empty before-graph "
                "classifier inventory and exactly the one requested classifier "
                "afterward",
            )
            continue
        snapshot = evidence.interfaces.get(interface_seat)
        if snapshot is None:
            classifier_report(
                classifier,
                f"complete qdisc/class/filter evidence is missing for Linux QoS "
                f"interface {interface_seat.target}/{interface_seat.interface}; "
                "filter-band vacancy and exact rollback are unknown",
            )
            continue
        if snapshot.filters:
            identities = "; ".join(
                f"pref {item.preference or '?'} fh {item.handle or '?'} "
                f"order {item.order or '?'}"
                for item in snapshot.filters)
            classifier_report(
                classifier,
                f"Linux QoS interface {interface_seat.target}/"
                f"{interface_seat.interface} already contains native filters "
                f"({identities}); only one addition to a completely empty filter "
                "inventory has an exact whole-band rollback",
            )
            continue

        owners = new_classifiers[classifier] & handled
        representative = new.records[sorted(owners)[0]]
        root_occupant, root_problem = root_observation(
            representative.root_seat)
        if root_problem is not None:
            classifier_report(classifier, root_problem)
            continue
        if (root_occupant is None or not root_occupant.exact
                or root_occupant.root_value is None
                or _effective_root(root_occupant.root_value)
                != _effective_root(representative.root_value)):
            classifier_report(
                classifier,
                f"classifier on {interface_seat.target}/"
                f"{interface_seat.interface} has no exact matching native HTB "
                f"root class {representative.root_seat.classid}",
            )
            continue

        class_seat = QoSSeat(
            classifier.target, classifier.interface, classifier.flowid)
        occupant, problem = observation(class_seat)
        if problem is not None:
            classifier_report(classifier, problem)
            continue
        expected_class = after.get(class_seat)
        if (occupant is None or expected_class is None or not occupant.exact
                or occupant.value is None
                or occupant.value != expected_class.value):
            classifier_report(
                classifier,
                f"classifier flowid {classifier.flowid} on "
                f"{interface_seat.target}/{interface_seat.interface} has no exact "
                "matching native HTB class occupant",
            )
            continue

        try:
            classifier_mutations.append(_classifier_addition_mutation(
                classifier, owners, ctx_after))
        except Exception as exc:
            classifier_report(
                classifier, f"{type(exc).__name__}: {exc}")

    band_addition_mutations: list[NativeMutation] = []
    claimed_bands: set[tuple[str, str, str, str]] = set()
    for classifier, owners in band_additions:
        interface_seat = QoSInterfaceSeat(classifier.target, classifier.interface)
        major = classifier.flowid.split(":", 1)[0]
        key = (classifier.target, classifier.interface, major, classifier.preference)
        removed_key = (classifier.target, classifier.interface, f"{major}:", "ip",
                       classifier.preference)
        if key in claimed_bands:
            band_report(classifier, owners,
                        f"two classifiers claim filter band {classifier.preference} on "
                        f"{interface_seat.target}/{interface_seat.interface}")
            continue
        snapshot = evidence.interfaces.get(interface_seat)
        if snapshot is None:
            band_report(classifier, owners,
                        f"complete qdisc/class/filter evidence is missing for Linux QoS "
                        f"interface {interface_seat.target}/{interface_seat.interface}; "
                        f"the vacancy of filter band {classifier.preference} is unknown")
            continue
        band = (band_of(snapshot, classifier)
                if removed_key not in removed_bands else [])
        if band:
            occupants = "; ".join(
                f"fh {item.handle or '?'} flowid {item.flowid or '?'} "
                f"src {item.source_prefix or '?'}" for item in band)
            band_report(classifier, owners,
                        f"filter band {classifier.preference} on {interface_seat.target}/"
                        f"{interface_seat.interface} already holds {occupants}; adding "
                        "there would make the band's rollback take theirs too")
            continue
        class_seat = QoSSeat(classifier.target, classifier.interface, classifier.flowid)
        if class_seat not in additions and class_seat not in replacements:
            occupant, problem = observation(class_seat)
            expected_class = after.get(class_seat)
            if problem is not None:
                band_report(classifier, owners, problem)
                continue
            if (occupant is None or expected_class is None or not occupant.exact
                    or occupant.value is None or occupant.value != expected_class.value):
                band_report(classifier, owners,
                            f"classifier flowid {classifier.flowid} on "
                            f"{interface_seat.target}/{interface_seat.interface} has no "
                            "exact matching native HTB class occupant")
                continue
        try:
            backend = backend_for(ctx_after.kind_of(classifier.target))
            if backend is None or ctx_after.kind_of(classifier.target) != "linux":
                raise ValueError(f"no Linux QoS backend for {classifier.target}")
            parent = f"{major}:"
            band_addition_mutations.append(NativeMutation(
                target=classifier.target,
                seat=NativeSeat("qos-filter-band",
                                (classifier.interface, parent, "ip", classifier.preference, "u32")),
                forward=(backend.qos_filter(
                    interface=classifier.interface, handle=major,
                    priority=classifier.preference, prefix=classifier.prefix,
                    classid=classifier.flowid),),
                rollback=(backend.delete_qos_filter(
                    interface=classifier.interface, handle=major,
                    priority=classifier.preference, classid=classifier.flowid),),
                reason=(f"install IPv4 source classifier for {classifier.flowid} on "
                        f"{classifier.interface} in filter band {classifier.preference}, "
                        "which the evidence proves empty"),
                order=QOS,
                provenance=owners,
            ))
            claimed_bands.add(key)
        except Exception as exc:
            band_report(classifier, owners, f"{type(exc).__name__}: {exc}")

    if diagnostics:
        return withhold()

    mutations: list[NativeMutation] = []
    active_owners: frozenset[str] = frozenset()
    try:
        for seat in root_replacements:
            active_owners = root_owners(seat)
            mutations.append(_root_mutation(
                seat, old_roots[seat], new_roots[seat],
                native_root_preimages[seat], ctx_after))
        for seat in additions:
            if seat in evidence_native_noop_seats:
                continue
            active_owners = after[seat].owners & handled
            mutations.append(_mutation(
                seat, None, after[seat], ctx_after))
        for seat in replacements:
            active_owners = (before[seat].owners | after[seat].owners) & handled
            mutations.append(_mutation(
                seat, before[seat], after[seat], ctx_after,
                native_preimages[seat]))
        # A filter is released before the class it feeds: the class cannot go
        # while a filter still names it, and the rollback (reversed) restores the
        # class before the filter.
        mutations.extend(band_removal_mutations)
        for seat in removals:
            active_owners = before[seat].owners & handled
            mutations.append(_mutation(
                seat, before[seat], None, ctx_before,
                native_preimages[seat]))
        # Class/root mutations were appended first.  With the same QOS band this keeps
        # a newly introduced flowid present before its filter is installed, and ANI's
        # reverse rollback order removes the filter before restoring/deleting the class.
        mutations.extend(classifier_mutations)
        mutations.extend(band_addition_mutations)
    except Exception as exc:
        for owner in sorted(active_owners or frozenset(handled)):
            record = record_for(owner)
            change = change_by_iri[owner]
            report(
                owner,
                record.classes if record else tuple(sorted(change.subject.classes)),
                f"{type(exc).__name__}: {exc}",
            )
        return withhold()

    represented = (frozenset(
        owner for mutation in mutations for owner in mutation.provenance)
        | frozenset(evidence_native_noop_owners))
    for owner in sorted(handled - represented):
        if _owner_native_noop(owner, old, effective, before, after):
            continue
        record = record_for(owner)
        change = change_by_iri[owner]
        report(
            owner,
            record.classes if record else tuple(sorted(change.subject.classes)),
            "QoS reconciler claimed this change but produced neither mutation "
            "provenance nor a proven native no-op",
        )
    if diagnostics:
        return withhold()
    return QoSReconciliation(
        handled | claimed_discriminants | neutral, mutations, [], [])
