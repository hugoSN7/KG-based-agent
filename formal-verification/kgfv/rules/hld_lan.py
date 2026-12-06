"""Lab rules on the user network: a DNS server is present, DHCP is active.

Rules: HLD_LAN_DNS_PRESENT, HLD_LAN_DHCP_ENABLED.
"""

from __future__ import annotations

import z3

from ..logic.dsl import Clause, rule
from .hld_defs import hld


@rule("HLD_LAN_DNS_PRESENT")
def dns_present(N) -> list[Clause]:
    """A DNS server handed out to a population subnet lies in a population
    subnet and is shown present (an attached address, or an ARP entry a device
    holds)."""
    H = hld(N)
    return [
        Clause(
            "dns-present", "fail",
            always=lambda: N.some("managesSubnet", (None, None), lambda pool, s: z3.And(
                N.Pop(s), N.some("dhcp_dns_server_ipv4", (pool, None), lambda x: z3.And(H.InPop(x), H.Present(x))))),
            message=lambda w: "No DNS server handed to users by DHCP lies in a population subnet and is shown present in the KG.",
        )
    ]


@rule("HLD_LAN_DHCP_ENABLED")
def dhcp_enabled(N) -> list[Clause]:
    """Every population subnet has a DHCP pool served by a DHCP service an OS
    runs. A server subnet -- no pool at all, and a device that is no firewall
    holding an address in it (a resolver, an application server) -- is a
    warning: it holds servers, not users. A user subnet shows no device of its
    own (the graph holds no desk), so without a pool it still fails."""
    H = hld(N)

    def active(s):
        return N.some("managesSubnet", (None, s), lambda pool: N.some(
            "managesPool", (None, pool), lambda svc: N.some("runsNetworkService", (None, svc))))

    return [
        Clause(
            "dhcp-per-population", "fail",
            over=[("s", "Subnet")],
            guard=lambda s: z3.And(N.Pop(s), z3.Not(H.ServerSubnet(s))),
            always=active,
            message=lambda w: (
                f"DHCP is not active on population subnet {w.net('s')}: no DHCPPool managing it is served by a DHCPService run by an OS."
            ),
        ),
        Clause(
            "dhcp-on-server-subnet", "warn",
            over=[("s", "Subnet")],
            guard=lambda s: z3.And(N.Pop(s), H.ServerSubnet(s)),
            always=active,
            message=lambda w: (
                f"DHCP is not active on population subnet {w.net('s')}, which has no pool and holds a device that is no "
                "firewall: a server subnet rather than a user network."
            ),
        ),
    ]
