"""Reconcile the administrative state of a routing instance by its native seat.

A :Routing_Table individual carries :routingAdminStatus, the one fact of its own the
graph configures: whether the instance forwards. Shutting it is what
`set / network-instance default admin-state disable` does on SR Linux and what
`set system ip disable-forwarding` does on VyOS. The instance keeps every static
route it was configured with and loses every active one, so the table is the
seat and the routes are consequences; a graph that expresses the fault as the
table's state can express the repair as one line.

baseV2 states the same VyOS leaf a second time, as the device's `:ipForwarding`: the
graph builder reads both off `system ip disable-forwarding`. Either fact moving reaches
the one seat, and the two must agree in the target graph -- `ipForwarding true` with
`routingAdminStatus "up"` on the default table, or `false` with `"down"` -- or the graph
describes two states of one leaf and is refused. Forwarding is no configured leaf on the
other platforms: a Linux host's comes from its role, an SR Linux router's from its
network-instances, and an `:ipForwarding` edit there is refused by name.

Mirrors interface_reconcile's admin path: the seat is judged on fresh configured
evidence, a missing seat is unknown rather than permission to trust either graph,
and a value the live device already holds is a no-op the graph is told about.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from .backends import backend_for
from .context import GraphContext, _expand, _short
from .interface_evidence import (_MISSING, _UNKNOWN, _VYOS_KINDS, _field, _path,
                                 _root, _tagged)
from .model import (Change, ChangeKind, Delta, NativeMutation, NativeSeat,
                    Unrepresentable)
from .order import ROUTING_INSTANCE
from .registry import RDFS_LABEL

TABLE_CLASS = ":Routing_Table"
ADMIN_STATUS = ":routingAdminStatus"
VRF_NAME = ":vrfName"
DEVICE_CLASS = ":Device"
IP_FORWARDING = ":ipForwarding"
CONFIGURED_ON = ":routingConfiguredOn"
DEFAULT_VRF = "default"
UP = "up"
DOWN = "down"
#: Predicates a table or a device may change beside its state without leaving this
#: reconciler.
_INCIDENTAL = frozenset({":factKind", RDFS_LABEL})


@dataclass(frozen=True, order=True)
class InstanceSeat:
    target: str
    vrf: str


@dataclass(frozen=True)
class RoutingInstanceNativeEvidence:
    """Configured live state of the graph-touched instance seats.

    True is forwarding enabled. A seat that is absent is unknown: the reconciler
    then refuses rather than trusting the source graph as the rollback preimage.
    """

    states: Mapping[InstanceSeat, bool] = field(default_factory=dict)


@dataclass
class RoutingInstanceReconciliation:
    handled: set[str]
    mutations: list[NativeMutation]
    unrepresentable: list[Unrepresentable]


def _admin_value(individual) -> bool | None:
    raw = individual.value(ADMIN_STATUS)
    if raw == UP:
        return True
    if raw == DOWN:
        return False
    return None


def _forwarding_value(raw) -> bool | None:
    text = str(raw).strip().lower() if raw is not None else None
    if text in ("true", "1"):
        return True
    if text in ("false", "0"):
        return False
    return None


def _seat_of(change: Change, ctx: GraphContext) -> InstanceSeat | None:
    subject = change.subject
    target = ctx.device_of(subject.iri)
    vrf = subject.value(VRF_NAME)
    if target is None or not vrf:
        return None
    return InstanceSeat(target, vrf)


def _stated_states(seat: InstanceSeat, ctx: GraphContext) -> tuple[set, set]:
    """What the graph states of one seat: the table's admin states, the device's
    forwarding flags (the latter only for a VyOS default instance)."""
    from rdflib import RDF
    tables, forwarding = set(), set()
    for table in ctx.graph.subjects(RDF.type, _expand(TABLE_CLASS)):
        short = _short(table)
        try:
            if ctx.device_of(short) != seat.target:
                continue
        except ValueError:
            continue
        if str(ctx.graph.value(table, _expand(VRF_NAME))) != seat.vrf:
            continue
        for value in ctx.graph.objects(table, _expand(ADMIN_STATUS)):
            tables.add({UP: True, DOWN: False}.get(str(value), str(value)))
    if seat.vrf == DEFAULT_VRF and ctx.kind_of(seat.target) in _VYOS_KINDS:
        for device in ctx.graph.subjects(RDF.type, _expand(DEVICE_CLASS)):
            try:
                if ctx.device_of(_short(device)) != seat.target:
                    continue
            except ValueError:
                continue
            for value in ctx.graph.objects(device, _expand(IP_FORWARDING)):
                parsed = _forwarding_value(value)
                forwarding.add(str(value) if parsed is None else parsed)
    return tables, forwarding


def reconcile_routing_instances(delta: Delta, ctx_before: GraphContext,
                                ctx_after: GraphContext, *,
                                evidence: RoutingInstanceNativeEvidence | None = None,
                                ) -> RoutingInstanceReconciliation:
    """Atomic instance-state mutations for a real before/after graph pair.

    A MODIFIED table whose :routingAdminStatus moved, and a MODIFIED device whose
    :ipForwarding moved, are this reconciler's: a table that appears or disappears is a
    VRF lifecycle no backend names, and it stays with the generic path, which refuses
    it by class.
    """
    evidence = evidence or RoutingInstanceNativeEvidence()
    result = RoutingInstanceReconciliation(set(), [], [])
    if ctx_before is ctx_after:
        return result

    owners: dict[InstanceSeat, list[Change]] = {}
    for change in delta.changes:
        if change.kind is not ChangeKind.MODIFIED:
            continue
        subject = change.subject
        classes = tuple(sorted(subject.classes))

        def refuse(why: str, subject=subject, classes=classes) -> None:
            result.unrepresentable.append(Unrepresentable(
                iri=subject.iri, classes=classes, kind="modified", why=why))

        if TABLE_CLASS in subject.classes and ADMIN_STATUS in change.changed_predicates:
            fact = ADMIN_STATUS
        elif DEVICE_CLASS in subject.classes and IP_FORWARDING in change.changed_predicates:
            fact = IP_FORWARDING
        else:
            continue
        result.handled.add(subject.iri)
        others = change.changed_predicates - {fact} - _INCIDENTAL
        if others:
            refuse(f"{', '.join(sorted(others))} changed beside {fact}; the instance"
                   " state is the only fact of a routing table or a device's forwarding"
                   " this compiler writes, and the rest is refused rather than dropped")
            continue
        if fact == ADMIN_STATUS:
            if _admin_value(change.after) is None:
                refuse(f"{ADMIN_STATUS} {change.after.value(ADMIN_STATUS)!r} is outside"
                       f" the vocabulary {UP!r} | {DOWN!r}")
                continue
            seat = _seat_of(change, ctx_after)
        else:
            if _forwarding_value(change.after.value(IP_FORWARDING)) is None:
                refuse(f"{IP_FORWARDING} {change.after.value(IP_FORWARDING)!r} is not a"
                       " boolean")
                continue
            target = ctx_after.device_of(subject.iri)
            kind = ctx_after.kind_of(target) if target else "unknown"
            if kind not in _VYOS_KINDS:
                refuse(f"{IP_FORWARDING} of a {kind} device is not a leaf this compiler"
                       " writes: VyOS forwarding is `system ip disable-forwarding`, a"
                       " Linux host's follows its role and an SR Linux router's its"
                       " network-instances")
                continue
            seat = InstanceSeat(target, DEFAULT_VRF)
        if seat is None:
            refuse("the table resolves to no device, or names no VRF; the seat cannot"
                   " be addressed")
            continue
        owners.setdefault(seat, []).append(change)

    for seat, changes in sorted(owners.items()):
        provenance = frozenset(change.subject.iri for change in changes)

        def refuse_all(why: str) -> None:
            for change in changes:
                result.unrepresentable.append(Unrepresentable(
                    iri=change.subject.iri, classes=tuple(sorted(change.subject.classes)),
                    kind="modified", why=why))

        tables, forwarding = _stated_states(seat, ctx_after)
        stated = tables | forwarding
        if len(stated) != 1 or not isinstance(next(iter(stated)), bool):
            refuse_all(f"the target graph states the forwarding of instance {seat.vrf} on"
                       f" {seat.target} as {sorted(map(str, stated))} (table"
                       f" {ADMIN_STATUS}, device {IP_FORWARDING}); on {seat.target} both"
                       " are one native leaf and must agree")
            continue
        wanted = next(iter(stated))
        observed = evidence.states.get(seat)
        if observed is None:
            refuse_all(f"no fresh configured evidence for the routing instance {seat.vrf}"
                       f" on {seat.target}; the graph source is not a rollback preimage")
            continue
        if observed == wanted:
            # Already what the target says: a no-op the record names, not a repeat.
            continue
        backend = backend_for(ctx_after.kind_of(seat.target))
        render = getattr(backend, "routing_instance_admin_state", None)
        forward = render(vrf=seat.vrf, enabled=wanted) if render is not None else None
        rollback = render(vrf=seat.vrf, enabled=observed) if render is not None else None
        if forward is None or rollback is None:
            refuse_all(f"{ctx_after.kind_of(seat.target)} has no native command for the"
                       f" administrative state of routing instance {seat.vrf}")
            continue
        result.mutations.append(NativeMutation(
            target=seat.target,
            seat=NativeSeat("routing-instance", (seat.vrf,)),
            forward=(forward,),
            rollback=(rollback,),
            reason=(f"routing instance {seat.vrf} is administratively "
                    f"{UP if wanted else DOWN} in the target graph"),
            order=ROUTING_INSTANCE,
            provenance=provenance,
        ))
    return result


def _seats(ctx: GraphContext) -> set[InstanceSeat]:
    from rdflib import RDF, URIRef
    seats: set[InstanceSeat] = set()
    for iri in ctx.graph.subjects(RDF.type, URIRef(str(_expand(TABLE_CLASS)))):
        # The short form: device resolution falls back to the IRI's own segments,
        # which it reads off the prefixed spelling the individuals carry.
        short = _short(iri)
        target = ctx.device_of(short)
        vrf = ctx._literal(short, (VRF_NAME,))
        if target is not None and vrf:
            seats.add(InstanceSeat(target, vrf))
    return seats


def _srl_instance_states(source: Any, candidates: set[InstanceSeat]) -> Any:
    """Configured SR Linux `admin-state` of each network-instance."""
    root = _root(source, "network-instance")
    if root is _UNKNOWN:
        return _UNKNOWN
    instances = _tagged(_field(root, "network-instance"), ("name",))
    if instances is _UNKNOWN:
        return _UNKNOWN
    states: dict[InstanceSeat, bool] = {}
    for seat in sorted(candidates):
        node = instances.get(seat.vrf)
        if node is None:
            continue
        raw = _field(node, "admin-state")
        if raw == "enable":
            states[seat] = True
        elif raw == "disable":
            states[seat] = False
        # Missing, duplicated, structured, or foreign values stay unknown.
    return states


def _vyos_instance_states(source: Any, candidates: set[InstanceSeat]) -> Any:
    """Configured VyOS state: presence of the valueless `system ip disable-forwarding`."""
    root = _root(source, "system")
    if root is _UNKNOWN:
        return _UNKNOWN
    ip = _path(root, "system", "ip")
    if ip is _UNKNOWN:
        return _UNKNOWN
    disable = _MISSING if ip is _MISSING else _field(ip, "disable-forwarding")
    states: dict[InstanceSeat, bool] = {}
    for seat in sorted(candidates):
        if seat.vrf != "default":
            continue
        if disable is _MISSING:
            states[seat] = True
        elif disable is None or disable == "" or (
                isinstance(disable, Mapping) and not disable):
            states[seat] = False
    return states


def routing_instance_native_evidence(
        device_data: Mapping[str, Any] | None,
        ctx_before: GraphContext,
        ctx_after: GraphContext) -> RoutingInstanceNativeEvidence:
    """Fresh configured state of every routing instance either graph names."""
    seats = _seats(ctx_before) | _seats(ctx_after)
    by_target: dict[str, set[InstanceSeat]] = {}
    for seat in seats:
        by_target.setdefault(seat.target, set()).add(seat)
    states: dict[InstanceSeat, bool] = {}
    for target, candidates in sorted(by_target.items()):
        record = (device_data or {}).get(target)
        if not isinstance(record, Mapping) or record.get("ok") is False:
            continue
        kinds = {ctx_before.kind_of(target), ctx_after.kind_of(target)}
        if len(kinds) != 1:
            continue
        kind = next(iter(kinds))
        recorded_kind = record.get("kind")
        if recorded_kind is not None and not (
                recorded_kind == kind
                or recorded_kind in _VYOS_KINDS and kind in _VYOS_KINDS):
            continue
        running = record.get("running")
        if kind == "nokia_srlinux":
            observed = _srl_instance_states(running, candidates)
        elif kind in _VYOS_KINDS:
            observed = _vyos_instance_states(running, candidates)
        else:
            continue
        if observed is not _UNKNOWN:
            states.update(observed)
    return RoutingInstanceNativeEvidence(states=states)
