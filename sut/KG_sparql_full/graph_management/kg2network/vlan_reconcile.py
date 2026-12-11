"""VLAN membership as a native seat.

A port belongs to a VLAN when its bridged subinterface is bound into the VLAN's
mac-vrf (SR Linux), when the parent carries a vif for it (VyOS), or when the switchport
names it (EOS: `switchport access vlan N`, `switchport trunk allowed vlan ... N`). baseV2
states membership on the port: `:accessVlan` for the untagged VLAN of an access port and
`:trunkAllowedVlan` for every VLAN a trunk carries tagged, so a membership change is a
MODIFIED :L2Interface whose VLAN set moved. The stated form must agree with the port's
live mode, read from the device: changing a port between access and trunk
(`:interfaceMode`) is not a membership change and is refused by name.

Scope, stated: membership of a VLAN that already exists on the device. Creating or
deleting the VLAN itself (an ADDED or REMOVED :VLANid, or a VLAN the device does not
declare) is a lifecycle this compiler does not model and refuses by name. Every
transition is judged against live evidence: joining needs the VLAN present and the port
absent from it, leaving needs observed presence, and an unknown port or VLAN refuses.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping
from dataclasses import dataclass, field

from rdflib import RDFS

from .backends import backend_for
from .context import GraphContext, _expand, _short
from .diff import _individuals
from .interface_reconcile import _one_interface_label
from .model import (Change, ChangeKind, Delta, Individual, NativeMutation, NativeSeat,
                    Unrepresentable)
from .order import VLAN_JOIN, VLAN_LEAVE

VLAN_CLASS = ":VLANid"
PORT_CLASS = ":L2Interface"
#: The untagged VLAN of an access port, and the tagged VLANs of a trunk.
ACCESS_VLAN = ":accessVlan"
TRUNK_VLAN = ":trunkAllowedVlan"
VLAN_NUMBER = ":vlanNumber"
_VYOS_KINDS = frozenset({"vyos", "vyosnetworks_vyos"})


@dataclass(frozen=True, order=True)
class VlanSeat:
    target: str
    port: str
    vlan: int


@dataclass(frozen=True)
class VlanMembershipObservation:
    """Live facts one membership transition is judged on."""

    present: bool            # the port is bound into this VLAN on the device
    vlan_exists: bool        # the VLAN's native container (mac-vrf) exists
    tagged: bool | None      # port mode: True trunk, False access, None unknown
    occupied: bool = False   # VyOS: the vif carries configuration of its own


@dataclass(frozen=True)
class VlanMembershipNativeEvidence:
    memberships: Mapping[VlanSeat, VlanMembershipObservation] = field(
        default_factory=dict)


@dataclass
class VlanProjection:
    seats: dict[VlanSeat, set[str]]                  # seat -> owner :L2Interface IRIs
    issues: list[tuple[str, tuple[str, ...], str]]
    #: seat -> whether the graph states it tagged (:trunkAllowedVlan)
    tagged: dict[VlanSeat, bool] = field(default_factory=dict)


@dataclass
class VlanReconciliation:
    handled: set[str]
    mutations: list[NativeMutation]
    unrepresentable: list[Unrepresentable]


def _vlan_number(individual: Individual, ctx: GraphContext) -> int | None:
    raw = individual.value(VLAN_NUMBER)
    if raw is None:
        raw = ctx.graph.value(_expand(individual.iri), RDFS.label)
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        return None


def _project(ctx: GraphContext) -> VlanProjection:
    individuals, _ignored = _individuals(ctx.graph)
    seats: dict[VlanSeat, set[str]] = defaultdict(set)
    tagged: dict[VlanSeat, bool] = {}
    issues: list[tuple[str, tuple[str, ...], str]] = []
    for iri, individual in sorted(individuals.items()):
        if PORT_CLASS not in individual.classes:
            continue
        stated = ([(reference, False) for reference in individual.values(ACCESS_VLAN)]
                  + [(reference, True) for reference in individual.values(TRUNK_VLAN)])
        if not stated:
            continue
        classes = tuple(sorted(individual.classes))
        try:
            target = ctx.device_of(iri)
            if target is None:
                raise ValueError(f"no device owns {iri}")
            port = _one_interface_label(individual, ctx)
        except Exception as exc:  # noqa: BLE001 - every reason becomes a refusal
            issues.append((iri, classes, f"{type(exc).__name__}: {exc}"))
            continue
        if len(individual.values(ACCESS_VLAN)) > 1:
            issues.append((iri, classes, f"{iri} states {len(individual.values(ACCESS_VLAN))} "
                                         f"{ACCESS_VLAN} values; an access port carries one "
                                         "untagged VLAN"))
            continue
        for reference, is_tagged in stated:
            vlan = individuals.get(_short(reference))
            number = (_vlan_number(vlan, ctx)
                      if vlan is not None and VLAN_CLASS in vlan.classes else None)
            if number is None:
                issues.append((iri, classes, f"{_short(reference)} is not a {VLAN_CLASS} "
                                             "with a numeric :vlanNumber in this graph"))
                continue
            seat = VlanSeat(target, port, number)
            if tagged.get(seat, is_tagged) != is_tagged:
                issues.append((iri, classes, f"{iri} states VLAN {number} both as "
                                             f"{ACCESS_VLAN} and {TRUNK_VLAN}"))
                continue
            tagged[seat] = is_tagged
            seats[seat].add(iri)
    return VlanProjection(dict(seats), issues, tagged)


def membership_moved(change: Change) -> bool:
    """Whether a change moves a port's VLAN memberships."""
    def stated(individual):
        if individual is None:
            return (), ()
        return (tuple(sorted(individual.values(ACCESS_VLAN))),
                tuple(sorted(individual.values(TRUNK_VLAN))))
    return stated(change.before) != stated(change.after)


