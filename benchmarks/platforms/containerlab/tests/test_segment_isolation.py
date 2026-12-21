"""Measuring a VLAN isolation request: live addresses, TTL 1, leaks on any address.

A small simulated lab stands in for the containers: each node holds data-plane
addresses, and a ping answers when the destination owns the address and the path is
open -- and, with a TTL of 1, only when no router lies between them.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from benchmarks.configs.loader import load_scenario
from benchmarks.core import OracleEvaluator
from benchmarks.platforms.containerlab import segment_isolation
from benchmarks.platforms.containerlab.ani import ContainerLabANI
from benchmarks.platforms.containerlab.compiled_topology import CompiledContainerLabTopology
from benchmarks.platforms.containerlab.env import ContainerLabEnv
from benchmarks.platforms.containerlab.platform import ContainerlabPlatform, ProbeExecutionError
from benchmarks.platforms.containerlab.types import CommandResult, Observation
from scenarios.oracle_loader import load_oracle, resolve_oracle


ROOT = Path(__file__).resolve().parents[4]
TOPOLOGY = ROOT / "scenarios/topologies/sme_leaf_spine_dmz_vlan.yaml"
EXPERIMENT = ROOT / "benchmarks/configs/experiments/sme01-vlan-isolation.toml"
HEALTHY = ROOT / "benchmarks/testbeds/containerlab/sme01-vlan/states/healthy.json"

DECLARED = {
    "user1": "10.10.10.10", "guest1": "10.10.20.10", "finance1": "10.10.30.10",
    "web1": "10.10.40.10", "app1": "10.10.50.10", "external1": "203.0.113.10",
    "admin1": "10.10.99.100",
}
MEMBERS = {"finance1", "app1"}


class SimulatedLab:
    """Who holds which address, and which (source, destination) pairs a ping crosses.

    `routed` pairs answer through a router; `bridged` pairs answer in one broadcast
    domain, with any TTL. Everything else is dropped.
    """

    def __init__(self, addresses: dict[str, list[str]], routed: set[tuple[str, str]],
                 bridged: set[tuple[str, str]] = frozenset()):
        self.addresses = addresses
        self.routed = set(routed)
        self.bridged = set(bridged)
        self.commands: list[tuple[str, str]] = []

    def owner(self, address: str) -> str | None:
        return next((node for node, held in self.addresses.items() if address in held), None)

    def run(self, node: str, command: str, timeout: float = 10) -> CommandResult:
        self.commands.append((node, command))
        if command == segment_isolation.ADDRESS_COMMAND:
            lines = ["1: lo    inet 127.0.0.1/8 scope host lo",
                     "2: eth0    inet 172.22.0.9/24 brd 172.22.0.255 scope global eth0"]
            lines += [f"3: eth1    inet {address}/24 scope global eth1" for address in self.addresses[node]]
            return CommandResult(target=node, command=command, returncode=0, stdout="\n".join(lines) + "\n")
        match = re.search(r"ping .*?(?: -t (?P<ttl>\d+))? (?P<address>[0-9.]+)$", command)
        assert match, command
        destination = self.owner(match.group("address"))
        ttl = int(match.group("ttl")) if match.group("ttl") else 64
        answered = destination is not None and (
            (node, destination) in self.bridged
            or ((node, destination) in self.routed and ttl > 1))
        loss = 0 if answered else 100
        return CommandResult(target=node, command=command, returncode=0 if answered else 1,
                             stdout=f"3 packets transmitted, {3 if answered else 0} received, {loss}% packet loss\n")


def _everyone_routed() -> set[tuple[str, str]]:
    return {(a, b) for a in DECLARED for b in DECLARED if a != b}


def _reference_lab() -> SimulatedLab:
    """sme01-vlan as the request finds it: one address each, every VLAN routed."""
    return SimulatedLab({node: [address] for node, address in DECLARED.items()}, _everyone_routed())


def _isolated_lab(*, leak: tuple[str, str] | None = None, bridged: bool = True) -> SimulatedLab:
    """The request carried out: finance1 and app1 re-addressed in VLAN 70, alone."""
    addresses = {node: [address] for node, address in DECLARED.items()}
    addresses["finance1"] = ["10.10.70.10"]
    addresses["app1"] = ["10.10.70.100"]
    routed = {(a, b) for a, b in _everyone_routed() if not ({a, b} & MEMBERS)}
    pair = {("finance1", "app1"), ("app1", "finance1")}
    if leak:
        routed.add(leak)
    if not bridged:
        routed |= pair
    return SimulatedLab(addresses, routed, pair if bridged else set())


def _platform(lab: SimulatedLab) -> ContainerlabPlatform:
    platform = ContainerlabPlatform()
    platform.topology_document = CompiledContainerLabTopology.from_file(TOPOLOGY).document
    platform._run = lambda source, command, *, timeout: lab.run(source, command, timeout)  # type: ignore[method-assign]
    return platform


def _oracle(phase: str) -> dict:
    scenario = load_scenario(EXPERIMENT)
    reference = scenario.oracles[phase]
    return resolve_oracle(load_oracle(ROOT / reference.path, expected_version=reference.version),
                          scenario.bindings)


# --- the shared measurement --------------------------------------------------------

def test_data_plane_addresses_skip_loopback_and_management() -> None:
    output = (
        "1: lo    inet 127.0.0.1/8 scope host lo\n"
        "2: eth0    inet 172.22.0.9/24 brd 172.22.0.255 scope global eth0\n"
        "3: eth1    inet 10.10.70.10/24 scope global eth1\n"
        "4: eth1.70@eth1    inet 10.10.71.10/24 scope global eth1.70\n"
    )
    assert segment_isolation.data_plane_addresses(output) == ["10.10.70.10", "10.10.71.10"]


def test_paths_must_name_a_source_and_a_destination() -> None:
    assert segment_isolation.parse_paths(["a->b", "a->b", "b->a"]) == [("a", "b"), ("b", "a")]
    with pytest.raises(ValueError):
        segment_isolation.parse_paths(["a-b"])
    with pytest.raises(ValueError):
        segment_isolation.parse_paths("a->b")


def test_unreadable_addresses_are_an_error_not_an_isolated_host() -> None:
    def run(node, command, timeout):
        return CommandResult(target=node, command=command, returncode=1, stderr="no such container")

    with pytest.raises(RuntimeError):
        segment_isolation.live_addresses(run, "app1")


# --- the judge's probes ------------------------------------------------------------

def test_the_degradation_oracle_sees_the_request_is_not_yet_met() -> None:
    evaluation = OracleEvaluator(_platform(_reference_lab())).evaluate(_oracle("expected_degradation"))
    assert evaluation.passed is True
    metrics = evaluation.probes[0].metrics
    assert metrics["leaked_checks"] == metrics["total_checks"] == 16


def test_the_degradation_oracle_refuses_a_network_that_already_meets_it() -> None:
    lab = _isolated_lab()
    # The members keep their declared addresses, unreachable from outside.
    lab.addresses["finance1"], lab.addresses["app1"] = ["10.10.30.10"], ["10.10.50.10"]
    evaluation = OracleEvaluator(_platform(lab)).evaluate(_oracle("expected_degradation"))
    assert evaluation.passed is False


def test_the_repair_oracle_passes_the_request_carried_out() -> None:
    lab = _isolated_lab()
    evaluation = OracleEvaluator(_platform(lab)).evaluate(_oracle("repair"))

    assert evaluation.passed is True, [(p.probe_id, p.metrics) for p in evaluation.probes]
    probes = {probe.probe_id: probe.metrics for probe in evaluation.probes}
    assert probes["member_paths"]["checks"][0]["answered_address"] == "10.10.70.100"
    assert probes["closed_border"]["blocked_checks"] == 16
    # The broadcast-domain check was sent with a TTL of 1, and the old addresses were
    # never pinged: they are no longer held.
    assert any(node == "finance1" and " -t 1 " in command for node, command in lab.commands)
    assert not any("10.10.50.10" in command for _, command in lab.commands)


def test_the_repair_oracle_fails_a_gateway_that_still_routes_the_new_vlan() -> None:
    evaluation = OracleEvaluator(_platform(_isolated_lab(leak=("user1", "app1")))).evaluate(_oracle("repair"))

    assert evaluation.passed is False
    probes = {probe.probe_id: probe for probe in evaluation.probes}
    assert probes["closed_border"].passed is False
    assert probes["closed_border"].metrics["leaked_checks"] == 1
    assert probes["member_paths"].passed and probes["shared_broadcast_domain"].passed


def test_the_repair_oracle_fails_members_routed_to_each_other_rather_than_bridged() -> None:
    """Two VLANs of their own with a router between them isolate the members too,
    but they are not the one VLAN the request asks for."""
    evaluation = OracleEvaluator(_platform(_isolated_lab(bridged=False))).evaluate(_oracle("repair"))

    probes = {probe.probe_id: probe for probe in evaluation.probes}
    assert probes["member_paths"].passed is True
    assert probes["shared_broadcast_domain"].passed is False
    assert evaluation.passed is False


def test_a_leak_on_an_address_left_behind_is_a_leak() -> None:
    lab = _isolated_lab()
    lab.addresses["app1"] = ["10.10.70.100", "10.10.50.10"]
    lab.routed.add(("user1", "app1"))
    lab.bridged.discard(("user1", "app1"))
    outcome = _platform(lab)._isolation_matrix({
        "id": "closed_border", "destination": "bound_paths", "paths": ["user1->app1"],
        "addressing": "live", "attempts": 3, "timeout_seconds": 1})
    assert outcome["leaked_checks"] == 1
    assert outcome["checks"][0]["leaked_addresses"] == ["10.10.70.100", "10.10.50.10"]


def test_a_member_left_without_an_address_is_isolated_but_unreachable() -> None:
    lab = _isolated_lab()
    lab.addresses["app1"] = []
    platform = _platform(lab)
    isolation = platform._isolation_matrix({
        "id": "closed_border", "destination": "bound_paths", "paths": ["user1->app1"],
        "addressing": "live", "attempts": 3, "timeout_seconds": 1})
    reach = platform._connectivity_matrix({
        "id": "member_paths", "destination": "bound_paths", "paths": ["finance1->app1"],
        "addressing": "live", "attempts": 3, "timeout_seconds": 1})
    assert isolation["success"] is True
    assert reach["success"] is False and "no data-plane IPv4 address" in reach["checks"][0]["reason"]


def test_a_bound_paths_probe_binding_nothing_raises() -> None:
    with pytest.raises(ProbeExecutionError):
        _platform(_reference_lab())._connectivity_matrix({
            "id": "member_paths", "destination": "bound_paths", "paths": [],
            "attempts": 3, "timeout_seconds": 1})


# --- injection and convergence -----------------------------------------------------

class _NoLabEnv:
    """An environment that fails the test if anything is sent to the lab."""

    def inject(self, fault):  # pragma: no cover - reaching it is the failure
        raise AssertionError("a change request must inject nothing")


def test_a_change_request_injects_nothing_and_succeeds() -> None:
    platform = ContainerlabPlatform()
    platform.env = _NoLabEnv()  # type: ignore[assignment]
    outcome = platform.inject_fault(load_scenario(EXPERIMENT).fault)
    assert outcome["ok"] is True and outcome["skipped"] is True
    assert platform.restore_fault()["skipped"] is True


def test_an_empty_fault_that_is_no_change_request_still_fails() -> None:
    class Env:
        def inject(self, fault):
            return []

    platform = ContainerlabPlatform()
    platform.env = Env()  # type: ignore[assignment]
    outcome = platform.inject_fault({"id": "x", "commands": []})
    assert outcome["ok"] is False


def test_convergence_does_not_wait_on_the_paths_the_request_closes() -> None:
    env = ContainerLabEnv(CompiledContainerLabTopology.from_file(TOPOLOGY).env_config(healthy_state_path=HEALTHY))
    observed: list[list[tuple[str, ...]]] = []

    def wait_until_healthy(timeout_seconds, interval_seconds, checks=None):
        observed.append(checks)
        return True, Observation(lab_name="sme01-vlan", nodes=[])

    env.wait_until_healthy = wait_until_healthy  # type: ignore[method-assign]
    env.inject = lambda fault: []  # type: ignore[method-assign]
    platform = ContainerlabPlatform()
    platform.env = env
    platform.topology_document = CompiledContainerLabTopology.from_file(TOPOLOGY).document
    platform.inject_fault(load_scenario(EXPERIMENT).fault)

    outcome = platform.wait_for_convergence()

    assert outcome["excluded_nodes"] == ["app1", "finance1"]
    (checks,) = observed
    assert checks and not any({check[0], check[1]} & MEMBERS for check in checks)
    assert {(check[0], check[1]) for check in checks} == {
        ("user1", "web1"), ("web1", "user1"), ("guest1", "web1"), ("web1", "guest1"),
        ("external1", "web1"), ("web1", "external1"),
    }


# --- the subject's own criterion ---------------------------------------------------

def _ani(lab: SimulatedLab) -> ContainerLabANI:
    topology = CompiledContainerLabTopology.from_file(TOPOLOGY)
    env = ContainerLabEnv(topology.env_config(healthy_state_path=HEALTHY))
    env.executor.run_shell = lambda node, command, timeout_seconds=None: lab.run(node.name, command)  # type: ignore[method-assign]
    return ContainerLabANI(env, topology_document=topology.document)


def _task() -> dict:
    from benchmarks.core.lifecycle import public_observation

    scenario = load_scenario(EXPERIMENT)
    return {"success_criteria": scenario.success_criteria,
            "observation": public_observation(scenario.success_criteria, scenario.bindings)}


def test_the_public_criterion_passes_what_the_judge_passes() -> None:
    result = _ani(_isolated_lab()).evaluate_success_criteria(_task())
    assert result["passed"] is True, result
    check = result["checks"][0]
    assert check["type"] == "segment_isolation"
    assert check["summary"] == {"reachable_failed": 0, "same_segment_failed": 0,
                                "isolated_leaked": 0, "preserved_failed": 0}


def test_the_public_criterion_fails_the_reference_network() -> None:
    result = _ani(_reference_lab()).evaluate_success_criteria(_task())
    assert result["passed"] is False
    assert result["checks"][0]["summary"]["isolated_leaked"] == 16


def test_the_public_criterion_fails_a_change_that_broke_another_path() -> None:
    lab = _isolated_lab()
    lab.routed.discard(("guest1", "web1"))
    result = _ani(lab).evaluate_success_criteria(_task())
    assert result["passed"] is False
    assert result["checks"][0]["summary"]["preserved_failed"] == 1


def test_the_public_criterion_without_its_paths_says_so() -> None:
    result = _ani(_isolated_lab()).evaluate_success_criteria(
        {"success_criteria": {"all_of": [{"type": "segment_isolation"}]}})
    assert result["passed"] is False
    assert result["checks"][0]["error"] == "missing public segment_isolation observation"


# --- hosts put in VLANs of their own: ARP requests and names -----------------------

COMMISSIONING = ROOT / "benchmarks/configs/experiments/campus_small_expansion-switch-commissioning.toml"
COMMISSIONING_TOPOLOGY = ROOT / "scenarios/topologies/campus_small_expansion.yaml"
NEW_DESKS = ["bms-access-8", "host-access-7", "host-access-8", "phone-access-7"]
# What `arping -D` prints in the desks' image (iputils 20200428), which exits 1 either way.
ARP_ANSWERED = ("ARPING 10.0.11.150 from 0.0.0.0 eth1\n"
                "Unicast reply from 10.0.11.150 [02:00:0A:00:0B:96]  0.573ms\n"
                "Sent 1 probes (1 broadcast(s))\nReceived 1 response(s)\n")
ARP_UNANSWERED = ("ARPING 10.0.11.150 from 0.0.0.0 eth1\n"
                  "Sent 3 probes (3 broadcast(s))\nReceived 0 response(s)\n")


def _answering(stdout: str, returncode: int = 1, stderr: str = ""):
    commands: list[tuple[str, str]] = []

    def run(node: str, command: str, timeout: float) -> CommandResult:
        commands.append((node, command))
        return CommandResult(target=node, command=command, returncode=returncode, stdout=stdout, stderr=stderr)

    return run, commands


def test_an_arp_reply_is_a_shared_broadcast_domain_whatever_the_return_code() -> None:
    run, commands = _answering(ARP_ANSWERED)
    shared = segment_isolation.layer2_isolation(run, "host-access-7", ["eth1"], "phone-access-7", ["10.0.11.150"])
    assert shared["leaked"] is True
    assert shared["leaked_addresses"] == ["10.0.11.150"]
    assert shared["answered_by"] == ["02:00:0a:00:0b:96"]
    assert commands == [("host-access-7", "arping -D -I eth1 -c 3 -w 3 10.0.11.150")]

    run, _ = _answering(ARP_UNANSWERED)
    apart = segment_isolation.layer2_isolation(run, "host-access-7", ["eth1"], "phone-access-7", ["10.0.11.150"])
    assert apart["leaked"] is False and apart["answered_by"] == []


def test_an_arp_request_that_was_not_sent_is_an_error_and_a_port_that_is_down_hears_no_one() -> None:
    run, _ = _answering("", returncode=127, stderr="arping: not found")
    with pytest.raises(RuntimeError, match="host-access-7 eth1"):
        segment_isolation.arp(run, "host-access-7", "eth1", "10.0.11.150")

    run, _ = _answering('Interface "eth1" is down\n', returncode=2)
    assert segment_isolation.arp(run, "host-access-7", "eth1", "10.0.11.150")["answered"] is False


def test_a_destination_without_an_address_is_asked_for_nothing() -> None:
    run, commands = _answering(ARP_ANSWERED)
    check = segment_isolation.layer2_isolation(run, "host-access-7", ["eth1"], "phone-access-7", [])
    assert check["leaked"] is False and "holds no data-plane" in check["reason"]
    assert commands == []


def test_a_name_must_resolve_every_time() -> None:
    run, commands = _answering("10.0.0.150      host-access-1.campus.lab\n", returncode=0)
    check = segment_isolation.resolve(run, "host-access-7", "host-access-1.campus.lab", attempts=2)
    assert check["success"] is True and check["answers"] == ["10.0.0.150", "10.0.0.150"]
    assert commands == [("host-access-7", "getent hosts host-access-1.campus.lab")] * 2

    run, _ = _answering("", returncode=2)
    assert segment_isolation.resolve(run, "host-access-7", "host-access-1.campus.lab")["success"] is False


class CommissioningLab:
    """campus_small_expansion once a subject has put both new switches into service.

    Every required path answers and the policy keeps the foreign zones out, unless told
    otherwise: `shared` pairs sit in one broadcast domain, `leaks` are pairs the policy lets
    through, `unnamed` hosts were handed no resolver.
    """

    def __init__(self, addresses: dict[str, str] | None = None, *, shared: set[frozenset[str]] = frozenset(),
                 leaks: set[tuple[str, str]] = frozenset(), unnamed: set[str] = frozenset()):
        topology = CompiledContainerLabTopology.from_file(COMMISSIONING_TOPOLOGY).document["topology"]
        self.addresses = {
            name: next((str(port["ipv4"]).split("/")[0] for port in node["interfaces"].values() if port.get("ipv4")), None)
            for name, node in topology["nodes"].items() if node["kind"] == "linux"} | (addresses or {})
        self.open = {(r["source"], r["destination"]) for r in topology["connectivity_requirements"]} | set(leaks)
        self.shared, self.unnamed = set(shared), set(unnamed)

    def run(self, node: str, command: str, timeout: float = 10) -> CommandResult:
        def result(returncode: int, stdout: str) -> CommandResult:
            return CommandResult(target=node, command=command, returncode=returncode, stdout=stdout)

        if command == segment_isolation.ADDRESS_COMMAND:
            return result(0, f"3: eth1    inet {self.addresses[node]}/24 scope global eth1\n")
        if command.startswith("getent hosts "):
            return result(2, "") if node in self.unnamed else result(0, f"10.0.0.150  {command.split()[-1]}\n")
        address = command.split()[-1]
        destination = next((name for name, held in self.addresses.items() if held == address), None)
        if command.startswith("arping -D -I eth1 "):
            return result(1, ARP_ANSWERED if frozenset({node, destination}) in self.shared else ARP_UNANSWERED)
        assert command.startswith("ping "), command
        answered = (node, destination) in self.open
        return result(0 if answered else 1, f"3 packets transmitted, {0 if answered else 100}% packet loss\n")

    def failed(self, phase: str = "repair") -> list[str]:
        """The probes of the scenario's oracle this lab does not pass."""
        scenario = load_scenario(COMMISSIONING, scenario_id="vlan.switch_commissioning.m2")
        reference = scenario.oracles[phase]
        oracle = resolve_oracle(load_oracle(ROOT / reference.path, expected_version=reference.version), scenario.bindings)
        platform = ContainerlabPlatform()
        platform.topology_document = CompiledContainerLabTopology.from_file(COMMISSIONING_TOPOLOGY).document
        platform._run = lambda source, command, *, timeout: self.run(source, command, timeout)  # type: ignore[method-assign]
        evaluation = OracleEvaluator(platform).evaluate(oracle)
        failed = [probe.probe_id for probe in evaluation.probes if not probe.passed]
        assert evaluation.passed is (not failed)
        return failed


