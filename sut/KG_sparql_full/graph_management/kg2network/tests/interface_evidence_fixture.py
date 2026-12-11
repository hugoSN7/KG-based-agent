"""Explicit native interface evidence for positive compiler fixtures."""
from __future__ import annotations

import ipaddress

from sut.KG_sparql_full.graph_management.kg2network.address_reconcile import (
    AddressNativeEvidence,
    AddressNativeValue,
    AddressSeat,
    _project as project_addresses,
)
from sut.KG_sparql_full.graph_management.kg2network.context import GraphContext
from sut.KG_sparql_full.graph_management.kg2network.interface_reconcile import (
    AdminNativeEvidence,
    AdminSeat,
    MembershipSeat,
    ZoneMembershipNativeEvidence,
    ZoneMembershipObservation,
    _memberships,
    _project as project_interfaces,
    _reduce_admin,
)


def _identity(seat: AddressSeat):
    return (seat.target, seat.family, seat.interface, seat.subinterface,
            str(ipaddress.ip_interface(seat.cidr).ip))


def fixture_address_evidence(
        before: GraphContext, after: GraphContext) -> AddressNativeEvidence:
    """Declare that source graph members are live and other identities vacant."""
    old, new = project_addresses(before), project_addresses(after)
    old_seats = {seat for record in old.records.values() for seat in record.seats}
    new_seats = {seat for record in new.records.values() for seat in record.seats}
    indexed: dict[tuple, list[AddressSeat]] = {}
    for seat in old_seats:
        indexed.setdefault(_identity(seat), []).append(seat)
    members: dict[AddressSeat, AddressNativeValue | None] = {}
    for seat in old_seats | new_seats:
        occupants = indexed.get(_identity(seat), [])
        if len(occupants) == 1:
            members[seat] = AddressNativeValue(occupants[0].cidr)
        elif not occupants:
            members[seat] = None
    return AddressNativeEvidence(members=members)


def fixture_zone_membership_evidence(
        before: GraphContext,
        after: GraphContext) -> ZoneMembershipNativeEvidence:
    """Declare that live functional membership equals the source projection."""
    old, new = project_interfaces(before), project_interfaces(after)
    old_members = _memberships(old.records)
    new_members = _memberships(new.records)
    zones_by_member: dict[tuple[str, str], set[str]] = {}
    for seat in old_members:
        zones_by_member.setdefault((seat.target, seat.member), set()).add(seat.zone)
    memberships: dict[MembershipSeat, ZoneMembershipObservation] = {}
    for seat in set(old_members) | set(new_members):
        zones = frozenset(zones_by_member.get((seat.target, seat.member), set()))
        memberships[seat] = ZoneMembershipObservation(
            present=seat.zone in zones, zones=zones)
    return ZoneMembershipNativeEvidence(memberships=memberships)


def fixture_admin_evidence(
        before: GraphContext, after: GraphContext) -> AdminNativeEvidence:
    """Declare that configured live admin values equal the source projection."""
    old, new = project_interfaces(before), project_interfaces(after)
    old_admin, _old_conflicts = _reduce_admin(old.records)
    new_admin, _new_conflicts = _reduce_admin(new.records)
    states: dict[AdminSeat, bool] = {}
    for seat in set(old_admin) | set(new_admin):
        if seat in old_admin:
            states[seat] = old_admin[seat].value
    return AdminNativeEvidence(states=states)


__all__ = [
    "fixture_address_evidence",
    "fixture_admin_evidence",
    "fixture_zone_membership_evidence",
]
