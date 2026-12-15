"""The DHCP clients of a topology, and how to make one ask its server again.

Shared by the fault injector, the judge and the ANI: all three move the client's
clock rather than wait for it. A lease here lasts 3600 s and udhcpc renews at T1,
half of that, which is the whole episode budget; a client left alone keeps
whatever the lease under the fault said until the episode is over, so a
server-side change is invisible on the desk until someone renews.
"""
from __future__ import annotations

import re
from typing import Any, Callable, Mapping

#: Where the healthy state's udhcpc keeps its pid; the desk has one DHCP port.
UDHCPC_PIDFILE = "/var/run/udhcpc.eth1.pid"
DHCP_INTERFACE = "eth1"
#: How long a renewal waits for an address before reporting what it saw. Under a
#: fault that removed the pool no address ever comes, and the wait ends by the clock.
RENEWAL_WAIT_SECONDS = 15
#: The address the renewal shell prints once its wait is over (`ip -4 addr show`).
_ADDRESS = re.compile(r"\binet (\d{1,3}(?:\.\d{1,3}){3}/\d{1,2})\b")


def dhcp_client_nodes(topology_document: Mapping[str, Any] | None) -> list[str]:
    """Nodes the descriptor says take their address from DHCP, in name order."""
    nodes = ((topology_document or {}).get("topology") or {}).get("nodes") or {}
    return sorted(
        name for name, node in nodes.items()
        if isinstance(node, Mapping) and node.get("address_assignment") == "dhcp"
    )


def dhcp_renew_shell(*, interface: str = DHCP_INTERFACE,
                     wait_seconds: int = RENEWAL_WAIT_SECONDS,
                     report_address: bool = False) -> str:
    """Release, renew, and wait for an address, as one shell command on the client.

    Releasing flushes the address through the hook's `deconfig` branch; renewing
    restarts the discovery a second later, so the desk is provisioned by the
    configuration as it stands now. /etc/resolv.conf is truncated first because
    the hook only rewrites it when the lease actually carries option 6: without
    this, a lease that stopped advertising a resolver would leave the previous one
    in place and the fault would be invisible on the desk. The wait that follows
    is what turns "the client was told to ask" into "the client has answered or
    had its chance": a probe run in the gap between release and the new lease
    measured the gap, not the network. Always exits 0: a client that gets no
    address is a fact the renewal and the probes report, not a failed renewal.

    `report_address` prints the client's IPv4 addresses once the wait is over, so
    that the renewal says what the client got (`renewal_address`): the judge's and
    the ANI's renewal (`renew_dhcp_clients`) only. The fault's own command stays
    the shell without it, byte for byte: the seed register fingerprints a fault by
    its commands and its restore commands (webui/seeds.py), and a changed command
    is a recorded seed that no longer resolves (SeedDrift).
    """
    report = f"ip -4 addr show {interface} 2>/dev/null; " if report_address else ""
    return (
        f"sh -c 'P=$(cat {UDHCPC_PIDFILE} 2>/dev/null); "
        ": > /etc/resolv.conf; "
        'if [ -n "$P" ]; then kill -USR2 $P; sleep 2; kill -USR1 $P; fi; '
        f"i=0; while [ $i -lt {int(wait_seconds)} ]; do "
        f"ip -4 addr show {interface} 2>/dev/null | grep -q \" inet \" && break; "
        f"i=$((i+1)); sleep 1; done; {report}exit 0'"
    )


def renewal_address(stdout: str | None) -> str | None:
    """The IPv4 address (with its prefix length) the renewal shell printed, or None when the client has none."""
    match = _ADDRESS.search(stdout or "")
    return match.group(1) if match else None


def renew_dhcp_clients(topology_document: Mapping[str, Any] | None,
                       run: Callable[[str, str], Any]) -> dict[str, Any]:
    """Renew every DHCP client of the topology; what each one reported.

    `run(client, command)` executes a shell command on a node and returns an
    object with `ok`, `returncode` and `stdout`. `ok` says the renewal ran;
    `address` says what the client holds once it is over, None when it got no
    address in the wait (a pool that no longer serves it, a server that does not
    answer), which `no_address` then says in words: a subject reading its check
    after a DHCP repair sees whether the desk was served, not only that it asked.
    A topology without DHCP clients renews nothing and says so with an empty list
    rather than being skipped in silence.
    """
    outcomes = []
    for client in dhcp_client_nodes(topology_document):
        try:
            result = run(client, dhcp_renew_shell(report_address=True))
        except Exception as exc:  # noqa: BLE001 - one client must not hide the others
            outcomes.append({"client": client, "ok": False, "error": f"{type(exc).__name__}: {exc}"})
            continue
        ok = bool(getattr(result, "ok", False))
        outcome = {"client": client, "ok": ok, "returncode": getattr(result, "returncode", None)}
        if ok:
            outcome["address"] = renewal_address(getattr(result, "stdout", ""))
            if outcome["address"] is None:
                outcome["no_address"] = (f"no IPv4 address on {DHCP_INTERFACE} "
                                         f"{RENEWAL_WAIT_SECONDS} s after the renewal")
        outcomes.append(outcome)
    return {"clients": outcomes}
