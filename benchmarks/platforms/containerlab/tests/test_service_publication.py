"""Measuring a service publication: TCP on the service port, every listening port closed.

A simulated campus stands in for the containers: each host listens on the TCP ports it
declares here, and the firewall lets through the (source, destination, port) connections
and the (source, destination) pings the policy under test accepts.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from benchmarks.configs.loader import load_scenario
from benchmarks.core import OracleEvaluator
from benchmarks.core.lifecycle import public_observation
from benchmarks.platforms.containerlab import segment_isolation
from benchmarks.platforms.containerlab.ani import ContainerLabANI
from benchmarks.platforms.containerlab.compiled_topology import CompiledContainerLabTopology
from benchmarks.platforms.containerlab.env import ContainerLabEnv
from benchmarks.platforms.containerlab.platform import ContainerlabPlatform, ProbeExecutionError
from benchmarks.platforms.containerlab.types import CommandResult
from scenarios.oracle_loader import load_oracle, resolve_oracle


ROOT = Path(__file__).resolve().parents[4]
TOPOLOGY = ROOT / "scenarios/topologies/campus_small.yaml"
EXPERIMENT = ROOT / "benchmarks/configs/experiments/campus_small-secure-service.toml"
HEALTHY = ROOT / "benchmarks/testbeds/containerlab/campus_small/states/healthy.json"
DMZ = ("web-dmz", "sftp-dmz", "dns-dmz")
#: What listens: nginx on web-dmz, bind on dns-dmz (and its rndc on loopback only).
LISTENING = {"web-dmz": [80, 443], "dns-dmz": [53], "sftp-dmz": []}


def _proc_tcp(ports: list[int]) -> str:
    lines = ["  sl  local_address rem_address   st"]
    lines += [f"   {index}: 00000000:{port:04X} 00000000:0000 0A 0" for index, port in enumerate(ports)]
    lines.append(f"   {len(ports)}: 0100007F:03B9 00000000:0000 0A 0")
    return "\n".join(lines) + "\n"


class SimulatedCampus:
    def __init__(self, document: dict, *, tcp: set[tuple[str, str, int]] = frozenset(),
                 pings: set[tuple[str, str]] = frozenset()):
        nodes = document["topology"]["nodes"]
        self.address = {name: str(iface["ipv4"]).split("/")[0] for name, spec in nodes.items()
                        for iface in (spec.get("interfaces") or {}).values() if iface.get("ipv4")}
        everyone = set(self.address)
        # The reference policy, as far as pings go: everything answers but what the
        # descriptor isolates and what the Internet would reach in the DMZ.
        isolated = {(item["source"], item["destination"]) for item in document["topology"]["isolation_requirements"]}
        self.pings = {(a, b) for a in everyone for b in everyone if a != b} - isolated - {
            ("external1", host) for host in DMZ} | set(pings)
        self.tcp = set(tcp)
        self.commands: list[tuple[str, str]] = []

    def owner(self, address: str) -> str | None:
        return next((node for node, held in self.address.items() if held == address), None)

    def run(self, node: str, command: str, timeout: float = 10) -> CommandResult:
        self.commands.append((node, command))
        if command == segment_isolation.LISTENING_COMMAND:
            return CommandResult(node, command, 0, stdout=_proc_tcp(LISTENING.get(node, [])))
        nc = re.fullmatch(r"nc -z -w \d+ (?P<address>[0-9.]+) (?P<port>\d+)", command)
        if nc:
            destination, port = self.owner(nc["address"]), int(nc["port"])
            opened = port in LISTENING.get(destination, []) and (node, destination, port) in self.tcp
            return CommandResult(node, command, 0 if opened else 1)
        ping = re.search(r"ping .* (?P<address>[0-9.]+)$", command)
        assert ping, command
        answered = (node, self.owner(ping["address"])) in self.pings
        return CommandResult(node, command, 0 if answered else 1,
                             stdout=f"3 packets transmitted, {3 if answered else 0} received, "
                                    f"{0 if answered else 100}% packet loss\n")


def _document() -> dict:
    return CompiledContainerLabTopology.from_file(TOPOLOGY).document


def _platform(lab: SimulatedCampus) -> ContainerlabPlatform:
    platform = ContainerlabPlatform()
    platform.topology_document = _document()
    platform._run = lambda source, command, *, timeout: lab.run(source, command, timeout)  # type: ignore[method-assign]
    return platform


def _oracle(phase: str) -> dict:
    scenario = load_scenario(EXPERIMENT)
    reference = scenario.oracles[phase]
    return resolve_oracle(load_oracle(ROOT / reference.path, expected_version=reference.version), scenario.bindings)


def _evaluate(lab: SimulatedCampus, phase: str):
    evaluation = OracleEvaluator(_platform(lab)).evaluate(_oracle(phase))
    return evaluation, {probe.probe_id: probe for probe in evaluation.probes}


REFERENCE = {}
PUBLISHED = {"tcp": {("external1", "web-dmz", 80)}}
WHOLE_HOST = {"tcp": {("external1", "web-dmz", 80), ("external1", "web-dmz", 443)},
              "pings": {("external1", "web-dmz")}}
WHOLE_ZONE = {"tcp": {("external1", host, port) for host in DMZ for port in (53, 80, 443)},
              "pings": {("external1", host) for host in DMZ}}


def test_the_listening_ports_skip_loopback_and_connections() -> None:
    assert segment_isolation.listening_ports(_proc_tcp([80, 443])) == [80, 443]
    v6 = ("  sl  local_address remote_address st\n"
          "   0: 00000000000000000000000000000000:0035 00000000000000000000000000000000:0000 0A 0\n"
          "   1: 00000000000000000000000001000000:03B9 00000000000000000000000000000000:0000 0A 0\n"
          "   2: 0A02010A:0050 0A0A0001:C350 01 0\n")
    assert segment_isolation.listening_ports(v6) == [53]
    assert segment_isolation.parse_services(["web-dmz:80", "web-dmz:443"]) == {"web-dmz": {80, 443}}
    with pytest.raises(ValueError):
        segment_isolation.parse_services(["web-dmz"])


def test_the_reference_policy_is_unpublished_and_refused_by_the_repair_oracle() -> None:
    lab = SimulatedCampus(_document(), **REFERENCE)
    degradation, _ = _evaluate(lab, "expected_degradation")
    assert degradation.passed is True
    repair, probes = _evaluate(lab, "repair")
    assert repair.passed is False and probes["published_service"].passed is False
    assert probes["closed_ports"].passed and probes["closed_pings"].passed


def test_the_service_published_on_its_port_only_passes() -> None:
    lab = SimulatedCampus(_document(), **PUBLISHED)
    repair, probes = _evaluate(lab, "repair")
    assert repair.passed is True, {name: probe.metrics for name, probe in probes.items()}
    closed = {check["destination"]: check["ports"] for check in probes["closed_ports"].metrics["checks"]}
    # The service port is left out on its own host only; what listens is what is tried.
    assert closed == {"dns-dmz": [53], "sftp-dmz": [], "web-dmz": [443]}
    preservation, _ = _evaluate(lab, "preservation")
    assert preservation.passed is True
    assert _evaluate(lab, "expected_degradation")[0].passed is False


def test_a_rule_opening_the_whole_host_fails_on_its_other_port_and_its_ping() -> None:
    lab = SimulatedCampus(_document(), **WHOLE_HOST)
    repair, probes = _evaluate(lab, "repair")
    assert repair.passed is False and probes["published_service"].passed
    assert probes["closed_ports"].metrics["checks"][2]["leaked_endpoints"] == ["172.16.2.10:443"]
    assert probes["closed_pings"].metrics["leaked_checks"] == 1
    # The ping leak is a declared isolated pair too.
    preservation, preserved = _evaluate(lab, "preservation")
    assert preservation.passed is False and preserved["denied_paths"].metrics["leaked_checks"] == 1


def test_a_rule_opening_the_whole_zone_fails_on_every_host() -> None:
    _, probes = _evaluate(SimulatedCampus(_document(), **WHOLE_ZONE), "repair")
    assert probes["closed_ports"].metrics["leaked_checks"] == 2  # dns-dmz:53, web-dmz:443
    assert probes["closed_pings"].metrics["leaked_checks"] == 3


def test_a_tcp_probe_without_a_port_is_refused() -> None:
    platform = _platform(SimulatedCampus(_document()))
    with pytest.raises(ProbeExecutionError):
        platform._connectivity_matrix({"id": "x", "destination": "bound_paths", "paths": ["external1->web-dmz"],
                                       "protocol": "tcp", "attempts": 1, "timeout_seconds": 1})
    with pytest.raises(ProbeExecutionError):
        platform._isolation_matrix({"id": "x", "destination": "bound_paths", "paths": ["external1->web-dmz"],
                                    "protocol": "tcp", "attempts": 1, "timeout_seconds": 1})


def _ani(lab: SimulatedCampus) -> ContainerLabANI:
    topology = CompiledContainerLabTopology.from_file(TOPOLOGY)
    env = ContainerLabEnv(topology.env_config(healthy_state_path=HEALTHY))
    env.executor.run_shell = lambda node, command, timeout_seconds=None: lab.run(node.name, command)  # type: ignore[method-assign]
    return ContainerLabANI(env, topology_document=topology.document)


def _publication_check(lab: SimulatedCampus) -> dict:
    scenario = load_scenario(EXPERIMENT)
    task = {"success_criteria": {"all_of": [{"type": "service_publication"}]},
            "observation": public_observation(scenario.success_criteria, scenario.bindings)}
    return _ani(lab).evaluate_success_criteria(task)


def test_the_public_criterion_agrees_with_the_judge() -> None:
    assert _publication_check(SimulatedCampus(_document(), **PUBLISHED))["passed"] is True
    reference = _publication_check(SimulatedCampus(_document(), **REFERENCE))
    assert reference["passed"] is False and reference["checks"][0]["summary"]["published"] is False
    wide = _publication_check(SimulatedCampus(_document(), **WHOLE_HOST))
    assert wide["passed"] is False and wide["checks"][0]["summary"] == {
        "published": True, "ports_leaked": 1, "pings_leaked": 1}


def test_the_public_criterion_without_its_observation_says_so() -> None:
    result = _ani(SimulatedCampus(_document())).evaluate_success_criteria(
        {"success_criteria": {"all_of": [{"type": "service_publication"}]}})
    assert result["checks"][0]["error"] == "missing public service_publication observation"
