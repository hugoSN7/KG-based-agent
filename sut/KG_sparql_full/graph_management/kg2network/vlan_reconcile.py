"""VLAN membership, a switch's VLAN declarations and a port's mode, as native seats.

A port belongs to a VLAN when its bridged subinterface is bound into the VLAN's
mac-vrf (SR Linux), when the parent carries a vif for it (VyOS), or when the switchport
names it (EOS: `switchport access vlan N`, `switchport trunk allowed vlan ... N`). baseV2
states membership on the port: `:accessVlan` for the untagged VLAN of an access port and
`:trunkAllowedVlan` for every VLAN a trunk carries tagged, so a membership change is a
MODIFIED :L2Interface whose VLAN set moved. The stated form must agree with the mode the
port is in once the edit is applied.

Scope, stated. Every transition is judged against live evidence: joining needs the port
absent from the VLAN, leaving needs observed presence, and an unknown port, VLAN or mode
refuses.

- Membership: compiled on every platform whose backend writes it.
- A VLAN the device does not declare: a platform with a VLAN database of its own (EOS
  `vlan N`) has it declared before the join that needs it, and the rollback deletes it
  again; elsewhere (an SR Linux mac-vrf) it is refused by name. The graph has no VLAN
  database per device -- one :VLANid per number is shared by every device -- so a
  declaration is what a join needs and is never deleted when the last member leaves: the
  switch keeps the VLAN, and the graph rebuilt from it does not show it, as it shows no
  VLAN no port carries.
- A port's mode (`:interfaceMode`, "access" or "trunk"): written where the backend writes
  it (EOS `switchport mode`), judged on the live mode. On VyOS it is no leaf but a
  restatement of the vifs -- a port is a trunk exactly when it carries a VLAN -- certified
  against the memberships the edit leaves it with, and nothing is written. Refused by name
  elsewhere. The memberships the same edit states on the port are judged against the mode
  it ends in, and the ones it drops against the mode it leaves.
- The default access VLAN (`Backend.default_access_vlan`, EOS VLAN 1): an access port is
  in it by naming no VLAN, so leaving it, or joining it once the port has left its own,
  writes nothing, and a block may be a session of its own (`Plan.to_ani` groups the
  contiguous runs of the sorted plan), which the device answers with no difference. A
  move out of it is the join alone, or the port's change to a trunk, and the join's
  rollback lands the port back in it; a move into it is the leave alone. Leaving it for
  no other VLAN is refused: no command takes an access port out of it.
- An ADDED or REMOVED :VLANid: the shared node configures nothing by itself. Creating
  it compiles when ports carry it in the target graph and every device carrying it
  creates the VLAN with its ports: a switch that declares its own VLANs (the joins
  declare it there), or VyOS, where the VLAN is the vif the port's membership creates
  (and its L3 side, the gateway, an :L3Interface the address and interface reconcilers
  give an address, a zone and an admin state). Deleting it compiles when no port carries
  it any more, nothing else names it, and every device that carried it is of that kind.
  Elsewhere, and renumbering a VLAN anywhere, is refused by name.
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
from .order import PORT_MODE, VLAN_DECLARE, VLAN_JOIN, VLAN_LEAVE

VLAN_CLASS = ":VLANid"
PORT_CLASS = ":L2Interface"
#: The untagged VLAN of an access port, and the tagged VLANs of a trunk.
ACCESS_VLAN = ":accessVlan"
TRUNK_VLAN = ":trunkAllowedVlan"
VLAN_NUMBER = ":vlanNumber"
#: How a switchport carries its VLANs, and whether each value means tagged.
MODE = ":interfaceMode"
MODES = {"access": False, "trunk": True}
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
class PortModeObservation:
    """Live facts of one switchport a mode change, and the joins after it, are judged on."""

    tagged: bool | None                       # True trunk, False access, None unknown
    access_vlan: int | None = None            # its access VLAN (VLAN 1 when it names none)
    #: Its explicit trunk allowed list, kept while the port is an access port; None when
    #: it names none, which on a trunk means every VLAN.
    trunk_allowed: frozenset[int] | None = None


@dataclass(frozen=True)
class VlanMembershipNativeEvidence:
    memberships: Mapping[VlanSeat, VlanMembershipObservation] = field(
        default_factory=dict)
    #: (device, port) -> its live mode, for every port whose :interfaceMode the edit moves.
    ports: Mapping[tuple[str, str], PortModeObservation] = field(default_factory=dict)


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


def mode_moved(change: Change) -> bool:
    """Whether a change moves the :interfaceMode of a port both graphs hold."""
    return (change.kind is ChangeKind.MODIFIED and change.before is not None
            and change.after is not None
            and change.before.values(MODE) != change.after.values(MODE))


def port_mode_seats(ctx_before: GraphContext, ctx_after: GraphContext
                    ) -> set[tuple[str, str]]:
    """(device, port) of every port whose :interfaceMode differs between the graphs: the
    ports the evidence must read the live mode of. One that cannot be resolved is left
    out; the reconciler refuses it by name."""
    before, _ = _individuals(ctx_before.graph)
    after, _ = _individuals(ctx_after.graph)
    seats: set[tuple[str, str]] = set()
    for iri, individual in after.items():
        old = before.get(iri)
        if (PORT_CLASS not in individual.classes or old is None
                or old.values(MODE) == individual.values(MODE)):
            continue
        try:
            target = ctx_after.device_of(iri)
            port = _one_interface_label(individual, ctx_after)
        except Exception:  # noqa: BLE001 - the reconciler names the reason
            continue
        if target is not None:
            seats.add((target, port))
    return seats


def _after_mode_change(observation: VlanMembershipObservation,
                       port: PortModeObservation, vlan: int) -> VlanMembershipObservation:
    """The membership a seat holds once its port's mode change has run (`port` is the
    port as the change leaves it)."""
    if port.tagged:
        present = port.trunk_allowed is not None and vlan in port.trunk_allowed
    else:
        present = port.access_vlan == vlan
    return VlanMembershipObservation(present=present, vlan_exists=observation.vlan_exists,
                                     tagged=port.tagged, occupied=observation.occupied)


def _native(backend, method: str, **arguments):
    """A backend's rendering, None where the platform does not define the method: the
    backends implement `Backend` structurally and do not inherit its defaults."""
    render = getattr(backend, method, None) if backend is not None else None
    return render(**arguments) if render is not None else None


def _default_access_vlan(backend) -> int | None:
    """The VLAN an access port is in when its configuration names none, None where the
    platform has no such default (`Backend.default_access_vlan`)."""
    return getattr(backend, "default_access_vlan", None) if backend is not None else None


def _declares_vlans(ctx: GraphContext, target: str) -> bool:
    backend = backend_for(ctx.kind_of(target))
    return (bool(_native(backend, "vlan_declaration", vlan=1))
            and bool(_native(backend, "delete_vlan_declaration", vlan=1)))


def _vlan_rides_membership(ctx: GraphContext, target: str) -> bool:
    """Whether a VLAN comes and goes with its ports' membership on `target`: where the
    switch declares its own VLANs (the joins declare it there), and on VyOS, where the
    VLAN is the vif its port's membership creates and deletes."""
    return ctx.kind_of(target) in _VYOS_KINDS or _declares_vlans(ctx, target)