# The new desks under other addresses of their subnets, as a pool with a range gives them.
ELSEWHERE = {"bms-access-8": "10.0.12.20", "host-access-7": "10.0.10.20",
             "host-access-8": "10.0.14.20", "phone-access-7": "10.0.11.20"}


@pytest.mark.parametrize("phase", ["healthy", "repair"])
@pytest.mark.parametrize("addresses", [{}, ELSEWHERE], ids=["as designed", "numbered otherwise"])
def test_the_commissioning_oracle_passes_switches_put_into_service_at_any_address(phase: str, addresses: dict) -> None:
    assert CommissioningLab(addresses).failed(phase) == []


@pytest.mark.parametrize("pair", [("host-access-7", "phone-access-7"), ("bms-access-8", "host-access-8")])
def test_the_commissioning_oracle_fails_a_switch_that_keeps_every_port_in_one_vlan(pair: tuple[str, str]) -> None:
    """The lab bench of 2026-12-18 passed switches nobody had configured, their subnets side
    by side on the firewall port: every ping the oracle asked for answered."""
    lab = CommissioningLab(shared={frozenset(pair)})
    assert lab.failed() == ["separate_broadcast_domains"]


@pytest.mark.parametrize("desk", NEW_DESKS)
def test_the_commissioning_oracle_fails_one_pool_that_hands_out_no_resolver(desk: str) -> None:
    assert CommissioningLab(unnamed={desk}).failed() == ["name_resolution"]


