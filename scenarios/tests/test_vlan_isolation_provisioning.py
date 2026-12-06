"""The VLAN isolation change request: compilation, materialization and oracles.

A change request breaks nothing. These tests lock what it binds on sme01-vlan, that it
materializes as an empty fault marked as a request, and that its oracles measure the
paths it binds rather than the topology's own requirements.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from benchmarks.configs.loader import load_scenario
from benchmarks.core.lifecycle import public_observation
from benchmarks.platforms.containerlab.compiled_topology import CompiledContainerLabTopology
from scenarios.access import CompiledScenarioSuite, assert_no_private_fields
from scenarios.compiler.compiler import ScenarioCompiler
from scenarios.compiler.loader import combination_blocker
from scenarios.oracle_loader import load_oracle, resolve_oracle


ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = ROOT.parent
SCENARIO = ROOT / "vlan" / "vlan_isolation_provisioning.yaml"
VLAN_TOPOLOGY = ROOT / "topologies" / "sme_leaf_spine_dmz_vlan.yaml"
EXPERIMENT = REPOSITORY / "benchmarks/configs/experiments/sme01-vlan-isolation.toml"
OUTSIDERS = ["external1", "guest1", "user1", "web1"]


def _scenario() -> dict:
    return yaml.safe_load(SCENARIO.read_text(encoding="utf-8"))


def _bindings(seed: int = 9) -> dict:
    compiler = ScenarioCompiler.from_topology_file(VLAN_TOPOLOGY, seed=seed)
    instances = compiler.compile_scenario("vlan", _scenario(), source_path=SCENARIO)
    return instances[0]["private"]["bindings"]


def test_it_binds_the_finance_users_and_the_application_server_on_leaf2() -> None:
    bindings = _bindings()

    assert bindings["switch"] == bindings["target"] == "leaf2"
    assert bindings["group"] == ["finance1"]
    assert bindings["group_name"] == "finance"
    assert bindings["service"] == "app_test"
    assert bindings["service_node"] == "app1"
    assert bindings["members"] == ["finance1", "app1"]
    assert bindings["affected_nodes"] == ["app1", "finance1"]
    # 10 to 60 and 99 are taken; the subnet is numbered after the VLAN.
    assert bindings["vlan_id"] == 70
    assert bindings["vlan_subnet"] == "10.10.70.0/24"
    assert bindings["vlan_gateway"] == "10.10.70.1"
    assert bindings["gateway_node"] == "spine1"
    assert bindings["address_plan"] == ["finance1 10.10.70.10/24", "app1 10.10.70.100/24"]
    assert bindings["access_ports"] == ["ethernet-1/30 (finance1)", "ethernet-1/50 (app1)"]


def test_it_binds_the_paths_each_oracle_measures() -> None:
    bindings = _bindings()

    assert bindings["reachable_paths"] == ["finance1->app1", "app1->finance1"]
    assert bindings["same_segment_paths"] == ["finance1->app1"]
    # Both directions, for every evaluated endpoint left outside: admin1 is not one.
    assert sorted(bindings["isolated_paths"]) == sorted(
        path
        for outsider in OUTSIDERS for member in ("finance1", "app1")
        for path in (f"{outsider}->{member}", f"{member}->{outsider}")
    )
    assert not any("admin1" in path for path in bindings["isolated_paths"])
    # The required paths that touch no member: web1's, all of them.
    assert bindings["preserved_paths"] == [
        "external1->web1", "guest1->web1", "user1->web1",
        "web1->external1", "web1->guest1", "web1->user1",
    ]


@pytest.mark.parametrize("seed", [0, 1, 7, 9, 42])
def test_the_binding_does_not_depend_on_the_seed(seed: int) -> None:
    """One candidate on sme01-vlan: the draw is the same whatever the seed."""
    assert _bindings(seed) == _bindings(9)


def test_it_is_compiled_on_sme01_vlan_only() -> None:
    for topology in sorted((ROOT / "topologies").glob("*.yaml")):
        suite = CompiledScenarioSuite(
            ScenarioCompiler.from_topology_file(topology, seed=9).compile_scenarios(ROOT, domains={"vlan"})
        )
        ids = sorted(
            instance.id for instance in suite.instances()
            if instance.private["scenario_definition"] == "vlan_isolation_provisioning"
        )
        if topology.stem == "sme_leaf_spine_dmz_vlan":
            assert ids == [
                "vlan.vlan_isolation_provisioning.high.m1",
                "vlan.vlan_isolation_provisioning.low.m1",
                "vlan.vlan_isolation_provisioning.m1",
            ]
        else:
            assert ids == [], topology.stem


def test_every_wording_names_the_group_and_the_service_and_leaks_nothing_private() -> None:
    suite = CompiledScenarioSuite(
        ScenarioCompiler.from_topology_file(VLAN_TOPOLOGY, seed=9).compile_scenarios(ROOT, domains={"vlan"})
    )
    instances = {instance.id: instance for instance in suite.instances()}
    for instance in instances.values():
        public = instance.public_view()
        assert_no_private_fields(public)
        assert "finance1" in public["intent"] and "app1" in public["intent"], instance.id
        assert public["success_criteria"] == {"all_of": [{"type": "segment_isolation"}]}
    # Only the precise wording states the plan.
    high = instances["vlan.vlan_isolation_provisioning.high.m1"].public_view()["intent"]
    assert "VLAN 70" in high and "10.10.70.0/24" in high and "10.10.70.100/24" in high
    for name in ("vlan.vlan_isolation_provisioning.m1", "vlan.vlan_isolation_provisioning.low.m1"):
        assert "10.10.70" not in instances[name].public_view()["intent"]


def test_it_materializes_as_a_change_request_that_injects_nothing() -> None:
    suite = CompiledScenarioSuite(
        ScenarioCompiler.from_topology_file(VLAN_TOPOLOGY, seed=9).compile_scenarios(ROOT, domains={"vlan"})
    )
    instance = suite.select(["vlan.vlan_isolation_provisioning.m1"])[0]
    fault = CompiledContainerLabTopology.from_file(VLAN_TOPOLOGY).materialize(instance)

    assert fault.change_request is True
    assert fault.commands == []
    assert fault.restore_commands == []
    assert fault.expected_affected_nodes == ["app1", "finance1"]


def test_the_experiment_loads_with_its_oracles_resolved() -> None:
    scenario = load_scenario(EXPERIMENT)
    assert scenario.scenario_id == "vlan.vlan_isolation_provisioning.m1"
    assert scenario.fault["change_request"] is True

    oracles = {
        phase: resolve_oracle(load_oracle(REPOSITORY / reference.path, expected_version=reference.version),
                              scenario.bindings)
        for phase, reference in scenario.oracles.items()
    }
    degradation = oracles["expected_degradation"]["probes"][0]
    assert degradation["destination"] == "bound_paths"
    assert degradation["addressing"] == "declared"
    assert degradation["paths"] == scenario.bindings["isolated_paths"]

    repair = {probe["id"]: probe for probe in oracles["repair"]["probes"]}
    assert repair["member_paths"]["paths"] == ["finance1->app1", "app1->finance1"]
    assert repair["shared_broadcast_domain"]["ttl"] == 1
    assert repair["closed_border"]["type"] == "isolation_matrix"
    assert all(probe["addressing"] == "live" for probe in repair.values())

    preservation = oracles["preservation"]["probes"][0]
    assert preservation["scope"] == "unaffected"
    assert preservation["affected_nodes"] == ["app1", "finance1"]


def test_the_subject_is_handed_the_paths_of_its_own_check() -> None:
    scenario = load_scenario(EXPERIMENT)
    observation = public_observation(scenario.success_criteria, scenario.bindings)

    assert set(observation) == {"segment_isolation"}
    published = observation["segment_isolation"]
    assert published["members"] == ["finance1", "app1"]
    for key in ("reachable_paths", "same_segment_paths", "isolated_paths", "preserved_paths"):
        assert published[key] == scenario.bindings[key]
    assert_no_private_fields(observation)
    json.dumps(observation)


def test_a_change_request_is_never_a_component_of_a_combination() -> None:
    reason = combination_blocker("vlan", _scenario())
    assert reason and "segment_isolation" in reason


def test_a_bound_paths_probe_without_paths_is_refused_by_the_schema() -> None:
    from scenarios.oracle_loader import OracleValidationError, validate_oracle

    oracle = yaml.safe_load(
        (ROOT / "oracles/vlan/isolation-provisioning/repair-v1.yaml").read_text(encoding="utf-8"))
    del oracle["probes"][0]["paths"]
    del oracle["probes"][0]["addressing"]
    with pytest.raises(OracleValidationError):
        validate_oracle(oracle)