def _lifecycle_refusal(change: Change, old: VlanProjection, new: VlanProjection,
                       ctx_before: GraphContext, ctx_after: GraphContext) -> str | None:
    """Why creating or deleting a :VLANid does not compile, None when it does.

    The node is shared by every device and configures nothing by itself: what a VLAN is
    on a device is its ports' membership, judged seat by seat, and, on a platform with a
    VLAN database of its own, the declaration a join writes. So the node may come and
    go with its ports where every device concerned declares its own VLANs."""
    added = change.kind is ChangeKind.ADDED
    side, ctx = (change.after, ctx_after) if added else (change.before, ctx_before)
    verb = "creating" if added else "deleting"
    generic = (f"VLAN lifecycle is not modelled: {verb} a VLAN (its mac-vrf, or a vif "
               f"family) has no native seat here; only membership of an existing VLAN "
               f"is compiled")
    number = _vlan_number(side, ctx) if side is not None else None
    if number is None:
        return generic
    carriers = sorted(seat for seat in (new if added else old).seats if seat.vlan == number)
    if added and not carriers:
        return (f"VLAN lifecycle is not modelled for a VLAN no port carries: creating "
                f"VLAN {number} configures nothing until a port joins it (a switch "
                f"declares a VLAN for the ports that join it)")
    if not added:
        if any(seat.vlan == number for seat in new.seats):
            return (f"VLAN lifecycle is not modelled for a VLAN ports still carry: "
                    f"deleting VLAN {number} while a port states it")
        naming = sorted(_short(subject) for subject in
                        set(ctx_after.graph.subjects(None, _expand(change.subject.iri))))
        if naming:
            return (f"VLAN lifecycle is not modelled for a VLAN something still names: "
                    f"deleting VLAN {number} leaves {', '.join(naming)} naming it")
    for target in sorted({seat.target for seat in carriers}):
        if not _vlan_rides_membership(ctx, target):
            return (f"VLAN lifecycle is not modelled on {target} "
                    f"({ctx.kind_of(target)}): {verb} VLAN {number} there is a VLAN "
                    f"(its mac-vrf) this compiler does not create or delete; only "
                    f"membership of an existing VLAN is compiled")
    return None


