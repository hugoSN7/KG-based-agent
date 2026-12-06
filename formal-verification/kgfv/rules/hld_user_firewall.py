"""HLD rules: User Services Firewall primary functions.

Rules: HLD_USF_DEFAULT_GATEWAY, HLD_USF_INTER_POP_ROUTING,
HLD_USF_INTERNET_GATEWAY, HLD_USF_QOS, HLD_USF_NAT. Its security-policy
statements (default deny, inter-population traffic blocked unless permitted)
are checked by HLD_P1_DEFAULT_DENY and HLD_P1_POPULATIONS_EXPLICIT.
"""

from __future__ import annotations

import z3

from ..logic.datatypes import ip_text
from ..logic.dsl import Clause, Witness, rule
from .hld_defs import hld


def _svi_on_population(N, vl, i, a, s):
    """i is a User Services firewall interface on population VLAN vl, with address a in subnet s."""
    return z3.And(N.PopVlan(vl), N.sym("onVlan")(i, vl), N.Addr(a, i, N.usf), N.SubnetOf(a, s))


@rule("HLD_USF_DEFAULT_GATEWAY", requires=("usf",))
def default_gateway(N) -> list[Clause]:
    """Each population VLAN ends on an addressed User Services firewall
    interface; DHCP hands out that address as gateway; no other L3 device sits
    in the population subnet."""
    return [
        Clause(
            "interface-per-population-vlan", "fail",
            over=[("vl", "VLANid")],
            guard=lambda vl: N.PopVlan(vl),
            always=lambda vl: N.some("onVlan", (None, vl), lambda i: N.some("ipAttachedTo", (None, i), lambda a: N.Addr(a, i, N.usf))),
            message=lambda w: f"Population VLAN {w.label('vl')} has no addressed interface on the User Services firewall.",
        ),
        Clause(
            "dhcp-hands-out-the-firewall", "fail",
            over=[("pool", "DHCPPool"), ("a", "L3Address")],
            some=[("vl", "VLANid"), ("i", "L3Interface"), ("s", "Subnet")],
            never=lambda pool, a, vl, i, s: z3.And(
                _svi_on_population(N, vl, i, a, s), N.sym("managesSubnet")(pool, s), z3.Not(N.sym("assignsDefaultGateway")(pool, a))),
            message=lambda w: f"DHCP pool {w['pool']} does not hand out the User Services firewall address {w.ip('a')} as gateway of {w.net('s')}.",
        ),
        Clause(
            "single-gateway", "fail",
            over=[("c", "PhysicalChassis"), ("s", "Subnet")],
            never=lambda c, s: z3.And(
                c != N.usf, N.L3Device(c), N.DevIn(c, s),
                N.exists([("vl", "VLANid"), ("i", "L3Interface"), ("a", "L3Address")], lambda vl, i, a: _svi_on_population(N, vl, i, a, s))),
            message=lambda w: f"{w['c']} also forwards at L3 in population subnet {w.net('s')}, competing with the User Services firewall as gateway.",
        ),
    ]


@rule("HLD_USF_INTER_POP_ROUTING", requires=("usf",))
def inter_pop_routing(N) -> list[Clause]:
    """The User Services firewall forwards at L3, delivers every host of every
    population subnet itself (longest-prefix match on a connected route), has a
    policy per population pair, and no other L3 device joins two populations."""
    H = hld(N)

    def several(b):
        return z3.And(N.Pop(b), N.exists([("a", "Subnet")], lambda a: z3.And(N.Pop(a), a != b)))

    return [
        Clause(
            "firewall-forwards", "fail",
            never=lambda: z3.Not(N.L3Device(N.usf)),
            message=lambda w: "The User Services firewall runs no ForwardingL3 process.",
        ),
        Clause(
            "routed-by-connected-route", "fail",
            over=[("b", "Subnet")],
            guard=several,
            some=[("e", "Route"), ("x", ":bv")],
            block_some=True,
            never=lambda b, e, x: z3.And(N.HostIn(x, b), N.LPM(N.usf, x, e)),
            message=lambda w: (
                f"The User Services firewall does not deliver population subnet {w.net('b')} itself: "
                f"{ip_text(w['x'])} matches route {w['e']}."
            ),
        ),
        Clause(
            "routed-at-all", "fail",
            over=[("b", "Subnet")],
            guard=several,
            some=[("x", ":bv")],
            never=lambda b, x: z3.And(N.HostIn(x, b), z3.Not(N.Routed(N.usf, x))),
            message=lambda w: f"The User Services firewall has no route for {ip_text(w['x'])} in population subnet {w.net('b')}.",
        ),
        Clause(
            "policy-per-pair", "fail",
            over=[("a", "Subnet"), ("b", "Subnet")],
            guard=lambda a, b: z3.And(N.Pop(a), N.Pop(b), a != b),
            always=lambda a, b: H.PopZonesHavePolicy(a, b),
            message=lambda w: f"No policy enforces {w.net('a')}->{w.net('b')} on the User Services firewall.",
        ),
        Clause(
            "no-other-router", "fail",
            over=[("c", "PhysicalChassis")],
            some=[("a", "Subnet"), ("b", "Subnet")],
            never=lambda c, a, b: z3.And(N.L3Device(c), c != N.usf, N.Pop(a), N.Pop(b), a != b, N.DevIn(c, a), N.DevIn(c, b)),
            message=lambda w: f"{w['c']} forwards at L3 between population subnets {w.net('a')} and {w.net('b')}, outside the User Services firewall policy.",
        ),
    ]


