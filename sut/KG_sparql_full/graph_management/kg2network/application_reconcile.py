"""Native-seat reconciliation for ruleset applications.

The integration path supplies running-state evidence and delegates ``HookPolicy`` and
``ZonePairPolicy`` here.  Project both complete graphs, reduce RDF aliases onto the
places the devices actually key, and only then plan an exact transition.  Direct
``compile_delta`` callers which omit evidence run the same reconciler with unknown native
state, so they fail closed rather than treating graph absence as native vacancy.

VyOS base-chain hooks and zone bindings are subtree-shaped resources.  The graph does
not describe every possible child of either subtree, and the shipped evidence proves
only the parent-delete spelling.  Consequently a destructive transition is emitted
only when ``ApplicationNativeEvidence`` proves the old subtree complete or the new
seat vacant.  Unknown is never treated as empty.
"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Iterable, Mapping, TypeAlias

from rdflib import Literal, RDF, RDFS, URIRef

from .backends import backend_for
from .context import GraphContext, _expand, _short
from .diff import _individuals
from .model import (Delta, NativeCommit, NativeMutation, NativeSeat,
                    Unrepresentable)
from .order import (HOOK_BINDING, HOOK_RELEASE, ZONE_BINDING,
                    ZONE_RELEASE)

HOOK_CLASS = ":HookPolicy"
ZONE_PAIR_CLASS = ":ZonePairPolicy"
RULESET_CLASS = ":FirewallRuleset"
ZONE_CLASS = ":SecurityZone"

RULESET = ":policyUsesRuleset"
RULESET_DEFAULT = ":rulesetDefaultAction"
APPLIES_AT = ":policyAppliesAt"
CHAIN = ":hookChain"
TABLE = ":hookTable"
ORDER = ":hookOrder"
FROM_ZONE = ":policyFromZone"
TO_ZONE = ":policyToZone"

_ATTACHMENT_CLASSES = frozenset({
    ":Device", ":PhysicalChassis", ":L1Interface", ":L2Interface", ":L3Interface",
})
_SR_INTERFACE_CLASSES = frozenset({":L2Interface", ":L3Interface"})
_SAFE_ATOM = re.compile(r"^[A-Za-z0-9_.:/-]+$")
_VYOS_KINDS = frozenset({"vyos", "vyosnetworks_vyos"})


@dataclass(frozen=True, order=True)
class VyOSHookSeat:
    target: str
    chain: str
    table: str
    order: int


@dataclass(frozen=True)
class VyOSHookValue:
    ruleset: str
    action: str = "jump"
    # Complete native children other than action/jump-target.  Projection from the
    # current ontology always has none; evidence may carry some, which makes a whole
    # rule delete non-compensable while still allowing an in-place target patch.
    extra_leaves: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True, order=True)
class VyOSBaseChainSeat:
    target: str
    chain: str
    table: str


@dataclass(frozen=True)
class VyOSBaseChainValue:
    #: None when the chain states no default-action: the graph then claims the leaf
    #: vacant (the platform's built-in default applies), which is how a chain holding
    #: only jumps and direct rules reaches the graph. Such a claim takes no native
    #: seat (`_reduce`), but it still records the chain, so a later default is a
    #: transition from vacancy rather than an unexplained new occupant.
    default_action: str | None


@dataclass(frozen=True, order=True)
class SRLinuxHookSeat:
    target: str
    interface: str
    direction: str
    family: str
    filter_name: str


@dataclass(frozen=True)
class SRLinuxHookValue:
    present: bool = True
    extra_leaves: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True, order=True)
class VyOSZonePairSeat:
    target: str
    to_zone: str
    from_zone: str

    @property
    def intra(self) -> bool:
        return self.to_zone == self.from_zone


@dataclass(frozen=True)
class VyOSZonePairValue:
    ruleset: str
    # Siblings below ``zone <to> from <from>`` (or intra-zone-filtering).  The
    # ontology currently carries only ``firewall name``.
    extra_leaves: tuple[tuple[str, str], ...] = ()


ApplicationSeat: TypeAlias = (
    VyOSHookSeat | VyOSBaseChainSeat | SRLinuxHookSeat | VyOSZonePairSeat)
ApplicationValue: TypeAlias = (
    VyOSHookValue | VyOSBaseChainValue | SRLinuxHookValue | VyOSZonePairValue)


@dataclass(frozen=True)
class ApplicationNativeEvidence:
    """Authoritative current native state for application seats.

    A key mapped to ``None`` proves the complete native seat vacant.  A missing key is
    unknown, not vacant.  VyOS values describe the complete observed subtree;
    non-empty ``extra_leaves`` therefore fail a whole-subtree delete closed.  SR Linux
    bindings need evidence too: an exact leaf delete is still the wrong rollback when
    the binding predated the RDF addition.
    """

    vyos_hooks: Mapping[VyOSHookSeat, VyOSHookValue | None] = field(
        default_factory=dict)
    vyos_base_chains: Mapping[
        VyOSBaseChainSeat, VyOSBaseChainValue | None] = field(
            default_factory=dict)
    vyos_zone_pairs: Mapping[VyOSZonePairSeat, VyOSZonePairValue | None] = field(
        default_factory=dict)
    srlinux_hooks: Mapping[SRLinuxHookSeat, SRLinuxHookValue | None] = field(
        default_factory=dict)
    #: Whether the device already carries the ``acl interface`` list entry a binding
    #: needs, keyed by ``(target, interface-id)``.  A binding is not one line on this
    #: platform: the entry has to exist and carry an ``interface-ref`` before a filter
    #: bound in it is consulted on anything.  Creating the entry means the
    #: compensation has to remove it again; joining one the device already has means
    #: removing only the filter.  A missing key is unknown, and unknown is refused.
    srlinux_acl_interfaces: Mapping[tuple[str, str], bool] = field(
        default_factory=dict)


@dataclass(frozen=True)
class ApplicationRecord:
    owner: str
    classes: tuple[str, ...]
    seat: ApplicationSeat
    value: ApplicationValue


@dataclass(frozen=True)
class MergedApplication:
    seat: ApplicationSeat
    value: ApplicationValue
    owners: frozenset[str]


@dataclass(frozen=True)
class ProjectionIssue:
    owner: str
    classes: tuple[str, ...]
    why: str


@dataclass
class ApplicationProjection:
    records: dict[str, ApplicationRecord]
    issues: list[ProjectionIssue]


@dataclass
class ApplicationReconciliation:
    handled: set[str]
    mutations: list[NativeMutation]
    commits: list[NativeCommit]
    unrepresentable: list[Unrepresentable]


@dataclass(frozen=True)
class _RawHook:
    owner: str
    classes: tuple[str, ...]
    target: str
    platform: str
    chain: str
    table: str
    order: int | None
    interface: str | None
    ruleset_refs: tuple[URIRef | Literal, ...]


@dataclass(frozen=True)
class _RawZonePair:
    owner: str
    classes: tuple[str, ...]
    target: str
    from_zone: str
    to_zone: str
    ruleset_refs: tuple[URIRef | Literal, ...]


RawApplication: TypeAlias = _RawHook | _RawZonePair


def _terms(ctx: GraphContext, owner: str, predicate: str) -> tuple:
    return tuple(sorted(ctx.graph.objects(_expand(owner), _expand(predicate)),
                        key=lambda term: (type(term).__name__, str(term))))


def _one_term(ctx: GraphContext, owner: str, predicate: str):
    terms = _terms(ctx, owner, predicate)
    if len(terms) != 1:
        raise ValueError(
            f"{owner} states {len(terms)} {predicate} values; exactly one is required")
    return terms[0]


def _some_terms(ctx: GraphContext, owner: str, predicate: str) -> tuple:
    terms = _terms(ctx, owner, predicate)
    if not terms:
        raise ValueError(f"{owner} states no {predicate}; at least one value is required")
    return terms


def _optional_text(ctx: GraphContext, owner: str, predicate: str) -> str | None:
    terms = _terms(ctx, owner, predicate)
    if len(terms) > 1:
        raise ValueError(
            f"{owner} states {len(terms)} {predicate} values; exactly one may apply")
    return str(terms[0]) if terms else None


def _label(ctx: GraphContext, subject: URIRef | str) -> str:
    node = _expand(subject) if isinstance(subject, str) else subject
    labels = tuple(ctx.graph.objects(node, RDFS.label))
    if len(labels) != 1:
        raise ValueError(
            f"{_short(str(node))} states {len(labels)} labels; one native name is required")
    return str(labels[0])


def _classes(ctx: GraphContext, subject: URIRef | str) -> frozenset[str]:
    node = _expand(subject) if isinstance(subject, str) else subject
    return frozenset(_short(str(kind)) for kind in ctx.graph.objects(node, RDF.type))


def _safe_atom(value: str, role: str) -> str:
    if not value or not _SAFE_ATOM.fullmatch(value):
        raise ValueError(f"unsafe {role} {value!r}; native path atoms may not contain whitespace or shell syntax")
    return value


def _device_of(ctx: GraphContext, iri: str, role: str) -> str:
    try:
        target = ctx.device_of(iri)
    except ValueError as exc:
        raise ValueError(f"{role} {iri} has ambiguous device ownership: {exc}") from exc
    if target is None:
        raise ValueError(f"no device owns {role} {iri}")
    return target


def _zone_options(ctx: GraphContext, reference) -> dict[str, str]:
    if isinstance(reference, URIRef):
        iri = _short(str(reference))
        if ZONE_CLASS not in _classes(ctx, reference):
            raise ValueError(f"{iri} is not a {ZONE_CLASS}")
        return {_device_of(ctx, iri, "zone"): _safe_atom(_label(ctx, reference), "zone name")}

    name = _safe_atom(str(reference), "zone name")
    options: dict[str, str] = {}
    for subject in ctx.graph.subjects(RDF.type, _expand(ZONE_CLASS)):
        labels = tuple(ctx.graph.objects(subject, RDFS.label))
        if len(labels) != 1 or str(labels[0]) != name:
            continue
        target = _device_of(ctx, _short(str(subject)), "zone")
        options[target] = name
    if not options:
        raise ValueError(f"zone literal {name!r} resolves to no configured zone")
    return options


def _ruleset_options(ctx: GraphContext, reference) -> dict[str, str]:
    if isinstance(reference, URIRef):
        iri = _short(str(reference))
        if RULESET_CLASS not in _classes(ctx, reference):
            raise ValueError(f"{iri} is not a {RULESET_CLASS}")
        name = _safe_atom(_label(ctx, reference), "ruleset name")
        try:
            target = ctx.device_of(iri)
        except ValueError as exc:
            raise ValueError(f"ruleset {iri} has ambiguous device ownership: {exc}") from exc
        return {target: name} if target is not None else {}

    name = _safe_atom(str(reference), "ruleset name")
    options: dict[str, str] = {}
    for subject in ctx.graph.subjects(RDF.type, _expand(RULESET_CLASS)):
        labels = tuple(ctx.graph.objects(subject, RDFS.label))
        if len(labels) != 1 or str(labels[0]) != name:
            continue
        iri = _short(str(subject))
        try:
            target = ctx.device_of(iri)
        except ValueError:
            continue
        if target is not None:
            options[target] = name
    if not options:
        raise ValueError(f"ruleset literal {name!r} resolves to no configured ruleset")
    return options


def _reference_name(ctx: GraphContext, reference, role: str) -> str:
    return _safe_atom(
        _label(ctx, reference) if isinstance(reference, URIRef) else str(reference),
        role,
    )


def _canonical_options(ctx: GraphContext, owner: str, predicate: str,
                       resolver, role: str, *, allow_unowned: bool = False,
                       ) -> tuple[tuple, dict[str, str]]:
    """Coalesce RDF aliases only when their target-local native value is equal."""
    references = _some_terms(ctx, owner, predicate)
    resolved: list[tuple[object, dict[str, str]]] = []
    for reference in references:
        options = resolver(ctx, reference)
        if not options and not (allow_unowned and isinstance(reference, URIRef)):
            raise ValueError(f"{owner} {predicate} reference {reference!r} has no target")
        resolved.append((reference, options))

    constrained = [set(options) for _reference, options in resolved if options]
    targets = set.intersection(*constrained) if constrained else set()
    if constrained and not targets:
        raise ValueError(
            f"{owner} states {predicate} references on different devices")

    combined: dict[str, str] = {}
    for target in sorted(targets):
        names = {
            options[target] if target in options
            else _reference_name(ctx, reference, role)
            for reference, options in resolved
        }
        if len(names) != 1:
            raise ValueError(
                f"{owner} states conflicting canonical {predicate} values on "
                f"{target}: {sorted(names)}")
        combined[target] = next(iter(names))

    if not constrained:
        names = {_reference_name(ctx, reference, role)
                 for reference, _options in resolved}
        if len(names) != 1:
            raise ValueError(
                f"{owner} states conflicting canonical {predicate} values: "
                f"{sorted(names)}")
    return references, combined


def _zone_has_native_member(ctx: GraphContext, *, target: str,
                            zone_name: str) -> bool:
    """Whether a target-local zone has one renderable L2/L3 member.

    A zone the device's running configuration holds with a member counts as having
    one even where the graph shows none: a VyOS `local-zone` (the device itself) or
    a zone of the management port, which the graph leaves out. Refusing them refused
    every apply that touched the firewall's zone policy on the campus labs, whose
    firewalls carry LOCAL and MGMT zones (E19 zone_policy m1, m3).
    """
    for zone in ctx.graph.subjects(RDF.type, _expand(ZONE_CLASS)):
        labels = tuple(ctx.graph.objects(zone, RDFS.label))
        if len(labels) != 1 or str(labels[0]) != zone_name:
            continue
        fact_kinds = tuple(ctx.graph.objects(zone, _expand(":factKind")))
        if fact_kinds and ({str(kind) for kind in fact_kinds}
                           != {"configuration"}):
            continue
        try:
            if _device_of(ctx, _short(str(zone)), "zone") != target:
                continue
        except ValueError:
            continue
        if zone_name in getattr(ctx, "native_zones", {}).get(target, frozenset()):
            return True
        for member in ctx.graph.subjects(_expand(":interfacePartOfZone"), zone):
            if len(_classes(ctx, member) & _SR_INTERFACE_CLASSES) != 1:
                continue
            fact_kinds = tuple(ctx.graph.objects(member, _expand(":factKind")))
            if fact_kinds and ({str(kind) for kind in fact_kinds}
                               != {"configuration"}):
                continue
            try:
                if _device_of(ctx, _short(str(member)), "zone member") != target:
                    continue
                _safe_atom(_label(ctx, member), "zone interface name")
            except ValueError:
                continue
            return True
    return False


def _attachment(ctx: GraphContext, owner: str) -> tuple[str, str, str]:
    reference = _one_term(ctx, owner, APPLIES_AT)
    if not isinstance(reference, URIRef):
        name = _safe_atom(str(reference), "interface name")
        found: dict[str, str] = {}
        found_classes: set[str] = set()
        for kind in _SR_INTERFACE_CLASSES:
            for subject in ctx.graph.subjects(RDF.type, _expand(kind)):
                labels = tuple(ctx.graph.objects(subject, RDFS.label))
                if len(labels) != 1 or str(labels[0]) != name:
                    continue
                target = _device_of(ctx, _short(str(subject)), "interface")
                found[target] = name
                found_classes.add(kind)
        if len(found) != 1 or len(found_classes) != 1:
            raise ValueError(
                f"literal attachment {name!r} does not identify one interface on one device")
        return next(iter(found)), next(iter(found_classes)), name

    iri = _short(str(reference))
    relevant = _classes(ctx, reference) & _ATTACHMENT_CLASSES
    if len(relevant) != 1:
        raise ValueError(
            f"{owner} attachment {iri} has {len(relevant)} supported attachment kinds")
    kind = next(iter(relevant))
    if kind == ":Device":
        # The device is the attachment: its label is the device name
        # (`firewall`), so the name is the device it resolves to.
        target = _device_of(ctx, iri, "device")
        return target, kind, target
    name = _safe_atom(_label(ctx, reference), "attachment name")
    if kind == ":PhysicalChassis":
        if ctx.kind_of(name) == "unknown":
            raise ValueError(f"chassis {iri} label {name!r} is not an inventory target")
        return name, kind, name
    return _device_of(ctx, iri, "interface"), kind, name


def _legacy_vyos_table(ctx: GraphContext, owner: str, chain: str,
                       order: int | None) -> str | None:
    try:
        label = _label(ctx, owner)
    except ValueError:
        return None
    parts = [part for part in label.split("-") if part]
    if len(parts) < 2 or parts[0] != chain:
        return None
    rest = parts[1:]
    if order is not None and rest and rest[-1] == str(order):
        rest = rest[:-1]
    return "-".join(rest) or None


def _raw_hook(owner: str, classes: tuple[str, ...], ctx: GraphContext) -> _RawHook:
    target, attachment_kind, attachment_name = _attachment(ctx, owner)
    platform = ctx.kind_of(target)
    chain = _safe_atom(str(_one_term(ctx, owner, CHAIN)), "hook chain")
    table = _optional_text(ctx, owner, TABLE)
    raw_order = _optional_text(ctx, owner, ORDER)
    order: int | None = None
    if raw_order not in (None, ""):
        try:
            order = int(raw_order)
        except ValueError as exc:
            raise ValueError(f"{owner} hook order {raw_order!r} is not an integer") from exc
        if not 1 <= order <= 999999:
            raise ValueError(f"{owner} hook order {order} is outside 1..999999")

    if platform in _VYOS_KINDS:
        # A base chain is the device's own forwarding path: it attaches at the
        # device. The chassis it attached at until 2026-10-29 is refused, naming
        # where it goes, rather than read as the same device.
        if attachment_kind != ":Device":
            raise ValueError(
                f"VyOS hook {owner} must attach to its device (:Device), "
                f"not {attachment_kind}")
        if attachment_name != target:
            raise ValueError(f"VyOS hook {owner} attaches to foreign device {attachment_name}")
        if table is None:
            table = _legacy_vyos_table(ctx, owner, chain, order)
        if table is None:
            raise ValueError(f"VyOS hook {owner} states no table and its label proves none")
        table = _safe_atom(table, "hook table")
    elif platform == "nokia_srlinux":
        if attachment_kind not in _SR_INTERFACE_CLASSES:
            raise ValueError(
                f"SR Linux hook {owner} must attach to an L2/L3 interface, not {attachment_kind}")
        if order is not None:
            raise ValueError(
                f"SR Linux hook {owner} states order {order}, but an ACL binding has no rank")
        table = _safe_atom(table or "ipv4", "ACL family")
    elif platform == "linux":
        raise ValueError("filtering on a Linux endpoint is not modelled")
    else:
        raise ValueError(f"no HookPolicy write contract for platform {platform!r}")

    return _RawHook(
        owner=owner,
        classes=classes,
        target=target,
        platform=platform,
        chain=chain,
        table=table,
        order=order,
        interface=None if attachment_kind == ":Device" else attachment_name,
        ruleset_refs=_some_terms(ctx, owner, RULESET),
    )


def _raw_zone_pair(owner: str, classes: tuple[str, ...],
                   ctx: GraphContext) -> _RawZonePair:
    from_refs, from_options = _canonical_options(
        ctx, owner, FROM_ZONE, _zone_options, "zone name")
    to_refs, to_options = _canonical_options(
        ctx, owner, TO_ZONE, _zone_options, "zone name")
    ruleset_refs, ruleset_options = _canonical_options(
        ctx, owner, RULESET, _ruleset_options, "ruleset name",
        allow_unowned=True)

    common = set(from_options) & set(to_options)
    if ruleset_options:
        common &= set(ruleset_options)
    if not common:
        raise ValueError(
            f"{owner} does not describe one device-local zone pair: from targets "
            f"{sorted(from_options)}, to targets {sorted(to_options)}, ruleset targets "
            f"{sorted(ruleset_options)}")
    if len(common) > 1:
        raise ValueError(
            f"{owner} matches zone pairs on {sorted(common)}; the target is ambiguous")
    else:
        target = next(iter(common))
    if ctx.kind_of(target) not in _VYOS_KINDS:
        if ctx.kind_of(target) == "nokia_srlinux":
            raise ValueError("zones are not modelled for SR Linux")
        if ctx.kind_of(target) == "linux":
            raise ValueError("zones on a Linux endpoint are not modelled")
        raise ValueError(f"no ZonePairPolicy write contract for {ctx.kind_of(target)!r}")

    for role, name in (("from", from_options[target]), ("to", to_options[target])):
        if not _zone_has_native_member(ctx, target=target, zone_name=name):
            raise ValueError(
                f"{owner} {role} zone {name!r} on {target} has no valid "
                "target-local native interface member")

    return _RawZonePair(
        owner=owner,
        classes=classes,
        target=target,
        from_zone=from_options[target],
        to_zone=to_options[target],
        ruleset_refs=ruleset_refs,
    )


def _resolve_ruleset(raw: RawApplication, ctx: GraphContext,
                     iri_targets: Mapping[str, frozenset[str]]) -> str:
    references, options = _canonical_options(
        ctx, raw.owner, RULESET, _ruleset_options, "ruleset name",
        allow_unowned=True)
    for reference in references:
        if not isinstance(reference, URIRef):
            continue
        iri = _short(str(reference))
        users = iri_targets.get(iri, frozenset())
        if users and users != frozenset({raw.target}):
            raise ValueError(
                f"ruleset {iri} is applied from devices {sorted(users)}; one RDF "
                "ruleset cannot denote native rulesets on several devices")
    if options and raw.target not in options:
        raise ValueError(
            f"{raw.owner} on {raw.target} references a ruleset owned by "
            f"{sorted(options)}")
    if raw.target in options:
        return options[raw.target]
    names: set[str] = set()
    for reference in references:
        if not isinstance(reference, URIRef):
            continue
        iri = _short(str(reference))
        if iri_targets.get(iri) == frozenset({raw.target}):
            names.add(_safe_atom(_label(ctx, reference), "ruleset name"))
    if len(names) == 1:
        return next(iter(names))
    raise ValueError(
        f"{raw.owner} names no unique ruleset local to target {raw.target}")


def _base_chain_default(raw: _RawHook, ruleset: str,
                        ctx: GraphContext) -> str | None:
    hook_name = _label(ctx, raw.owner)
    if hook_name != ruleset:
        raise ValueError(
            f"rankless VyOS hook {raw.owner} names {hook_name!r}, but its base-chain "
            f"ruleset is {ruleset!r}; only the parser's equal-name signature proves "
            "a built-in chain default")

    candidates: set[URIRef] = {
        reference for reference in raw.ruleset_refs
        if isinstance(reference, URIRef)
    }
    for reference in raw.ruleset_refs:
        if not isinstance(reference, Literal):
            continue
        for subject in ctx.graph.subjects(RDF.type, _expand(RULESET_CLASS)):
            labels = tuple(ctx.graph.objects(subject, RDFS.label))
            if len(labels) != 1 or str(labels[0]) != ruleset:
                continue
            iri = _short(str(subject))
            try:
                if ctx.device_of(iri) == raw.target:
                    candidates.add(subject)
            except ValueError:
                continue
    if not candidates:
        raise ValueError(
            f"base-chain hook {raw.owner} has no concrete FirewallRuleset whose "
            "default action can be read")

    actions: set[str | None] = set()
    for candidate in sorted(candidates, key=str):
        iri = _short(str(candidate))
        if RULESET_CLASS not in _classes(ctx, candidate):
            raise ValueError(f"{iri} is not a {RULESET_CLASS}")
        if _label(ctx, candidate) != ruleset:
            raise ValueError(
                f"base-chain ruleset {iri} does not carry native name {ruleset!r}")
        defaults = _terms(ctx, iri, RULESET_DEFAULT)
        if len(defaults) > 1:
            raise ValueError(
                f"base-chain ruleset {iri} states {len(defaults)} "
                f"{RULESET_DEFAULT} values; at most one is allowed")
        # No default stated: the chain has no default-action leaf, which is a native
        # state of its own (the parser writes this chain because it holds rules).
        actions.add(str(defaults[0]) if defaults else None)
    if len(actions) != 1:
        raise ValueError(
            f"base-chain aliases for {raw.owner} state conflicting default actions "
            f"{sorted(str(action) for action in actions)}")
    return next(iter(actions))


def _record(raw: RawApplication, ruleset: str,
            ctx: GraphContext) -> ApplicationRecord:
    if isinstance(raw, _RawZonePair):
        record = ApplicationRecord(
            raw.owner,
            raw.classes,
            VyOSZonePairSeat(raw.target, raw.to_zone, raw.from_zone),
            VyOSZonePairValue(ruleset),
        )
        # Exercise both proven backend spellings before this record can participate in
        # a no-op.  Evidence gates whether deletion is *safe* for a transition; this
        # call establishes that the backend can at least address the projected seat.
        _binding_lines(record.seat, record.value)
        _delete_lines(record.seat, record.value)
        return record
    if raw.platform in _VYOS_KINDS:
        if raw.order is None:
            record = ApplicationRecord(
                raw.owner,
                raw.classes,
                VyOSBaseChainSeat(raw.target, raw.chain, raw.table),
                VyOSBaseChainValue(_base_chain_default(raw, ruleset, ctx)),
            )
            if record.value.default_action is not None:
                _binding_lines(record.seat, record.value)
            _delete_lines(record.seat, record.value)
            return record
        record = ApplicationRecord(
            raw.owner,
            raw.classes,
            VyOSHookSeat(raw.target, raw.chain, raw.table, raw.order),
            VyOSHookValue(ruleset),
        )
        _binding_lines(record.seat, record.value)
        _delete_lines(record.seat, record.value)
        return record

    # The SR parser deliberately appends the family to the graph ruleset identity so
    # equal native filter names in ipv4 and ipv6 remain different RDF resources.  The
    # device path carries the name and family separately; passing the graph label
    # through verbatim creates a different, usually nonexistent filter.
    suffix = f"-{raw.table}"
    if not ruleset.endswith(suffix) or ruleset == suffix:
        raise ValueError(
            f"SR Linux ruleset identity {ruleset!r} does not prove a native filter "
            f"name for family {raw.table!r}; expected the parser's '<name>{suffix}' form")
    native_name = _safe_atom(ruleset[:-len(suffix)], "ACL filter name")
    assert raw.interface is not None
    record = ApplicationRecord(
        raw.owner,
        raw.classes,
        SRLinuxHookSeat(raw.target, raw.interface, raw.chain, raw.table, native_name),
        SRLinuxHookValue(),
    )
    _binding_lines(record.seat, record.value)
    _delete_lines(record.seat, record.value)
    return record


def project_applications(ctx: GraphContext) -> ApplicationProjection:
    """Project every Hook/ZonePair in one complete graph before comparing graphs."""
    individuals, _ignored = _individuals(ctx.graph)
    raws: list[RawApplication] = []
    issues: list[ProjectionIssue] = []

    for owner, individual in sorted(individuals.items()):
        classes = tuple(sorted(individual.classes))
        try:
            application_classes = individual.classes & {HOOK_CLASS, ZONE_PAIR_CLASS}
            if len(application_classes) > 1:
                raise ValueError(
                    f"{owner} is both HookPolicy and ZonePairPolicy; one RDF owner "
                    "cannot choose two native application grammars")
            if HOOK_CLASS in application_classes:
                raws.append(_raw_hook(owner, classes, ctx))
            elif ZONE_PAIR_CLASS in application_classes:
                raws.append(_raw_zone_pair(owner, classes, ctx))
        except Exception as exc:
            issues.append(ProjectionIssue(
                owner, classes, f"{type(exc).__name__}: {exc}"))

    by_reference: dict[str, set[str]] = defaultdict(set)
    for raw in raws:
        for reference in raw.ruleset_refs:
            if isinstance(reference, URIRef):
                by_reference[_short(str(reference))].add(raw.target)
    iri_targets = {iri: frozenset(targets) for iri, targets in by_reference.items()}

    records: dict[str, ApplicationRecord] = {}
    for raw in raws:
        try:
            records[raw.owner] = _record(
                raw, _resolve_ruleset(raw, ctx, iri_targets), ctx)
        except Exception as exc:
            issues.append(ProjectionIssue(
                raw.owner, raw.classes, f"{type(exc).__name__}: {exc}"))
    return ApplicationProjection(records=records, issues=issues)


def _reduce(records: Mapping[str, ApplicationRecord]) -> tuple[
        dict[ApplicationSeat, MergedApplication],
        list[tuple[ApplicationSeat, tuple[ApplicationRecord, ...]]]]:
    grouped: dict[ApplicationSeat, list[ApplicationRecord]] = defaultdict(list)
    for record in records.values():
        grouped[record.seat].append(record)
    merged: dict[ApplicationSeat, MergedApplication] = {}
    conflicts: list[tuple[ApplicationSeat, tuple[ApplicationRecord, ...]]] = []
    for seat, claims in sorted(grouped.items(), key=lambda item: repr(item[0])):
        values = {claim.value for claim in claims}
        if len(values) != 1:
            conflicts.append((seat, tuple(sorted(claims, key=lambda claim: claim.owner))))
            continue
        if _claims_vacancy(next(iter(values))):
            # The graph says the seat holds nothing: no native occupant to merge.
            continue
        merged[seat] = MergedApplication(
            seat=seat,
            value=next(iter(values)),
            owners=frozenset(claim.owner for claim in claims),
        )
    return merged, conflicts


def _claims_vacancy(value: ApplicationValue) -> bool:
    """A base chain stating no default-action claims its default seat vacant."""
    return isinstance(value, VyOSBaseChainValue) and value.default_action is None


def _same_native_value(left: ApplicationValue,
                       right: ApplicationValue) -> bool:
    if type(left) is not type(right):
        return False
    if isinstance(left, VyOSHookValue):
        assert isinstance(right, VyOSHookValue)
        return left.action == right.action and left.ruleset == right.ruleset
    if isinstance(left, VyOSBaseChainValue):
        assert isinstance(right, VyOSBaseChainValue)
        return left.default_action == right.default_action
    if isinstance(left, VyOSZonePairValue):
        assert isinstance(right, VyOSZonePairValue)
        return left.ruleset == right.ruleset
    if isinstance(left, SRLinuxHookValue):
        assert isinstance(right, SRLinuxHookValue)
        return left.present == right.present
    return left == right


def _evidence_for(seat: ApplicationSeat,
                  evidence: ApplicationNativeEvidence):
    if isinstance(seat, VyOSHookSeat):
        return evidence.vyos_hooks
    if isinstance(seat, VyOSBaseChainSeat):
        return evidence.vyos_base_chains
    if isinstance(seat, VyOSZonePairSeat):
        return evidence.vyos_zone_pairs
    return evidence.srlinux_hooks


def _evidence_items(evidence: ApplicationNativeEvidence):
    yield from evidence.vyos_hooks.items()
    yield from evidence.vyos_base_chains.items()
    yield from evidence.vyos_zone_pairs.items()
    yield from evidence.srlinux_hooks.items()


def _carry_protected_claims(
        source: Mapping[ApplicationSeat, MergedApplication],
        desired: Mapping[ApplicationSeat, MergedApplication],
        handled: set[str],
        ) -> tuple[dict[ApplicationSeat, MergedApplication],
                   list[tuple[frozenset[str], str]]]:
    """Carry config-to-observed and other non-delta occupants into the target."""
    target = dict(desired)
    failures: list[tuple[frozenset[str], str]] = []
    for seat, previous in source.items():
        protected = previous.owners - handled
        if not protected:
            continue
        wanted = target.get(seat)
        if wanted is None:
            target[seat] = MergedApplication(
                seat, previous.value, frozenset(protected))
        elif _same_native_value(previous.value, wanted.value):
            target[seat] = MergedApplication(
                seat, wanted.value, wanted.owners | protected)
        else:
            affected = frozenset((previous.owners | wanted.owners) & handled)
            failures.append((
                affected,
                f"native application seat {seat} remains claimed by unchanged/non-"
                f"configuration owners {sorted(protected)}, so it cannot change from "
                f"{previous.value!r} to {wanted.value!r}",
            ))
    return target, failures


def _overlay_native_evidence(
        source_graph: Mapping[ApplicationSeat, MergedApplication],
        desired_graph: Mapping[ApplicationSeat, MergedApplication],
        handled: set[str], evidence: ApplicationNativeEvidence,
        ) -> tuple[dict[ApplicationSeat, MergedApplication],
                   dict[ApplicationSeat, MergedApplication],
                   list[tuple[frozenset[str], str]]]:
    """Use explicit observations as the authoritative native preimage.

    An observed occupant absent from the source graph is external.  It is preserved,
    except that an exactly equal desired binding is a native no-op.  Only a graph-owned
    preimage whose every owner participates in this transaction may be replaced or
    removed.
    """
    source = dict(source_graph)
    target = dict(desired_graph)
    failures: list[tuple[frozenset[str], str]] = []
    for seat, observed in _evidence_items(evidence):
        previous = source_graph.get(seat)
        wanted = target.get(seat)
        affected = frozenset(
            ((previous.owners if previous else frozenset())
             | (wanted.owners if wanted else frozenset())) & handled)
        if observed is None:
            source.pop(seat, None)
            continue

        source[seat] = MergedApplication(
            seat, observed, previous.owners if previous else frozenset())
        if previous is not None and not _same_native_value(
                previous.value, observed):
            failures.append((
                affected,
                f"observed state for {seat} differs from the source graph: "
                f"observed {observed!r}, graph {previous.value!r}",
            ))
            continue

        if wanted is None:
            if (previous is None or not previous.owners
                    or not previous.owners <= handled):
                target[seat] = MergedApplication(
                    seat, observed,
                    (previous.owners - handled) if previous else frozenset())
            continue

        if _same_native_value(wanted.value, observed):
            if previous is None:
                failures.append((
                    affected,
                    f"native seat {seat} already carries the requested value outside "
                    "the source graph; persistent ownership metadata is unavailable, "
                    "so accepting this RDF addition would let a later graph removal "
                    "delete an operator binding",
                ))
                continue
            # Carry complete observed siblings into both sides.  This preserves a
            # graph-owned binding without dropping native leaves the ontology lacks.
            target[seat] = MergedApplication(seat, observed, wanted.owners)
            continue

        if previous is None:
            failures.append((
                affected,
                f"native seat {seat} is occupied outside the source projection by "
                f"{observed!r}; refusing to overwrite an operator binding",
            ))
        elif not previous.owners <= handled:
            failures.append((
                affected,
                f"native seat {seat} has protected source owners "
                f"{sorted(previous.owners - handled)}; refusing replacement",
            ))
    return source, target, failures


def _native_seat(seat: ApplicationSeat) -> NativeSeat:
    if isinstance(seat, VyOSHookSeat):
        return NativeSeat("vyos-hook-rule", (seat.chain, seat.table, str(seat.order)))
    if isinstance(seat, VyOSBaseChainSeat):
        return NativeSeat("vyos-base-chain-default", (seat.chain, seat.table))
    if isinstance(seat, SRLinuxHookSeat):
        return NativeSeat(
            "srl-acl-binding",
            (seat.interface, seat.direction, seat.filter_name, seat.family),
        )
    form = "intra" if seat.intra else "inter"
    return NativeSeat("vyos-zone-pair", (form, seat.to_zone, seat.from_zone))


def _binding_lines(seat: ApplicationSeat, value: ApplicationValue) -> tuple[str, ...]:
    backend = backend_for("vyos" if not isinstance(seat, SRLinuxHookSeat)
                          else "nokia_srlinux")
    assert backend is not None
    if isinstance(seat, VyOSHookSeat):
        assert isinstance(value, VyOSHookValue)
        return tuple(backend.hook_binding(
            chain=seat.chain, table=seat.table, order=seat.order,
            ruleset=value.ruleset, interface=None))
    if isinstance(seat, VyOSBaseChainSeat):
        assert isinstance(value, VyOSBaseChainValue)
        if value.default_action is None:
            raise ValueError(
                f"base chain {seat.chain} {seat.table} states no default action; "
                "a vacant default has nothing to bind")
        return (backend.firewall_base_chain_default(
            chain=seat.chain, table=seat.table,
            default_action=value.default_action),)
    if isinstance(seat, SRLinuxHookSeat):
        # The filter alone: this renders a binding into an ``acl interface`` entry
        # that is already there -- a replacement at an occupied seat, or the
        # compensation for a delete that removed the filter and left the entry.
        # An install that has to create the entry goes through _srl_install_lines.
        return (backend.acl_filter_binding(
            chain=seat.direction, table=seat.family,
            ruleset=seat.filter_name, interface=seat.interface),)
    assert isinstance(value, VyOSZonePairValue)
    return (backend.zone_pair_binding(
        to_zone=seat.to_zone, from_zone=seat.from_zone,
        ruleset=value.ruleset),)


def _delete_lines(seat: ApplicationSeat, value: ApplicationValue) -> tuple[str, ...]:
    backend = backend_for("vyos" if not isinstance(seat, SRLinuxHookSeat)
                          else "nokia_srlinux")
    assert backend is not None
    if isinstance(seat, VyOSHookSeat):
        assert isinstance(value, VyOSHookValue)
        return (backend.delete_hook_binding(
            chain=seat.chain, table=seat.table, order=seat.order,
            ruleset=value.ruleset, interface=None),)
    if isinstance(seat, VyOSBaseChainSeat):
        assert isinstance(value, VyOSBaseChainValue)
        return (backend.delete_firewall_base_chain_default(
            chain=seat.chain, table=seat.table),)
    if isinstance(seat, SRLinuxHookSeat):
        return (backend.delete_hook_binding(
            chain=seat.direction, table=seat.family, order=None,
            ruleset=seat.filter_name, interface=seat.interface),)
    assert isinstance(value, VyOSZonePairValue)
    # This is intentionally the shipped, parent-subtree spelling.  It is used only
    # after evidence proves the subtree has no unmodelled sibling leaf.
    return (backend.delete_zone_pair_binding(
        to_zone=seat.to_zone, from_zone=seat.from_zone),)


def _check_old_evidence(seat: ApplicationSeat, value: ApplicationValue,
                        evidence: ApplicationNativeEvidence, *, destructive: bool) -> None:
    if isinstance(seat, VyOSHookSeat):
        observations = evidence.vyos_hooks
        family = "VyOS hook rule"
    elif isinstance(seat, VyOSBaseChainSeat):
        observations = evidence.vyos_base_chains
        family = "VyOS base-chain default"
    elif isinstance(seat, VyOSZonePairSeat):
        observations = evidence.vyos_zone_pairs
        family = "VyOS zone-pair subtree"
    else:
        observations = evidence.srlinux_hooks
        family = "SR Linux ACL binding"
    if seat not in observations:
        raise ValueError(f"no complete native evidence for occupied {family} {seat}")
    observed = observations[seat]
    if observed is None:
        raise ValueError(f"native evidence says occupied {family} {seat} is vacant")
    if not _same_native_value(value, observed):
        raise ValueError(f"native evidence for {family} {seat} differs from the source graph")
    if (destructive and isinstance(
            observed, (VyOSHookValue, VyOSZonePairValue, SRLinuxHookValue))
            and observed.extra_leaves):
        paths = ", ".join(path for path, _ in observed.extra_leaves)
        raise ValueError(
            f"cannot delete {family} {seat}: source carries unmodelled native leaves {paths}")


def _srl_install_lines(seat: SRLinuxHookSeat,
                       evidence: ApplicationNativeEvidence
                       ) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Forward and compensation for a binding installed at a vacant SR Linux seat.

    The vacant seat is the filter, not the ``acl interface`` entry it lives in. When
    that entry has to be created, the plan attaches it and takes the whole entry back
    on rollback; when the device already has it, the entry and its attachment are the
    operator's and only the filter this plan added comes off again. Which of the two
    it is, is a fact about the device, so the plan states it only from evidence.
    """
    backend = backend_for("nokia_srlinux")
    assert backend is not None
    present = evidence.srlinux_acl_interfaces.get((seat.target, seat.interface))
    if present is None:
        raise ValueError(
            f"native presence of acl interface {seat.interface!r} on {seat.target} is "
            f"unknown; a binding that may or may not have to create the list entry "
            f"has no exact rollback")
    if present:
        # The entry and its interface-ref are already there; creating them again would
        # put them into a compensation that never created them.
        return (backend.acl_filter_binding(
            chain=seat.direction, table=seat.family,
            ruleset=seat.filter_name, interface=seat.interface),), (
            backend.delete_hook_binding(
                chain=seat.direction, table=seat.family, order=None,
                ruleset=seat.filter_name, interface=seat.interface),)
    lines = backend.hook_binding(
        chain=seat.direction, table=seat.family, order=None,
        ruleset=seat.filter_name, interface=seat.interface)
    return tuple(lines), (backend.delete_acl_interface(interface=seat.interface),)


