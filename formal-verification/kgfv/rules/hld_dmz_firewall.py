"""HLD rules: DMZ and Internet Firewall.

Rules: HLD_DZF_DMZ_TERMINATION, HLD_DZF_INTERNET_EDGE,
HLD_DZF_INTER_DMZ_ENFORCEMENT, HLD_DZF_DEDICATED_DMZ_INTERFACE,
HLD_DZF_INTER_FW_LINK, HLD_DZF_MGMT_INTERFACE, HLD_DZF_USER_TO_DMZ_BOTH_FW,
HLD_DZF_DMZ_TO_INTERNET_EXPLICIT.
"""

from __future__ import annotations

import z3

from ..logic.datatypes import ip_text
from ..logic.dsl import _SYMBOLIC, Clause, Witness, _concrete, rule
from ..logic.theory import ACCEPT
from .hld_defs import hld


def _packet(w: Witness) -> str:
    p = w.packet or {}
    return f"{p.get('protocol')} {p.get('source_ip')} -> {p.get('destination_ip')}:{p.get('port')}"


@rule("HLD_DZF_DMZ_TERMINATION", requires=("dzf",))
def dmz_termination(N) -> list[Clause]:
    """Every DMZ subnet terminates on the DMZ/Internet firewall alone: no other
    L3 device routes it, every DMZ interface of the firewall is in a security
    zone, and that zone holds no inter-firewall link interface."""
    return [
        Clause(
            "dmz-exists", "info",
            always=lambda: N.exists([("d", "Subnet")], lambda d: N.Dmz(d)),
            message=lambda w: "No DMZ subnet can be derived on the DMZ/Internet firewall; nothing to terminate.",
        ),
        Clause(
            "dmz-routed-by-dmz-firewall", "fail",
            over=[("d", "Subnet"), ("c", "PhysicalChassis")],
            never=lambda d, c: z3.And(N.Dmz(d), N.DevIn(c, d), N.L3Device(c), c != N.dzf),
            message=lambda w: f"DMZ subnet {w.net('d')} is also routed by {w['c']}, bypassing the DMZ/Internet firewall.",
        ),
        Clause(
            "dmz-interface-in-zone", "fail",
            over=[("d", "Subnet"), ("i", "L3Interface")],
            never=lambda d, i: z3.And(N.Dmz(d), N.IfaceIn(i, N.dzf, d), z3.Not(N.some("interfacePartOfZone", (i, None)))),
            message=lambda w: f"DMZ interface {w['i']} belongs to no security zone.",
        ),
        Clause(
            "dmz-zone-without-link", "fail",
            over=[("d", "Subnet"), ("i", "L3Interface")],
            some=[("z", "SecurityZone"), ("j", "L3Interface")],
            never=lambda d, i, z, j: z3.And(
                N.Dmz(d), N.IfaceIn(i, N.dzf, d), N.sym("interfacePartOfZone")(i, z), N.sym("interfacePartOfZone")(j, z), N.LinkIface(j)),
            message=lambda w: f"DMZ zone {w.label('z')} also contains inter-firewall link interface {w['j']}.",
        ),
    ]


@rule("HLD_DZF_INTERNET_EDGE", requires=("internet",))
def internet_edge(N) -> list[Clause]:
    """Every route towards the internet is on the one firewall that connects to
    it (the DMZ/Internet firewall)."""

    def message(w: Witness) -> str:
        r = w.term("r")
        devices = [c for c in N.T.members("PhysicalChassis") if w.holds(N.RouteDev(r, N.T.const[c]))]
        if not devices:
            return f"Internet route {w['r']} cannot be attached to any device."
        if not any(w.holds(N.Firewall(N.T.const[c])) for c in devices):
            return f"Internet route {w['r']} is on {devices[0]}, which is not a firewall."
        return f"Internet connectivity is split across firewalls; route {w['r']} is on {devices[0]}."

    return [
        Clause(
            "internet-on-one-firewall", "fail",
            over=[("r", "Route")],
            guard=lambda r: N.ExtRoute(r),
            always=lambda r: N.exists([("c", "PhysicalChassis")], lambda c: z3.And(
                N.RouteDev(r, c), N.InternetFw(c),
                z3.Not(N.exists([("c2", "PhysicalChassis")], lambda c2: z3.And(N.InternetFw(c2), c2 != c))))),
            message=message,
        )
    ]


