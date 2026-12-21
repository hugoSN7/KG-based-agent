"""Reconcile interface admin state, MTU and zone membership by native seats.

L1/L2/L3 individuals can be aliases for one device leaf, while a security zone stores
only interface names and has no RDF-owner identity.  Projecting the complete graphs
before diffing makes those facts explicit: equal aliases coalesce, conflicting claims
fail closed, and changing which individual owns an unchanged membership is a no-op.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Mapping

from rdflib import RDF, RDFS

from .backends import backend_for
from .backends.base import native_block
from .context import GraphContext, _expand, _short
from .diff import _individuals
from .emitters.interface import (ADMIN_STATUS, CLASSES, DOWN, LAYER_OF, MTU,
                                 PART_OF_ZONE, UP)
from .model import (Change, Delta, Individual, NativeCommit, NativeMutation,
                    NativeSeat, Unrepresentable)
from .order import INTERFACE, ZONE_MEMBERSHIP

INTERFACE_CLASSES = frozenset(CLASSES)
ZONE_CLASS = ":SecurityZone"
_VYOS_KINDS = frozenset({"vyos", "vyosnetworks_vyos"})


@dataclass(frozen=True)
class AdminSeat:
    target: str
    interface: str
    subinterface: str | None

    @property
    def native_name(self) -> str:
        return (f"{self.interface}.{self.subinterface}"
                if self.subinterface is not None else self.interface)

    @property
    def sort_key(self) -> tuple[str, str, str]:
        return self.target, self.interface, self.subinterface or ""


@dataclass(frozen=True)
class AdminNativeEvidence:
    """Configured live value for graph-touched interface admin seats.

    A missing seat is unknown, not permission to trust the source graph.  Values come
    only from the fresh ``get_running_config`` snapshot; operational state is never an
    authority for rollback.
    """

    states: Mapping[AdminSeat, bool] = field(default_factory=dict)


@dataclass(frozen=True)
class MtuSeat:
    """One configured MTU leaf: an interface (or subinterface) and the layer whose MTU
    the value is. The layer is part of the seat because SR Linux keeps the port MTU and
    the IP MTU as two leaves of the same interface, and they are different values."""

    target: str
    interface: str
    subinterface: str | None
    layer: str

    @property
    def native_name(self) -> str:
        return (f"{self.interface}.{self.subinterface}"
                if self.subinterface is not None else self.interface)

    @property
    def sort_key(self) -> tuple[str, str, str, str]:
        return self.target, self.interface, self.subinterface or "", self.layer


@dataclass(frozen=True)
class MtuNativeEvidence:
    """Configured live MTU of graph-touched seats, read just before apply.

    A seat absent from ``values`` is unknown. A seat mapped to None was read and holds
    no configured value, i.e. it runs at the platform default -- which is what an
    interface whose graph individual states no ``:interfaceMtu`` means.
    """

    values: Mapping[MtuSeat, int | None] = field(default_factory=dict)


@dataclass(frozen=True, order=True)
class MembershipSeat:
    target: str
    zone: str
    member: str


@dataclass(frozen=True)
class ZoneMembershipObservation:
    """Complete live zone occupancy for one interface member."""

    present: bool
    zones: frozenset[str]


@dataclass(frozen=True)
class ZoneMembershipNativeEvidence:
    """Explicit presence/vacancy for graph-touched membership seats."""

    memberships: Mapping[MembershipSeat, ZoneMembershipObservation] = field(
        default_factory=dict)


@dataclass(frozen=True)
class InterfaceRecord:
    owner: str
    classes: tuple[str, ...]
    target: str
    label: str
    admin_seat: AdminSeat | None
    admin_value: bool | None
    memberships: frozenset[MembershipSeat]
    mtu_seat: MtuSeat | None = None
    mtu_value: int | None = None


@dataclass(frozen=True)
class ProjectionIssue:
    owner: str
    classes: tuple[str, ...]
    why: str


@dataclass
class Projection:
    records: dict[str, InterfaceRecord]
    issues: list[ProjectionIssue]


@dataclass(frozen=True)
class MergedAdmin:
    seat: AdminSeat
    value: bool
    owners: frozenset[str]


@dataclass(frozen=True)
class MergedMtu:
    seat: MtuSeat
    value: int | None
    owners: frozenset[str]


@dataclass
class InterfaceReconciliation:
    handled: set[str]
    mutations: list[NativeMutation]
    commits: list[NativeCommit]
    unrepresentable: list[Unrepresentable]


def _one_interface_label(individual: Individual, ctx: GraphContext) -> str:
    labels = tuple(ctx.graph.objects(_expand(individual.iri), RDFS.label))
    if len(labels) != 1:
        raise ValueError(
            f"{individual.iri} states {len(labels)} labels; its native interface "
            f"name is ambiguous")
    label = str(labels[0])
    if not ctx.is_interface_name(label):
        raise ValueError(
            f"{individual.iri} is named {label!r}, which is not an interface name")
    return label


def _split_interface(label: str) -> tuple[str, str | None]:
    if "." not in label:
        return label, None
    interface, _, subinterface = label.rpartition(".")
    return interface, subinterface


def _admin_value(individual: Individual) -> bool | None:
    values = individual.values(ADMIN_STATUS)
    if len(values) > 1:
        raise ValueError(
            f"{individual.iri} states {len(values)} {ADMIN_STATUS} values; one native "
            f"admin leaf has one value")
    if not values:
        return None
    if values[0] == UP:
        return True
    if values[0] == DOWN:
        return False
    raise ValueError(
        f"{individual.iri} carries {ADMIN_STATUS} {values[0]!r}; the ontology closes "
        f"it to {UP!r} or {DOWN!r}")


def _mtu_value(individual: Individual) -> int | None:
    values = individual.values(MTU)
    if len(values) > 1:
        raise ValueError(
            f"{individual.iri} states {len(values)} {MTU} values; one native MTU leaf "
            f"has one value")
    if not values:
        return None
    try:
        value = int(str(values[0]).strip())
    except ValueError:
        raise ValueError(
            f"{individual.iri} carries {MTU} {values[0]!r}, which is not an integer "
            f"number of bytes") from None
    if value <= 0:
        raise ValueError(f"{individual.iri} carries {MTU} {value}; an MTU is positive")
    return value


def _mtu_seat(individual: Individual, target: str, interface: str,
              subinterface: str | None, value: int | None) -> MtuSeat | None:
    layers = sorted(LAYER_OF[cls] for cls in individual.classes & INTERFACE_CLASSES)
    if len(layers) == 1:
        return MtuSeat(target, interface, subinterface, layers[0])
    if value is not None:
        raise ValueError(
            f"{individual.iri} is typed as {len(layers)} interface layers; its {MTU} "
            f"names no single layer")
    return None


def _zone_for(reference: str, target: str, individual: Individual,
              ctx: GraphContext) -> tuple[str, str]:
    if reference.startswith(":") or reference.startswith("http"):
        iri = reference
    else:
        iri = ctx.zone_iri_by_label(reference, device=target)
        if iri is None:
            raise ValueError(
                f"{individual.iri} names zone {reference!r}, which resolves to no "
                f"single :SecurityZone on {target}")
    resource = _expand(iri)
    if (resource, RDF.type, _expand(ZONE_CLASS)) not in ctx.graph:
        raise ValueError(
            f"{individual.iri} points {PART_OF_ZONE} at {iri}, which is not a "
            f":SecurityZone")
    labels = tuple(ctx.graph.objects(resource, RDFS.label))
    if len(labels) != 1:
        raise ValueError(
            f"{iri} states {len(labels)} labels; its native zone name is ambiguous")
    zone_target = ctx.device_of(_short(str(resource)))
    if zone_target != target:
        raise ValueError(
            f"{individual.iri} belongs to {target}, but zone {str(labels[0])!r} belongs "
            f"to {zone_target or 'no device'}")
    return iri, str(labels[0])


def _project(ctx: GraphContext) -> Projection:
    individuals, _ignored = _individuals(ctx.graph)
    records: dict[str, InterfaceRecord] = {}
    issues: list[ProjectionIssue] = []
    for iri, individual in sorted(individuals.items()):
        if not (individual.classes & INTERFACE_CLASSES):
            continue
        classes = tuple(sorted(individual.classes))
        try:
            target = ctx.device_of(iri)
            if target is None:
                raise ValueError(f"no device owns {iri}")
            if backend_for(ctx.kind_of(target)) is None:
                raise ValueError(f"no backend for platform {ctx.kind_of(target)!r}")
            label = _one_interface_label(individual, ctx)
            interface, subinterface = _split_interface(label)
            value = _admin_value(individual)
            admin_seat = (AdminSeat(target, interface, subinterface)
                          if value is not None else None)
            mtu_value = _mtu_value(individual)
            mtu_seat = _mtu_seat(individual, target, interface, subinterface,
                                 mtu_value)
            memberships = set()
            for reference in individual.values(PART_OF_ZONE):
                _zone_iri, zone = _zone_for(reference, target, individual, ctx)
                memberships.add(MembershipSeat(target, zone, label))
            records[iri] = InterfaceRecord(
                owner=iri,
                classes=classes,
                target=target,
                label=label,
                admin_seat=admin_seat,
                admin_value=value,
                memberships=frozenset(memberships),
                mtu_seat=mtu_seat,
                mtu_value=mtu_value,
            )
        except Exception as exc:
            issues.append(ProjectionIssue(
                iri, classes, f"{type(exc).__name__}: {exc}"))
    return Projection(records, issues)


def _reduce_admin(records: dict[str, InterfaceRecord]) -> tuple[
        dict[AdminSeat, MergedAdmin],
        list[tuple[AdminSeat, tuple[InterfaceRecord, ...]]]]:
    grouped: dict[AdminSeat, list[InterfaceRecord]] = defaultdict(list)
    for record in records.values():
        if record.admin_seat is not None:
            grouped[record.admin_seat].append(record)
    merged: dict[AdminSeat, MergedAdmin] = {}
    conflicts: list[tuple[AdminSeat, tuple[InterfaceRecord, ...]]] = []
    for seat, claims in sorted(grouped.items(), key=lambda item: item[0].sort_key):
        values = {claim.admin_value for claim in claims}
        if len(values) != 1:
            conflicts.append((seat, tuple(claims)))
            continue
        merged[seat] = MergedAdmin(
            seat=seat,
            value=bool(next(iter(values))),
            owners=frozenset(claim.owner for claim in claims),
        )
    return merged, conflicts


def _reduce_mtu(records: dict[str, InterfaceRecord]) -> tuple[
        dict[MtuSeat, MergedMtu],
        list[tuple[MtuSeat, tuple[InterfaceRecord, ...]]]]:
    """Every interface individual occupies its MTU seat, stated value or None.

    Unlike the admin seat, an individual that states no MTU still claims its seat:
    the ontology makes absence mean "the platform default", which is a value the
    device can be set back to, not an unknown. Two individuals on one seat (aliases)
    must agree, None included.
    """
    grouped: dict[MtuSeat, list[InterfaceRecord]] = defaultdict(list)
    for record in records.values():
        if record.mtu_seat is not None:
            grouped[record.mtu_seat].append(record)
    merged: dict[MtuSeat, MergedMtu] = {}
    conflicts: list[tuple[MtuSeat, tuple[InterfaceRecord, ...]]] = []
    for seat, claims in sorted(grouped.items(), key=lambda item: item[0].sort_key):
        values = {claim.mtu_value for claim in claims}
        if len(values) != 1:
            conflicts.append((seat, tuple(claims)))
            continue
        merged[seat] = MergedMtu(
            seat=seat, value=next(iter(values)),
            owners=frozenset(claim.owner for claim in claims))
    return merged, conflicts


def _memberships(records: dict[str, InterfaceRecord]) -> dict[
        MembershipSeat, frozenset[str]]:
    grouped: dict[MembershipSeat, set[str]] = defaultdict(set)
    for record in records.values():
        for seat in record.memberships:
            grouped[seat].add(record.owner)
    return {seat: frozenset(owners) for seat, owners in grouped.items()}


def _vif_created(seat: AdminSeat, ctx_before: GraphContext,
                 ctx_after: GraphContext) -> bool | str | None:
    """Whether the edit creates the VyOS vif an admin seat names: True when its parent
    port joins the vif's VLAN in this edit (vlan_reconcile writes that membership as
    the vif, and deletes the vif whole on rollback), a reason when it does not, None
    when the seat is no VyOS vif."""
    if (seat.subinterface is None or not seat.subinterface.isdigit()
            or ctx_after.kind_of(seat.target) not in _VYOS_KINDS):
        return None
    from .vlan_reconcile import VlanSeat, _project as project_vlans
    member = VlanSeat(seat.target, seat.interface, int(seat.subinterface))
    if member in project_vlans(ctx_after).seats and member not in project_vlans(ctx_before).seats:
        return True
    return (f"{seat.native_name} on {seat.target} is a vif no membership of this edit "
            f"creates: on VyOS a vif is its port's membership of VLAN "
            f"{int(seat.subinterface)} (:trunkAllowedVlan on {seat.interface}), which "
            f"this edit does not add")


def _unrepresentable(change_by_iri: dict[str, Change], owner: str,
                     classes: tuple[str, ...], why: str) -> Unrepresentable:
    change = change_by_iri.get(owner)
    return Unrepresentable(
        iri=owner,
        classes=(tuple(sorted(change.subject.classes)) if change else classes),
        kind=(change.kind.value if change else "modified"),
        why=why,
    )


def reconcile_interfaces(delta: Delta, ctx_before: GraphContext,
                         ctx_after: GraphContext, *,
                         admin_evidence: AdminNativeEvidence | None = None,
                         membership_evidence: ZoneMembershipNativeEvidence | None = None,
                         mtu_evidence: MtuNativeEvidence | None = None,
                         ) -> InterfaceReconciliation:
    """Return atomic interface mutations for a real before/after graph pair."""
    admin_evidence = admin_evidence or AdminNativeEvidence()
    mtu_evidence = mtu_evidence or MtuNativeEvidence()
    membership_evidence = (membership_evidence
                           or ZoneMembershipNativeEvidence())
    change_by_iri = {change.subject.iri: change for change in delta.changes}
    handled = {
        iri for iri, change in change_by_iri.items()
        if change.subject.classes & INTERFACE_CLASSES
    }
    if not handled or ctx_before is ctx_after:
        return InterfaceReconciliation(set(), [], [], [])

    old, new = _project(ctx_before), _project(ctx_after)
    old_admin, old_conflicts = _reduce_admin(old.records)
    new_admin, new_conflicts = _reduce_admin(new.records)
    old_members, new_members = (_memberships(old.records),
                                _memberships(new.records))
    # The delta is the authority boundary.  A whole-graph projection can omit an
    # unrelated interface because that record is malformed (or lost its interface
    # class), but absence from that projection is not a request to edit the device.
    # A native seat is therefore installed only for a changed claimant and released
    # only when every source claimant is changed.  An unchanged alias keeps the seat.
    additions = sorted(
        seat for seat in set(new_members) - set(old_members)
        if new_members[seat] & handled
    )
    removals = sorted(
        seat for seat in set(old_members) - set(new_members)
        if old_members[seat] & handled and old_members[seat] <= handled
    )
    effective_members = (set(old_members) - set(removals)) | set(additions)
    affected_member_keys = {
        (record.target, record.label)
        for projection in (old, new)
        for owner, record in projection.records.items()
        if owner in handled
    }
    diagnostics: list[Unrepresentable] = []
    seen: set[tuple[str, str]] = set()

    def report(owner: str, classes: tuple[str, ...], why: str) -> None:
        key = (owner, why)
        if key in seen:
            return
        seen.add(key)
        diagnostics.append(_unrepresentable(
            change_by_iri, owner, classes, why))

    for issue in old.issues + new.issues:
        if issue.owner in handled:
            report(issue.owner, issue.classes, issue.why)

    for seat, claims in old_conflicts + new_conflicts:
        owners = {claim.owner for claim in claims}
        if owners & handled:
            why = (f"{', '.join(sorted(owners))} claim native admin seat "
                   f"{seat.native_name} on {seat.target} with conflicting values")
            for claim in claims:
                report(claim.owner, claim.classes, why)

    conflicted_admin_seats = {
        seat for seat, _claims in old_conflicts + new_conflicts
    }

    def membership_conflicts(seats: set[MembershipSeat]) -> dict[
            tuple[str, str], set[str]]:
        by_member: dict[tuple[str, str], set[str]] = defaultdict(set)
        for membership in seats:
            by_member[(membership.target, membership.member)].add(membership.zone)
        return {key: zones for key, zones in by_member.items() if len(zones) > 1}

    # The backend validates this as a functional native relation.  Check the source
    # too: a rollback to an already-conflicting source is not an exact executable
    # inverse.  The effective target deliberately preserves delta-unaffected source
    # seats instead of trusting omissions in the full target projection.
    for stage, seats in (("source", set(old_members)),
                         ("target", effective_members)):
        for key, zones in sorted(membership_conflicts(seats).items()):
            if key not in affected_member_keys:
                continue
            claims = [seat for seat in seats
                      if (seat.target, seat.member) == key]
            owners = set().union(*(
                set(old_members.get(seat, frozenset()))
                | set(new_members.get(seat, frozenset()))
                for seat in claims
            ))
            if not owners & handled:
                continue
            why = (f"native interface {key[1]} on {key[0]} occupies more than one "
                   f"zone in the {stage} projection: {', '.join(sorted(zones))}")
            for owner in sorted(owners):
                record = new.records.get(owner) or old.records.get(owner)
                if record is not None:
                    report(owner, record.classes, why)

    # `set firewall zone Z interface I` creates Z as a side effect on VyOS.  Deleting
    # I is not the inverse of creating Z: it leaves a newly-created parent behind (and
    # may fail validation as an empty zone).  Until the model has an explicit native
    # zone lifecycle, refuse rather than claim that child deletion is exact rollback.
    for seat in additions:
        zone_existed = ctx_before.zone_iri_by_label(
            seat.zone, device=seat.target) is not None
        source_members = {
            old_seat.member for old_seat in old_members
            if (old_seat.target, old_seat.zone) == (seat.target, seat.zone)
        }
        if zone_existed and source_members:
            continue
        if not zone_existed:
            why = (f"joining zone {seat.zone} on {seat.target} would implicitly "
                   f"create the native zone, but no explicit zone lifecycle provides "
                   f"its exact inverse")
        else:
            why = (f"zone {seat.zone} on {seat.target} has no source members; "
                   f"rolling back the addition would leave an invalid empty zone, "
                   f"and no explicit zone lifecycle provides an executable inverse")
        for owner in sorted(new_members[seat] & handled):
            record = new.records[owner]
            report(owner, record.classes, why)

    # A functional admin leaf must be known on both sides of a mutation. Membership
    # absence is exact only inside the changed-claimant scope established above;
    # missing admin status always means unknown.
    for seat in sorted(set(old_admin) | set(new_admin), key=lambda item: item.sort_key):
        # A conflicting projection is deliberately absent from the reduced map.  It is
        # not a one-sided unknown and has already received its precise diagnostic.
        if seat in conflicted_admin_seats:
            continue
        before_value, after_value = old_admin.get(seat), new_admin.get(seat)
        if before_value and after_value:
            continue
        owners = ((before_value.owners if before_value else frozenset())
                  | (after_value.owners if after_value else frozenset()))
        if not owners & handled:
            continue
        why = (f"removing an interface or introducing its native state is not "
               f"expressible: admin seat {seat.native_name} on {seat.target} "
               f"is stated on only one side, so exact rollback is unknown")
        if after_value is not None:
            if seat in admin_evidence.states and admin_evidence.states[seat] == after_value.value:
                # The interface exists live in the stated state: nothing to write, and
                # nothing to roll back.
                continue
            created = _vif_created(seat, ctx_before, ctx_after)
            if created is True:
                if after_value.value:
                    # The vif comes up enabled when its port's VLAN membership creates
                    # it, and that membership's rollback deletes it whole.
                    continue
                why = (f"{seat.native_name} on {seat.target} is a vif this edit creates, "
                       f"and a vif comes up enabled: its admin state {DOWN!r} on creation "
                       f"is not compiled")
            elif created:
                why = created
        projection = old if before_value else new
        for owner in sorted(owners):
            record = projection.records[owner]
            report(owner, record.classes, why)

    # VyOS rejects a zone with no members. Evaluate only the scoped transition above:
    # projection loss for an unrelated record leaves its source seat in place.
    old_by_zone: dict[tuple[str, str], set[str]] = defaultdict(set)
    new_by_zone: dict[tuple[str, str], set[str]] = defaultdict(set)
    for seat in old_members:
        old_by_zone[(seat.target, seat.zone)].add(seat.member)
    for seat in effective_members:
        new_by_zone[(seat.target, seat.zone)].add(seat.member)
    for zone, members in old_by_zone.items():
        if members and not new_by_zone.get(zone):
            removed = [seat for seat in removals
                       if (seat.target, seat.zone) == zone]
            owners = set().union(*(set(old_members[seat]) for seat in removed)) \
                if removed else set()
            if owners & handled:
                for owner in sorted(owners):
                    record = old.records[owner]
                    report(owner, record.classes,
                           f"{sorted(members)[0]} is zone {zone[1]}'s last member; the device "
                           f"cannot hold an empty zone")

    planned_additions: list[MembershipSeat] = []
    planned_removals: list[MembershipSeat] = []
    for seat in additions:
        owners = new_members[seat] & handled
        observation = membership_evidence.memberships.get(seat)
        if observation is None:
            why = (f"live occupancy of {seat.member} in zone {seat.zone} on "
                   f"{seat.target} is unknown; graph absence is not vacancy evidence")
        elif observation.present:
            if observation.zones == frozenset({seat.zone}):
                # Already present before this graph edit: emitting an add whose inverse
                # deletes the member would make rollback destructive.
                continue
            why = (f"live interface {seat.member} on {seat.target} occupies zones "
                   f"{', '.join(sorted(observation.zones))}; expected only {seat.zone}")
        else:
            expected_sources = {
                old_seat.zone for old_seat in removals
                if old_seat.target == seat.target and old_seat.member == seat.member
            }
            unexpected = set(observation.zones) - expected_sources
            if unexpected:
                why = (f"live interface {seat.member} on {seat.target} occupies "
                       f"unexpected zone(s) {', '.join(sorted(unexpected))}; refusing "
                       f"to join {seat.zone}")
            else:
                planned_additions.append(seat)
                continue
        for owner in sorted(owners):
            record = new.records[owner]
            report(owner, record.classes, why)

    for seat in removals:
        owners = old_members[seat] & handled
        observation = membership_evidence.memberships.get(seat)
        if observation is None:
            why = (f"live presence of {seat.member} in zone {seat.zone} on "
                   f"{seat.target} is unknown; removal requires observed presence")
        elif not observation.present:
            occupied = (f"; it instead occupies {', '.join(sorted(observation.zones))}"
                        if observation.zones else "")
            why = (f"live interface {seat.member} is absent from zone {seat.zone} on "
                   f"{seat.target}{occupied}; removal requires observed presence")
        elif observation.zones != frozenset({seat.zone}):
            why = (f"live interface {seat.member} on {seat.target} occupies zones "
                   f"{', '.join(sorted(observation.zones))}; source membership is "
                   "not a complete functional preimage")
        else:
            planned_removals.append(seat)
            continue
        for owner in sorted(owners):
            record = old.records[owner]
            report(owner, record.classes, why)

    # The graph is desired-state history, not a live preimage certificate.  Reconcile
    # every actual binary transition against the configured value observed immediately
    # before apply.  If another actor already reached the target, the transition is a
    # native no-op: emitting it with a graph-derived rollback would undo that actor's
    # work.  Only a live value equal to the graph source authorizes mutation.
    planned_admin: list[tuple[AdminSeat, MergedAdmin, MergedAdmin, bool]] = []
    for seat in sorted(set(old_admin) | set(new_admin), key=lambda item: item.sort_key):
        before_value, after_value = old_admin.get(seat), new_admin.get(seat)
        if (before_value is None or after_value is None
                or before_value.value == after_value.value):
            continue
        owners = (before_value.owners | after_value.owners) & handled
        if not owners:
            continue
        if seat not in admin_evidence.states:
            why = (f"configured live admin state of {seat.native_name} on "
                   f"{seat.target} is unknown; the source graph is not rollback "
                   "preimage evidence")
        else:
            observed = admin_evidence.states[seat]
            if type(observed) is not bool:
                why = (f"configured live admin state of {seat.native_name} on "
                       f"{seat.target} is unparseable; expected a boolean native "
                       "preimage")
            elif observed == after_value.value:
                # Already at the requested value.  In particular, never attach the
                # stale source value as a destructive rollback to this no-op.
                continue
            elif observed == before_value.value:
                planned_admin.append(
                    (seat, before_value, after_value, observed))
                continue
            else:
                # Kept explicit even though today's admin leaf is binary: extending
                # the model must fail closed until the new native value is handled.
                why = (f"configured live admin state of {seat.native_name} on "
                       f"{seat.target} matches neither graph source nor target")
        for owner in sorted(owners):
            record = new.records.get(owner) or old.records[owner]
            report(owner, record.classes, why)

    # MTU, judged like the admin state: the transition is between the two graphs, but
    # the rollback is the value configured on the device just before apply, and a
    # device already at the target is a no-op rather than a write. None is a value
    # here (the platform default), so a seat with no evidence is the only unknown.
    old_mtu, old_mtu_conflicts = _reduce_mtu(old.records)
    new_mtu, new_mtu_conflicts = _reduce_mtu(new.records)
    for seat, claims in old_mtu_conflicts + new_mtu_conflicts:
        owners = {claim.owner for claim in claims}
        if owners & handled:
            why = (f"{', '.join(sorted(owners))} claim the {seat.layer} MTU of "
                   f"{seat.native_name} on {seat.target} with conflicting values")
            for claim in claims:
                report(claim.owner, claim.classes, why)
    conflicted_mtu_seats = {
        seat for seat, _claims in old_mtu_conflicts + new_mtu_conflicts
    }
    planned_mtu: list[tuple[MtuSeat, MergedMtu, MergedMtu, int | None]] = []
    for seat in sorted(set(old_mtu) | set(new_mtu), key=lambda item: item.sort_key):
        if seat in conflicted_mtu_seats:
            continue
        before_value, after_value = old_mtu.get(seat), new_mtu.get(seat)
        owners = ((before_value.owners if before_value else frozenset())
                  | (after_value.owners if after_value else frozenset())) & handled
        if not owners:
            continue
        if before_value is None or after_value is None:
            # The interface itself appears, disappears or is renamed. With no MTU
            # stated there is nothing to carry; with one, there is no native preimage.
            present = before_value or after_value
            if present.value is None:
                continue
            projection = old if before_value else new
            for owner in sorted(owners):
                record = projection.records[owner]
                report(owner, record.classes,
                       f"the {seat.layer} MTU of {seat.native_name} on {seat.target} is "
                       f"stated on only one side: the interface itself appears or "
                       f"disappears, so its MTU has no native preimage")
            continue
        if before_value.value == after_value.value:
            continue
        if seat not in mtu_evidence.values:
            why = (f"configured live {seat.layer} MTU of {seat.native_name} on "
                   f"{seat.target} is unknown; the source graph is not rollback "
                   "preimage evidence")
        else:
            observed = mtu_evidence.values[seat]
            if observed == after_value.value:
                # Already there: a write with the graph's stale source as its rollback
                # would undo whoever got the device there.
                continue
            if observed == before_value.value:
                planned_mtu.append((seat, before_value, after_value, observed))
                continue
            shown = "the platform default" if observed is None else str(observed)
            why = (f"configured live {seat.layer} MTU of {seat.native_name} on "
                   f"{seat.target} is {shown}, which matches neither the graph "
                   f"source nor the target")
        for owner in sorted(owners):
            record = new.records.get(owner) or old.records[owner]
            report(owner, record.classes, why)

    if diagnostics:
        return InterfaceReconciliation(handled, [], [], diagnostics)

    mutations: list[NativeMutation] = []
    membership_by_target: dict[str, list[NativeMutation]] = defaultdict(list)
    commits: list[NativeCommit] = []
    active_owners: frozenset[str] = frozenset()
    try:
        for seat, before_value, after_value, observed in planned_admin:
            active_owners = (before_value.owners | after_value.owners) & handled
            backend = backend_for(ctx_after.kind_of(seat.target))
            if backend is None:
                raise ValueError(f"no backend for {seat.target}")
            mutations.append(NativeMutation(
                target=seat.target,
                seat=NativeSeat(
                    "interface-admin",
                    (seat.interface, seat.subinterface or "")),
                forward=native_block(backend.interface_admin_state(
                    interface=seat.interface, subinterface=seat.subinterface,
                    enabled=after_value.value)),
                rollback=native_block(backend.interface_admin_state(
                    interface=seat.interface, subinterface=seat.subinterface,
                    enabled=observed)),
                reason=(f"{seat.native_name} is administratively "
                        f"{UP if after_value.value else DOWN} in the target graph"),
                order=INTERFACE,
                provenance=before_value.owners | after_value.owners,
            ))

        for seat, before_value, after_value, observed in planned_mtu:
            active_owners = (before_value.owners | after_value.owners) & handled
            backend = backend_for(ctx_after.kind_of(seat.target))
            if backend is None:
                raise ValueError(f"no backend for {seat.target}")
            target_mtu = after_value.value
            mutations.append(NativeMutation(
                target=seat.target,
                seat=NativeSeat(
                    "interface-mtu",
                    (seat.interface, seat.subinterface or "", seat.layer)),
                forward=native_block(backend.interface_mtu(
                    interface=seat.interface, subinterface=seat.subinterface,
                    layer=seat.layer, mtu=target_mtu)),
                rollback=native_block(backend.interface_mtu(
                    interface=seat.interface, subinterface=seat.subinterface,
                    layer=seat.layer, mtu=observed)),
                reason=(f"the {seat.layer} MTU of {seat.native_name} is "
                        f"{target_mtu if target_mtu is not None else 'the platform default'}"
                        f" in the target graph"),
                order=INTERFACE,
                provenance=before_value.owners | after_value.owners,
            ))

        # Install before release within each target candidate. NativeCommit below seals
        # the two halves together, so another target's globally sorted work cannot split
        # a move into two device commits. Its reverse-block semantics restores the old
        # membership before withdrawing the new one.
        for seat in planned_additions:
            active_owners = new_members[seat] & handled
            backend = backend_for(ctx_after.kind_of(seat.target))
            if backend is None:
                raise ValueError(f"no backend for {seat.target}")
            membership_by_target[seat.target].append(NativeMutation(
                target=seat.target,
                seat=NativeSeat("zone-membership", (seat.zone, seat.member)),
                forward=(backend.zone_interface(
                    zone=seat.zone, interface=seat.member),),
                rollback=(backend.delete_zone_interface(
                    zone=seat.zone, interface=seat.member),),
                reason=f"{seat.member} belongs to zone {seat.zone} in the target graph",
                order=ZONE_MEMBERSHIP,
                provenance=new_members[seat],
            ))
        for seat in planned_removals:
            active_owners = old_members[seat] & handled
            backend = backend_for(ctx_before.kind_of(seat.target))
            if backend is None:
                raise ValueError(f"no backend for {seat.target}")
            membership_by_target[seat.target].append(NativeMutation(
                target=seat.target,
                seat=NativeSeat("zone-membership", (seat.zone, seat.member)),
                forward=(backend.delete_zone_interface(
                    zone=seat.zone, interface=seat.member),),
                rollback=(backend.zone_interface(
                    zone=seat.zone, interface=seat.member),),
                reason=(f"{seat.member} no longer belongs to zone {seat.zone} in the "
                        f"target graph"),
                order=ZONE_MEMBERSHIP + 1,
                provenance=old_members[seat],
            ))

        for target, target_mutations in sorted(membership_by_target.items()):
            active_owners = frozenset().union(*(
                mutation.provenance for mutation in target_mutations
            )) & handled
            commits.append(NativeCommit(
                target=target,
                mutations=tuple(target_mutations),
                reason=f"atomically reconcile zone memberships on {target}",
                order=min(mutation.order for mutation in target_mutations),
            ))
    except Exception as exc:
        # Attribute a render failure to the native seat being rendered, not to the
        # lexically first interface in the delta.  Returning every handled owner is
        # the conservative fallback for an unexpected error outside a seat operation.
        failures: list[Unrepresentable] = []
        for owner in sorted(active_owners or frozenset(handled)):
            record = new.records.get(owner) or old.records.get(owner)
            change = change_by_iri.get(owner)
            classes = (record.classes if record is not None else
                       tuple(sorted(change.subject.classes)) if change else ())
            failures.append(_unrepresentable(
                change_by_iri, owner, classes, f"{type(exc).__name__}: {exc}"))
        return InterfaceReconciliation(handled, [], [], failures)
    return InterfaceReconciliation(handled, mutations, commits, [])
