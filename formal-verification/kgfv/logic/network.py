"""Network definitions: first-order predicates over Σ that the rules use.

Every notion the rules need -- which device an interface belongs to, what a
firewall is, which subnets are populations or DMZs, longest-prefix match,
first-match firewall policies, NAT, forwarding paths, connectivity -- is a
named definition ``∀x̄. Name(x̄) ↔ body(x̄)`` over the OWL vocabulary. The
rules are formulas over these definitions; nothing is decided in Python.

Quantifiers are mostly guarded by a KG relation (``some``): ``∃v. l3ManagedBy(i,
v) ∧ hostedOn(v, c)``. Under the closed world such a quantifier ranges over the
relation's extension, which is how the default ``ground`` mode expands it.

Closed-world reading of firewall policies (SEMANTICS.md): a packet is accepted
only when the KG says so -- the first matching rule of the governing ruleset
accepts it, or no rule matches and the ruleset's default is ``accept``, or no
zone-pair policy exists and the destination zone's default is ``accept``
(between two zones). A missing default, a missing policy and intra-zone
traffic without policy are refusals.

Hooks (``:HookPolicy``) are chains of their own: a ruleset consulted
device-wide on a traversal point (a VyOS base chain) or on one interface (an
SR Linux ACL binding). Every chain a packet traverses must let it through, the
zone policy being one more, so a hook can only refuse: a packet is dropped on
a chain when a hook drops it before any hook of that chain has accepted it.

Transitive closures are not first-order definable; two bounded encodings are
exact on this finite domain:

* connectivity by iterated squaring, ``R₀ = Link ∪ =`` and
  ``Rₖ₊₁(x,y) = ∃z. Rₖ(x,z) ∧ Rₖ(z,y)``, with ⌈log₂ n⌉ levels for n devices;
* forwarding paths unrolled K steps (bounded model checking). Forwarding
  depends on (device, destination) only and source NAT rewrites the source, so
  a path longer than the number of forwarding devices repeats a device: K is
  that number plus one.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable, Sequence

import z3

from .dsl import Logic, Packet, _SYMBOLIC, _concrete, mk_and, mk_eq, mk_or
from .theory import ACCEPT, BV32, Theory
from .theory import DROP as REFUSE

FWD, DELIVER, EXITS, DROP = 0, 1, 2, 3
IND = ":ind"
BV = ":bv"
INT = ":int"
BOOL = ":bool"

# Hook tables that filter another family than IPv4 (SR Linux ACL types); a
# VyOS table ('filter', 'raw') or no table at all filters the IPv4 path.
NON_IPV4_TABLES = ("mac", "ipv6")


def _same(a: z3.ExprRef, b: z3.ExprRef) -> z3.BoolRef:
    """a = b, decided at once when both are values."""
    ka, kb = _concrete(a), _concrete(b)
    if ka is not _SYMBOLIC and kb is not _SYMBOLIC:
        return z3.BoolVal(ka == kb)
    return mk_eq(a, b)


@dataclass
class Path:
    """K unrolled forwarding steps of one packet (bounded model checking)."""

    device: list[z3.ExprRef]
    has_in: list[z3.BoolRef]
    ingress: list[z3.ExprRef]
    src: list[z3.BitVecRef]
    entry: list[z3.ExprRef]
    outcome: list[z3.ArithRef]
    has_out: list[z3.BoolRef]
    egress: list[z3.ExprRef]
    active: list[z3.BoolRef]
    constraints: z3.BoolRef
    dst: z3.BitVecRef
    proto: z3.ArithRef
    port: z3.ArithRef

    def steps(self) -> range:
        return range(len(self.entry))

    def free(self) -> list[z3.ExprRef]:
        """The path's own variables (start device, ingress and packet excluded),
        existentially quantified wherever the path appears."""
        out = (self.device[1:] + self.has_in[1:] + self.ingress[1:] + self.src[1:] + self.entry + self.outcome
               + self.has_out + self.egress + self.active[1:])
        return [v for v in out if _concrete(v) is _SYMBOLIC]


class Network(Logic):
    def __init__(self, theory: Theory, mode: str = "ground") -> None:
        super().__init__(theory, mode)
        self.role_symbols = {"usf": z3.Const("usf", theory.Ind), "dzf": z3.Const("dzf", theory.Ind)}
        self.bound_roles: dict[str, str] = {}
        self._entries: dict[str, list[str]] = {}
        self._egresses: dict[str, list[str]] = {}
        self._firewalls: list[str] | None = None
        self._filtering: list[str] | None = None
        self._paths: dict[tuple, tuple] = {}
        # Set by the runner from the model: devices that forward to another KG
        # device (loop bound) and the forwarding-path unrolling bound.
        self.forwarders = len(theory.members("PhysicalChassis"))
        self.path_steps = self.forwarders + 1
        self._define()
        n = max(2, len(theory.members("PhysicalChassis")))
        self.levels = max(1, math.ceil(math.log2(n)))
        self._define_reachability()

    # ------------------------------------------------------------------ #
    def _define(self) -> None:  # noqa: C901 -- one definition after the other
        S, E, A, D, some = self.sym, self.exists, self.forall, self.define, self.some
        rank = self.T.rank

        # -- attachment of interfaces, zones and OSes to devices -----------
        self.DevL2 = D("DevL2", [("i", IND), ("c", IND)],
                       lambda i, c: some("l2ManagedBy", (i, None), lambda v: S("hostedOn")(v, c)),
                       "L2 interface i is managed by an OS hosted on chassis c.")
        self.DevL3 = D("DevL3", [("i", IND), ("c", IND)],
                       lambda i, c: some("l3ManagedBy", (i, None), lambda v: S("hostedOn")(v, c)),
                       "L3 interface i is managed by an OS hosted on chassis c.")

        def runs(c: z3.ExprRef, process: str) -> z3.BoolRef:
            return some("hostedOn", (None, c), lambda v: some("runsNetworkProcess", (v, None), lambda p: self.member(process, p)))

        self.Firewall = D("Firewall", [("c", IND)], lambda c: z3.And(self.member("PhysicalChassis", c), runs(c, "TrafficFiltering")),
                          "Chassis c hosts an OS running a TrafficFiltering process.")
        self.L3Device = D("L3Device", [("c", IND)], lambda c: z3.And(self.member("PhysicalChassis", c), runs(c, "ForwardingL3")),
                          "Chassis c hosts an OS running a ForwardingL3 process.")
        self.ZoneOnDev = D("ZoneOnDev", [("z", IND), ("c", IND)],
                           lambda z, c: some("zoneOnDevice", (z, None), lambda v: S("hostedOn")(v, c)))
        self.ZoneDev = D("ZoneDev", [("z", IND), ("c", IND)],
                         lambda z, c: z3.Or(self.ZoneOnDev(z, c), z3.And(
                             z3.Not(some("zoneOnDevice", (z, None), lambda v: some("hostedOn", (v, None)))),
                             some("interfacePartOfZone", (None, z), lambda i: self.DevL3(i, c)))),
                         "Zone z belongs to chassis c: zoneOnDevice, else the device of its interfaces.")
        self.LocalZone = D("LocalZone", [("z", IND)],
                           lambda z: z3.And(self.member("SecurityZone", z), z3.Not(some("interfacePartOfZone", (None, z))),
                                            E([("c", "PhysicalChassis")], lambda c: self.ZoneDev(z, c))),
                           "A zone with no interface: the device itself (VyOS 'local').")
        self.OwnZone = D("OwnZone", [("c", IND), ("z", IND)],
                         lambda c, z: z3.And(self.LocalZone(z), self.ZoneDev(z, c),
                                             z3.Not(E([("z2", "SecurityZone")], lambda z2: z3.And(self.LocalZone(z2), self.ZoneDev(z2, c), rank(z2) < rank(z))))),
                         "The (first) local zone of chassis c.")

        # -- addresses and subnets ---------------------------------------
        self.Ip = D("Ip", [("a", IND), ("x", BV)], lambda a, x: S("hasIpValue_ipv4")(a, x), "Address a has IPv4 value x.")
        self.HasIp = D("HasIp", [("a", IND)], lambda a: some("hasIpValue_ipv4", (a, None)))
        self.HasPrefix = D("HasPrefix", [("s", IND)], lambda s: some("subnetPrefix", (s, None, None, None)))
        self.InSubnet = D("InSubnet", [("x", BV), ("s", IND)],
                          lambda x, s: some("subnetPrefix", (s, None, None, None), lambda lo, hi, l: z3.And(z3.ULE(lo, x), z3.ULE(x, hi))),
                          "x lies in the prefix of subnet s.")
        self.HostIn = D("HostIn", [("x", BV), ("s", IND)],
                        lambda x, s: some("subnetPrefix", (s, None, None, None), lambda lo, hi, l: z3.Or(
                            z3.And(l >= 31, z3.ULE(lo, x), z3.ULE(x, hi)),
                            z3.And(l < 31, z3.ULT(lo, x), z3.ULT(x, hi)))),
                        "x is a host address of s (network and broadcast addresses excluded below /31).")
        self.Overlap = D("Overlap", [("s1", IND), ("s2", IND)],
                         lambda s1, s2: some("subnetPrefix", (s1, None, None, None), lambda lo1, hi1, l1: some(
                             "subnetPrefix", (s2, None, None, None), lambda lo2, hi2, l2: z3.And(z3.ULE(lo1, hi2), z3.ULE(lo2, hi1)))),
                         "The prefixes of s1 and s2 overlap.")
        self.SubnetOf = D("SubnetOf", [("a", IND), ("s", IND)], lambda a, s: z3.And(S("ipBelongsToSubnet")(a, s), self.HasPrefix(s)),
                          "Address a belongs to subnet s, whose prefix is known.")
        self.Addr = D("Addr", [("a", IND), ("i", IND), ("c", IND)],
                      lambda a, i, c: z3.And(S("ipAttachedTo")(a, i), self.HasIp(a), self.DevL3(i, c)),
                      "Address a (with an IPv4 value) is attached to interface i of chassis c.")
        self.DevIn = D("DevIn", [("c", IND), ("s", IND)],
                       lambda c, s: some("ipAttachedTo", (None, None), lambda a, i: z3.And(self.HasIp(a), self.DevL3(i, c), self.SubnetOf(a, s))),
                       "Chassis c has an address in subnet s.")
        self.IfaceIn = D("IfaceIn", [("i", IND), ("c", IND), ("s", IND)],
                         lambda i, c, s: some("ipAttachedTo", (None, i), lambda a: z3.And(self.HasIp(a), self.DevL3(i, c), self.SubnetOf(a, s))),
                         "Interface i of chassis c has an address in subnet s.")
        self.Svi = D("Svi", [("i", IND), ("c", IND), ("s", IND)],
                     lambda i, c, s: z3.And(self.IfaceIn(i, c, s), z3.Not(some("ipAttachedTo", (None, None), lambda a, j: z3.And(
                         rank(j) < rank(i), self.HasIp(a), self.DevL3(j, c), self.SubnetOf(a, s))))),
                     "i is the (first) interface of chassis c in subnet s.")
        self.Owner = D("Owner", [("a", IND), ("i", IND)],
                       lambda a, i: z3.And(S("ipAttachedTo")(a, i), z3.Not(some("ipAttachedTo", (a, None), lambda j: rank(j) < rank(i)))),
                       "i is the interface owning address a (the first one it is attached to).")

        # -- roles derived from structure (HLD) --------------------------
        self.ExtNH = D("ExtNH", [("a", IND)], lambda a: z3.And(self.member("L3Address", a), z3.Not(some("ipAttachedTo", (a, None)))),
                       "A next hop no KG interface owns: outside the network.")
        self.RouteDev = D("RouteDev", [("r", IND), ("c", IND)],
                          lambda r, c: some("routePartOfTable", (r, None), lambda t: some("routingConfiguredOn", (t, None), lambda v: S("hostedOn")(v, c))),
                          "Route r is in a routing table of an OS hosted on chassis c.")
        self.ExtRoute = D("ExtRoute", [("r", IND)],
                          lambda r: z3.And(self.member("Route", r), some("routeNextHop", (r, None), lambda a: self.ExtNH(a))),
                          "Route r leads to a next hop outside the network.")
        self.InternetFw = D("InternetFw", [("c", IND)],
                            lambda c: z3.And(self.Firewall(c), E([("r", "Route")], lambda r: z3.And(self.ExtRoute(r), self.RouteDev(r, c)))),
                            "A firewall holding a route towards a next hop outside the network.")
        self.MlagVlan = D("MlagVlan", [("vl", IND)],
                          lambda vl: some("mlagLocalInterface", (None, None), lambda v, i: S("onVlan")(i, vl)),
                          "VLAN vl carries an MLAG peering interface.")
        self.PopVlan = D("PopVlan", [("vl", IND)],
                         lambda vl: z3.And(self.member("VLANid", vl), z3.Not(self.MlagVlan(vl)),
                                           some("onVlan", (None, vl), lambda i: some("ipAttachedTo", (None, i), lambda a: self.HasIp(a)))),
                         "A population VLAN: terminated by an addressed L3 interface, MLAG peering excluded.")
        self.PopIface = D("PopIface", [("i", IND)], lambda i: some("onVlan", (i, None), lambda vl: self.PopVlan(vl)),
                          "Interface i sits on a population VLAN.")
        self.Pop = D("Pop", [("s", IND)],
                     lambda s: some("ipAttachedTo", (None, None), lambda a, i: z3.And(self.HasIp(a), self.PopIface(i), self.SubnetOf(a, s))),
                     "A population subnet: the subnet of an address on a population VLAN interface.")
        self.UserFw = D("UserFw", [("c", IND)],
                        lambda c: z3.And(self.Firewall(c), some("ipAttachedTo", (None, None), lambda a, i: z3.And(self.HasIp(a), self.DevL3(i, c), self.PopIface(i)))),
                        "A firewall terminating a population VLAN.")
        self.Mgmt = D("Mgmt", [("s", IND)],
                      lambda s: z3.And(self.member("Subnet", s), self.HasPrefix(s),
                                       E([("c1", "PhysicalChassis"), ("c2", "PhysicalChassis")], lambda c1, c2: c1 != c2),
                                       A([("c", "PhysicalChassis")], lambda c: self.DevIn(c, s))),
                      "The management network: a subnet every chassis has an address in.")
        self.IpOwnerDev = D("IpOwnerDev", [("a", IND), ("c", IND)],
                            lambda a, c: some("ipAttachedTo", (a, None), lambda i: z3.And(self.Owner(a, i), self.DevL3(i, c))),
                            "Address a belongs to chassis c.")
        self.Shared = D("Shared", [("s", IND)],
                        lambda s: z3.And(self.usf != self.dzf, z3.Not(self.Mgmt(s)), self.DevIn(self.usf, s), self.DevIn(self.dzf, s)),
                        "Subnet s (not management) has addresses on both firewalls.")
        self.Crossing = D("Crossing", [("s", IND)],
                          lambda s: z3.And(self.Shared(s), some("routeNextHop", (None, None), lambda r, a: z3.And(
                              S("ipBelongsToSubnet")(a, s),
                              z3.Or(z3.And(self.RouteDev(r, self.usf), self.IpOwnerDev(a, self.dzf)), z3.And(self.RouteDev(r, self.dzf), self.IpOwnerDev(a, self.usf)))))),
                          "A shared subnet that carries the next hop of a route from one firewall to the other.")
        self.InterFw = D("InterFw", [("s", IND)],
                         lambda s: z3.Or(self.Crossing(s), z3.And(self.Shared(s), z3.Not(E([("s2", "Subnet")], lambda s2: self.Crossing(s2))))),
                         "The inter-firewall link subnet.")
        self.InternetIface = D("InternetIface", [("i", IND)],
                               lambda i: some("routeExitInterface", (None, i), lambda r: z3.And(self.ExtRoute(r), E(
                                   [("c", "PhysicalChassis")], lambda c: z3.And(self.RouteDev(r, c), self.InternetFw(c))))),
                               "The exit interface of an internet route of an internet firewall.")
        self.InternetZone = D("InternetZone", [("z", IND)],
                              lambda z: some("interfacePartOfZone", (None, z), lambda i: self.InternetIface(i)))
        self.InternetSubnet = D("InternetSubnet", [("s", IND)],
                                lambda s: some("ipAttachedTo", (None, None), lambda a, i: z3.And(self.HasIp(a), self.InternetIface(i), self.SubnetOf(a, s))))
        self.Transit = D("Transit", [("s", IND)],
                         lambda s: some("routeNextHop", (None, None), lambda r, a: z3.And(
                             # routeDiscard, not Discard: the SMT-LIB export defines in this order
                             self.RouteDev(r, self.dzf), z3.Not(S("routeDiscard")(r, True)), z3.Not(self.ExtNH(a)), S("ipBelongsToSubnet")(a, s))),
                         "A transit subnet: it carries the next hop, owned by a KG device, of a route of the DMZ/Internet firewall.")
        self.Dmz = D("Dmz", [("s", IND)],
                     lambda s: z3.And(self.DevIn(self.dzf, s), z3.Not(self.Mgmt(s)), z3.Not(self.InterFw(s)), z3.Not(self.Transit(s)),
                                      z3.Not(self.InternetSubnet(s)), z3.Not(self.Pop(s))),
                     "A DMZ subnet: a subnet of the DMZ/Internet firewall that is no other domain and no transit link.")
        self.PopZone = D("PopZone", [("s", IND), ("z", IND)],
                         lambda s, z: some("interfacePartOfZone", (None, z), lambda i: self.Svi(i, self.usf, s)),
                         "z is the zone of the User Services firewall's interface in subnet s.")
        self.DmzZone = D("DmzZone", [("s", IND), ("z", IND)],
                         lambda s, z: some("interfacePartOfZone", (None, z), lambda i: self.Svi(i, self.dzf, s)),
                         "z is the zone of the DMZ/Internet firewall's interface in subnet s.")
        self.LinkIface = D("LinkIface", [("i", IND)],
                           lambda i: some("ipAttachedTo", (None, i), lambda a: some("ipBelongsToSubnet", (a, None), lambda s: z3.And(self.HasIp(a), self.HasPrefix(s), self.InterFw(s)))),
                           "An interface on the inter-firewall link.")

        # -- routing: FIB entries and longest-prefix match ---------------
        self.Discard = D("Discard", [("r", IND)], lambda r: S("routeDiscard")(r, True), "Route r is a discard (null) route.")
        self.StaticEntry = D("StaticEntry", [("c", IND), ("r", IND)],
                             lambda c, r: z3.And(self.member("Route", r), self.RouteDev(r, c),
                                                 some("routeTargetSubnet", (r, None), lambda s: self.HasPrefix(s)),
                                                 z3.Or(self.Discard(r), some("routeNextHop", (r, None), lambda a: self.HasIp(a)))),
                             "A static route of chassis c with a target prefix and a next hop (or discard).")
        self.ConnEntry = D("ConnEntry", [("c", IND), ("a", IND), ("i", IND)],
                           lambda c, a, i: z3.And(self.member("L3Address", a), self.Addr(a, i, c), some("ipBelongsToSubnet", (a, None), lambda s: self.HasPrefix(s))),
                           "A connected route of chassis c: its address a on interface i, with a's subnet.")
        self.Entry = D("Entry", [("c", IND), ("e", IND)],
                       lambda c, e: z3.Or(self.StaticEntry(c, e), some("ipAttachedTo", (e, None), lambda i: self.ConnEntry(c, e, i))),
                       "e is a FIB entry of chassis c.")
        self.EntryLen = D("EntryLen", [("e", IND), ("n", INT)],
                          lambda e, n: z3.Or(
                              z3.And(self.member("Route", e), some("routeTargetSubnet", (e, None), lambda s: some("subnetPrefix", (s, None, None, None), lambda lo, hi, l: l == n))),
                              z3.And(self.member("L3Address", e), some("ipBelongsToSubnet", (e, None), lambda s: some("subnetPrefix", (s, None, None, None), lambda lo, hi, l: l == n)))),
                          "The prefix length of FIB entry e.")
        self.Covers = D("Covers", [("e", IND), ("x", BV)],
                        lambda e, x: z3.Or(
                            z3.And(self.member("Route", e), some("routeTargetSubnet", (e, None), lambda s: self.InSubnet(x, s))),
                            z3.And(self.member("L3Address", e), some("ipBelongsToSubnet", (e, None), lambda s: self.InSubnet(x, s)))),
                        "FIB entry e covers destination x.")
        self.Better = D("Better", [("e1", IND), ("e2", IND)], self._better,
                        "Entry e1 wins over e2: longer prefix, then connected before static, then name order.")
        self.LPM = D("LPM", [("c", IND), ("x", BV), ("e", IND)], self._lpm,
                     "Longest-prefix match: e is the FIB entry chassis c uses for destination x.",
                     split=(0, "PhysicalChassis"))
        self.Routed = D("Routed", [("c", IND), ("x", BV)], lambda c, x: self._candidates(c, lambda e: self.Covers(e, x)),
                        "Some FIB entry of chassis c covers x.", split=(0, "PhysicalChassis"))
        self.NHDev = D("NHDev", [("r", IND), ("c", IND)],
                       lambda r, c: some("routeNextHop", (r, None), lambda a: self.IpOwnerDev(a, c)),
                       "The next hop of route r belongs to chassis c.")
        self.NHIngress = D("NHIngress", [("r", IND), ("i", IND)], lambda r, i: some("routeNextHop", (r, None), lambda a: self.Owner(a, i)),
                           "i is the interface owning the next hop of route r.")
        self.Fwd = D("Fwd", [("c", IND), ("x", BV), ("c2", IND)],
                     lambda c, x, c2: E([("r", "Route")], lambda r: z3.And(self.LPM(c, x, r), z3.Not(self.Discard(r)), self.NHDev(r, c2))),
                     "Chassis c forwards destination x to chassis c2.", split=(0, "PhysicalChassis"))
        self.Egress = D("Egress", [("r", IND), ("c", IND), ("i", IND)],
                        lambda r, c, i: z3.Or(S("routeExitInterface")(r, i), z3.And(
                            z3.Not(some("routeExitInterface", (r, None))),
                            some("routeNextHop", (r, None), lambda a: some("hasIpValue_ipv4", (a, None), lambda y: some(
                                "ipAttachedTo", (None, i), lambda e: z3.And(self.ConnEntry(c, e, i), self.Covers(e, y))))))),
                        "Egress interface of route r: routeExitInterface, else the connected interface towards its next hop.")

        # -- firewall policies: first match ------------------------------
        self.Applied = D("Applied", [("rs", IND)],
                         lambda rs: some("policyUsesRuleset", (None, rs), lambda p: z3.Or(
                             z3.And(self.member("ZonePairPolicy", p), some("policyFromZone", (p, None)), some("policyToZone", (p, None))),
                             self.member("HookPolicy", p))),
                         "Ruleset rs is applied: by a zone-pair policy, or by a hook.")
        self.Listed = D("Listed", [("r", IND), ("rs", IND)],
                        lambda r, rs: z3.And(self.member("FirewallRule", r), S("ruleInRuleset")(r, rs), self.Applied(rs)),
                        "Rule r belongs to ruleset rs, which a zone-pair policy or a hook applies.")
        self.Ordered = D("Ordered", [("r", IND)], lambda r: some("fw_order", (r, None)), "Rule r has an fw_order.")
        self.Before = D("Before", [("r1", IND), ("r2", IND)],
                        lambda r1, r2: z3.Or(
                            z3.And(self.Ordered(r1), z3.Not(self.Ordered(r2))),
                            some("fw_order", (r1, None), lambda n1: some("fw_order", (r2, None), lambda n2: z3.Or(
                                n1 < n2, z3.And(n1 == n2, rank(r1) < rank(r2))))),
                            z3.And(z3.Not(self.Ordered(r1)), z3.Not(self.Ordered(r2)), rank(r1) < rank(r2))),
                        "r1 comes before r2 in first-match order (fw_order, unordered rules last, then name).")
        self.AddrMatch = D("AddrMatch", [("o", IND), ("x", BV)],
                           lambda o, x: some("addr_prefix_range", (o, None, None, None), lambda lo, hi, l: z3.And(z3.ULE(lo, x), z3.ULE(x, hi))),
                           "x matches one prefix of address object o.")
        self.SrcOK = D("SrcOK", [("r", IND), ("x", BV)], lambda r, x: self._addr_ok("fwSourceAddress", r, x),
                       "The source x satisfies rule r's source objects (none: any).")
        self.DstOK = D("DstOK", [("r", IND), ("x", BV)], lambda r, x: self._addr_ok("fwDestinationAddress", r, x),
                       "The destination x satisfies rule r's destination objects (none: any).")
        self.ProtoOK = D("ProtoOK", [("r", IND), ("p", INT)],
                         lambda r, p: z3.Or(S("fw_flow_any")(r), z3.Not(some("fw_flow", (r, None))), S("fw_flow_proto")(r, p)),
                         "Protocol p satisfies rule r's fw_flow (any, or none stated).")
        self.PortOK = D("PortOK", [("r", IND), ("q", INT)], lambda r, q: self._port_ok("fwDestinationPort", r, q),
                        "Port q satisfies rule r's port objects (none: any).")
        self.Match = D("Match", [("r", IND), ("s", BV), ("d", BV), ("p", INT), ("q", INT)],
                       lambda r, s, d, p, q: z3.And(self.SrcOK(r, s), self.DstOK(r, d), self.ProtoOK(r, p), self.PortOK(r, q)),
                       "Rule r matches the packet (source s, destination d, protocol p, destination port q).")
        self.FirstMatch = D("FirstMatch", [("r", IND), ("rs", IND), ("s", BV), ("d", BV), ("p", INT), ("q", INT)],
                            lambda r, rs, s, d, p, q: z3.And(self.Listed(r, rs), self.Match(r, s, d, p, q), z3.Not(some(
                                "ruleInRuleset", (None, rs), lambda r2: z3.And(self.Listed(r2, rs), self.Before(r2, r), self.Match(r2, s, d, p, q))))),
                            "r is the first rule of ruleset rs that matches the packet.")
        self.Accepting = D("Accepting", [("r", IND)], lambda r: S("fw_action_value")(r, ACCEPT), "Rule r accepts.")
        self.SameAction = D("SameAction", [("r1", IND), ("r2", IND)],
                            lambda r1, r2: some("fw_action_value", (r1, None), lambda act: S("fw_action_value")(r2, act)),
                            "Rules r1 and r2 have the same action.")
        self.Accepts = D("Accepts", [("rs", IND), ("s", BV), ("d", BV), ("p", INT), ("q", INT)],
                         lambda rs, s, d, p, q: z3.Or(
                             some("ruleInRuleset", (None, rs), lambda r: z3.And(self.FirstMatch(r, rs, s, d, p, q), self.Accepting(r))),
                             z3.And(z3.Not(some("ruleInRuleset", (None, rs), lambda r: z3.And(self.Listed(r, rs), self.Match(r, s, d, p, q)))),
                                    S("rulesetDefaultAction_value")(rs, ACCEPT))),
                         "Ruleset rs accepts the packet: its first matching rule accepts, or none matches and its default is accept.")
        self.Refuses = D("Refuses", [("rs", IND), ("s", BV), ("d", BV), ("p", INT), ("q", INT)],
                         lambda rs, s, d, p, q: z3.Or(
                             some("ruleInRuleset", (None, rs), lambda r: z3.And(self.FirstMatch(r, rs, s, d, p, q), S("fw_action_value")(r, REFUSE))),
                             z3.And(z3.Not(some("ruleInRuleset", (None, rs), lambda r: z3.And(self.Listed(r, rs), self.Match(r, s, d, p, q)))),
                                    S("rulesetDefaultAction_value")(rs, REFUSE))),
                         "Ruleset rs refuses the packet: its first matching rule drops it, or none matches and its default is drop.")
        self.Decides = D("Decides", [("rs", IND), ("s", BV), ("d", BV), ("p", INT), ("q", INT)],
                         lambda rs, s, d, p, q: z3.Or(self.Accepts(rs, s, d, p, q), self.Refuses(rs, s, d, p, q)),
                         "Ruleset rs ends the packet's traversal of its chain, accepting or dropping it; any other outcome "
                         "(a 'return' default, none stated) hands it back to the chain.")

        # -- hooks: a ruleset consulted at a traversal point (HookPolicy) ----
        self.HookOrdered = D("HookOrdered", [("k", IND)], lambda k: some("hookOrder", (k, None)), "Hook k has a hookOrder.")
        self.SameChain = D("SameChain", [("k1", IND), ("k2", IND)],
                           lambda k1, k2: z3.And(
                               some("policyAppliesAt", (k1, None), lambda x: S("policyAppliesAt")(k2, x)),
                               some("hookChain", (k1, None), lambda ch: S("hookChain")(k2, ch)),
                               z3.Or(some("hookTable", (k1, None), lambda t: S("hookTable")(k2, t)),
                                     z3.And(z3.Not(some("hookTable", (k1, None))), z3.Not(some("hookTable", (k2, None)))))),
                           "Hooks k1 and k2 sit on the same chain and table at the same point.")
        self.HookBefore = D("HookBefore", [("k1", IND), ("k2", IND)],
                            lambda k1, k2: z3.And(self.SameChain(k1, k2), z3.Or(
                                z3.And(self.HookOrdered(k1), z3.Not(self.HookOrdered(k2))),
                                some("hookOrder", (k1, None), lambda n1: some("hookOrder", (k2, None), lambda n2: z3.Or(
                                    n1 < n2, z3.And(n1 == n2, rank(k1) < rank(k2))))),
                                z3.And(z3.Not(self.HookOrdered(k1)), z3.Not(self.HookOrdered(k2)), rank(k1) < rank(k2)))),
                            "Hook k1 is consulted before k2 on their chain: by hookOrder (the jumps of a VyOS base chain), "
                            "the chain's own ruleset (no order) last, then name.")
        # A VyOS base chain numbers its jumps (ranked hooks) and its own rules (the
        # rules of the ruleset its rankless hook applies) in one sequence: rule 5
        # accept, rule 10 jump, rule 20 drop are consulted in that order.
        self.Decisive = D("Decisive", [("r", IND)],
                          lambda r: z3.Or(S("fw_action_value")(r, ACCEPT), S("fw_action_value")(r, REFUSE)),
                          "Rule r accepts or drops.")
        self.JumpBeforeRule = D("JumpBeforeRule", [("j", IND), ("r", IND)],
                                lambda j, r: z3.And(self.HookOrdered(j), z3.Or(
                                    z3.Not(self.Ordered(r)),
                                    some("hookOrder", (j, None), lambda n: some("fw_order", (r, None), lambda m: n < m)))),
                                "Jump j comes before rule r of its chain's own ruleset (by number; an unnumbered rule last).")
        self.RuleBeforeJump = D("RuleBeforeJump", [("r", IND), ("j", IND)],
                                lambda r, j: some("fw_order", (r, None), lambda m: some("hookOrder", (j, None), lambda n: m < n)),
                                "Rule r of a chain's own ruleset comes before jump j of that chain.")
        self.HookDecidesBefore = D("HookDecidesBefore", [("k", IND), ("s", BV), ("d", BV), ("p", INT), ("q", INT)],
                                   lambda k, s, d, p, q: E([("k2", "HookPolicy")], lambda k2: z3.And(self.HookBefore(k2, k), some(
                                       "policyUsesRuleset", (k2, None), lambda rs2: self.Decides(rs2, s, d, p, q)))),
                                   "A hook before k on its chain accepts or drops the packet.", split=(0, "HookPolicy"))
        self.ChainRuleBefore = D("ChainRuleBefore", [("j", IND), ("s", BV), ("d", BV), ("p", INT), ("q", INT)],
                                 lambda j, s, d, p, q: E([("b", "HookPolicy")], lambda b: z3.And(
                                     z3.Not(self.HookOrdered(b)), self.SameChain(b, j),
                                     some("policyUsesRuleset", (b, None), lambda rs: some("ruleInRuleset", (None, rs), lambda r: z3.And(
                                         self.Listed(r, rs), self.Decisive(r), self.RuleBeforeJump(r, j), self.Match(r, s, d, p, q)))))),
                                 "A rule of the chain's own ruleset numbered before jump j matches the packet, and decides it.",
                                 split=(0, "HookPolicy"))
        self.JumpDecidesBefore = D("JumpDecidesBefore", [("k", IND), ("r", IND), ("s", BV), ("d", BV), ("p", INT), ("q", INT)],
                                   lambda k, r, s, d, p, q: E([("j", "HookPolicy")], lambda j: z3.And(
                                       self.SameChain(j, k), self.JumpBeforeRule(j, r),
                                       some("policyUsesRuleset", (j, None), lambda rs2: self.Decides(rs2, s, d, p, q)))),
                                   "A jump of k's chain numbered before rule r accepts or drops the packet.",
                                   split=(0, "HookPolicy"))
        self.HookRefuses = D("HookRefuses", [("k", IND), ("s", BV), ("d", BV), ("p", INT), ("q", INT)],
                             lambda k, s, d, p, q: some("policyUsesRuleset", (k, None), lambda rs: z3.Or(
                                 # A jump: its ruleset refuses, and neither an earlier jump nor an
                                 # earlier rule of the chain itself decided first.
                                 z3.And(self.HookOrdered(k), self.Refuses(rs, s, d, p, q),
                                        z3.Not(self.HookDecidesBefore(k, s, d, p, q)),
                                        z3.Not(self.ChainRuleBefore(k, s, d, p, q))),
                                 # The chain's own ruleset (or an interface binding): a rule of it
                                 # drops, no jump numbered before that rule decided first ...
                                 z3.And(z3.Not(self.HookOrdered(k)), some("ruleInRuleset", (None, rs), lambda r: z3.And(
                                     self.FirstMatch(r, rs, s, d, p, q), S("fw_action_value")(r, REFUSE),
                                     z3.Not(self.JumpDecidesBefore(k, r, s, d, p, q)),
                                     z3.Not(E([("k2", "HookPolicy")], lambda k2: z3.And(
                                         z3.Not(self.HookOrdered(k2)), self.HookBefore(k2, k), some(
                                             "policyUsesRuleset", (k2, None), lambda rs2: self.Decides(rs2, s, d, p, q)))))))),
                                 # ... or none of its rules matches, its default drops, and no hook
                                 # of the chain decided before the default is reached.
                                 z3.And(z3.Not(self.HookOrdered(k)),
                                        z3.Not(some("ruleInRuleset", (None, rs), lambda r: z3.And(self.Listed(r, rs), self.Match(r, s, d, p, q)))),
                                        S("rulesetDefaultAction_value")(rs, REFUSE),
                                        z3.Not(self.HookDecidesBefore(k, s, d, p, q))))),
                             "Hook k drops the packet: the jumps and the chain's own rules are consulted by number, the chain's "
                             "default last, and the first that accepts or drops is k's and drops.",
                             split=(0, "HookPolicy"))
        self.Ipv4Hook = D("Ipv4Hook", [("k", IND)],
                          lambda k: z3.And(self.member("HookPolicy", k), z3.Not(z3.Or(*[S("hookTable")(k, t) for t in NON_IPV4_TABLES]))),
                          "Hook k filters IPv4 packets: its table is not another family's (SR Linux 'mac', 'ipv6').")
        self.DevHook = D("DevHook", [("k", IND), ("c", IND)],
                         lambda k, c: some("policyAppliesAt", (k, None), lambda x: z3.Or(_same(x, c), S("hostedOn")(x, c))),
                         "Hook k applies device-wide on chassis c, at an OS it hosts (or at c): a VyOS base chain.")
        self.Meets = D("Meets", [("k", IND), ("c", IND), ("hin", BOOL), ("i", IND), ("hout", BOOL), ("o", IND)],
                       lambda k, c, hin, i, hout, o: z3.And(self.Ipv4Hook(k), z3.Or(
                           z3.And(self.DevHook(k, c), z3.Or(
                               z3.And(hin, S("hookChain")(k, "prerouting")),
                               z3.And(hin, hout, S("hookChain")(k, "forward")),
                               z3.And(hin, z3.Not(hout), S("hookChain")(k, "input")),
                               z3.And(z3.Not(hin), S("hookChain")(k, "output")),
                               z3.And(hout, S("hookChain")(k, "postrouting")))),
                           z3.And(hin, S("policyAppliesAt")(k, i), S("hookChain")(k, "input")),
                           z3.And(hout, S("policyAppliesAt")(k, o), S("hookChain")(k, "output")))),
                       "Chassis c consults hook k on a packet that enters by i (hin; else c sends it) and leaves by o "
                       "(hout; else it is for c): device-wide, prerouting and forward or input on the way in, output when c "
                       "sends it, postrouting on the way out; on an interface, the input binding of i and the output binding of o.",
                       split=(0, "HookPolicy"))
        self.HopRefused = D("HopRefused", [("c", IND), ("hin", BOOL), ("i", IND), ("hout", BOOL), ("o", IND),
                                           ("s", BV), ("d", BV), ("p", INT), ("q", INT)],
                            lambda c, hin, i, hout, o, s, d, p, q: E([("k", "HookPolicy")], lambda k: z3.And(
                                self.Meets(k, c, hin, i, hout, o), self.HookRefuses(k, s, d, p, q))),
                            "A hook chassis c consults on the packet drops it.", split=(0, "PhysicalChassis"))
        self.Hooked = D("Hooked", [("c", IND)],
                        lambda c: z3.And(self.member("PhysicalChassis", c), E([("k", "HookPolicy")], lambda k: z3.Or(
                            self.DevHook(k, c), some("policyAppliesAt", (k, None), lambda x: self.DevL3(x, c))))),
                        "Chassis c consults a hook: device-wide, or on one of its L3 interfaces.")
        self.Policy = D("Policy", [("p", IND), ("z1", IND), ("z2", IND)],
                        lambda p, z1, z2: z3.And(self.member("ZonePairPolicy", p), S("policyFromZone")(p, z1), S("policyToZone")(p, z2)),
                        "p is the zone-pair policy from zone z1 to zone z2.")
        self.HasPolicy = D("HasPolicy", [("z1", IND), ("z2", IND)],
                           lambda z1, z2: some("policyFromZone", (None, z1), lambda p: self.Policy(p, z1, z2)),
                           "A zone-pair policy governs traffic from zone z1 to zone z2.")
        self.PairAccepts = D("PairAccepts", [("z1", IND), ("z2", IND), ("s", BV), ("d", BV), ("p", INT), ("q", INT)],
                             lambda z1, z2, s, d, p, q: z3.Or(
                                 some("policyFromZone", (None, z1), lambda pol: z3.And(self.Policy(pol, z1, z2), some(
                                     "policyUsesRuleset", (pol, None), lambda rs: self.Accepts(rs, s, d, p, q)))),
                                 z3.And(z3.Not(self.HasPolicy(z1, z2)), z1 != z2, S("zoneDefaultAction_value")(z2, ACCEPT))),
                             "Traffic from zone z1 to zone z2 is accepted (closed world: only what the KG accepts).")
        self.ZoneIn = D("ZoneIn", [("c", IND), ("hin", BOOL), ("i", IND), ("z", IND)],
                        lambda c, hin, i, z: z3.Or(z3.And(hin, S("interfacePartOfZone")(i, z)), z3.And(z3.Not(hin), self.OwnZone(c, z))),
                        "The zone a packet enters chassis c from: its ingress interface's zone, or c's own zone.")
        self.HopAccepts = D("HopAccepts", [("c", IND), ("hin", BOOL), ("i", IND), ("o", IND), ("s", BV), ("d", BV), ("p", INT), ("q", INT)],
                            lambda c, hin, i, o, s, d, p, q: z3.And(
                                z3.Not(self.HopRefused(c, hin, i, z3.BoolVal(True), o, s, d, p, q)),
                                z3.Or(
                                    z3.Not(self.Firewall(c)),
                                    E([("z1", "SecurityZone")], lambda z1: z3.And(self.ZoneIn(c, hin, i, z1), some(
                                        "interfacePartOfZone", (o, None), lambda z2: self.PairAccepts(z1, z2, s, d, p, q)))),
                                    z3.And(z3.Not(E([("z1", "SecurityZone")], lambda z1: self.ZoneIn(c, hin, i, z1))),
                                           some("interfacePartOfZone", (o, None), lambda z2: S("zoneDefaultAction_value")(z2, ACCEPT))))),
                            "Chassis c lets the packet through from ingress i (or itself) to egress o: no hook it consults "
                            "drops it, and on a firewall its zone policy accepts it.",
                            split=(0, "PhysicalChassis"))

        # -- NAT: source translation by masquerade ------------------------
        self.Masquerade = D("Masquerade", [("n", IND)],
                            lambda n: z3.Or(
                                some("hasNATAction", (n, None), lambda act: z3.Or(
                                    S("natActionLabel")(act, "masquerade"), S("natActionLabel")(act, "interface"))),
                                S("nat_action")(n, "masquerade")),
                            "NAT rule n translates to the address of its outbound interface.")
        self.NatMatch = D("NatMatch", [("n", IND), ("s", BV), ("d", BV), ("p", INT), ("q", INT)],
                          lambda n, s, d, p, q: z3.And(
                              self._addr_ok("natSourceAddress", n, s), self._addr_ok("natDestinationAddress", n, d),
                              z3.Or(S("nat_protocol_any")(n), z3.Not(some("nat_protocol", (n, None))), S("nat_protocol_proto")(n, p)),
                              self._port_ok("natOriginalPort", n, q)),
                          "NAT rule n matches the packet.")
        self.SnatTo = D("SnatTo", [("c", IND), ("o", IND), ("s", BV), ("d", BV), ("p", INT), ("q", INT), ("t", BV)],
                        lambda c, o, s, d, p, q, t: some("natOutboundInterface", (None, o), lambda n: z3.And(
                            S("nat_type")(n, "source"), self.DevL3(o, c), self.Masquerade(n), self.NatMatch(n, s, d, p, q),
                            some("ipAttachedTo", (None, o), lambda a: self.Ip(a, t)))),
                        "A source NAT rule of chassis c on egress o translates the packet's source to t.")
        self.Translated = D("Translated", [("c", IND), ("o", IND), ("s", BV), ("d", BV), ("p", INT), ("q", INT)],
                            lambda c, o, s, d, p, q: some("natOutboundInterface", (None, o), lambda n: z3.And(
                                S("nat_type")(n, "source"), self.DevL3(o, c), self.Masquerade(n), self.NatMatch(n, s, d, p, q),
                                some("ipAttachedTo", (None, o), lambda a: self.HasIp(a)))),
                            "Some source NAT rule of chassis c on egress o translates the packet.")
        self.SnatStep = D("SnatStep", [("c", IND), ("o", IND), ("s", BV), ("d", BV), ("p", INT), ("q", INT), ("s2", BV)],
                          lambda c, o, s, d, p, q, s2: z3.Or(
                              self.SnatTo(c, o, s, d, p, q, s2),
                              z3.And(z3.Not(self.Translated(c, o, s, d, p, q)), s2 == s)),
                          "The source after the NAT of hop (c, egress o): translated, or unchanged when no rule translates it.")

        # -- one forwarding step (bounded model checking) ------------------
        self.Step = D("Step", [("c", IND), ("hin", BOOL), ("i", IND), ("s", BV), ("d", BV), ("p", INT), ("q", INT),
                               ("e", IND), ("out", INT), ("hout", BOOL), ("o", IND), ("c2", IND), ("hin2", BOOL), ("i2", IND), ("s2", BV)],
                      self._step, "One forwarding step at chassis c (outcome 0 forwarded, 1 delivered, 2 exits, 3 dropped).")

        # -- topology --------------------------------------------------------
        self.Wire0 = D("Wire0", [("p", IND), ("q", IND)],
                       lambda p, q: z3.And(S("isWiredTo")(p, q), p != q, some("belongsTo", (p, None)), some("belongsTo", (q, None))),
                       "A cable between two ports of KG devices.")
        self.Wire = D("Wire", [("p", IND), ("q", IND)],
                      lambda p, q: z3.And(self.Wire0(p, q), some("belongsTo", (p, None), lambda c1: some("belongsTo", (q, None), lambda c2: c1 != c2))),
                      "A cable between two different devices.")
        self.Link = D("Link", [("c1", IND), ("c2", IND)],
                      lambda c1, c2: some("isWiredTo", (None, None), lambda p, q: z3.And(self.Wire(p, q), S("belongsTo")(p, c1), S("belongsTo")(q, c2))),
                      "Devices c1 and c2 are cabled.")
        self.LinkMinusWire = D("LinkMinusWire", [("c1", IND), ("c2", IND), ("p0", IND), ("q0", IND)],
                               lambda c1, c2, p0, q0: some("isWiredTo", (None, None), lambda p, q: z3.And(
                                   self.Wire(p, q), S("belongsTo")(p, c1), S("belongsTo")(q, c2),
                                   z3.Not(z3.Or(z3.And(p == p0, q == q0), z3.And(p == q0, q == p0))))),
                               "Devices c1 and c2 are cabled other than by the cable p0-q0.")
        self.L1Vlan = D("L1Vlan", [("p", IND), ("vl", IND)],
                        lambda p, vl: some("logicallyBoundTo", (None, p), lambda l2: S("taggedWith")(vl, l2)),
                        "Port p carries VLAN vl (an L2 interface bound to it is tagged with vl).")
        self.LinkVlan = D("LinkVlan", [("c1", IND), ("c2", IND), ("vl", IND)],
                          lambda c1, c2, vl: some("isWiredTo", (None, None), lambda p, q: z3.And(
                              self.Wire0(p, q), S("belongsTo")(p, c1), S("belongsTo")(q, c2), z3.Or(self.L1Vlan(p, vl), self.L1Vlan(q, vl)))),
                          "A cable between c1 and c2 carries VLAN vl.")
        self.VlanMember = D("VlanMember", [("vl", IND), ("c", IND)],
                            lambda vl, c: z3.Or(
                                E([("c2", "PhysicalChassis")], lambda c2: z3.Or(self.LinkVlan(c, c2, vl), self.LinkVlan(c2, c, vl))),
                                some("onVlan", (None, vl), lambda i: self.DevL3(i, c))),
                            "Chassis c takes part in VLAN vl: a cable carrying it, or an L3 interface on it.")
        self.ActiveL1 = D("ActiveL1", [("p", IND)],
                          lambda p: some("logicallyBoundTo", (None, p), lambda l2: z3.Or(
                              some("taggedWith", (None, l2)), some("boundToL2", (None, l2)))),
                          "Port p is in use: bound to an L2 interface that carries a VLAN or an L3 interface.")

    # ------------------------------------------------------------------ #
    def _define_reachability(self) -> None:
        """Connectivity by iterated squaring (exact with ⌈log₂ n⌉ levels)."""
        E, D = self.exists, self.define
        dev = [("z", "PhysicalChassis")]

        def ladder(name: str, extra: Sequence[tuple[str, str]], base: Callable[..., z3.BoolRef], doc: str):
            level = D(f"{name}0", [("x", IND), ("y", IND), *extra], lambda x, y, *k: z3.Or(x == y, base(x, y, *k)), f"{doc} (paths of length ≤ 1)")
            for n in range(1, self.levels + 1):
                prev = level
                level = D(f"{name}{n}", [("x", IND), ("y", IND), *extra],
                          lambda x, y, *k, prev=prev: E(dev, lambda z: z3.And(prev(x, z, *k), prev(z, y, *k))),
                          f"{doc} (paths of length ≤ {2 ** n})")
            self._links[level.name] = base
            return level

        self._links: dict[str, Callable[..., z3.BoolRef]] = {}

        self.Reach = ladder("Reach", [], lambda x, y: self.Link(x, y), "x and y are connected by cables")
        self.ReachMinusWire = ladder("ReachMinusWire", [("p0", IND), ("q0", IND)],
                                     lambda x, y, p0, q0: self.LinkMinusWire(x, y, p0, q0), "connected without the cable p0-q0")
        self.ReachMinusDev = ladder("ReachMinusDev", [("d", IND)],
                                    lambda x, y, d: z3.And(self.Link(x, y), x != d, y != d), "connected without device d")
        self.ReachVlan = ladder("ReachVlan", [("vl", IND)],
                                lambda x, y, vl: self.LinkVlan(x, y, vl), "connected by cables carrying VLAN vl")

    def disconnected(self, reach, x: z3.ExprRef, y: z3.ExprRef, *k: z3.ExprRef) -> tuple[list[z3.ExprRef], z3.BoolRef]:
        """¬reach(x, y, k̄) where it occurs positively in a query (a ``never``
        clause), as (existential variables, formula).

        Dual of the ladder: x and y are disconnected iff some set of devices
        contains x, not y, and is closed under the links (a cut; take the set
        reachable from x). The set is one fresh Boolean per device, existential
        like the clause's other variables. Exact on the finite device set, and
        Z3 finds a cut far faster than it refutes every path of the negated
        ladder. Printing and the SMT-LIB export keep ¬reach."""
        if self.symbolic or self.mode != "ground":
            return [], z3.Not(reach(x, y, *k))
        base = self._links[reach.name]
        names = self.T.members("PhysicalChassis")
        side = {name: z3.FreshBool("cut") for name in names}

        def inside(t: z3.ExprRef) -> z3.BoolRef:
            name = _concrete(t)
            if name is not _SYMBOLIC:
                return side[name] if name in side else z3.BoolVal(False)
            return mk_or([mk_and([mk_eq(t, self.T.const[n]), side[n]]) for n in names])

        const = self.T.const
        closed = [z3.Implies(mk_and([side[u], base(const[u], const[v], *k)]), side[v]) for u in names for v in names if u != v]
        return list(side.values()), mk_and([inside(x), z3.Not(inside(y)), *closed])

    # ------------------------------------------------------------------ #
    def entries_of(self, device: str) -> list[str]:
        """The FIB entries of a device, decided by Z3 once: the individuals e
        with Δ ⊨ Entry(device, e). Used to unfold ∃e. Entry(device, e) ∧ … over
        exactly those entries."""
        found = self._entries.get(device)
        if found is None:
            solver = self.T.solver()
            e = z3.FreshConst(self.T.Ind, "e")
            solver.add(self.Entry(self.T.const[device], e))
            found = []
            while solver.check() == z3.sat:
                value = solver.model().eval(e, model_completion=True)
                found.append(str(value))
                solver.add(e != value)
            self._entries[device] = found = sorted(found, key=self.T.rank_of.__getitem__)
        return found

    def _lpm(self, c: z3.ExprRef, x: z3.ExprRef, e: z3.ExprRef) -> z3.BoolRef:
        if self.mode == "ground" and not self.symbolic and _concrete(c) is not _SYMBOLIC and _concrete(e) is _SYMBOLIC:
            return mk_or([mk_and([mk_eq(e, self.T.const[name]), self.LPM(c, x, self.T.const[name])])
                          for name in self.entries_of(_concrete(c))])
        return z3.And(self.Entry(c, e), self.Covers(e, x), z3.Not(self._candidates(
            c, lambda e2: z3.And(self.Covers(e2, x), self.Better(e2, e)))))

    def _candidates(self, c: z3.ExprRef, fn: Callable[[z3.ExprRef], z3.BoolRef]) -> z3.BoolRef:
        """∃e. Entry(c, e) ∧ fn(e): over the static routes and the attached
        addresses (the FIB entries)."""
        if self.mode == "ground" and not self.symbolic and _concrete(c) is not _SYMBOLIC:
            return mk_or([mk_and([self.Entry(c, self.T.const[name]), fn(self.T.const[name])])
                          for name in self.entries_of(_concrete(c))])
        return z3.Or(
            self.some("routePartOfTable", (None, None), lambda e, t: z3.And(self.StaticEntry(c, e), fn(e))),
            self.some("ipAttachedTo", (None, None), lambda e, i: z3.And(self.ConnEntry(c, e, i), fn(e))))

    def _better(self, e1: z3.ExprRef, e2: z3.ExprRef) -> z3.BoolRef:
        rank = self.T.rank
        conn1, conn2 = self.member("L3Address", e1), self.member("L3Address", e2)
        tie = z3.Or(z3.And(conn1, z3.Not(conn2)), z3.And(conn1 == conn2, rank(e1) < rank(e2)))
        return self.exists([("n1", INT), ("n2", INT)], lambda n1, n2: z3.And(
            self.EntryLen(e1, n1), self.EntryLen(e2, n2), z3.Or(n1 > n2, z3.And(n1 == n2, tie))))

    def _addr_ok(self, prop: str, rule: z3.ExprRef, x: z3.ExprRef) -> z3.BoolRef:
        return z3.Or(z3.Not(self.some(prop, (rule, None))), self.some(prop, (rule, None), lambda o: self.AddrMatch(o, x)))

    def _port_ok(self, prop: str, rule: z3.ExprRef, q: z3.ExprRef) -> z3.BoolRef:
        return z3.Or(z3.Not(self.some(prop, (rule, None))), self.some(prop, (rule, None), lambda o: self.some(
            "port_spec_range", (o, None, None), lambda lo, hi: z3.And(lo <= q, q <= hi))))

    def _step(self, c, hin, i, s, d, p, q, e, out, hout, o, c2, hin2, i2, s2) -> z3.BoolRef:
        if self.mode == "ground" and not self.symbolic and _concrete(c) is _SYMBOLIC:
            # Case split on the device: each case only unfolds that device's FIB.
            return mk_or([mk_and([mk_eq(c, self.T.const[dev]), self._step(self.T.const[dev], hin, i, s, d, p, q, e, out, hout, o, c2, hin2, i2, s2)])
                          for dev in self.T.members("PhysicalChassis")])
        if self.mode == "ground" and not self.symbolic and _concrete(e) is _SYMBOLIC:
            # Case split on the FIB entry the device uses (or none).
            cases = [mk_and([mk_eq(out, z3.IntVal(DROP)), z3.Not(self.Routed(c, d))])]
            for name in self.entries_of(_concrete(c)):
                entry = self.T.const[name]
                cases.append(mk_and([mk_eq(e, entry), self._step(c, hin, i, s, d, p, q, entry, out, hout, o, c2, hin2, i2, s2)]))
            return mk_or(cases)
        E = self.exists
        routed = z3.And(self.LPM(c, d, e), self.member("Route", e), z3.Not(self.Discard(e)))
        egress = z3.Or(z3.And(hout, self.Egress(e, c, o)),
                       z3.And(z3.Not(hout), z3.Not(E([("j", "L3Interface")], lambda j: self.Egress(e, c, j)))))
        snat = z3.Or(z3.And(hout, self.SnatStep(c, o, s, d, p, q, s2)), z3.And(z3.Not(hout), s2 == s))
        return z3.Or(
            z3.And(out == DROP, z3.Or(z3.Not(self.Routed(c, d)), z3.And(self.LPM(c, d, e), self.member("Route", e), self.Discard(e)))),
            z3.And(out == DELIVER, self.LPM(c, d, e), hout, self.ConnEntry(c, e, o), self.SnatStep(c, o, s, d, p, q, s2)),
            z3.And(out == FWD, routed, self.NHDev(e, c2), egress, hin2, self.NHIngress(e, i2), snat),
            z3.And(out == EXITS, routed, z3.Not(E([("c3", "PhysicalChassis")], lambda c3: self.NHDev(e, c3))), egress, snat),
        )

    # ------------------------------------------------------------------ #
    # Packets, paths and roles, used by the rules
    # ------------------------------------------------------------------ #
    def match(self, r: z3.ExprRef, h: Packet) -> z3.BoolRef:
        return self.Match(r, h.src, h.dst, h.proto, h.port)

    def pair_accepts(self, z1: z3.ExprRef, z2: z3.ExprRef, h: Packet) -> z3.BoolRef:
        return self.PairAccepts(z1, z2, h.src, h.dst, h.proto, h.port)

    def forall_packet(self, fn: Callable[[Packet], z3.BoolRef], name: str = "h") -> z3.BoolRef:
        h = self.packet(name)
        return z3.ForAll(list(h), z3.Implies(self.dom(h), fn(h)))

    def matches_all(self, r: z3.ExprRef) -> z3.BoolRef:
        """No packet escapes rule r."""
        return self.forall_packet(lambda h: self.match(r, h))

    def covers(self, a: z3.ExprRef, b: z3.ExprRef) -> z3.BoolRef:
        """Every packet rule b matches is matched by rule a."""
        return self.forall_packet(lambda h: z3.Implies(self.match(b, h), self.match(a, h)))

    def path(self, start: z3.ExprRef, ingress: z3.ExprRef | None, h: Packet, steps: int, name: str = "π") -> Path:
        """The forwarding path of packet h entering ``start`` on ``ingress``
        (None: sent by the device itself), unrolled ``steps`` times."""
        Ind = self.T.Ind

        def mk(sort: z3.SortRef, tag: str) -> z3.ExprRef:
            return z3.FreshConst(sort, f"{name}{tag}")

        dev = [start] + [mk(Ind, f"_dev{k}") for k in range(1, steps + 1)]
        has_in = [z3.BoolVal(ingress is not None)] + [mk(z3.BoolSort(), f"_hasin{k}") for k in range(1, steps + 1)]
        ing = [ingress if ingress is not None else mk(Ind, "_in0")] + [mk(Ind, f"_in{k}") for k in range(1, steps + 1)]
        src = [h.src] + [mk(BV32, f"_src{k}") for k in range(1, steps + 1)]
        entry = [mk(Ind, f"_e{k}") for k in range(steps)]
        out = [mk(z3.IntSort(), f"_out{k}") for k in range(steps)]
        has_out = [mk(z3.BoolSort(), f"_hasout{k}") for k in range(steps)]
        egress = [mk(Ind, f"_o{k}") for k in range(steps)]
        active = [z3.BoolVal(True)] + [mk(z3.BoolSort(), f"_act{k}") for k in range(1, steps + 1)]
        parts = []
        for k in range(steps):
            parts.append(active[k + 1] == z3.And(active[k], out[k] == FWD))
            parts.append(z3.Implies(active[k], self.Step(
                dev[k], has_in[k], ing[k], src[k], h.dst, h.proto, h.port,
                entry[k], out[k], has_out[k], egress[k], dev[k + 1], has_in[k + 1], ing[k + 1], src[k + 1])))
        return Path(dev, has_in, ing, src, entry, out, has_out, egress, active, z3.And(*parts), h.dst, h.proto, h.port)

    def shared_path(self, key: str, start: z3.ExprRef | None = None) -> tuple[z3.ExprRef, z3.ExprRef, Packet, Path]:
        """(start, ingress, h, path): the path of a fresh packet h entering
        ``start`` (a fresh chassis when None) on a fresh interface, unrolled
        ``path_steps`` times. It does not depend on a clause's tuple, only the
        constraints put on it do, so a rule deciding one query per tuple builds
        it once (per view) under ``key``; each query is decided on its own."""
        cache_key = (key, self.symbolic, self.tracking)
        hit = self._paths.get(cache_key)
        if hit is None:
            c = start if start is not None else z3.FreshConst(self.T.Ind, "start")
            i = z3.FreshConst(self.T.Ind, "i")
            h = self.packet("h")
            hit = (c, i, h, self.path(c, i, h, self.path_steps))
            self._paths[cache_key] = hit
        return hit

    def delivered(self, path: Path, subnet: z3.ExprRef | None = None) -> z3.BoolRef:
        """The packet is delivered (to a host of ``subnet``)."""
        hit = z3.Or(*[z3.And(path.active[k], path.outcome[k] == DELIVER) for k in path.steps()])
        return z3.And(hit, self.HostIn(path.dst, subnet)) if subnet is not None else hit

    def exits(self, path: Path, external_only: bool = False) -> z3.BoolRef:
        parts = []
        for k in path.steps():
            step = z3.And(path.active[k], path.outcome[k] == EXITS)
            if external_only:
                step = z3.And(step, self.some("routeNextHop", (path.entry[k], None), lambda a: self.ExtNH(a)))
            parts.append(step)
        return z3.Or(*parts)

    def hops(self, path: Path, k: int, devices: Sequence[str] | None = None) -> list[tuple[str, str, z3.BoolRef]]:
        """The ways step k of a path can pass a packet on: (device, egress,
        condition). ``Step`` makes the egress one of the device's egress
        interfaces, so these cases are exhaustive."""
        out = []
        for dev in devices if devices is not None else self.T.members("PhysicalChassis"):
            for egress in self.egresses_of(dev):
                cond = mk_and([path.active[k], z3.Not(path.outcome[k] == DROP), path.has_out[k],
                               mk_eq(path.device[k], self.T.const[dev]), mk_eq(path.egress[k], self.T.const[egress])])
                out.append((dev, egress, cond))
        return out

    def accepted_all(self, path: Path) -> z3.BoolRef:
        """Every filtering hop of the path accepts the header it sees (after the
        previous hops' NAT, before its own)."""
        if self.mode != "ground" or self.symbolic:
            return z3.And(*[z3.Implies(z3.And(path.active[k], path.outcome[k] != DROP, path.has_out[k]),
                                       self.HopAccepts(path.device[k], path.has_in[k], path.ingress[k], path.egress[k],
                                                       path.src[k], path.dst, path.proto, path.port))
                            for k in path.steps()])
        parts = []
        for k in path.steps():
            for dev, egress, cond in self.hops(path, k, self.filtering_devices()):
                parts.append(z3.Implies(cond, self.HopAccepts(self.T.const[dev], path.has_in[k], path.ingress[k], self.T.const[egress],
                                                              path.src[k], path.dst, path.proto, path.port)))
        return mk_and(parts)

    def firewalls(self) -> list[str]:
        """The chassis Z3 shows to be firewalls (cached): other devices let every packet through."""
        if self._firewalls is None:
            self._firewalls = self._enumerate(lambda c: self.Firewall(c), "c")
        return self._firewalls

    def filtering_devices(self) -> list[str]:
        """The chassis a packet can be refused at (cached, decided by Z3): the
        firewalls, and the devices that consult a hook. Others let every packet through."""
        if self._filtering is None:
            self._filtering = self._enumerate(lambda c: z3.Or(self.Firewall(c), self.Hooked(c)), "c")
        return self._filtering

    def egresses_of(self, device: str) -> list[str]:
        """The interfaces a packet can leave a device by (cached, decided by Z3):
        the egress of a static entry or the interface of a connected one."""
        found = self._egresses.get(device)
        if found is None:
            c = self.T.const[device]
            entries = [self.T.const[e] for e in self.entries_of(device)]
            found = self._enumerate(lambda o: mk_or([z3.Or(self.Egress(e, c, o), self.ConnEntry(c, e, o)) for e in entries]), "o")
            self._egresses[device] = found
        return found

    def _enumerate(self, predicate: Callable[[z3.ExprRef], z3.BoolRef], name: str) -> list[str]:
        solver = self.T.solver()
        x = z3.FreshConst(self.T.Ind, name)
        solver.add(predicate(x))
        found = []
        while solver.check() == z3.sat:
            value = solver.model().eval(x, model_completion=True)
            found.append(str(value))
            solver.add(x != value)
        return sorted(found, key=self.T.rank_of.__getitem__)

    def traverses(self, path: Path, device: z3.ExprRef) -> z3.BoolRef:
        return z3.Or(*[z3.And(path.active[k], path.device[k] == device) for k in path.steps()])

    def internet_space(self, x: z3.ExprRef) -> z3.BoolRef:
        """x is outside every specific prefix the KG names: the internet."""
        return z3.Not(self.some("subnetPrefix", (None, None, None, None), lambda s, lo, hi, l: z3.And(l > 0, z3.ULE(lo, x), z3.ULE(x, hi))))

    # ------------------------------------------------------------------ #
    @property
    def usf(self) -> z3.ExprRef:
        return self.role("usf")

    @property
    def dzf(self) -> z3.ExprRef:
        return self.role("dzf")

    def role(self, name: str) -> z3.ExprRef:
        """The constant naming a role (ιx. candidate(x)). Once Z3 has shown that
        exactly one individual is a candidate, the formulas being solved use
        that individual (equals for equals); printed formulas keep the symbol."""
        if self.symbolic or name not in self.bound_roles:
            return self.role_symbols[name]
        return self.T.const[self.bound_roles[name]]

    def bind_role(self, name: str, value: str) -> z3.BoolRef:
        self.bound_roles[name] = value
        self._memo.clear()
        return self.role_symbols[name] == self.T.const[value]
