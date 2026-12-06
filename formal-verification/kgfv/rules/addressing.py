"""Generic addressing rule: an IPv4 address is held by one L3 interface, or by
the interfaces of MLAG peers that share it on purpose (the gateway SVIs of an
MLAG pair).

MLAG peers are read as the structural check that preceded this rule read them:
the two interfaces are bound to L2 interfaces tagged with a common MlagId, and
are managed by different OSes (one OS holding an address twice is no MLAG
semantics, whatever bundle its interfaces reference).

Rule: IP_DUPLICATE_ASSIGNMENT.
"""

from __future__ import annotations

from types import SimpleNamespace

import z3

from ..logic.datatypes import ip_text
from ..logic.dsl import Clause, Witness, rule
from ..logic.network import Network


def addressing(N: Network) -> SimpleNamespace:
    """The addressing definitions of N (registered once)."""
    cached = getattr(N, "_addressing", None)
    if cached is not None:
        return cached
    D, some = N.define, N.some
    A = SimpleNamespace()
    A.IpOn = D("IpOn", [("i", ":ind"), ("x", ":bv")],
               lambda i, x: some("ipAttachedTo", (None, i), lambda a: some("hasIpValue_ipv4", (a, x))),
               "Interface i holds an address of IPv4 value x.")
    A.MlagOf = D("MlagOf", [("i", ":ind"), ("m", ":ind")],
                 lambda i, m: some("boundToL2", (i, None), lambda l2: some("interfaceTaggedWithMlag", (l2, m))),
                 "L3 interface i is bound to an L2 interface tagged with MLAG ID m.")
    A.MlagPeers = D("MlagPeers", [("i", ":ind"), ("j", ":ind")],
                    lambda i, j: z3.And(
                        some("boundToL2", (i, None), lambda l2: some("interfaceTaggedWithMlag", (l2, None), lambda m: A.MlagOf(j, m))),
                        some("l3ManagedBy", (i, None)),
                        some("l3ManagedBy", (j, None)),
                        z3.Not(some("l3ManagedBy", (i, None), lambda v: some("l3ManagedBy", (j, v))))),
                    "i and j share an MLAG ID and are managed by different OSes: MLAG peers.")
    N._addressing = A
    return A


@rule("IP_DUPLICATE_ASSIGNMENT")
def duplicate_assignment(N) -> list[Clause]:
    """No IPv4 address is held by two L3 interfaces that are not MLAG peers:
    ¬∃x,i,j. rank(i) < rank(j) ∧ IpOn(i, x) ∧ IpOn(j, x) ∧ ¬MlagPeers(i, j).
    One address node attached twice and two address nodes of one value are
    the same duplicate."""
    A = addressing(N)

    def holders(x: int) -> list[str]:
        return sorted({i for a, _ in N.T.lookup("hasIpValue_ipv4", {1: x}) for _, i in N.T.lookup("ipAttachedTo", {0: a})})

    def message(w: Witness) -> str:
        return (
            f"IP address {ip_text(w['x'])} is held by the L3 interfaces {', '.join(holders(w['x']))}, "
            f"of which {w['i']} and {w['j']} are not MLAG peers (no common MLAG ID on two different OSes)."
        )

    return [
        Clause(
            "unique-address",
            "fail",
            over=[("x", ":bv")],
            some=[("i", "L3Interface"), ("j", "L3Interface")],
            never=lambda x, i, j: z3.And(N.T.rank(i) < N.T.rank(j), A.IpOn(i, x), A.IpOn(j, x), z3.Not(A.MlagPeers(i, j))),
            message=message,
        )
    ]
