"""The renewal shell the injector, the judge and the ANI share."""
from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace

from benchmarks.platforms.containerlab import ani as ani_module
from benchmarks.platforms.containerlab.ani import ContainerLabANI
from benchmarks.platforms.containerlab.compiled_topology import CompiledContainerLabTopology
from benchmarks.platforms.containerlab.dhcp_clients import (
    dhcp_client_nodes, dhcp_renew_shell, renew_dhcp_clients, renewal_address)
from benchmarks.platforms.containerlab.safety import check_command_safety
from benchmarks.platforms.containerlab.types import CommandResult

ROOT = Path(__file__).resolve().parents[4]
DNS = CompiledContainerLabTopology.from_file(ROOT / "scenarios/topologies/sme_leaf_spine_dmz_dns.yaml").document
SMALL = CompiledContainerLabTopology.from_file(ROOT / "scenarios/topologies/sme_leaf_spine_dmz_small.yaml").document


def test_clients_are_the_nodes_the_descriptor_assigns_by_dhcp() -> None:
    assert dhcp_client_nodes(DNS) == ["admin1", "finance1", "guest1", "user1"]
    assert dhcp_client_nodes(SMALL) == []
    assert dhcp_client_nodes(None) == []


def test_renewal_shell_releases_renews_waits_and_passes_the_safety_gate() -> None:
    shell = dhcp_renew_shell()
    for piece in ("kill -USR2", "kill -USR1", ": > /etc/resolv.conf",
                  "ip -4 addr show eth1", "while [ $i -lt 15 ]", "exit 0"):
        assert piece in shell, piece
    ok, reason = check_command_safety(shell)
    assert ok, reason
    assert "\n" not in shell
    # The renewal of the judge and the ANI prints what the client holds once the wait is over.
    reporting = dhcp_renew_shell(report_address=True)
    assert reporting == shell.replace("done; exit 0'", "done; ip -4 addr show eth1 2>/dev/null; exit 0'")
    ok, reason = check_command_safety(reporting)
    assert ok, reason


def test_the_faults_shell_is_the_one_the_seed_register_recorded() -> None:
    """The seed register fingerprints a fault by its commands (webui/seeds.py): a change of this shell is a SeedDrift
    for every recorded DHCP seed, and a campaign replaying them runs nothing."""
    assert dhcp_renew_shell() == (
        "sh -c 'P=$(cat /var/run/udhcpc.eth1.pid 2>/dev/null); : > /etc/resolv.conf; if [ -n \"$P\" ]; then "
        "kill -USR2 $P; sleep 2; kill -USR1 $P; fi; i=0; while [ $i -lt 15 ]; do ip -4 addr show eth1 2>/dev/null | "
        "grep -q \" inet \" && break; i=$((i+1)); sleep 1; done; exit 0'")


def test_injection_release_command_is_the_shared_shell() -> None:
    topology = CompiledContainerLabTopology.from_file(ROOT / "scenarios/topologies/sme_leaf_spine_dmz_dns.yaml")
    command = topology._dhcp_release_command({"client": "user1"})
    assert command.target == "user1" and command.mode == "shell"
    assert command.command == dhcp_renew_shell()


IP_ADDR = """3: eth1@if12: <BROADCAST,MULTICAST,UP,LOWER_UP,M-DOWN> mtu 9500 qdisc noqueue state UP
    inet 10.0.1.150/24 brd 10.0.1.255 scope global eth1
       valid_lft forever preferred_lft forever
"""


def test_the_address_is_read_from_what_the_shell_printed() -> None:
    assert renewal_address(IP_ADDR) == "10.0.1.150/24"
    assert renewal_address("3: eth1@if12: <BROADCAST> mtu 9500 state UP\n") is None
    assert renewal_address("") is None and renewal_address(None) is None


def test_renew_reports_every_client_what_it_got_and_survives_one_failure() -> None:
    seen = []

    def run(client, command):
        seen.append(client)
        if client == "guest1":
            raise RuntimeError("container gone")
        if client == "finance1":
            return CommandResult(target=client, command=command, returncode=0, stdout="3: eth1@if12: <UP>\n")
        if client == "user1":
            return CommandResult(target=client, command=command, returncode=1, stderr="no such pid")
        return CommandResult(target=client, command=command, returncode=0, stdout=IP_ADDR)

    outcome = renew_dhcp_clients(DNS, run)
    assert seen == ["admin1", "finance1", "guest1", "user1"]
    assert outcome["clients"] == [
        {"client": "admin1", "ok": True, "returncode": 0, "address": "10.0.1.150/24"},
        # A renewal that ran and got nothing: said, and not a failed renewal.
        {"client": "finance1", "ok": True, "returncode": 0, "address": None,
         "no_address": "no IPv4 address on eth1 15 s after the renewal"},
        {"client": "guest1", "ok": False, "error": "RuntimeError: container gone"},
        # A renewal that did not run says nothing of the address.
        {"client": "user1", "ok": False, "returncode": 1},
    ]
    assert renew_dhcp_clients(SMALL, run) == {"clients": []}


def _ani(document, monkeypatch):
    calls: list[tuple[str, str]] = []

    class Executor:
        def run_shell(self, node, command, timeout_seconds=None):
            calls.append((node.name, command))
            return CommandResult(target=node.name, command=command, returncode=0, stdout=IP_ADDR)

    nodes = {name: SimpleNamespace(name=name) for name in ("admin1", "finance1", "guest1", "user1")}
    env = SimpleNamespace(config=SimpleNamespace(nodes=nodes), executor=Executor())
    monkeypatch.setattr(ani_module, "VALIDATION_SETTLE_SECONDS", 0.0)
    return ContainerLabANI(env, topology_document=document), calls


def test_ani_settles_a_change_by_renewing_the_clients(monkeypatch) -> None:
    ani, calls = _ani(DNS, monkeypatch)
    assert ani._settle_after_change() is False and calls == []
    ani._change_applied_at = time.monotonic()
    assert ani._settle_after_change() is True
    assert [client for client, _ in calls] == ["admin1", "finance1", "guest1", "user1"]
    assert ani._last_lease_renewal["clients"][0] == {"client": "admin1", "ok": True, "returncode": 0,
                                                     "address": "10.0.1.150/24"}
    # One change earns one renewal.
    assert ani._settle_after_change() is False and len(calls) == 4


def test_ani_without_dhcp_clients_renews_nobody(monkeypatch) -> None:
    ani, calls = _ani(SMALL, monkeypatch)
    ani._change_applied_at = time.monotonic()
    assert ani._settle_after_change() is True
    assert calls == [] and ani._last_lease_renewal is None