@rule("HLD_DZF_INTER_DMZ_ENFORCEMENT", requires=("dzf",))
def inter_dmz(N) -> list[Clause]:
    """A policy governs traffic between every ordered pair of DMZ subnets, even
    inside one zone. Its default is HLD_P1_DEFAULT_DENY's to judge."""

    def message(w: Witness) -> str:
        zones = [z for z in N.T.members("SecurityZone") if w.holds(N.DmzZone(w.term("d1"), N.T.const[z]))]
        others = [z for z in N.T.members("SecurityZone") if w.holds(N.DmzZone(w.term("d2"), N.T.const[z]))]
        same = " (same zone)" if zones and zones == others else ""
        return f"No policy enforces DMZ-to-DMZ traffic {w.net('d1')}->{w.net('d2')}{same} on the DMZ/Internet firewall."

    return [
        Clause(
            "policy-per-dmz-pair", "fail",
            over=[("d1", "Subnet"), ("d2", "Subnet")],
            guard=lambda d1, d2: z3.And(N.Dmz(d1), N.Dmz(d2), d1 != d2),
            always=lambda d1, d2: N.exists([("z1", "SecurityZone"), ("z2", "SecurityZone")], lambda z1, z2: z3.And(
                N.DmzZone(d1, z1), N.DmzZone(d2, z2), N.HasPolicy(z1, z2))),
            message=message,
        )
    ]


@rule("HLD_DZF_DEDICATED_DMZ_INTERFACE", requires=("dzf",))
def dedicated_dmz_interface(N) -> list[Clause]:
    """Each DMZ subnet has exactly one interface on the DMZ/Internet firewall,
    which carries no other subnet and sits in at most one zone."""
    return [
        Clause(
            "one-interface", "fail",
            over=[("d", "Subnet")],
            guard=lambda d: N.Dmz(d),
            always=lambda d: N.exists([("i", "L3Interface")], lambda i: z3.And(N.IfaceIn(i, N.dzf, d), z3.Not(
                N.exists([("j", "L3Interface")], lambda j: z3.And(N.IfaceIn(j, N.dzf, d), j != i))))),
            message=lambda w: f"DMZ subnet {w.net('d')} is not carried by exactly one interface of the DMZ/Internet firewall.",
        ),
        Clause(
            "single-subnet", "fail",
            over=[("d", "Subnet"), ("i", "L3Interface")],
            some=[("s", "Subnet")],
            never=lambda d, i, s: z3.And(
                N.Dmz(d), N.IfaceIn(i, N.dzf, d), s != d,
                N.some("ipAttachedTo", (None, i), lambda a: z3.And(N.HasIp(a), N.SubnetOf(a, s)))),
            message=lambda w: f"DMZ interface {w['i']} also carries {w.net('s')}.",
        ),
        Clause(
            "single-zone", "fail",
            over=[("d", "Subnet"), ("i", "L3Interface")],
            some=[("z1", "SecurityZone"), ("z2", "SecurityZone")],
            never=lambda d, i, z1, z2: z3.And(
                N.Dmz(d), N.IfaceIn(i, N.dzf, d), N.sym("interfacePartOfZone")(i, z1), N.sym("interfacePartOfZone")(i, z2), z1 != z2),
            message=lambda w: f"DMZ interface {w['i']} belongs to several security zones.",
        ),
    ]


@rule("HLD_DZF_INTER_FW_LINK", requires=("usf", "dzf", "distinct"))
def inter_fw_link(N) -> list[Clause]:
    """An inter-firewall link subnet exists and is cabled, and the DMZ/Internet
    firewall routes every population host back through the User Services
    firewall. With one chassis for both functions there is no link: the rule
    does not apply."""

    def back_through_usf(e):
        return z3.And(N.member("Route", e), z3.Not(N.Discard(e)), N.NHDev(e, N.usf))

    return [
        Clause(
            "link-subnet", "fail",
            always=lambda: N.exists([("s", "Subnet")], lambda s: N.InterFw(s)),
            message=lambda w: "No subnet carries an address on both the User Services and the DMZ/Internet firewall.",
        ),
        Clause(
            "routes-back", "fail",
            over=[("s", "Subnet")],
            guard=lambda s: N.Pop(s),
            some=[("e", ":ind"), ("x", ":bv")],
            block_some=True,
            never=lambda s, e, x: z3.And(N.HostIn(x, s), N.LPM(N.dzf, x, e), z3.Not(back_through_usf(e))),
            message=lambda w: (
                f"The DMZ/Internet firewall does not route population subnet {w.net('s')} back through the User Services "
                f"firewall: {ip_text(w['x'])} uses entry {w['e']}."
            ),
        ),
        Clause(
            "routed-back-at-all", "fail",
            over=[("s", "Subnet")],
            guard=lambda s: N.Pop(s),
            some=[("x", ":bv")],
            never=lambda s, x: z3.And(N.HostIn(x, s), z3.Not(N.Routed(N.dzf, x))),
            message=lambda w: f"The DMZ/Internet firewall has no route for {ip_text(w['x'])} in population subnet {w.net('s')}.",
        ),
        Clause(
            "link-cabled", "fail",
            over=[("s", "Subnet")],
            guard=lambda s: N.InterFw(s),
            always=lambda s: N.some("boundToL2", (None, None), lambda i, l2: z3.And(
                N.IfaceIn(i, N.usf, s),
                N.some("logicallyBoundTo", (l2, None), lambda p: N.some("isWiredTo", (p, None), lambda q: N.some(
                    "logicallyBoundTo", (None, q), lambda l2b: N.some("boundToL2", (None, l2b), lambda j: N.IfaceIn(j, N.dzf, s))))))),
            message=lambda w: (
                f"The L3 link {w.net('s')} between the firewalls has no isWiredTo between their physical ports; "
                "in the closed world the firewalls are not cabled together."
            ),
        ),
    ]


