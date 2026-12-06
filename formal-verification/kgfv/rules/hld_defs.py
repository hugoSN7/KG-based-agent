"""Definitions shared by the HLD rules, over the network definitions.

The four domains of the HLD's separation of functions are the population, DMZ,
management and internet subnets (``network.py`` derives them from structure:
no device name, VLAN number or zone label is assumed).
"""

from __future__ import annotations

from types import SimpleNamespace

import z3

from ..logic.datatypes import FULL_SPACE
from ..logic.network import Network

DOMAINS = ("population", "dmz", "management", "internet")


def two_firewalls(N: Network) -> bool:
    """Both roles are bound, to different chassis: the DMZ/Internet firewall is
    the exit of what the User Services firewall passes on."""
    roles = N.bound_roles
    return "usf" in roles and "dzf" in roles and roles["usf"] != roles["dzf"]


def hld(N: Network) -> SimpleNamespace:
    """The HLD definitions of N (registered once)."""
    cached = getattr(N, "_hld", None)
    if cached is not None:
        return cached
    D, some, S, E = N.define, N.some, N.sym, N.exists
    H = SimpleNamespace()
    domain = {"population": N.Pop, "dmz": N.Dmz, "management": N.Mgmt, "internet": N.InternetSubnet}
    H.domain = domain
    H.InDomain = {
        name: D(f"In{name.capitalize()}Domain", [("c", ":ind")],
                lambda c, f=f: some("ipAttachedTo", (None, None), lambda a, i: z3.And(
                    N.HasIp(a), N.DevL3(i, c), some("ipBelongsToSubnet", (a, None), lambda s: z3.And(N.HasPrefix(s), f(s))))),
                f"Chassis c has an address in a {name} subnet.")
        for name, f in domain.items()
    }
    H.ZoneInDomain = {
        name: D(f"ZoneIn{name.capitalize()}Domain", [("c", ":ind"), ("z", ":ind")],
                lambda c, z, f=f: some("ipAttachedTo", (None, None), lambda a, i: z3.And(
                    N.HasIp(a), N.DevL3(i, c), S("interfacePartOfZone")(i, z),
                    some("ipBelongsToSubnet", (a, None), lambda s: z3.And(N.HasPrefix(s), f(s))))),
                f"Zone z of chassis c holds an interface in a {name} subnet.")
        for name, f in domain.items()
    }
    pairs = [(a, b) for i, a in enumerate(DOMAINS) for b in DOMAINS[i + 1:]]
    H.pairs = pairs
    H.SeveralDomains = D("SeveralDomains", [("c", ":ind")],
                         lambda c: z3.Or(*[z3.And(H.InDomain[a](c), H.InDomain[b](c)) for a, b in pairs]),
                         "Chassis c has addresses in two different domains.")
    H.MgmtIface = D("MgmtIface", [("f", ":ind"), ("i", ":ind")],
                    lambda f, i: E([("s", "Subnet")], lambda s: z3.And(N.Mgmt(s), N.IfaceIn(i, f, s))),
                    "Interface i of chassis f is on the management network.")
    H.MgmtZone = D("MgmtZone", [("f", ":ind"), ("z", ":ind")],
                   lambda f, z: some("interfacePartOfZone", (None, z), lambda i: H.MgmtIface(f, i)),
                   "Zone z of chassis f holds a management interface.", split=(0, "PhysicalChassis"))
    H.LocalOf = D("LocalOf", [("f", ":ind"), ("z", ":ind")], lambda f, z: z3.And(N.LocalZone(z), N.ZoneDev(z, f)),
                  "z is a local zone (the device itself) of chassis f.", split=(0, "PhysicalChassis"))
    H.Production = D("Production", [("f", ":ind"), ("z", ":ind")],
                     lambda f, z: z3.And(N.ZoneDev(z, f), z3.Not(H.MgmtZone(f, z)), z3.Not(H.LocalOf(f, z))),
                     "z is a production zone of chassis f (neither management nor local).", split=(0, "PhysicalChassis"))
    H.InRuleset = D("InPolicy", [("r", ":ind"), ("p", ":ind")],
                    lambda r, p: some("policyUsesRuleset", (p, None), lambda rs: N.Listed(r, rs)),
                    "Rule r is in the ruleset that policy p applies.")
    H.SrcAny = D("SrcAny", [("r", ":ind")],
                 lambda r: z3.Or(z3.Not(some("fwSourceAddress", (r, None))),
                                 some("fwSourceAddress", (r, None), lambda o: some("addr_prefix_range", (o, FULL_SPACE[0], FULL_SPACE[1], None)))),
                 "Rule r accepts any source (no source object, or 0.0.0.0/0).")
    H.DstAny = D("DstAny", [("r", ":ind")],
                 lambda r: z3.Or(z3.Not(some("fwDestinationAddress", (r, None))),
                                 some("fwDestinationAddress", (r, None), lambda o: some("addr_prefix_range", (o, FULL_SPACE[0], FULL_SPACE[1], None)))),
                 "Rule r accepts any destination.")
    H.ProtoAny = D("ProtoAny", [("r", ":ind")], lambda r: z3.Or(S("fw_flow_any")(r), z3.Not(some("fw_flow", (r, None)))),
                   "Rule r matches any protocol.")
    H.InterPop = D("InterPopPolicy", [("p", ":ind")],
                   lambda p: E([("a", "Subnet"), ("b", "Subnet")], lambda a, b: z3.And(
                       N.Pop(a), N.Pop(b), a != b,
                       E([("za", "SecurityZone"), ("zb", "SecurityZone")], lambda za, zb: z3.And(N.PopZone(a, za), N.PopZone(b, zb), N.Policy(p, za, zb))))),
                   "Policy p governs traffic between two population subnets.")
    H.PopZonesHavePolicy = D("PopPolicy", [("a", ":ind"), ("b", ":ind")],
                             lambda a, b: E([("za", "SecurityZone"), ("zb", "SecurityZone")], lambda za, zb: z3.And(
                                 N.PopZone(a, za), N.PopZone(b, zb), N.HasPolicy(za, zb))),
                             "A policy governs the zones of population subnets a and b on the User Services firewall.")
    H.InPop = D("InPopulation", [("x", ":bv")], lambda x: E([("s", "Subnet")], lambda s: z3.And(N.Pop(s), N.InSubnet(x, s))),
                "x lies in a population subnet.")
    H.Present = D("Present", [("x", ":bv")],
                  lambda x: z3.Or(
                      some("hasIpValue_ipv4", (None, x), lambda a: some("ipAttachedTo", (a, None))),
                      some("ip_address_ipv4", (None, x), lambda e: some("hasARPEntry", (None, e), lambda t: some("hasARPTable", (None, t))))),
                  "Address x is shown present: attached to an interface, or in an ARP table of a device.")
    H.ServerSubnet = D("ServerSubnet", [("s", ":ind")],
                       lambda s: z3.And(
                           z3.Not(some("managesSubnet", (None, s))),
                           some("ipAttachedTo", (None, None), lambda a, i: z3.And(
                               N.HasIp(a), N.SubnetOf(a, s), N.exists([("c", "PhysicalChassis")], lambda c: z3.And(
                                   N.DevL3(i, c), z3.Not(N.Firewall(c))))))),
                       "Subnet s has no DHCP pool and a device that is no firewall has an address in it: a server subnet.")
    H.RangeCovers = D("RangeCovers", [("o", ":ind"), ("s", ":ind")],
                      lambda o, s: some("addr_prefix_range", (o, None, None, None), lambda lo, hi, l: some(
                          "subnetPrefix", (s, None, None, None), lambda slo, shi, sl: z3.And(z3.ULE(lo, slo), z3.ULE(shi, hi)))),
                      "A prefix of address object o includes subnet s.")
    H.SnatCovers = D("SnatCovers", [("n", ":ind"), ("s", ":ind")],
                     lambda n, s: z3.And(S("nat_type")(n, "source"), some("natSourceAddress", (n, None), lambda o: H.RangeCovers(o, s))),
                     "Source NAT rule n translates the whole of subnet s.")
    H.DmzZoneOf = D("DmzZoneOfFirewall", [("z", ":ind")],
                    lambda z: E([("d", "Subnet")], lambda d: z3.And(N.Dmz(d), some("interfacePartOfZone", (None, z), lambda i: N.IfaceIn(i, N.dzf, d)))),
                    "z is the zone of an interface of the DMZ/Internet firewall in a DMZ subnet.")
    N._hld = H
    return H
