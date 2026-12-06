"""HLD rules: Principle 1, Least Privilege Access.

Rules: HLD_P1_DEFAULT_DENY, HLD_P1_POPULATIONS_EXPLICIT,
HLD_P1_LEAST_PRIVILEGE_BROAD, HLD_P1_PERMITS_ENFORCED,
HLD_P1_DMZ_ISOLATED_FROM_USERS, HLD_P1_MGMT_CONTROLLED.

Policy default actions are judged by HLD_P1_DEFAULT_DENY alone, so a
default-accept policy yields one finding there and is not reported again by the
rules that check whether a policy exists or what its explicit rules allow.
"""

from __future__ import annotations

import z3

from ..logic.dsl import Clause, Witness, mk_and, rule
from ..logic.network import _same
from ..logic.theory import DROP
from .hld_defs import hld, two_firewalls


def _packet(w: Witness) -> str:
    p = w.packet or {}
    return f"{p.get('protocol')} {p.get('source_ip')} -> {p.get('destination_ip')}:{p.get('port')}"


def _default_of(N, ruleset: str) -> str:
    values = [args[1] for args in N.T.lookup("rulesetDefaultAction", {0: ruleset})]
    return ", ".join(values) or "none stated"


@rule("HLD_P1_DEFAULT_DENY")
def default_deny(N) -> list[Clause]:
    """Every zone-pair policy of a firewall (traffic the firewall originates
    excepted) applies a ruleset whose default is drop, and every firewall zone
    that states a default states drop. With two firewalls, a User Services
    firewall policy toward the inter-firewall link is not judged: what it passes
    meets the DMZ/Internet firewall, the exit, whose policies are."""

    def toward_exit(c, z2):
        if not two_firewalls(N):
            return z3.BoolVal(False)
        return z3.And(c == N.usf, N.some("interfacePartOfZone", (None, z2), lambda i: z3.And(N.LinkIface(i), N.DevL3(i, N.usf))))

    def guard(p):
        return N.exists([("z1", "SecurityZone"), ("z2", "SecurityZone"), ("c", "PhysicalChassis")], lambda z1, z2, c: z3.And(
            N.Policy(p, z1, z2), N.ZoneDev(z1, c), N.Firewall(c), z3.Not(N.LocalZone(z1)), z3.Not(toward_exit(c, z2))))

    def message(w: Witness) -> str:
        rulesets = [args[1] for args in N.T.lookup("policyUsesRuleset", {0: w["p"]})]
        if not rulesets:
            return f"Policy {w['p']} applies no ruleset, so no default deny is stated for its zone pair."
        return (
            f"Policy {w['p']} uses ruleset {w.theory.labels.get(rulesets[0], rulesets[0])} whose default action is "
            f"{_default_of(N, rulesets[0])}; least privilege requires default deny."
        )

    return [
        Clause(
            "policy-default-drop", "fail",
            over=[("p", "ZonePairPolicy")],
            guard=guard,
            always=lambda p: N.some("policyUsesRuleset", (p, None), lambda rs: N.sym("rulesetDefaultAction_value")(rs, DROP)),
            message=message,
        ),
        Clause(
            "zone-default-drop", "fail",
            over=[("z", "SecurityZone")],
            guard=lambda z: N.exists([("c", "PhysicalChassis")], lambda c: z3.And(N.ZoneDev(z, c), N.Firewall(c))),
            never=lambda z: N.some("zoneDefaultAction_value", (z, None), lambda a: a != DROP),
            message=lambda w: f"Zone {w.label('z')} ({w['z']}) defaults to accept for traffic no zone pair covers; least privilege requires default deny.",
        ),
    ]


@rule("HLD_P1_POPULATIONS_EXPLICIT", requires=("usf",))
def populations_explicit(N) -> list[Clause]:
    """A firewall policy governs every ordered pair of population subnets."""
    return [
        Clause(
            "policy-per-population-pair", "fail",
            over=[("a", "Subnet"), ("b", "Subnet")],
            guard=lambda a, b: z3.And(N.Pop(a), N.Pop(b), a != b),
            always=lambda a, b: hld(N).PopZonesHavePolicy(a, b),
            message=lambda w: f"No firewall policy governs traffic between population subnets {w.net('a')} -> {w.net('b')}.",
        )
    ]