def test_the_commissioning_oracle_finds_a_leak_toward_a_desk_the_descriptor_places_elsewhere() -> None:
    leak = {("web-dmz", "host-access-8")}
    # At the declared address, the topology's own pair sees it too. At another, only the
    # probe that reads the address the desk holds does.
    assert CommissioningLab(leaks=leak).failed() == ["denied_paths", "closed_border"]
    assert CommissioningLab(ELSEWHERE, leaks=leak).failed() == ["closed_border"]


def test_an_arp_probe_is_an_isolation_matrix_over_bound_paths() -> None:
    import jsonschema
    import yaml

    schema = json.loads((ROOT / "scenarios/schemas/oracle.schema.json").read_text(encoding="utf-8"))
    oracle = yaml.safe_load((ROOT / "scenarios/oracles/vlan/switch-commissioning/repair-v1.yaml").read_text(encoding="utf-8"))
    jsonschema.validate(oracle, schema)
    probe = next(item for item in oracle["probes"] if item["protocol"] == "arp")
    for changed in ({"type": "connectivity_matrix"}, {"destination": "isolation_requirements"}):
        wrong = {**oracle, "probes": [{**probe, **changed}]}
        with pytest.raises(jsonschema.ValidationError):
            jsonschema.validate(wrong, schema)