@rule("HLD_DZF_MGMT_INTERFACE", requires=("usf", "dzf", "mgmt"))
def mgmt_interface(N) -> list[Clause]:
    """Each firewall has an interface on the management network, in a zone that
    holds no inter-firewall link interface."""
    H = hld(N)

    def firewall(f):
        return z3.Or(f == N.usf, f == N.dzf)

    return [
        Clause(
            "has-management-interface", "fail",
            over=[("f", "PhysicalChassis")],
            guard=firewall,
            always=lambda f: N.exists([("i", "L3Interface")], lambda i: H.MgmtIface(f, i)),
            message=lambda w: f"{w['f']} has no interface on the management network.",
        ),
        Clause(
            "management-interface-in-zone", "fail",
            over=[("f", "PhysicalChassis"), ("i", "L3Interface")],
            never=lambda f, i: z3.And(firewall(f), H.MgmtIface(f, i), z3.Not(N.some("interfacePartOfZone", (i, None)))),
            message=lambda w: f"Management interface {w['i']} of {w['f']} belongs to no security zone.",
        ),
        Clause(
            "management-zone-without-link", "fail",
            over=[("f", "PhysicalChassis"), ("i", "L3Interface")],
            some=[("z", "SecurityZone"), ("j", "L3Interface")],
            never=lambda f, i, z, j: z3.And(
                firewall(f), H.MgmtIface(f, i), N.sym("interfacePartOfZone")(i, z), N.sym("interfacePartOfZone")(j, z), N.LinkIface(j)),
            message=lambda w: f"Management zone {w.label('z')} on {w['f']} also holds inter-firewall link interface {w['j']}.",
        ),
    ]


