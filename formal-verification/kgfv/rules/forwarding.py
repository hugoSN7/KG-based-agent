"""Generic forwarding rules: no forwarding loop, and the DNS server a DHCP pool
hands out is reachable on udp/53 from the pool's subnet.

Rules: DP_FORWARDING_LOOP, DHCP_DNS_UNREACHABLE.
"""

from __future__ import annotations

import z3

from ..logic.datatypes import ip_text
from ..logic.dsl import Clause, Witness, rule


def _cycle(w: Witness, steps: int) -> tuple[list[str], list[str]]:
    devices = [w[f"c{i}"] for i in range(steps + 1)]
    routes = [w[f"r{i}"] for i in range(steps)]
    for j in range(1, len(devices)):
        if devices[j] in devices[:j]:
            i = devices.index(devices[j])
            return devices[i:j + 1], routes[i:j]
    return devices, routes


@rule("DP_FORWARDING_LOOP")
def forwarding_loop(N) -> list[Clause]:
    """No destination is forwarded in a cycle:
    ¬∃x, c₀…c_K, r₀…r_{K-1}. ⋀ᵢ LPM(cᵢ, x, rᵢ) ∧ ¬Discard(rᵢ) ∧ NHDev(rᵢ, cᵢ₊₁),
    with K one more than the number of devices that forward to another device,
    so that a chain of K forwarding steps repeats a device (pigeonhole)."""
    steps = N.forwarders + 1

    def chain(x, *rest):
        cs, rs = rest[: steps + 1], rest[steps + 1:]
        return z3.And(*[z3.And(N.LPM(cs[i], x, rs[i]), z3.Not(N.Discard(rs[i])), N.NHDev(rs[i], cs[i + 1])) for i in range(steps)])

    def block(w: Witness, variables: dict) -> z3.BoolRef:
        _, routes = _cycle(w, steps)
        used = [z3.Or(*[variables[f"r{i}"] == N.T.const[r] for i in range(steps)]) for r in sorted(set(routes))]
        return z3.Not(z3.And(*used))

    def message(w: Witness) -> str:
        cycle, routes = _cycle(w, steps)
        return (
            f"Packets to {ip_text(w['x'])} loop between {' -> '.join(cycle)} without ever being delivered. "
            f"Caused by KG routes: {', '.join(routes)}."
        )

    return [
        Clause(
            "no-cycle",
            "fail",
            some=[("x", ":bv")] + [(f"c{i}", "PhysicalChassis") for i in range(steps + 1)] + [(f"r{i}", "Route") for i in range(steps)],
            never=chain,
            block=block,
            message=message,
        )
    ]


@rule("DHCP_DNS_UNREACHABLE")
def dhcp_dns(N) -> list[Clause]:
    """A DNS server handed out by a DHCP pool to a subnet it does not belong to
    is reached on udp/53 from that subnet: some packet from a host of the
    subnet, sent through the pool's gateway, is delivered (or leaves the
    network) with every firewall on its path accepting it."""

    def reaches(pool, s, x):
        g = z3.FreshConst(N.T.Ind, "gw")
        y = z3.FreshConst(z3.BitVecSort(32), "gwip")
        c, i, h, path = N.shared_path("dhcp-dns")
        body = z3.And(
            N.sym("assignsDefaultGateway")(pool, g), N.Ip(g, y), N.InSubnet(y, s), N.Owner(g, i), N.DevL3(i, c),
            N.dom(h), N.HostIn(h.src, s), h.dst == x, h.proto == 17, h.port == 53,
            path.constraints, z3.Or(N.delivered(path), N.exits(path)), N.accepted_all(path),
        )
        # Every header field is bound, h.dst too: left free it would be one
        # destination for all the (pool, s, x) of the exported ∀∃ formula.
        return [g, i, c, y, *h] + path.free(), body

    return [
        Clause(
            "dns-reached",
            "fail",
            over=[("pool", "DHCPPool"), ("s", "Subnet"), ("x", ":bv")],
            guard=lambda pool, s, x: z3.And(
                N.sym("managesSubnet")(pool, s), N.sym("dhcp_dns_server_ipv4")(pool, x), N.HasPrefix(s), z3.Not(N.InSubnet(x, s))),
            exists=reaches,
            message=lambda w: (
                f"DNS {ip_text(w['x'])}, handed out by DHCP pool {w['pool']} to {w.net('s')}, is not reached on udp/53: "
                "no packet from that subnet, sent through the pool's gateway, is delivered with every firewall on its path accepting it."
            ),
        )
    ]