@rule("HLD_P1_LEAST_PRIVILEGE_BROAD", requires=("usf",))
def least_privilege_broad(N) -> list[Clause]:
    """No accept rule between populations is broad (any protocol, or any source
    to any destination) while matching traffic between two population subnets.
    A rule that matches every packet is FW_ANY_ANY_PERMIT's finding."""
    H = hld(N)

    def bad(r, h, p, s1, s2):
        return z3.And(
            H.InterPop(p), H.InRuleset(r, p), N.Accepting(r), z3.Not(N.matches_all(r)),
            z3.Or(H.ProtoAny(r), z3.And(H.SrcAny(r), H.DstAny(r))),
            N.Pop(s1), N.Pop(s2), s1 != s2, N.HostIn(h.src, s1), N.HostIn(h.dst, s2), N.match(r, h))

    def message(w: Witness) -> str:
        reason = "any protocol" if w.holds(H.ProtoAny(w.term("r"))) else "any source to any destination"
        return (
            f"Rule '{w.label('r')}' permits {reason} between population subnets ({w.net('s1')} -> {w.net('s2')}, "
            f"e.g. {_packet(w)}); this is broader than least privilege."
        )

    return [
        Clause(
            "no-broad-permit", "warn",
            over=[("r", "FirewallRule")],
            some=[("p", "ZonePairPolicy"), ("s1", "Subnet"), ("s2", "Subnet")],
            packet=True,
            never=lambda r, h, p, s1, s2: bad(r, h, p, s1, s2),
            message=message,
        )
    ]


@rule("HLD_P1_PERMITS_ENFORCED")
def permits_enforced(N) -> list[Clause]:
    """What an explicit permit of a firewall's zone policy accepts, the firewall
    lets through: no hook it consults on that traffic -- a base chain, an
    interface ACL -- drops it.

    The other HLD rules judge the policy the zone pairs state. Every chain a
    packet traverses must accept it, so a hook can only take permits away: when
    one refuses part of what a zone pair permits, the firewall enforces another
    policy than the one they judge, and the business flows the permits stand for
    do not pass. Default actions are HLD_P1_DEFAULT_DENY's: only permits by a
    rule are checked here."""
    some = N.some

    def side(c, z, has, i):
        """The traffic comes from (goes to) zone z of c: by an interface of c in
        z, or from (to) c itself for its local zone."""
        return z3.Or(
            z3.And(has, some("interfacePartOfZone", (None, z), lambda iv: z3.And(_same(i, iv), N.DevL3(iv, c)))),
            z3.And(z3.Not(has), N.LocalZone(z), N.ZoneDev(z, c)))

    def bad(c, p, h, r, z1, z2, k, i, o, hin, hout):
        s, d, pr, q = h
        permitted = some("policyFromZone", (None, None), lambda pv, z1v: some("policyToZone", (pv, None), lambda z2v: some(
            "policyUsesRuleset", (pv, None), lambda rs: some("ruleInRuleset", (None, rs), lambda rv: mk_and([
                N.member("ZonePairPolicy", pv), _same(p, pv), _same(z1, z1v), _same(z2, z2v), _same(r, rv),
                N.Accepting(rv), N.FirstMatch(rv, rs, s, d, pr, q), N.ZoneDev(z1v, c), N.ZoneDev(z2v, c),
                side(c, z1v, hin, i), side(c, z2v, hout, o)])))))
        return mk_and([N.Firewall(c), z3.Or(hin, hout), N.HookRefuses(k, s, d, pr, q), N.Meets(k, c, hin, i, hout, o), permitted])

    def message(w: Witness) -> str:
        chain = ", ".join(str(args[1]) for args in N.T.lookup("hookChain", {0: w["k"]})) or "no stated"
        return (
            f"On {w['c']}, hook {w.label('k')} ({chain} chain) drops traffic {w.label('z1')}->{w.label('z2')} that rule "
            f"'{w.label('r')}' of the zone policy permits, e.g. {_packet(w)}: the firewall does not enforce the policy its zones state."
        )

    return [
        Clause(
            "permits-not-overridden", "fail",
            over=[("c", "PhysicalChassis"), ("p", "ZonePairPolicy")],
            some=[("r", "FirewallRule"), ("z1", "SecurityZone"), ("z2", "SecurityZone"), ("k", "HookPolicy"),
                  ("i", "L3Interface"), ("o", "L3Interface"), ("hin", ":bool"), ("hout", ":bool")],
            packet=True,
            never=bad,
            message=message,
        )
    ]


