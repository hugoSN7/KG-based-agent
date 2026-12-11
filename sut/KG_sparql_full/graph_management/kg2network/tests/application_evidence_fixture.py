"""Explicit native evidence for legacy positive compiler fixtures.

These tests predate running-state extraction.  Their declared fixture contract is that
the native source equals the before graph and every newly introduced seat is vacant.
Production code must never infer either fact from RDF alone.
"""
from __future__ import annotations

from sut.KG_sparql_full.graph_management.kg2network.application_reconcile import (
    ApplicationNativeEvidence,
    SRLinuxHookSeat,
    VyOSBaseChainSeat,
    VyOSBaseChainValue,
    VyOSHookSeat,
    VyOSZonePairSeat,
    project_applications,
)
from sut.KG_sparql_full.graph_management.kg2network.context import GraphContext


def fixture_application_evidence(
        before: GraphContext, after: GraphContext) -> ApplicationNativeEvidence:
    old = project_applications(before).records
    new = project_applications(after).records
    # A base chain stating no default claims its default seat vacant: so is the device.
    source = {record.seat: (None if isinstance(record.value, VyOSBaseChainValue)
                            and record.value.default_action is None else record.value)
              for record in old.values()}
    for record in new.values():
        source.setdefault(record.seat, None)
    # Same contract for the SR Linux `acl interface` list entry: an interface the
    # before graph already binds a filter on has one, an interface only the after
    # graph names does not.
    acl_interfaces: dict[tuple[str, str], bool] = {}
    for record in old.values():
        if isinstance(record.seat, SRLinuxHookSeat):
            acl_interfaces[(record.seat.target, record.seat.interface)] = True
    for record in new.values():
        if isinstance(record.seat, SRLinuxHookSeat):
            acl_interfaces.setdefault(
                (record.seat.target, record.seat.interface), False)
    return ApplicationNativeEvidence(
        vyos_hooks={seat: value for seat, value in source.items()
                    if isinstance(seat, VyOSHookSeat)},
        vyos_base_chains={seat: value for seat, value in source.items()
                          if isinstance(seat, VyOSBaseChainSeat)},
        vyos_zone_pairs={seat: value for seat, value in source.items()
                         if isinstance(seat, VyOSZonePairSeat)},
        srlinux_hooks={seat: value for seat, value in source.items()
                       if isinstance(seat, SRLinuxHookSeat)},
        srlinux_acl_interfaces=acl_interfaces,
    )