def reconcile_vlans(delta: Delta, ctx_before: GraphContext, ctx_after: GraphContext,
                    *, evidence: VlanMembershipNativeEvidence | None = None,
                    ) -> VlanReconciliation:
    """Return atomic VLAN mutations for a real before/after graph pair: the switches'
    VLAN declarations, the ports' mode changes, and the memberships."""
    evidence = evidence or VlanMembershipNativeEvidence()
    # A :VLANid is claimed for its lifecycle; a port for the memberships it states and
    # its mode, and only when they moved -- its admin state, MTU and zone are
    # interface_reconcile's.
    changes = {change.subject.iri: change for change in delta.changes
               if VLAN_CLASS in change.subject.classes
               or (PORT_CLASS in change.subject.classes
                   and (membership_moved(change) or mode_moved(change)))}
    result = VlanReconciliation(set(changes), [], [])
    if not changes or ctx_before is ctx_after:
        return result

    def refuse(iri: str, classes, kind: str, why: str) -> None:
        result.unrepresentable.append(Unrepresentable(
            iri=iri, classes=tuple(sorted(classes)), kind=kind, why=why))

    old, new = _project(ctx_before), _project(ctx_after)

    lifecycle: set[str] = set()
    for iri, change in sorted(changes.items()):
        if VLAN_CLASS not in change.subject.classes:
            continue
        if change.kind is not ChangeKind.MODIFIED:
            why = _lifecycle_refusal(change, old, new, ctx_before, ctx_after)
            if why is not None:
                refuse(iri, change.subject.classes, change.kind.value, why)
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

    for iri, classes, why in old.issues + new.issues:
        if iri in handled:
            refuse(iri, classes, "modified", why)

    # A port's mode goes ahead of its memberships: the joins are judged against the
    # mode it ends in. `retagged` holds each port a mode change moves, as it leaves it.
    retagged: dict[tuple[str, str], PortModeObservation] = {}
    mode_refused: set[str] = set()
    for iri, change in sorted(changes.items()):
        if PORT_CLASS not in change.subject.classes or not mode_moved(change):
            continue
        why, mutation, port = _reconcile_mode(change, ctx_before, ctx_after, evidence)
        if why is not None:
            refuse(iri, change.subject.classes, "modified", why)
            mode_refused.add(iri)
            continue
        if mutation is not None:
            result.mutations.append(mutation)
            retagged[(mutation.target, port[0])] = port[1]

    # A VLAN a port keeps but carries in the other form (trunk 130 -> access 130) is a
    # leave in the old form and a join in the new one: same seat, other native lines.
    retyped = {seat for seat in set(new.seats) & set(old.seats)
               if old.tagged[seat] != new.tagged[seat]}
    additions = sorted(seat for seat in (set(new.seats) - set(old.seats)) | retyped
                       if new.seats[seat] & handled)
    removals = sorted(seat for seat in (set(old.seats) - set(new.seats)) | retyped
                      if old.seats[seat] & handled and old.seats[seat] <= handled)

    def backend_and_kind(seat: VlanSeat, ctx: GraphContext):
        kind = ctx.kind_of(seat.target)
        return backend_for(kind), kind

    # The ports that join, and leave, an access VLAN in this edit: a port moving out of
    # the default access VLAN, or into it, writes only the other half of the move.
    access_joins = {(seat.target, seat.port) for seat in additions if not new.tagged[seat]}
    access_leaves = {(seat.target, seat.port) for seat in removals if not old.tagged[seat]}

    #: (device, VLAN) -> the declaration a join needs, its compensation, the joiners.
    declarations: dict[tuple[str, int], tuple[list[str], list[str], set[str]]] = {}
    for seat in additions:
        owners = sorted(new.seats[seat] & handled)
        if set(owners) <= mode_refused:
            continue  # refused with its port's mode
        observation = evidence.memberships.get(seat)
        port_after = retagged.get((seat.target, seat.port))
        if observation is not None and port_after is not None:
            observation = _after_mode_change(observation, port_after, seat.vlan)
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
        elif observation.tagged is None:
            why = (f"the tagging mode of {seat.port} on {seat.target} is unknown, so "
                   f"the native form of its VLAN {seat.vlan} membership cannot be chosen")
        elif observation.tagged != new.tagged[seat]:
            why = _mode_mismatch(seat, new.tagged[seat], observation.tagged,
                                 writes_mode=_writes_mode(backend))
        elif not observation.vlan_exists:
            declaration = _native(backend, "vlan_declaration", vlan=seat.vlan)
            undeclaration = _native(backend, "delete_vlan_declaration", vlan=seat.vlan)
            if not declaration or not undeclaration:
                why = (f"VLAN {seat.vlan} has no native container on {seat.target} "
                       f"(no mac-vrf vlan{seat.vlan}); creating one is a VLAN lifecycle "
                       f"this compiler does not model")
            else:
                declarations.setdefault(
                    (seat.target, seat.vlan), (declaration, undeclaration, set()))[2].update(owners)
        if why is None and observation.present:
            # Already a member before this graph edit: an add whose inverse would
            # delete a pre-existing binding makes rollback destructive.
            continue
        if (why is None and not new.tagged[seat]
                and seat.vlan == _default_access_vlan(backend)
                and (seat.target, seat.port) in access_leaves):
            # The leave of the port's own access VLAN lands it here: this join would
            # write nothing, and alone in its session the device refuses it as no change.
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

    for (target, number), (forward, rollback, owners) in sorted(declarations.items()):
        result.mutations.append(NativeMutation(
            target=target,
            seat=NativeSeat("vlan", (str(number),)),
            forward=tuple(forward), rollback=tuple(rollback),
            reason=f"declare VLAN {number} on {target}",
            order=VLAN_DECLARE, provenance=frozenset(owners)))

    for seat in removals:
        owners = sorted(old.seats[seat] & handled)
        if set(owners) <= mode_refused:
            continue  # refused with its port's mode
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
            why = _mode_mismatch(seat, old.tagged[seat], observation.tagged,
                                 writes_mode=False)
        elif observation.occupied:
            why = (f"vif {seat.vlan} on {seat.port} ({seat.target}) still carries "
                   f"configuration of its own; remove those facts first, deleting the "
                   f"vif underneath them is not a membership change")
        elif not old.tagged[seat] and seat.vlan == _default_access_vlan(backend):
            # The port is in the default access VLAN by naming none: leaving it writes
            # nothing (vlan.vlan_rollout.m1, 2026-12-17: `no switchport access vlan`
            # alone in its session failed and rolled back a whole apply). The join, or
            # the trunk the port becomes, is the move; with neither, nothing takes the
            # port out of it.
            port_after = retagged.get((seat.target, seat.port))
            if ((seat.target, seat.port) in access_joins
                    or (port_after is not None and port_after.tagged)):
                continue
            why = (f"{seat.port} on {seat.target} leaves VLAN {seat.vlan}, the VLAN an "
                   f"access port of {kind!r} is in when it names none: no command takes the "
                   f"port out of it. State the VLAN the port moves to, or make it a trunk")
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
    # that never comes sits in VLAN 1), so nothing of a refused port compiles. The same
    # holds of its mode, and of a declaration whose joiner is refused.
    refused = {item.iri for item in result.unrepresentable}
    result.mutations = [mutation for mutation in result.mutations
                        if not mutation.provenance & refused]
    result.handled = set(changes)
    return result


