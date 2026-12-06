"""HLD rules: Separation of Functions and its Function Separation Rationale.

Rules: HLD_SEPARATION_OF_FUNCTIONS, HLD_RAT_SECURITY_ISOLATION.

Each defect has one owner: the user firewall inside a DMZ is
HLD_RAT_SECURITY_ISOLATION, another L3 device in a DMZ and an interface without
zone belong to the interface rules (HLD_DZF_DMZ_TERMINATION,
HLD_DZF_MGMT_INTERFACE); separation of functions keeps what only it checks --
disjoint domains, and zones that do not mix them. Both functions on one chassis
is no defect any rule reports: the rules relating two firewalls then do not
apply.
"""

from __future__ import annotations

import z3

from ..logic.dsl import Clause, Witness, rule
from .hld_defs import hld


@rule("HLD_SEPARATION_OF_FUNCTIONS", requires=("usf", "dzf"))
def separation_of_functions(N) -> list[Clause]:
    """User traffic, application services (DMZ), management and internet access
    use distinct subnets, and a device in several of them is a firewall whose
    zones keep them apart."""
    H = hld(N)

    def domains_of(w: Witness, name: str) -> list[str]:
        return [d for d, f in H.domain.items() if w.holds(f(w.term(name)))]

    return [
        Clause(
            "disjoint-domains", "fail",
            over=[("s1", "Subnet"), ("s2", "Subnet")],
            never=lambda s1, s2: z3.And(
                z3.Or(*[z3.And(H.domain[a](s1), H.domain[b](s2)) for a, b in H.pairs]), N.Overlap(s1, s2)),
            message=lambda w: f"The {'/'.join(domains_of(w, 's1'))} subnet {w.net('s1')} overlaps the {'/'.join(domains_of(w, 's2'))} subnet {w.net('s2')}.",
        ),
        Clause(
            "dmz-firewall-outside-populations", "fail",
            over=[("a", "L3Address")],
            guard=lambda a: N.usf != N.dzf,
            never=lambda a: z3.And(N.HasIp(a), N.some("ipAttachedTo", (a, None), lambda i: N.DevL3(i, N.dzf)),
                                   N.some("ipBelongsToSubnet", (a, None), lambda s: N.Pop(s))),
            message=lambda w: f"The DMZ/Internet firewall has address {w.ip('a')} in a population subnet.",
        ),
        Clause(
            "router-is-firewall", "fail",
            over=[("c", "PhysicalChassis")],
            never=lambda c: z3.And(H.SeveralDomains(c), N.L3Device(c), z3.Not(N.Firewall(c))),
            message=lambda w: f"{w['c']} forwards at L3 without traffic filtering between several domains.",
        ),
        Clause(
            "zones-separate-domains", "fail",
            over=[("c", "PhysicalChassis"), ("z", "SecurityZone")],
            never=lambda c, z: z3.And(H.SeveralDomains(c), N.L3Device(c), N.Firewall(c), z3.Or(*[
                z3.And(H.ZoneInDomain[a](c, z), H.ZoneInDomain[b](c, z)) for a, b in H.pairs])),
            message=lambda w: (
                f"On {w['c']} zone {w.label('z')} holds interfaces of the "
                f"{' and '.join(d for d in H.domain if w.holds(H.ZoneInDomain[d](w.term('c'), w.term('z'))))} domains, "
                "so no policy separates them."
            ),
        ),
    ]


@rule("HLD_RAT_SECURITY_ISOLATION", requires=("usf", "dzf", "distinct"))
def security_isolation(N) -> list[Clause]:
    """The User Services firewall has no interface in a DMZ. With one chassis
    for both functions there is nothing to isolate: the rule does not apply."""
    return [
        Clause(
            "user-firewall-outside-dmz", "fail",
            over=[("d", "Subnet")],
            never=lambda d: z3.And(N.Dmz(d), N.DevIn(N.usf, d)),
            message=lambda w: f"The User Services firewall has an interface in DMZ subnet {w.net('d')}.",
        ),
    ]
