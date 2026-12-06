"""Generic topology rules: explicit cabling, single-failure tolerance and VLAN
continuity, as first-order formulas over the KG.

Connectivity (``Reach``) is the transitive closure of the cable relation, which
first-order logic cannot define in general; on the finite set of devices it is
exactly ⌈log₂ n⌉ levels of iterated squaring (``network.py``). Where a clause
needs two devices to be disconnected, Z3 looks for a cut instead
(``Network.disconnected``): a set of devices holding one and not the other,
closed under the links.

Rules: DP_EXPLICIT_TOPOLOGY_INCOMPLETE, DP_SINGLE_FAILURE, DP_VLAN_DISCONTINUITY.
"""

from __future__ import annotations

import z3

from ..logic.dsl import Clause, Witness, rule


def with_cut(connected: z3.BoolRef, cut: tuple[list[z3.ExprRef], z3.BoolRef]) -> tuple[list[z3.ExprRef], z3.BoolRef]:
    """connected ∧ the cut separates the devices: (the cut's variables, formula)."""
    variables, separated = cut
    return variables, z3.And(connected, separated)


@rule("DP_EXPLICIT_TOPOLOGY_INCOMPLETE")
def explicit_topology(N) -> list[Clause]:
    """Every port in use (bound to an L2 interface that carries a VLAN or an L3
    interface) is cabled: ¬∃p. ActiveL1(p) ∧ ¬∃q. Wire0(p, q)."""
    return [
        Clause(
            "active-port-cabled",
            "warn",
            over=[("p", "L1Interface")],
            never=lambda p: z3.And(N.ActiveL1(p), z3.Not(N.some("isWiredTo", (p, None), lambda q: N.Wire0(p, q)))),
            aggregate=True,
            message=lambda ws: (
                f"{len(ws)} active L1 interface(s) have no isWiredTo peer, e.g. "
                + ", ".join(w["p"] for w in ws[:5])
                + ". In the closed world these ports are not cabled."
            ),
        )
    ]


@rule("DP_SINGLE_FAILURE")
def single_failure(N) -> list[Clause]:
    """Every pair of devices connected by cables stays connected after any single
    cable or device failure; and the cables connect every pair of devices."""
    return [
        Clause(
            "cable-failure",
            "warn",
            over=[("p", "L1Interface"), ("q", "L1Interface")],
            guard=lambda p, q: z3.And(N.Wire(p, q), N.T.rank(p) < N.T.rank(q)),
            some=[("c1", "PhysicalChassis"), ("c2", "PhysicalChassis")],
            never=lambda p, q, c1, c2: with_cut(N.Reach(c1, c2), N.disconnected(N.ReachMinusWire, c1, c2, p, q)),
            message=lambda w: (
                f"Single failure of the cable {w['p']} <-> {w['q']} disconnects {w['c1']} from {w['c2']} "
                "(e.g.); the KG has no redundant path for it."
            ),
        ),
        Clause(
            "device-failure",
            "warn",
            over=[("d", "PhysicalChassis")],
            some=[("c1", "PhysicalChassis"), ("c2", "PhysicalChassis")],
            never=lambda d, c1, c2: with_cut(z3.And(c1 != d, c2 != d, N.Reach(c1, c2)), N.disconnected(N.ReachMinusDev, c1, c2, d)),
            message=lambda w: f"Failure of device {w['d']} disconnects {w['c1']} from {w['c2']} (e.g.), which have no other path.",
        ),
        Clause(
            "connected-baseline",
            "warn",
            over=[("c1", "PhysicalChassis"), ("c2", "PhysicalChassis")],
            guard=lambda c1, c2: N.T.rank(c1) < N.T.rank(c2),
            never=lambda c1, c2: N.disconnected(N.Reach, c1, c2),
            aggregate=True,
            message=lambda ws: (
                f"{len(ws)} device pair(s) are not connected by the KG's cables (e.g. "
                + ", ".join(f"{w['c1']}~{w['c2']}" for w in ws[:3])
                + "), so the network is partitioned before any failure."
            ),
        ),
    ]


@rule("DP_VLAN_DISCONTINUITY")
def vlan_continuity(N) -> list[Clause]:
    """Every two devices taking part in a numbered VLAN are connected by cables
    that carry it."""

    def message(w: Witness) -> str:
        number = next((args[1] for args in N.T.lookup("vlanNumber", {0: w["vl"]})), w["vl"])
        return (
            f"VLAN {number} is split: {w['c1']} and {w['c2']} both take part in it but no chain of cables carrying "
            "it joins them, so they cannot exchange its traffic."
        )

    return [
        Clause(
            "vlan-connected",
            "warn",
            over=[("vl", "VLANid")],
            guard=lambda vl: N.some("vlanNumber", (vl, None)),
            some=[("c1", "PhysicalChassis"), ("c2", "PhysicalChassis")],
            never=lambda vl, c1, c2: with_cut(z3.And(N.VlanMember(vl, c1), N.VlanMember(vl, c2)), N.disconnected(N.ReachVlan, c1, c2, vl)),
            message=message,
        )
    ]