def _check_vacancy(seat: ApplicationSeat,
                   evidence: ApplicationNativeEvidence) -> None:
    observations = _evidence_for(seat, evidence)
    if seat not in observations:
        raise ValueError(
            f"native vacancy of {seat} is unknown; absence from the graph is not evidence")
    if observations[seat] is not None:
        raise ValueError(f"native seat {seat} is occupied outside the source projection")


def _transition(old: MergedApplication | None, new: MergedApplication | None,
                evidence: ApplicationNativeEvidence) -> tuple[int, NativeMutation]:
    assert old is not None or new is not None
    seat = (new or old).seat  # type: ignore[union-attr]
    owners = ((old.owners if old else frozenset())
              | (new.owners if new else frozenset()))
    if old is not None and new is not None:
        _check_old_evidence(seat, old.value, evidence, destructive=False)
        forward = _binding_lines(seat, new.value)
        rollback = _binding_lines(seat, old.value)
        phase = 0
        reason = f"replace native ruleset application at {seat}"
    elif new is not None:
        _check_vacancy(seat, evidence)
        if isinstance(seat, SRLinuxHookSeat):
            forward, rollback = _srl_install_lines(seat, evidence)
        else:
            forward = _binding_lines(seat, new.value)
            rollback = _delete_lines(seat, new.value)
        phase = 0
        reason = f"install native ruleset application at vacant {seat}"
    else:
        assert old is not None
        _check_old_evidence(seat, old.value, evidence, destructive=True)
        forward = _delete_lines(seat, old.value)
        rollback = _binding_lines(seat, old.value)
        phase = 1
        reason = f"remove complete native ruleset application at {seat}"
    if new is None:
        order = (ZONE_RELEASE if isinstance(seat, VyOSZonePairSeat)
                 else HOOK_RELEASE)
    else:
        order = (ZONE_BINDING if isinstance(seat, VyOSZonePairSeat)
                 else HOOK_BINDING)
    return phase, NativeMutation(
        target=seat.target,
        seat=_native_seat(seat),
        forward=forward,
        rollback=rollback,
        reason=reason,
        order=order,
        provenance=owners,
    )