@rule("HLD_P1_DMZ_ISOLATED_FROM_USERS", requires=("usf", "dzf"))
def dmz_isolated_from_users(N) -> list[Clause]:
    """No packet from a DMZ host is delivered to a host of a population subnet
    with every firewall on its path accepting it (closed world: only what the
    KG accepts passes)."""

    def bad(d, u, h, i):
        path = N.path(N.dzf, i, h, N.path_steps)
        return path.free(), z3.And(
            N.Dmz(d), N.Pop(u), N.Svi(i, N.dzf, d), N.HostIn(h.src, d),
            path.constraints, N.delivered(path, u), N.accepted_all(path))

    return [
        Clause(
            "no-accepted-dmz-to-user", "fail",
            over=[("d", "Subnet"), ("u", "Subnet")],
            some=[("i", "L3Interface")],
            packet=True,
            never=bad,
            message=lambda w: f"A new connection {w.net('d')}->{w.net('u')} is accepted end to end, e.g. {_packet(w)}.",
        )
    ]


@rule("HLD_P1_MGMT_CONTROLLED", requires=("mgmt",))
def mgmt_controlled(N) -> list[Clause]:
    """Management access to each firewall comes only from restricted sources and
    no production zone is admitted into the management zone; a device on the
    management network that is not a firewall has no represented control."""
    H = hld(N)
    return [
        Clause(
            "management-default", "fail",
            over=[("f", "PhysicalChassis"), ("mz", "SecurityZone"), ("lz", "SecurityZone")],
            never=lambda f, mz, lz: z3.And(
                N.Firewall(f), H.MgmtZone(f, mz), H.LocalOf(f, lz), z3.Not(N.HasPolicy(mz, lz)), mz != lz,
                N.sym("zoneDefaultAction_value")(lz, N.T.value("action", "accept"))),
            message=lambda w: f"Management access {w.label('mz')}->{w.label('lz')} to {w['f']} has no policy and the zone default accepts it from any source.",
        ),
        Clause(
            "management-restricted-source", "fail",
            over=[("f", "PhysicalChassis"), ("r", "FirewallRule")],
            some=[("mz", "SecurityZone"), ("lz", "SecurityZone"), ("p", "ZonePairPolicy")],
            never=lambda f, r, mz, lz, p: z3.And(
                N.Firewall(f), H.MgmtZone(f, mz), H.LocalOf(f, lz), N.Policy(p, mz, lz), H.InRuleset(r, p), N.Accepting(r), H.SrcAny(r)),
            message=lambda w: f"On {w['f']}, rule '{w.label('r')}' accepts management access from any source (no restricted bastion source).",
        ),
        Clause(
            "production-not-into-management", "fail",
            over=[("f", "PhysicalChassis"), ("r", "FirewallRule")],
            some=[("pz", "SecurityZone"), ("mz", "SecurityZone"), ("p", "ZonePairPolicy")],
            never=lambda f, r, pz, mz, p: z3.And(
                N.Firewall(f), H.Production(f, pz), H.MgmtZone(f, mz), N.Policy(p, pz, mz), H.InRuleset(r, p), N.Accepting(r)),
            message=lambda w: f"On {w['f']}, production zone {w.label('pz')} is permitted into management zone {w.label('mz')} by rule '{w.label('r')}'.",
        ),
        Clause(
            "production-not-into-management-by-default", "fail",
            over=[("f", "PhysicalChassis"), ("pz", "SecurityZone"), ("mz", "SecurityZone")],
            never=lambda f, pz, mz: z3.And(
                N.Firewall(f), H.Production(f, pz), H.MgmtZone(f, mz), z3.Not(N.HasPolicy(pz, mz)), pz != mz,
                N.sym("zoneDefaultAction_value")(mz, N.T.value("action", "accept"))),
            message=lambda w: f"On {w['f']}, production zone {w.label('pz')} reaches management zone {w.label('mz')} through the zone default.",
        ),
        Clause(
            "management-only-on-firewalls", "fail",
            over=[("c", "PhysicalChassis")],
            never=lambda c: z3.And(z3.Not(N.Firewall(c)), N.exists([("s", "Subnet")], lambda s: z3.And(N.Mgmt(s), N.DevIn(c, s)))),
            aggregate=True,
            message=lambda ws: (
                f"No access control is represented for the management interfaces of {len(ws)} non-firewall device(s): "
                + ", ".join(w["c"] for w in ws) + "."
            ),
        ),
    ]