@rule("HLD_DZF_USER_TO_DMZ_BOTH_FW", requires=("usf", "dzf"))
def user_to_dmz_both_fw(N) -> list[Clause]:
    """User-to-DMZ traffic is delivered, crosses both firewalls, finds a policy
    on each, and the DMZ/Internet firewall -- the exit -- refuses part of it,
    judged on the header it sees (after the user firewall's NAT); the user
    firewall may only relay it. With one chassis for both functions the clauses
    read for that one firewall: crossed, governed, refusing."""

    def start(u, h, i):
        return N.path(N.usf, i, h, N.path_steps)

    def delivered(u, d):
        _, i, h, path = N.shared_path("user-to-dmz", N.usf)
        return [i, *h] + path.free(), z3.And(N.dom(h), N.Svi(i, N.usf, u), N.HostIn(h.src, u), path.constraints, N.delivered(path, d))

    def not_both(u, d, h, i):
        path = start(u, h, i)
        return path.free(), z3.And(N.Pop(u), N.Dmz(d), N.Svi(i, N.usf, u), N.HostIn(h.src, u), path.constraints, N.delivered(path, d),
                                   z3.Not(z3.And(N.traverses(path, N.usf), N.traverses(path, N.dzf))))

    def hop_cases(path, f):
        """(step, firewall, egress zones, case condition) for every way a step of
        the path can pass the packet on through firewall f."""
        known = _concrete(f)
        devices = [known] if known is not _SYMBOLIC else N.firewalls()
        for k in path.steps():
            for dev, egress, cond in N.hops(path, k, devices):
                device = N.T.const[dev]
                zones = [N.T.const[z2] for (_, z2) in N.T.lookup("interfacePartOfZone", {0: egress})]
                yield k, device, zones, z3.And(cond, f == device)

    def governed(path, k, device, z2, extra=lambda z1: z3.BoolVal(True)):
        """A policy governs the zones step k crosses on device (egress zone z2)."""
        return N.exists([("z1", "SecurityZone")], lambda z1: z3.And(
            N.ZoneIn(device, path.has_in[k], path.ingress[k], z1), N.HasPolicy(z1, z2), extra(z1)))

    def hop_without_policy(f, u, d, h, i):
        path = start(u, h, i)
        absent = [z3.And(cond, z3.Not(z3.Or(*[governed(path, k, device, z2) for z2 in zones])))
                  for k, device, zones, cond in hop_cases(path, f)]
        return path.free(), z3.And(z3.Or(f == N.usf, f == N.dzf), N.Pop(u), N.Dmz(d), N.Svi(i, N.usf, u), N.HostIn(h.src, u),
                                   path.constraints, N.delivered(path, d), z3.Or(*absent))

    def refused_hop(path, f, refused: bool):
        hops = []
        for k, device, zones, cond in hop_cases(path, f):
            for z2 in zones:
                refuses = (lambda z1, k=k, z2=z2: z3.Not(N.PairAccepts(z1, z2, path.src[k], path.dst, path.proto, path.port))) if refused else (lambda z1: z3.BoolVal(True))
                hops.append(z3.And(cond, governed(path, k, device, z2, refuses)))
        return z3.Or(*hops)

    def policed_path(f, u, d, refused: bool):
        _, i, h, path = N.shared_path("user-to-dmz", N.usf)
        return [i, *h] + path.free(), z3.And(N.dom(h), N.Svi(i, N.usf, u), N.HostIn(h.src, u), path.constraints,
                                            N.delivered(path, d), refused_hop(path, f, refused))


    return [
        Clause(
            "delivered", "fail",
            over=[("u", "Subnet"), ("d", "Subnet")],
            guard=lambda u, d: z3.And(N.Pop(u), N.Dmz(d)),
            exists=delivered,
            message=lambda w: f"No user traffic {w.net('u')}->{w.net('d')} is delivered to the DMZ subnet.",
        ),
        Clause(
            "crosses-both-firewalls", "fail",
            over=[("u", "Subnet"), ("d", "Subnet")],
            some=[("i", "L3Interface")],
            packet=True,
            never=lambda u, d, h, i: not_both(u, d, h, i),
            message=lambda w: f"{w.net('u')}->{w.net('d')} does not traverse both firewalls, e.g. {_packet(w)}.",
        ),
        Clause(
            "policy-on-each-firewall", "fail",
            over=[("f", "PhysicalChassis"), ("u", "Subnet"), ("d", "Subnet")],
            some=[("i", "L3Interface")],
            packet=True,
            never=lambda f, u, d, h, i: hop_without_policy(f, u, d, h, i),
            message=lambda w: f"{w['f']} has no policy for the zones that user-to-DMZ traffic {w.net('u')}->{w.net('d')} crosses, so it does not control it.",
        ),
        Clause(
            "dmz-firewall-refuses", "fail",
            over=[("f", "PhysicalChassis"), ("u", "Subnet"), ("d", "Subnet")],
            guard=lambda f, u, d: z3.And(f == N.dzf, N.Pop(u), N.Dmz(d)),
            when=lambda f, u, d: policed_path(f, u, d, refused=False),
            exists=lambda f, u, d: policed_path(f, u, d, refused=True),
            message=lambda w: (
                f"{w['f']} only relays user-to-DMZ traffic {w.net('u')}->{w.net('d')}: its policy refuses no packet it sees "
                "(Z3: UNSAT), so the DMZ/Internet firewall does not control the flow."
            ),
        ),
    ]


@rule("HLD_DZF_DMZ_TO_INTERNET_EXPLICIT", requires=("dzf",))
def dmz_to_internet_explicit(N) -> list[Clause]:
    """DMZ-to-internet traffic is governed by an explicit policy, or refused by
    the internet zone's default. Whether a policy denies by default is
    HLD_P1_DEFAULT_DENY's to judge."""
    H = hld(N)
    return [
        Clause(
            "zones-exist", "info",
            always=lambda: N.exists([("dz", "SecurityZone"), ("iz", "SecurityZone")], lambda dz, iz: z3.And(H.DmzZoneOf(dz), N.InternetZone(iz))),
            message=lambda w: "No DMZ zone or internet zone can be derived on the DMZ/Internet firewall.",
        ),
        Clause(
            "explicit-policy", "fail",
            over=[("dz", "SecurityZone"), ("iz", "SecurityZone")],
            never=lambda dz, iz: z3.And(H.DmzZoneOf(dz), N.InternetZone(iz), z3.Not(N.HasPolicy(dz, iz)), dz != iz,
                                        N.sym("zoneDefaultAction_value")(iz, ACCEPT)),
            message=lambda w: f"No explicit policy governs {w.label('dz')}->{w.label('iz')} and the zone default lets DMZ traffic reach the internet.",
        ),
    ]
