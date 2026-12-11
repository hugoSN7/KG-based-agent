"""Declared live VLAN membership evidence for compiler fixtures.

Contract: the device equals the before graph (every source seat present, every
target-only seat absent), every VLAN named on either side exists as a mac-vrf or
vif family on its device, and each port's tagging mode is declared by the test.
Production code never infers any of this from RDF.
"""
from __future__ import annotations

from sut.KG_sparql_full.graph_management.kg2network.context import GraphContext
from sut.KG_sparql_full.graph_management.kg2network.vlan_reconcile import (
    VlanMembershipNativeEvidence,
    VlanMembershipObservation,
    VlanSeat,
    _project,
)


def fixture_vlan_evidence(ctx_before: GraphContext, ctx_after: GraphContext, *,
                          tagged_ports: frozenset[tuple[str, str]] = frozenset(),
                          missing_vlans: frozenset[tuple[str, int]] = frozenset(),
                          occupied: frozenset[VlanSeat] = frozenset(),
                          ) -> VlanMembershipNativeEvidence:
    old = set(_project(ctx_before).seats)
    new = set(_project(ctx_after).seats)
    memberships = {}
    for seat in old | new:
        memberships[seat] = VlanMembershipObservation(
            present=seat in old,
            vlan_exists=(seat.target, seat.vlan) not in missing_vlans,
            tagged=(seat.target, seat.port) in tagged_ports,
            occupied=seat in occupied,
        )
    return VlanMembershipNativeEvidence(memberships=memberships)