@rule("HLD_USF_INTERNET_GATEWAY", requires=("usf", "internet"))
def internet_gateway(N) -> list[Clause]:
    """Every packet from a population host towards the internet (an address no
    specific KG prefix covers), sent to the User Services firewall, leaves the
    network through an external next hop."""

    def bad(s, h, i):
        path = N.path(N.usf, i, h, N.path_steps)
        return path.free(), z3.And(
            N.Pop(s), N.Svi(i, N.usf, s), N.HostIn(h.src, s), N.internet_space(h.dst),
            path.constraints, z3.Not(N.exits(path, external_only=True)))

    def message(w: Witness) -> str:
        p = w.packet or {}
        return f"Traffic from {w.net('s')} towards the internet does not leave through an external next hop, e.g. to {p.get('destination_ip')}."

    return [
        Clause(
            "exits-to-internet", "fail",
            over=[("s", "Subnet")],
            some=[("i", "L3Interface")],
            packet=True,
            never=bad,
            message=message,
        )
    ]


@rule("HLD_USF_QOS", requires=("usf",))
def qos(N) -> list[Clause]:
    """QoS is enforced on the User Services firewall. QoS elsewhere is not
    reported: the HLD asks the firewall to enforce it, not that nothing else does,
    and puts QoS on every switch port, trunk and firewall interface (Principle 3);
    a WAN circuit is shaped where it narrows. Until 2026-10-29 QoS elsewhere was a
    warning, which ranked a design placement below the firewall's."""
    return [
        Clause(
            "qos-exists", "fail",
            always=lambda: z3.Or(
                N.some("activatedOnL3", (None, None), lambda q, i: N.DevL3(i, N.usf)),
                N.some("activatedOnL2", (None, None), lambda q, i: N.DevL2(i, N.usf))),
            message=lambda w: "No QoS rule is activated on the User Services firewall.",
        ),
    ]


@rule("HLD_USF_NAT", requires=("usf",))
def nat(N) -> list[Clause]:
    """Every population subnet is translated by a source NAT rule whose
    outbound interface is on the User Services firewall, or on the DMZ/Internet
    firewall: with two firewalls, translating at the exit is as good."""
    H = hld(N)

    def on_a_firewall(i):
        if "dzf" not in N.bound_roles:
            return N.DevL3(i, N.usf)
        return z3.Or(N.DevL3(i, N.usf), N.DevL3(i, N.dzf))

    def message(w: Witness) -> str:
        s = w.term("s")
        elsewhere = [n for n in N.T.members("NATRule") if w.holds(H.SnatCovers(N.T.const[n], s))]
        if elsewhere:
            return (f"User traffic {w.net('s')} is translated by NAT rule {', '.join(elsewhere)}, "
                    "on neither the User Services nor the DMZ/Internet firewall.")
        return f"No source NAT covers population subnet {w.net('s')}."

    return [
        Clause(
            "source-nat-on-firewall", "fail",
            over=[("s", "Subnet")],
            guard=lambda s: N.Pop(s),
            always=lambda s: N.some("natOutboundInterface", (None, None), lambda n, i: z3.And(H.SnatCovers(n, s), on_a_firewall(i))),
            message=message,
        )
    ]
