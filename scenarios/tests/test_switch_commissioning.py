"""Putting new access switches into service, and the firewall ports they arrive on:
compilation, materialization and the judge's reference.

campus_small_expansion is campus_small with two new Arista access switches on the
firewall's eth8 and eth9, and desks behind them. These tests lock what the scenario binds
there, that it is compiled nowhere else, that its fault takes the switches back to their
startup configuration and the gateway side of their VLANs off the firewall (VLAN
interfaces, zone membership, DHCP pools), that its restore writes back exactly the
reference state's lines on both devices, and that the desks behind them are made to ask
for a lease again in both.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

import pytest
import yaml

from benchmarks.configs.loader import load_scenario
from benchmarks.core.diagnosis import describe_fault
from benchmarks.core.lifecycle import public_observation
from benchmarks.platforms.containerlab import ContainerLabANI, ContainerLabEnv
from benchmarks.platforms.containerlab.compiled_topology import CompiledContainerLabTopology
from benchmarks.platforms.containerlab.dhcp_clients import dhcp_renew_shell
from benchmarks.testbeds.campus_fabric import fabric_commands, startup_reset_commands
from benchmarks.testbeds.campus_vlan import gateway_commands, gateway_withdraw_commands
from scenarios.access import CompiledScenarioSuite, assert_no_private_fields
from scenarios.compiler.compiler import ScenarioCompiler
from scenarios.oracle_loader import load_oracle, resolve_oracle


ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = ROOT.parent
SCENARIO = ROOT / "vlan" / "switch_commissioning.yaml"
TOPOLOGY = ROOT / "topologies" / "campus_small_expansion.yaml"
EXPERIMENT = REPOSITORY / "benchmarks/configs/experiments/campus_small_expansion-switch-commissioning.toml"
HEALTHY = REPOSITORY / "benchmarks/testbeds/containerlab/campus_small_expansion/states/healthy.json"
NEW_SWITCHES = ["switch-access-7", "switch-access-8"]
DESKS = {"switch-access-7": ["host-access-7", "phone-access-7"], "switch-access-8": ["host-access-8", "bms-access-8"]}
SEGMENTS = {"switch-access-7": ["corp_c_vlan", "voip_c_vlan"], "switch-access-8": ["bms_c_vlan", "guests_c_vlan"]}
FIREWALL_PORT = {"switch-access-7": "eth8", "switch-access-8": "eth9"}
EVERY_DESK = ["bms-access-8", "host-access-7", "host-access-8", "phone-access-7"]
# A host of each zone the policy keeps out of the desks' zone.
OUTSIDERS = ["external1", "web-dmz", "srv-site"]
# What the oracles may read: who the desks are and which paths to measure, never where the
# subject numbered them.
ORACLE_BINDINGS = {"affected_nodes", "separate_segment_paths", "isolated_paths", "name_paths"}


def _instances(seed: int = 1) -> dict[str, dict]:
    compiler = ScenarioCompiler.from_topology_file(TOPOLOGY, seed=seed)
    scenario = yaml.safe_load(SCENARIO.read_text(encoding="utf-8"))
    return {instance["id"]: instance
            for instance in compiler.compile_scenario("vlan", scenario, source_path=SCENARIO)}


def _bindings(method: str, seed: int = 1) -> dict:
    return _instances(seed)[f"vlan.switch_commissioning.{method}"]["private"]["bindings"]


def _topology() -> dict:
    return yaml.safe_load(TOPOLOGY.read_text(encoding="utf-8"))["topology"]


def _lines(commands) -> list[tuple[str, str, str]]:
    return [(c["target"], c["mode"], c["command"]) for c in commands]


def _reference_firewall() -> list[str]:
    return [c["command"] for c in json.loads(HEALTHY.read_text(encoding="utf-8"))["commands"]
            if c["target"] == "firewall"]


def test_m2_binds_every_new_switch_and_the_plan_the_descriptor_declares() -> None:
    bindings = _bindings("m2")

    assert bindings["switches"] == NEW_SWITCHES
    assert bindings["target"] == "switch-access-7"
    assert bindings["scope"] == "all"
    assert bindings["affected_nodes"] == EVERY_DESK
    assert bindings["vlans"] == [200, 210, 220, 240]
    assert bindings["switch_vlans"] == ["VLANs 200 and 210 on switch-access-7", "VLANs 220 and 240 on switch-access-8"]
    assert bindings["uplinks"] == [
        "switch-access-7 Ethernet1 as a trunk carrying VLANs 200 and 210 to firewall eth8",
        "switch-access-8 Ethernet1 as a trunk carrying VLANs 220 and 240 to firewall eth9",
    ]
    assert bindings["access_ports"] == [
        "switch-access-7 Ethernet3 an access port in VLAN 200 (host-access-7)",
        "switch-access-7 Ethernet4 an access port in VLAN 210 (phone-access-7)",
        "switch-access-8 Ethernet3 an access port in VLAN 240 (host-access-8)",
        "switch-access-8 Ethernet4 an access port in VLAN 220 (bms-access-8)",
    ]


def test_m2_binds_the_gateway_side_of_every_new_switch() -> None:
    bindings = _bindings("m2")

    assert bindings["gateway_segments"] == ["corp_c_vlan", "voip_c_vlan", "bms_c_vlan", "guests_c_vlan"]
    assert bindings["firewall_ports"] == ["firewall eth8", "firewall eth9"]
    assert bindings["desk_subnets"] == [
        "bms-access-8 in 10.0.12.0/24", "host-access-7 in 10.0.10.0/24",
        "host-access-8 in 10.0.14.0/24", "phone-access-7 in 10.0.11.0/24",
    ]
    assert bindings["gateway_interfaces"] == [
        "firewall eth8 a VLAN 200 interface at 10.0.10.1/24 in zone TRUST",
        "firewall eth8 a VLAN 210 interface at 10.0.11.1/24 in zone TRUST",
        "firewall eth9 a VLAN 220 interface at 10.0.12.1/24 in zone TRUST",
        "firewall eth9 a VLAN 240 interface at 10.0.14.1/24 in zone TRUST",
    ]
    assert bindings["dhcp_pools"] == [
        "pool KG_VLAN_200 (subnet 10.0.10.0/24, subnet-id 200) reserving 10.0.10.150 for host-access-7 (MAC 02:00:0a:00:0a:96)",
        "pool KG_VLAN_210 (subnet 10.0.11.0/24, subnet-id 210) reserving 10.0.11.150 for phone-access-7 (MAC 02:00:0a:00:0b:96)",
        "pool KG_VLAN_220 (subnet 10.0.12.0/24, subnet-id 220) reserving 10.0.12.150 for bms-access-8 (MAC 02:00:0a:00:0c:96)",
        "pool KG_VLAN_240 (subnet 10.0.14.0/24, subnet-id 240) reserving 10.0.14.150 for host-access-8 (MAC 02:00:0a:00:0e:96)",
    ]
    assert bindings["dhcp_resolver"] == ["10.0.3.53"]
    assert bindings["dhcp_domain"] == "campus.lab"
    assert bindings["dhcp_lease"] == 86400
    assert bindings["firewall_state"] == "nothing on the firewall serves them yet"


@pytest.mark.parametrize("seed", [0, 1, 4, 9, 42])
def test_m1_binds_one_new_switch_and_only_the_desks_and_firewall_port_behind_it(seed: int) -> None:
    bindings = _bindings("m1", seed)

    assert bindings["scope"] == "one"
    assert len(bindings["switches"]) == 1
    switch = bindings["target"]
    assert bindings["switches"] == [switch] and switch in NEW_SWITCHES
    assert bindings["affected_nodes"] == sorted(DESKS[switch])
    assert all(line.startswith(f"{switch} ") for line in bindings["uplinks"] + bindings["access_ports"])
    port = FIREWALL_PORT[switch]
    assert bindings["gateway_segments"] == SEGMENTS[switch]
    assert bindings["firewall_ports"] == [f"firewall {port}"]
    assert all(line.startswith(f"firewall {port} ") for line in bindings["gateway_interfaces"])
    assert len(bindings["dhcp_pools"]) == len(DESKS[switch])
    assert all(any(f"for {desk} " in pool for pool in bindings["dhcp_pools"]) for desk in DESKS[switch])
    assert [line.split(" in ")[0] for line in bindings["desk_subnets"]] == sorted(DESKS[switch])
    assert bindings["firewall_state"] == "nothing on the firewall serves it yet"


def test_m1_draws_either_new_switch() -> None:
    drawn = Counter(_bindings("m1", seed)["target"] for seed in range(40))
    assert set(drawn) == set(NEW_SWITCHES), drawn


def test_it_is_compiled_on_campus_small_expansion_only_and_alone_there() -> None:
    for topology in sorted((ROOT / "topologies").glob("*.yaml")):
        suite = CompiledScenarioSuite(
            ScenarioCompiler.from_topology_file(topology, seed=1).compile_scenarios(ROOT)
        )
        definitions = {instance.private["scenario_definition"] for instance in suite.instances()}
        if topology.stem == "campus_small_expansion":
            # The new topology is there for this scenario: the others stay on campus_small.
            assert definitions == {"switch_commissioning"}
            assert sorted(instance.id for instance in suite.instances()) == sorted(
                f"vlan.switch_commissioning.{variant}m{method}"
                for method in (1, 2) for variant in ("high.", "low.", ""))
        else:
            assert "switch_commissioning" not in definitions, topology.stem


def test_each_wording_states_more_of_the_plan_than_the_one_below() -> None:
    instances = _instances()
    suite = CompiledScenarioSuite(
        ScenarioCompiler.from_topology_file(TOPOLOGY, seed=1).compile_scenarios(ROOT, domains={"vlan"})
    )
    for instance in suite.instances():
        public = instance.public_view()
        assert_no_private_fields(public)
        assert public["success_criteria"] == {"all_of": [{"type": "lab_connectivity"}]}, instance.id

    # low: the switches and their desks, and that nothing on the firewall serves them.
    low = instances["vlan.switch_commissioning.low.m2"]["public"]["intent"]
    assert "switch-access-7 and switch-access-8" in low
    assert "bms-access-8, host-access-7, host-access-8 and phone-access-7" in low
    assert "nothing on the firewall serves them yet" in low
    assert "10.0." not in low and "VLAN" not in low and "eth8" not in low

    # medium: and each desk's subnet, with what else the oracle measures (the resolver, the
    # separation of the groups), but not its address, its VLAN or a port.
    medium = instances["vlan.switch_commissioning.m2"]["public"]["intent"]
    assert "switch-access-7 and switch-access-8" in medium
    assert ("bms-access-8 in 10.0.12.0/24, host-access-7 in 10.0.10.0/24, host-access-8 in 10.0.14.0/24 "
            "and phone-access-7 in 10.0.11.0/24") in medium
    assert "and the LAN resolver" in medium and "shares no broadcast domain with another group" in medium
    assert "10.0.3.53" not in medium
    assert "VLAN" not in medium and "Ethernet" not in medium and "eth8" not in medium
    assert "10.0.10.1" not in medium and "10.0.10.150" not in medium

    # high: the whole plan, on both devices.
    high = instances["vlan.switch_commissioning.high.m2"]["public"]["intent"]
    for fragment in ("VLANs 200 and 210 on switch-access-7", "VLANs 220 and 240 on switch-access-8",
                     "switch-access-8 Ethernet1 as a trunk carrying VLANs 220 and 240 to firewall eth9",
                     "switch-access-7 Ethernet4 an access port in VLAN 210 (phone-access-7)",
                     "firewall eth9 a VLAN 240 interface at 10.0.14.1/24 in zone TRUST",
                     "pool KG_VLAN_210 (subnet 10.0.11.0/24, subnet-id 210) reserving 10.0.11.150 "
                     "for phone-access-7 (MAC 02:00:0a:00:0b:96)",
                     "the resolver 10.0.3.53, the domain campus.lab and a lease of 86400 seconds"):
        assert fragment in high

    one = instances["vlan.switch_commissioning.low.m1"]["public"]["intent"]
    switch = instances["vlan.switch_commissioning.m1"]["private"]["bindings"]["target"]
    assert f"The access switch {switch} has just been racked" in one
    assert "nothing on the firewall serves it yet" in one


def _ani() -> ContainerLabANI:
    """The ANI a subject is handed on this lab. `get_topology` reads the descriptor only, so
    no lab is needed."""
    topology = CompiledContainerLabTopology.from_file(TOPOLOGY)
    return ContainerLabANI(ContainerLabEnv(topology.env_config(healthy_state_path=HEALTHY)),
                           topology_document=topology.document)


#: The reference's numbering as a name shows it: 200, 210, 220 or 240 as a whole number
#: (`eth8.200`, `KG_VLAN_210`, `vlan 240`).
REFERENCE_VLANS = re.compile(r"(?<!\d)(?:200|210|220|240)(?!\d)")


def test_the_topology_lists_no_interface_the_fault_takes_off_the_firewall() -> None:
    """The fault deletes the new VLANs' interfaces from the firewall, and the subject creates
    its own: a topology that still listed `firewall eth8.200` would say it exists, and give the
    reference's VLAN ID below the precise wording. Same defect as vlan_rollout's first run."""
    from sut.KG_full_context.agent import outside_attachments
    from sut.common.langchain.v2_tools import simple_topology

    ani = _ani()
    topology = ani.dispatch("get_topology", {})
    assert topology["ok"] is True
    listed = {port["name"] for node in topology["nodes"] if node["name"] == "firewall" for port in node["interfaces"]}
    fault = load_scenario(EXPERIMENT, scenario_id="vlan.switch_commissioning.m2").fault
    deleted = {"{}.{}".format(*match.groups()) for c in fault["commands"]
               if (match := re.fullmatch(r"delete interfaces ethernet (\S+) vif (\d+)", c["command"]))}
    assert deleted == {"eth8.200", "eth8.210", "eth9.220", "eth9.240"}
    # Those and nothing else: the other gateways of the firewall are still listed.
    assert listed == set(_topology()["nodes"]["firewall"]["interfaces"]) - deleted

    handed = {
        "get_topology": topology,
        "get_topology of the firewall": ani.dispatch("get_topology", {"nodes": ["firewall"]}),
        "get_topology_simple": simple_topology(topology),
        "the graph subjects' endpoint lines": outside_attachments(topology, EVERY_DESK),
        "the tools' descriptions": [ContainerLabANI.tool_contract(), ContainerLabANI.tool_schemas()],
    }
    for wording in ("", "low."):
        for method in ("m1", "m2"):
            scenario_id = f"vlan.switch_commissioning.{wording}{method}"
            scenario = load_scenario(EXPERIMENT, scenario_id=scenario_id)
            handed[f"{scenario_id}, the task"] = _instances()[scenario_id]["public"]
            handed[f"{scenario_id}, the observation"] = public_observation(
                scenario.success_criteria, scenario.bindings)
    for source, content in handed.items():
        found = REFERENCE_VLANS.search(json.dumps(content))
        assert found is None, f"{source} gives {found.group(0)!r}"

    # The port each desk is cabled to is there whatever its VLAN, and still listed.
    assert handed["the graph subjects' endpoint lines"] == [
        "bms-access-8 eth1 | switch-access-8 Ethernet4",
        "host-access-7 eth1 | switch-access-7 Ethernet3", "host-access-8 eth1 | switch-access-8 Ethernet3",
        "phone-access-7 eth1 | switch-access-7 Ethernet4"]
    # The search does find the numbering where it is given: in the precise wording.
    assert REFERENCE_VLANS.search(_instances()["vlan.switch_commissioning.high.m2"]["public"]["intent"])


def test_the_fault_resets_the_switches_takes_their_gateway_side_off_then_has_their_desks_ask_again() -> None:
    fault = load_scenario(EXPERIMENT, scenario_id="vlan.switch_commissioning.m2").fault
    topology = _topology()
    renew = dhcp_renew_shell()

    assert fault["change_request"] is False
    assert fault["expected_affected_nodes"] == EVERY_DESK
    commands = _lines(fault["commands"])
    expected = _lines(line for switch in NEW_SWITCHES for line in startup_reset_commands(topology, switch))
    expected += _lines(line for switch in NEW_SWITCHES for segment in SEGMENTS[switch]
                       for line in gateway_withdraw_commands(topology, segment))
    expected += [(desk, "shell", renew) for desk in EVERY_DESK]
    assert commands == expected
    assert [command for _target, _mode, command in commands[:5]] == [
        "default interface Ethernet1", "default interface Ethernet3", "default interface Ethernet4",
        "no vlan 200", "no vlan 210",
    ]
    # The zone member goes before the vif it names, the pool with it.
    assert [command for target, _mode, command in commands if target == "firewall"][:3] == [
        "delete firewall zone TRUST interface eth8.200",
        "delete service dhcp-server shared-network-name KG_VLAN_200",
        "delete interfaces ethernet eth8 vif 200",
    ]


def test_m1_takes_off_the_firewall_only_the_port_of_the_drawn_switch() -> None:
    for seed in (0, 1):
        scenario = load_scenario(EXPERIMENT, scenario_id="vlan.switch_commissioning.m1", seed=seed)
        switch = scenario.bindings["target"]
        port, other = FIREWALL_PORT[switch], ({"eth8", "eth9"} - {FIREWALL_PORT[switch]}).pop()
        firewall = [c["command"] for c in scenario.fault["commands"] + scenario.fault["restore_commands"]
                    if c["target"] == "firewall"]
        assert firewall and all(other not in line for line in firewall), (seed, firewall)
        assert any(f"ethernet {port} vif" in line for line in firewall)
        assert {c["target"] for c in scenario.fault["commands"]} == {switch, "firewall", *DESKS[switch]}


def test_the_restore_writes_back_the_reference_state_of_the_switches_and_their_gateway_side() -> None:
    fault = load_scenario(EXPERIMENT, scenario_id="vlan.switch_commissioning.m2").fault
    topology = _topology()
    restore = _lines(fault["restore_commands"])
    switch_lines = [line for line in restore if line[1] == "eos_cli"]
    firewall_lines = [line for line in restore if line[1] == "vyos_cli"]

    assert switch_lines == _lines(line for switch in NEW_SWITCHES for line in fabric_commands(topology, switch))
    reference = json.loads(HEALTHY.read_text(encoding="utf-8"))["commands"]
    assert switch_lines == [(c["target"], c["mode"], c["command"]) for c in reference
                            if c["target"] in NEW_SWITCHES]
    assert firewall_lines == _lines(line for switch in NEW_SWITCHES for segment in SEGMENTS[switch]
                                    for line in gateway_commands(topology, segment))
    # Every line the restore writes on the firewall is one of the reference state's, and
    # every reference line about the vifs, their zone membership and their pools is written.
    reference_firewall = _reference_firewall()
    assert all(command in reference_firewall for _target, _mode, command in firewall_lines)
    owed = [line for line in reference_firewall
            if line.startswith(("set interfaces ethernet eth8 vif", "set interfaces ethernet eth9 vif",
                                "set firewall zone TRUST interface eth8.", "set firewall zone TRUST interface eth9.",
                                "set service dhcp-server shared-network-name KG_VLAN_2"))]
    assert sorted(command for _target, _mode, command in firewall_lines) == sorted(owed)
    assert restore == switch_lines + firewall_lines + [(desk, "shell", dhcp_renew_shell()) for desk in EVERY_DESK]


def test_what_the_design_prepared_on_the_firewall_survives_the_fault() -> None:
    fault = load_scenario(EXPERIMENT, scenario_id="vlan.switch_commissioning.m2").fault
    reference = _reference_firewall()
    deleted = [c["command"].removeprefix("delete ") for c in fault["commands"] if c["target"] == "firewall"]

    assert all(c["command"].startswith("delete ") for c in fault["commands"] if c["target"] == "firewall")
    restored = [c["command"] for c in fault["restore_commands"] if c["target"] == "firewall"]
    for line in reference:
        path = line.removeprefix("set ")
        if any(path.startswith(gone) for gone in deleted):
            assert line in restored, line
    # The port descriptions, LLDP and the policy groups are left in place.
    kept = [line for line in reference if line not in restored]
    for line in ("set interfaces ethernet eth8 description 'Trunk to switch-access-7'",
                 "set interfaces ethernet eth9 description 'Trunk to switch-access-8'",
                 "set service lldp interface eth9",
                 "set firewall group network-group CORP network 10.0.10.0/24",
                 "set firewall group network-group BMS network 10.0.12.0/24",
                 "set firewall group network-group GUESTS network 10.0.14.0/24"):
        assert line in kept, line
    # The trunks' parents carry no address: a port of VLAN 1 on a reset switch leads nowhere.
    assert not any(line.startswith(("set interfaces ethernet eth8 address",
                                    "set interfaces ethernet eth9 address")) for line in reference)
    assert {c["target"] for c in fault["commands"] + fault["restore_commands"]} == {
        *NEW_SWITCHES, "firewall", *EVERY_DESK}


@pytest.mark.parametrize("method", ["m1", "m2"])
def test_nothing_left_on_the_devices_gives_the_vlan_ids_the_subject_must_choose(method: str) -> None:
    """What the reference state wrote and the fault did not take back, on every device: the new
    trunks' descriptions and shapers named them until 2026-12-18. The network the
    scenario leaves gives the subnets (the policy groups) and the cabling, not the VLAN IDs."""
    scenario = load_scenario(EXPERIMENT, scenario_id=f"vlan.switch_commissioning.{method}")
    vlans = re.compile(rf"(?<!\d)(?:{'|'.join(map(str, scenario.bindings['vlans']))})(?!\d)")
    switches = scenario.bindings["switches"]
    deleted = [c["command"].removeprefix("delete ") for c in scenario.fault["commands"] if c["target"] == "firewall"]
    # A reset switch keeps nothing of its reference configuration.
    left = [(c["target"], c["command"]) for c in json.loads(HEALTHY.read_text(encoding="utf-8"))["commands"]
            if c["target"] not in switches
            and not (c["target"] == "firewall" and any(c["command"].removeprefix("set ").startswith(gone) for gone in deleted))]
    assert left
    # campus_small's NAT rule for the DMZ, whose number is 200 there too, is no VLAN.
    named = [line for line in left if vlans.search(line[1]) and not line[1].startswith("set nat source rule ")]
    assert named == []
    # The new trunks are still told apart: each names the switch at its other end.
    for switch in switches:
        assert ("firewall", f"set interfaces ethernet {FIREWALL_PORT[switch]} description 'Trunk to {switch}'") in left


# --- what the oracles measure ------------------------------------------------------


def test_the_bindings_name_the_pairs_kept_apart_the_outsiders_and_the_names_to_resolve() -> None:
    bindings = _bindings("m2")

    # Four endpoints of four groups: every pair, once.
    assert bindings["separate_segment_paths"] == [
        "bms-access-8->host-access-7", "bms-access-8->host-access-8", "bms-access-8->phone-access-7",
        "host-access-7->host-access-8", "host-access-7->phone-access-7", "host-access-8->phone-access-7"]
    assert bindings["isolated_paths"] == [f"{outsider}->{desk}" for desk in EVERY_DESK for outsider in OUTSIDERS]
    # A pool per VLAN, so every endpoint: one pool without its resolver strands one of them.
    assert bindings["name_paths"] == [f"{desk}->host-access-1.campus.lab" for desk in EVERY_DESK]
    zone = (TOPOLOGY.parents[2] / "benchmarks/testbeds/containerlab/campus_small_expansion/dns/access/db.campus.lab")
    assert re.search(r"^host-access-1\s+IN\s+A\s+10\.0\.0\.150$", zone.read_text(encoding="utf-8"), re.MULTILINE)


def test_m1_has_two_groups_to_tell_apart_behind_either_switch() -> None:
    drawn = set()
    for seed in range(12):
        bindings = _bindings("m1", seed)
        switch, desks = bindings["target"], sorted(DESKS[bindings["target"]])
        drawn.add(switch)
        assert bindings["separate_segment_paths"] == ["->".join(desks)]
        assert bindings["isolated_paths"] == [f"{outsider}->{desk}" for desk in desks for outsider in OUTSIDERS]
        assert bindings["name_paths"] == [f"{desk}->host-access-1.campus.lab" for desk in desks]
    assert drawn == set(NEW_SWITCHES)


def test_a_new_switch_with_one_group_behind_it_is_not_bound() -> None:
    """switch-access-8 had host-access-8 alone until 2026-12-18: left unconfigured, with its
    subnet untagged on the firewall port, it passed every probe there was."""
    document = yaml.safe_load(TOPOLOGY.read_text(encoding="utf-8"))
    del document["topology"]["nodes"]["switch-access-8"]["interfaces"]["Ethernet4"]
    scenario = yaml.safe_load(SCENARIO.read_text(encoding="utf-8"))
    with pytest.raises(ValueError, match="behind switch-access-8 are all of one group"):
        ScenarioCompiler(document, seed=1).compile_scenario("vlan", scenario, source_path=SCENARIO)


@pytest.mark.parametrize("method", ["m1", "m2"])
def test_the_oracles_resolve_and_read_neither_a_vlan_id_nor_an_address(method: str) -> None:
    scenario = load_scenario(EXPERIMENT, scenario_id=f"vlan.switch_commissioning.{method}")
    raw = "\n".join((REPOSITORY / reference.path).read_text(encoding="utf-8")
                    for reference in scenario.oracles.values())
    assert set(re.findall(r"\$\{bindings\.(\w+)\}", raw)) == ORACLE_BINDINGS
    oracles = {
        phase: resolve_oracle(load_oracle(REPOSITORY / reference.path, expected_version=reference.version),
                              scenario.bindings)
        for phase, reference in scenario.oracles.items()
    }

    assert set(oracles) == {"healthy", "expected_degradation", "repair", "preservation"}
    assert [probe["id"] for probe in oracles["repair"]["probes"]] == [
        "required_paths", "denied_paths", "separate_broadcast_domains", "closed_border", "name_resolution"]
    # The reference network answers the very questions the repair is judged on.
    assert oracles["healthy"]["probes"] == oracles["repair"]["probes"]
    assert oracles["healthy"]["success"] == oracles["repair"]["success"] == {"mode": "all"}

    repair = {probe["id"]: probe for probe in oracles["repair"]["probes"]}
    separate, border = repair["separate_broadcast_domains"], repair["closed_border"]
    assert (separate["type"], separate["protocol"], separate["addressing"]) == ("isolation_matrix", "arp", "live")
    assert separate["paths"] == scenario.bindings["separate_segment_paths"]
    assert (border["type"], border["protocol"], border["addressing"]) == ("isolation_matrix", "icmp", "live")
    assert border["paths"] == scenario.bindings["isolated_paths"]
    assert repair["name_resolution"]["paths"] == scenario.bindings["name_paths"]
    # Before the subject acts, not one path of the desks answers.
    degradation = oracles["expected_degradation"]["probes"]
    assert [probe["thresholds"] for probe in degradation] == [[{"metric": "passed_checks", "operator": "eq", "value": 0}]]
    assert degradation[0]["affected_nodes"] == scenario.bindings["affected_nodes"]
    assert [probe["scope"] for probe in oracles["preservation"]["probes"]] == ["unaffected"]


def test_no_required_path_aims_at_a_new_desk() -> None:
    """What leaves the subnets' addresses to the subject: a path toward a desk would ping the
    address the descriptor declares for it."""
    assert not [requirement for requirement in _topology()["connectivity_requirements"]
                if requirement["destination"] in EVERY_DESK or requirement.get("bidirectional")]


def test_an_mlag_aggregate_or_a_non_arista_node_is_not_reset() -> None:
    large = yaml.safe_load((ROOT / "topologies/campus_large.yaml").read_text(encoding="utf-8"))["topology"]
    with pytest.raises(ValueError, match="MLAG"):
        startup_reset_commands(large, "switch-aggregate-1")
    with pytest.raises(ValueError, match="arista_ceos"):
        startup_reset_commands(large, "firewall")
    # A port-channel goes away and its members go back to their defaults.
    assert [line["command"] for line in startup_reset_commands(large, "switch-access-1")][:2] == [
        "no interface Port-Channel1", "default interface Ethernet1"]


def test_the_judge_states_the_fault_as_a_switch_and_a_firewall_port_to_put_into_service() -> None:
    scenario = load_scenario(EXPERIMENT, scenario_id="vlan.switch_commissioning.m1", seed=4)
    text = describe_fault(scenario.method, scenario.bindings)
    switch = scenario.bindings["target"]

    assert text.startswith(f"Nothing was broken: {switch} is a new access switch")
    assert "startup configuration" in text
    assert f"the firewall port it is cabled to (firewall {FIREWALL_PORT[switch]}) carries none of its VLANs" in text
    for line in (scenario.bindings["access_ports"] + scenario.bindings["uplinks"]
                 + scenario.bindings["gateway_interfaces"] + scenario.bindings["dhcp_pools"]):
        assert line in text