def _unrepresentable(change_by_iri, owner: str, classes: tuple[str, ...],
                     why: str) -> Unrepresentable:
    change = change_by_iri.get(owner)
    return Unrepresentable(
        iri=owner,
        classes=classes if classes else tuple(sorted(change.subject.classes)) if change else (),
        kind=change.kind.value if change else "modified",
        why=why,
    )


def application_lifecycle_commit(*, target: str,
                                 prepare: Iterable[NativeMutation] = (),
                                 applications: Iterable[NativeMutation] = (),
                                 retire: Iterable[NativeMutation] = (),
                                 reason: str = "reconcile ruleset application lifecycle",
                                 order: int = ZONE_BINDING) -> NativeCommit:
    """Seal dependency preparation, application switch, and retirement in order.

    ``NativeCommit`` cannot span targets.  Callers integrating the standalone planner
    must therefore refuse a distributed lifecycle or make an explicit higher-level
    availability decision; silently flattening it would reopen the partial-failure
    window this helper closes.
    """
    mutations = tuple(prepare) + tuple(applications) + tuple(retire)
    wrong = sorted({mutation.target for mutation in mutations
                    if mutation.target != target})
    if wrong:
        raise ValueError(
            f"application lifecycle for {target} includes other targets {wrong}")
    return NativeCommit(target=target, mutations=mutations,
                        reason=reason, order=order)


