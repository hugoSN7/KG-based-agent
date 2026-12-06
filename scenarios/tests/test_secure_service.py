"""The secure_service change request: what it binds on the campus labs, how it compiles.

Nothing is injected. These tests lock the service it binds (web_http on web-dmz, published
from UNTRUST), that it compiles on the three campus labs only, that it materializes as an
empty change request, and that its oracles measure TCP on the paths it binds.
"""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from benchmarks.configs.loader import load_scenario
from benchmarks.core.diagnosis import describe_fault
from benchmarks.core.lifecycle import public_observation
from benchmarks.platforms.containerlab.compiled_topology import CompiledContainerLabTopology
from scenarios.access import CompiledScenarioSuite, assert_no_private_fields
from scenarios.compiler.compiler import ScenarioCompiler
from scenarios.compiler.loader import combination_blocker
from scenarios.oracle_loader import load_oracle, resolve_oracle


ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = ROOT.parent
SCENARIO = ROOT / "filtering" / "secure_service.yaml"
CAMPUS = ("campus_small", "campus_medium", "campus_large")


def _scenario() -> dict:
    return yaml.safe_load(SCENARIO.read_text(encoding="utf-8"))


def _bindings(topology: str, seed: int = 1) -> dict:
    compiler = ScenarioCompiler.from_topology_file(ROOT / "topologies" / f"{topology}.yaml", seed=seed)
    return compiler.compile_scenario("filtering", _scenario(), source_path=SCENARIO)[0]["private"]["bindings"]


@pytest.mark.parametrize("topology", CAMPUS)
def test_it_binds_the_dmz_web_service_published_from_the_internet(topology: str) -> None:
    bindings = _bindings(topology)
    assert bindings["target"] == "firewall"
    assert (bindings["service"], bindings["service_node"], bindings["service_port"]) == ("web_http", "web-dmz", 80)
    assert bindings["service_address"] == "172.16.2.10"
    assert (bindings["outside_zone"], bindings["service_zone"]) == ("UNTRUST", "DMZ")
    assert bindings["external_source"] == "external1"
    assert bindings["closed_hosts"] == ["dns-dmz", "sftp-dmz", "web-dmz"]
    assert bindings["published_paths"] == ["external1->web-dmz"]
    assert bindings["closed_paths"] == ["external1->dns-dmz", "external1->sftp-dmz", "external1->web-dmz"]
    assert bindings["open_services"] == ["web-dmz:80"]
    # No required path changes: convergence waits on every one of them.
    assert bindings["affected_nodes"] == []


@pytest.mark.parametrize("seed", [0, 1, 7, 9])
def test_the_binding_is_no_draw(seed: int) -> None:
    """A change request takes no random draw: it moves no other scenario's."""
    assert _bindings("campus_small", seed) == _bindings("campus_small", 1)


def test_it_is_compiled_on_the_campus_labs_only() -> None:
    for topology in sorted((ROOT / "topologies").glob("*.yaml")):
        suite = CompiledScenarioSuite(
            ScenarioCompiler.from_topology_file(topology, seed=1).compile_scenarios(ROOT, domains={"filtering"}))
        ids = sorted(instance.id for instance in suite.instances()
                     if instance.private["scenario_definition"] == "secure_service")
        expected = (["filtering.secure_service.high.m1", "filtering.secure_service.low.m1",
                     "filtering.secure_service.m1"] if topology.stem in CAMPUS else [])
        assert ids == expected, topology.stem


def test_the_wordings_ask_to_secure_the_service_and_leak_nothing_private() -> None:
    suite = CompiledScenarioSuite(ScenarioCompiler.from_topology_file(
        ROOT / "topologies" / "campus_small.yaml", seed=1).compile_scenarios(ROOT, domains={"filtering"}))
    views = {instance.id: instance.public_view() for instance in suite.instances()
             if instance.private["scenario_definition"] == "secure_service"}
    for view in views.values():
        assert_no_private_fields(view)
        assert view["intent"].startswith("Secure web_http")
        assert view["success_criteria"] == {"all_of": [{"type": "lab_connectivity"}, {"type": "service_publication"}]}
    assert views["filtering.secure_service.low.m1"]["intent"] == "Secure web_http."
    medium = views["filtering.secure_service.m1"]["intent"]
    assert "tcp/80" in medium and "UNTRUST" in medium and "firewall" not in medium
    high = views["filtering.secure_service.high.m1"]["intent"]
    assert "172.16.2.10" in high and "on firewall" in high


def test_it_materializes_as_a_change_request_that_injects_nothing() -> None:
    topology = ROOT / "topologies" / "campus_small.yaml"
    suite = CompiledScenarioSuite(
        ScenarioCompiler.from_topology_file(topology, seed=1).compile_scenarios(ROOT, domains={"filtering"}))
    fault = CompiledContainerLabTopology.from_file(topology).materialize(
        suite.select(["filtering.secure_service.m1"])[0])
    assert fault.change_request is True
    assert fault.commands == fault.restore_commands == fault.expected_affected_nodes == []


@pytest.mark.parametrize("topology", CAMPUS)
def test_the_experiment_loads_with_its_oracles_resolved(topology: str) -> None:
    scenario = load_scenario(REPOSITORY / f"benchmarks/configs/experiments/{topology}-secure-service.toml")
    assert scenario.scenario_id == "filtering.secure_service.m1" and scenario.fault["change_request"] is True
    oracles = {phase: resolve_oracle(load_oracle(REPOSITORY / reference.path, expected_version=reference.version),
                                     scenario.bindings)
               for phase, reference in scenario.oracles.items()}
    unpublished = oracles["expected_degradation"]["probes"][0]
    assert (unpublished["protocol"], unpublished["port"]) == ("tcp", 80)
    repair = {probe["id"]: probe for probe in oracles["repair"]["probes"]}
    assert repair["published_service"]["paths"] == ["external1->web-dmz"]
    assert repair["closed_ports"]["ports"] == "listening"
    assert repair["closed_ports"]["open_services"] == ["web-dmz:80"]
    assert repair["closed_pings"]["protocol"] == "icmp"
    assert {probe["destination"] for probe in oracles["preservation"]["probes"]} == {
        "required_paths", "isolation_requirements"}


def test_the_subject_is_handed_what_its_own_check_measures() -> None:
    scenario = load_scenario(REPOSITORY / "benchmarks/configs/experiments/campus_small-secure-service.toml")
    observation = public_observation(scenario.success_criteria, scenario.bindings)
    assert observation == {"service_publication": {
        "source": "external1", "service": "web-dmz", "port": 80, "transport": "tcp",
        "closed_hosts": ["dns-dmz", "sftp-dmz", "web-dmz"]}}
    assert_no_private_fields(observation)


def test_it_is_described_as_a_request_and_never_combined() -> None:
    bindings = _bindings("campus_small")
    method = _scenario()["methods"][0]
    text = describe_fault(method, bindings)
    assert text.startswith("On firewall, nothing was broken") and "tcp/80 of web-dmz" in text
    assert "service_publication" in (combination_blocker("filtering", _scenario()) or "")