def _writes_mode(backend) -> bool:
    return bool(_native(backend, "port_mode", port="-", trunk=True, implicit_allowed=False))


def _reconcile_mode(change: Change, ctx_before: GraphContext, ctx_after: GraphContext,
                    evidence: VlanMembershipNativeEvidence,
                    ) -> tuple[str | None, NativeMutation | None,
                               tuple[str, PortModeObservation] | None]:
    """One port's :interfaceMode change: (why it refuses, None, None), or (None, the
    mutation, (port, the port as the mutation leaves it)), or (None, None, None) when the
    live port is already in the target mode."""
    iri = change.subject.iri
    before, after = change.before.values(MODE), change.after.values(MODE)
    if len(before) > 1 or len(after) > 1:
        return (f"{iri} states {max(len(before), len(after))} {MODE} values; a port is "
                f"in one mode", None, None)
    old_mode, new_mode = (before[0] if before else None), (after[0] if after else None)
    try:
        target = ctx_after.device_of(iri)
        if target is None or target != ctx_before.device_of(iri):
            raise ValueError(f"{iri} is not on one device in both graphs")
        port = _one_interface_label(change.after, ctx_after)
    except Exception as exc:  # noqa: BLE001 - every reason becomes a refusal
        return f"{type(exc).__name__}: {exc}", None, None
    kind = ctx_after.kind_of(target)
    if kind in _VYOS_KINDS:
        return _vyos_mode(change, port, target, new_mode), None, None
    if old_mode not in MODES or new_mode not in MODES:
        return (f"{iri} changes {MODE} from {old_mode!r} to {new_mode!r}; a switchport "
                f"moves between \"access\" and \"trunk\", and a port that bridges nothing "
                f"does not become one through the graph", None, None)
    trunk = MODES[new_mode]
    stray, kept = (ACCESS_VLAN, TRUNK_VLAN) if trunk else (TRUNK_VLAN, ACCESS_VLAN)
    if change.after.values(stray):
        stated = ", ".join(sorted(map(_short, change.after.values(stray))))
        return (f"{port} on {target} becomes {'a trunk' if trunk else 'an access port'} "
                f"but still states {stray} {stated}; "
                f"{'a trunk states its VLANs' if trunk else 'an access port states its VLAN'} "
                f"with {kept}", None, None)
    backend = backend_for(kind)
    if not _writes_mode(backend):
        return (f"platform {kind!r} does not write a port's mode: {port} on {target} "
                f"does not become {'a trunk' if trunk else 'an access port'} through "
                f"the graph", None, None)
    live = evidence.ports.get((target, port))
    if live is None or live.tagged is None:
        return (f"the live mode of {port} on {target} is unknown, so its change to "
                f"{new_mode!r} cannot be judged; graph state is not device evidence",
                None, None)
    if live.tagged == trunk:
        return None, None, None  # the device already holds the repair
    implicit = live.trunk_allowed is None
    forward = _native(backend, "port_mode", port=port, trunk=trunk, implicit_allowed=implicit)
    rollback = _native(backend, "revert_port_mode", port=port, trunk=trunk,
                       implicit_allowed=implicit)
    if not forward or not rollback:
        return (f"platform {kind!r} has no exact inverse of {port}'s mode change",
                None, None)
    leaves = PortModeObservation(
        tagged=trunk, access_vlan=live.access_vlan,
        trunk_allowed=(live.trunk_allowed or frozenset()) if trunk else live.trunk_allowed)
    mutation = NativeMutation(
        target=target, seat=NativeSeat("port-mode", (port,)),
        forward=tuple(forward), rollback=tuple(rollback),
        reason=f"{port} becomes {'a trunk' if trunk else 'an access port'}",
        order=PORT_MODE, provenance=frozenset({iri}))
    return None, mutation, (port, leaves)