def reconcile_vlans(delta: Delta, ctx_before: GraphContext, ctx_after: GraphContext,
                    *, evidence: VlanMembershipNativeEvidence | None = None,
                    ) -> VlanReconciliation:
    """Return atomic VLAN membership mutations for a real before/after graph pair."""
    evidence = evidence or VlanMembershipNativeEvidence()
    # A :VLANid is claimed for its lifecycle (refused below); a port for the
    # memberships it states, and only when they moved -- its admin state, MTU and
    # zone are interface_reconcile's.
    changes = {change.subject.iri: change for change in delta.changes
               if VLAN_CLASS in change.subject.classes
               or (PORT_CLASS in change.subject.classes and membership_moved(change))}
    result = VlanReconciliation(set(changes), [], [])
    if not changes or ctx_before is ctx_after:
        return result

    def refuse(iri: str, classes, kind: str, why: str) -> None:
        result.unrepresentable.append(Unrepresentable(
            iri=iri, classes=tuple(sorted(classes)), kind=kind, why=why))

    lifecycle: set[str] = set()
    for iri, change in sorted(changes.items()):
        if VLAN_CLASS not in change.subject.classes:
            continue
        if change.kind is not ChangeKind.MODIFIED:
            verb = "creating" if change.kind is ChangeKind.ADDED else "deleting"
            refuse(iri, change.subject.classes, change.kind.value,
                   f"VLAN lifecycle is not modelled: {verb} a VLAN (its mac-vrf, or a "
                   f"vif family) has no native seat here; only membership of an "
                   f"existing VLAN is compiled")
            lifecycle.add(iri)
        elif change.before and change.after and (
                _vlan_number(change.before, ctx_before)
                != _vlan_number(change.after, ctx_after)):
            refuse(iri, change.subject.classes, "modified",
                   "renumbering a VLAN is not a membership change and has no exact "
                   "native inverse")
            lifecycle.add(iri)
    handled = set(changes) - lifecycle
    # Membership is stated on the port, so a port joining a VLAN this same edit
    # creates (or leaving one it deletes) is a separate change; compiling it alone
    # would bind a port to a container the refused lifecycle never builds.
    refused_numbers = {number for iri in lifecycle
                       for side, ctx in ((changes[iri].before, ctx_before),
                                         (changes[iri].after, ctx_after))
                       if side is not None
                       for number in [_vlan_number(side, ctx)] if number is not None}

    old, new = _project(ctx_before), _project(ctx_after)
    for iri, classes, why in old.issues + new.issues:
        if iri in handled:
            refuse(iri, classes, "modified", why)

    additions = sorted(seat for seat in set(new.seats) - set(old.seats)
                       if new.seats[seat] & handled)
    removals = sorted(seat for seat in set(old.seats) - set(new.seats)
                      if old.seats[seat] & handled and old.seats[seat] <= handled)

    def backend_and_kind(seat: VlanSeat, ctx: GraphContext):
        kind = ctx.kind_of(seat.target)
        return backend_for(kind), kind

    for seat in additions:
        owners = sorted(new.seats[seat] & handled)
        observation = evidence.memberships.get(seat)
        backend, kind = backend_and_kind(seat, ctx_after)
        why = None
        if seat.vlan in refused_numbers:
            why = (f"{seat.port} on {seat.target} joins VLAN {seat.vlan}, whose "
                   f"lifecycle change in this same edit is refused")
        elif backend is None:
            why = f"no backend for platform {kind!r} on {seat.target}"
        elif observation is None:
            why = (f"live membership of {seat.port} in VLAN {seat.vlan} on "
                   f"{seat.target} is unknown; graph absence is not vacancy evidence")
        elif not observation.vlan_exists:
            why = (f"VLAN {seat.vlan} has no native container on {seat.target} "
                   f"(no mac-vrf vlan{seat.vlan}); creating one is a VLAN lifecycle "
                   f"this compiler does not model")
        elif observation.tagged is None:
            why = (f"the tagging mode of {seat.port} on {seat.target} is unknown, so "
                   f"the native form of its VLAN {seat.vlan} membership cannot be chosen")
        elif observation.tagged != new.tagged[seat]:
            why = _mode_mismatch(seat, new.tagged[seat], observation.tagged)
        elif observation.present:
            # Already a member before this graph edit: an add whose inverse would
            # delete a pre-existing binding makes rollback destructive.
            continue
        if why is None:
            forward = backend.vlan_member(port=seat.port, vlan=seat.vlan,
                                          tagged=new.tagged[seat])
            rollback = backend.delete_vlan_member(port=seat.port, vlan=seat.vlan,
                                                  tagged=new.tagged[seat])
            if not forward or not rollback:
                why = f"platform {kind!r} does not model VLAN membership"
        if why is not None:
            for owner in owners:
                refuse(owner, changes[owner].subject.classes, "modified", why)
            continue
        result.mutations.append(NativeMutation(
            target=seat.target,
            seat=NativeSeat("vlan-member", (seat.port, str(seat.vlan))),
            forward=tuple(forward), rollback=tuple(rollback),
            reason=f"{seat.port} joins VLAN {seat.vlan}",
            order=VLAN_JOIN, provenance=frozenset(owners)))

    for seat in removals:
        owners = sorted(old.seats[seat] & handled)
        observation = evidence.memberships.get(seat)
        backend, kind = backend_and_kind(seat, ctx_before)
        why = None
        if seat.vlan in refused_numbers:
            why = (f"{seat.port} on {seat.target} leaves VLAN {seat.vlan}, whose "
                   f"lifecycle change in this same edit is refused")
        elif backend is None:
            why = f"no backend for platform {kind!r} on {seat.target}"
        elif observation is None:
            why = (f"live presence of {seat.port} in VLAN {seat.vlan} on "
                   f"{seat.target} is unknown; removal requires observed presence")
        elif not observation.present:
            why = (f"live port {seat.port} is not a member of VLAN {seat.vlan} on "
                   f"{seat.target}; removal requires observed presence")
        elif observation.tagged is None:
            why = (f"the tagging mode of {seat.port} on {seat.target} is unknown, so "
                   f"the native form of its VLAN {seat.vlan} membership cannot be chosen")
        elif observation.tagged != old.tagged[seat]:
            why = _mode_mismatch(seat, old.tagged[seat], observation.tagged)
        elif observation.occupied:
            why = (f"vif {seat.vlan} on {seat.port} ({seat.target}) still carries "
                   f"configuration of its own; remove those facts first, deleting the "
                   f"vif underneath them is not a membership change")
        if why is None:
            forward = backend.delete_vlan_member(port=seat.port, vlan=seat.vlan,
                                                 tagged=old.tagged[seat])
            rollback = backend.vlan_member(port=seat.port, vlan=seat.vlan,
                                           tagged=old.tagged[seat])
            if not forward or not rollback:
                why = f"platform {kind!r} does not model VLAN membership"
        if why is not None:
            for owner in owners:
                refuse(owner, changes[owner].subject.classes, "modified", why)
            continue
        result.mutations.append(NativeMutation(
            target=seat.target,
            seat=NativeSeat("vlan-member", (seat.port, str(seat.vlan))),
            forward=tuple(forward), rollback=tuple(rollback),
            reason=f"{seat.port} leaves VLAN {seat.vlan}",
            order=VLAN_LEAVE, provenance=frozenset(owners)))

    # A port's leave and join are one move: when either half is refused, the other
    # half alone would strand the port (an access port that left VLAN 100 for a join
    # that never comes sits in VLAN 1), so nothing of a refused port compiles.
    refused = {item.iri for item in result.unrepresentable}
    result.mutations = [mutation for mutation in result.mutations
                        if not mutation.provenance & refused]
    result.handled = set(changes)
    return result


def _mode_mismatch(seat: VlanSeat, stated: bool, live: bool) -> str:
    def form(tagged: bool) -> str:
        return (f"a tagged member ({TRUNK_VLAN}) of a trunk" if tagged
                else f"the untagged VLAN ({ACCESS_VLAN}) of an access port")
    return (f"the graph states VLAN {seat.vlan} as {form(stated)} on {seat.port}, but "
            f"{seat.port} is {'a trunk' if live else 'an access port'} on {seat.target}; "
            "changing a port between access and trunk is not a membership change this "
            "compiler expresses")
