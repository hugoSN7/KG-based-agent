"""Declared live VLAN membership evidence for compiler fixtures.

Contract: the device equals the before graph (every source seat present, every
target-only seat absent), every VLAN named on either side exists as a mac-vrf or
vif family on its device, and each port's tagging mode is declared by the test.
A port whose :interfaceMode the edit moves is observed in the mode the test declares,
with the VLANs of the before graph: its access VLAN (VLAN 1 when it states none) and,
on a trunk, its allowed list; `ports` overrides that observation.
Production code never infers any of this from RDF.
"""
from __future__ import annotations

from collections.abc import Mapping

from sut.KG_sparql_full.graph_management.kg2network.context import GraphContext
from sut.KG_sparql_full.graph_management.kg2network.vlan_reconcile import (
    PortModeObservation,
    VlanMembershipNativeEvidence,
    VlanMembershipObservation,
    VlanSeat,
    _project,
    port_mode_seats,
)


def fixture_vlan_evidence(ctx_before: GraphContext, ctx_after: GraphContext, *,
                          tagged_ports: frozenset[tuple[str, str]] = frozenset(),
                          missing_vlans: frozenset[tuple[str, int]] = frozenset(),
                          occupied: frozenset[VlanSeat] = frozenset(),
                          ports: Mapping[tuple[str, str], PortModeObservation] | None = None,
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
    modes = {}
    for target, port in port_mode_seats(ctx_before, ctx_after):
        held = sorted(seat.vlan for seat in old if (seat.target, seat.port) == (target, port))
        tagged = (target, port) in tagged_ports
        modes[(target, port)] = PortModeObservation(
            tagged=tagged,
            access_vlan=1 if tagged or not held else held[0],
            trunk_allowed=frozenset(held) if tagged else None)
    modes.update(ports or {})
    return VlanMembershipNativeEvidence(memberships=memberships, ports=modes)