def reconcile_applications(delta: Delta, ctx_before: GraphContext,
                           ctx_after: GraphContext,
                           *, evidence: ApplicationNativeEvidence | None = None,
                           ) -> ApplicationReconciliation:
    """Reconcile HookPolicy/ZonePairPolicy by native seat."""
    evidence = evidence or ApplicationNativeEvidence()
    # Full-render callers intentionally pass one context.  Until compile integration
    # explicitly delegates these families, claiming them here would suppress legacy
    # rendering without producing a replacement plan.
    if ctx_before is ctx_after:
        return ApplicationReconciliation(set(), [], [], [])
    change_by_iri = {change.subject.iri: change for change in delta.changes}
    old_projection = project_applications(ctx_before)
    new_projection = project_applications(ctx_after)
    handled: set[str] = set()
    for owner, change in change_by_iri.items():
        classes = ((change.before.classes if change.before else frozenset())
                   | (change.after.classes if change.after else frozenset()))
        if classes & {HOOK_CLASS, ZONE_PAIR_CLASS}:
            handled.add(owner)

    # A literal ruleset reference is not an RDF edge, so ``diff`` cannot pull its
    # application into the one-hop closure when the ruleset's label changes.  Native
    # projection can: claim every application whose resolved seat/value (or failure)
    # differs across the two complete graphs.  This is application-specific dependency
    # handling, not a generic unchanged-referrer shortcut.
    old_issues = {issue.owner: issue.why for issue in old_projection.issues}
    new_issues = {issue.owner: issue.why for issue in new_projection.issues}
    ruleset_transition = any(
        RULESET_CLASS in ((change.before.classes if change.before else frozenset())
                          | (change.after.classes if change.after else frozenset()))
        for change in delta.changes)
    if ruleset_transition:
        # An unchanged application can be unprojectable on both sides (for example,
        # its ruleset reference is dangling).  Its identical projection issue does
        # not prove independence from a ruleset rename/delete.  Claim the malformed
        # referrer so target-scoped lifecycle coupling withholds the firewall half.
        handled.update(old_issues)
        handled.update(new_issues)
    for owner in (set(old_projection.records) | set(new_projection.records)
                  | set(old_issues) | set(new_issues)):
        old_record = old_projection.records.get(owner)
        new_record = new_projection.records.get(owner)
        # A configuration application becoming observed is deliberately absent from
        # the delta and remains a protected claimant.  Dependency inference must not
        # turn that fact-kind boundary into an application removal.
        if (owner not in change_by_iri and (old_record is None or new_record is None)
                and old_issues.get(owner) is None
                and new_issues.get(owner) is None):
            continue
        if (old_record != new_record
                or old_issues.get(owner) != new_issues.get(owner)):
            handled.add(owner)
    if not handled:
        return ApplicationReconciliation(set(), [], [], [])
    old, old_conflicts = _reduce(old_projection.records)
    new, new_conflicts = _reduce(new_projection.records)

    diagnostics: list[Unrepresentable] = []
    seen: set[tuple[str, str]] = set()

    def record_classes(owner: str) -> tuple[str, ...]:
        record = (new_projection.records.get(owner)
                  or old_projection.records.get(owner))
        if record is not None:
            return record.classes
        change = change_by_iri.get(owner)
        if change is None:
            return ()
        return tuple(sorted(
            (change.before.classes if change.before else frozenset())
            | (change.after.classes if change.after else frozenset())))

    def report(owner: str, classes: tuple[str, ...], why: str) -> None:
        if owner not in handled or (owner, why) in seen:
            return
        seen.add((owner, why))
        diagnostics.append(_unrepresentable(
            change_by_iri, owner, classes, why))

    unhandled_projection_issues: list[ProjectionIssue] = []
    for issue in old_projection.issues + new_projection.issues:
        if issue.owner in handled:
            report(issue.owner, issue.classes, issue.why)
        else:
            unhandled_projection_issues.append(issue)

    # Complete-graph projection is the safety proof that no invisible alias owns a
    # seat we are about to vacate.  A malformed application outside the delta defeats
    # that proof, so every application transition is withheld rather than treating the
    # bad occupant as absent.
    for issue in unhandled_projection_issues:
        why = ("complete application projection contains unhandled malformed occupant "
               f"{issue.owner}: {issue.why}; native-seat impact is unknown")
        for owner in sorted(handled):
            report(owner, record_classes(owner), why)

    for seat, claims in old_conflicts + new_conflicts:
        owners = frozenset(claim.owner for claim in claims)
        if not owners & handled:
            why = (f"complete application projection contains an unhandled native-seat "
                   f"conflict at {seat}; native-seat impact is unknown")
            for owner in sorted(handled):
                report(owner, record_classes(owner), why)
            continue
        detail = ", ".join(
            f"{claim.owner}={claim.value!r}" for claim in claims)
        why = (f"native application seat {seat} has conflicting RDF owners: {detail}; "
               "one native seat holds one value")
        for claim in claims:
            report(claim.owner, claim.classes, why)

    # Validation happens above before any equal-seat/value no-op is considered.  A
    # device->interface edit that renders the same legacy VyOS lines is consequently
    # a refusal, not silence.
    for owner in sorted(set(old_projection.records) & set(new_projection.records)
                        & handled):
        before, after = old_projection.records[owner], new_projection.records[owner]
        if before.seat.target != after.seat.target:
            report(owner, after.classes,
                   f"{owner} moves from {before.seat.target} to {after.seat.target}; "
                   "a NativeCommit cannot span devices")
        elif before.seat != after.seat:
            occupied = old.get(after.seat)
            protected = ((occupied.owners - handled)
                         if occupied is not None else frozenset())
            if protected:
                report(
                    owner,
                    after.classes,
                    f"{owner} moves onto native application seat {after.seat}, which "
                    f"is already claimed by unchanged owners {sorted(protected)}; "
                    "equal values do not prove that two RDF applications are one "
                    "operator-owned binding",
                )

    # A remove+add under changed RDF identity must not disguise a distributed move.
    # Native properties can change at the same time as the IRI, so equality of a
    # portable signature is not evidence.  Refusing coincident independent edits is
    # conservative; emitting two loose device transactions can strand either half.
    old_only = [record for owner, record in old_projection.records.items()
                if owner in handled and owner not in new_projection.records]
    new_only = [record for owner, record in new_projection.records.items()
                if owner in handled and owner not in old_projection.records]
    for before in old_only:
        for after in new_only:
            if before.seat.target == after.seat.target:
                continue
            why = ("RDF identity churn may hide a native ruleset-application move "
                   f"from {before.seat.target} to {after.seat.target}; distributed "
                   "remove/add application transactions are refused even when native "
                   "rank or value changes simultaneously")
            report(before.owner, before.classes, why)
            report(after.owner, after.classes, why)

    if diagnostics:
        return ApplicationReconciliation(handled, [], [], diagnostics)

    relevant_seats = {
        seat for seat in set(old) | set(new)
        if (((old[seat].owners if seat in old else frozenset())
             | (new[seat].owners if seat in new else frozenset())) & handled)
    }
    desired, carry_failures = _carry_protected_claims(old, new, handled)
    source, desired, evidence_failures = _overlay_native_evidence(
        old, desired, handled, evidence)
    for owners, why in carry_failures + evidence_failures:
        for owner in sorted(owners):
            report(owner, record_classes(owner), why)
    if diagnostics:
        return ApplicationReconciliation(handled, [], [], diagnostics)

    changed = {
        seat for seat in relevant_seats
        if (seat not in source or seat not in desired
            or source[seat].value != desired[seat].value)
    }
    planned: dict[str, list[tuple[int, NativeMutation]]] = defaultdict(list)
    try:
        for seat in sorted(changed, key=repr):
            phase, mutation = _transition(
                source.get(seat), desired.get(seat), evidence)
            planned[mutation.target].append((phase, mutation))
    except Exception as exc:
        owners = ((source[seat].owners if seat in source else frozenset())
                  | (desired[seat].owners if seat in desired else frozenset()))
        why = f"{type(exc).__name__}: {exc}"
        for owner in sorted(owners):
            report(owner, record_classes(owner), why)
        return ApplicationReconciliation(handled, [], [], diagnostics)

    mutations: list[NativeMutation] = []
    commits: list[NativeCommit] = []
    for target, entries in sorted(planned.items()):
        ordered = tuple(mutation for _phase, mutation in sorted(
            entries,
            key=lambda item: (item[0], item[1].order,
                              item[1].seat.kind, item[1].seat.key),
        ))
        if len(ordered) == 1:
            mutations.append(ordered[0])
        elif ordered:
            commits.append(NativeCommit(
                target=target,
                mutations=ordered,
                reason="atomically reconcile native ruleset application seats",
                order=min(mutation.order for mutation in ordered),
            ))
    return ApplicationReconciliation(handled, mutations, commits, [])


__all__ = [
    "ApplicationNativeEvidence", "ApplicationProjection",
    "ApplicationReconciliation", "ApplicationRecord", "MergedApplication",
    "ProjectionIssue", "SRLinuxHookSeat", "SRLinuxHookValue",
    "VyOSBaseChainSeat", "VyOSBaseChainValue",
    "VyOSHookSeat", "VyOSHookValue", "VyOSZonePairSeat",
    "VyOSZonePairValue", "application_lifecycle_commit",
    "project_applications", "reconcile_applications",
]