def _vyos_mode(change: Change, port: str, target: str, new_mode: str | None) -> str | None:
    """Why a VyOS port's :interfaceMode does not compile, None when it restates the port.

    VyOS has no mode leaf: a port carries its VLANs as vifs, tagged, so it is a trunk
    exactly when it carries one (:trunkAllowedVlan) and has no switchport mode when it
    carries none. The mode is then certified against the memberships the edit leaves
    the port with, which vlan_reconcile compiles as vifs, and nothing is written."""
    if change.after.values(ACCESS_VLAN):
        return (f"{port} on {target} states {ACCESS_VLAN}; a VyOS port carries its VLANs "
                f"as vifs, tagged, and has no untagged VLAN")
    carried = sorted(_short(value) for value in change.after.values(TRUNK_VLAN))
    expected = "trunk" if carried else None
    if new_mode == expected:
        return None
    holds = (f"carries {', '.join(carried)}" if carried else "carries no VLAN")
    return (f"{port} on {target} states {MODE} {new_mode!r}, but a VyOS port has no mode "
            f"of its own: it is a trunk exactly when it carries a VLAN as a vif "
            f"({TRUNK_VLAN}), and {port} {holds} in the target graph")


def _mode_mismatch(seat: VlanSeat, stated: bool, live: bool, *, writes_mode: bool) -> str:
    def form(tagged: bool) -> str:
        return (f"a tagged member ({TRUNK_VLAN}) of a trunk" if tagged
                else f"the untagged VLAN ({ACCESS_VLAN}) of an access port")
    if writes_mode:
        # The platform writes a port's mode, which the edit leaves as it was.
        cause = (f"changing a port between access and trunk is a change of its {MODE}, "
                 f"which this edit leaves as it was")
    else:
        cause = ("changing a port between access and trunk is not a membership change this "
                 "compiler expresses")
    return (f"the graph states VLAN {seat.vlan} as {form(stated)} on {seat.port}, but "
            f"{seat.port} is {'a trunk' if live else 'an access port'} on {seat.target}; "
            + cause)
