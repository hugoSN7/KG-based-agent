"""Rolling a new VLAN out to every switch: compilation, materialization and the judge's
reference.

campus_medium_iot is campus_medium with a fifth access VLAN, 170, for four IoT devices, one
behind each access switch, gatewayed on the firewall's bond0.170 in zone TRUST and served by
the firewall's DHCP service. The reference state holds all of it; the fault takes it away
from every switch and from the firewall. These tests lock what the scenario binds there,
that it is compiled nowhere else, that its fault withdraws every line of the VLAN the
reference state holds and its restore writes them back, and that its oracles read neither
the VLAN ID nor the subnet: the subject may create the VLAN under any of them.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import yaml

from benchmarks.configs.loader import load_scenario
from benchmarks.core.diagnosis import describe_fault
from benchmarks.core.lifecycle import public_observation
from benchmarks.platforms.containerlab import ContainerLabANI, ContainerLabEnv
from benchmarks.platforms.containerlab.compiled_topology import CompiledContainerLabTopology
from benchmarks.platforms.containerlab.dhcp_clients import dhcp_renew_shell
from benchmarks.testbeds import campus_vlan
from benchmarks.testbeds.campus_fabric import access_port_lines
from scenarios.access import CompiledScenarioSuite, assert_no_private_fields
from scenarios.compiler.compiler import ScenarioCompiler
from scenarios.oracle_loader import load_oracle, resolve_oracle


ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = ROOT.parent
SCENARIO = ROOT / "vlan" / "vlan_rollout.yaml"
TOPOLOGY = ROOT / "topologies" / "campus_medium_iot.yaml"
EXPERIMENT = REPOSITORY / "benchmarks/configs/experiments/campus_medium_iot-vlan-rollout.toml"
HEALTHY = REPOSITORY / "benchmarks/testbeds/containerlab/campus_medium_iot/states/healthy.json"
SEGMENT = "iot_vlan"
DEVICES = ["iot-access-1", "iot-access-2", "iot-access-3", "iot-access-4"]
ACCESS_SWITCHES = ["switch-access-1", "switch-access-2", "switch-access-3", "switch-access-4"]
SWITCHES = [*ACCESS_SWITCHES, "switch-aggregate-1", "switch-aggregate-2"]
# What the oracles may read: who the devices are and which paths to measure, never where
# the subject numbered them.
ORACLE_BINDINGS = {"affected_nodes", "same_segment_paths", "isolated_paths", "probe_source", "probe_name"}


def _instances(seed: int = 1) -> dict[str, dict]:
    compiler = ScenarioCompiler.from_topology_file(TOPOLOGY, seed=seed)
    scenario = yaml.safe_load(SCENARIO.read_text(encoding="utf-8"))
    return {instance["id"]: instance
            for instance in compiler.compile_scenario("vlan", scenario, source_path=SCENARIO)}


def _bindings(seed: int = 1) -> dict:
    return _instances(seed)["vlan.vlan_rollout.m1"]["private"]["bindings"]


def _topology() -> dict:
    return yaml.safe_load(TOPOLOGY.read_text(encoding="utf-8"))["topology"]


def _reference() -> list[tuple[str, str, str]]:
    return [(c["target"], c["mode"], c["command"])
            for c in json.loads(HEALTHY.read_text(encoding="utf-8"))["commands"]]


def _lines(commands: list[dict]) -> list[tuple[str, str, str]]:
    return [(c["target"], c["mode"], c["command"]) for c in commands]


def _switch_blocks(reference: list[tuple[str, str, str]], switch: str) -> dict[str, list[str]]:
    """The reference state's lines of one switch, under the `interface X` or `vlan N`
    header that opens their block."""
    blocks: dict[str, list[str]] = {}
    header = ""
    for target, mode, command in reference:
        if target != switch or mode != "eos_cli":
            continue
        if command.startswith(("interface ", "vlan ")):
            header = command
            blocks.setdefault(header, [])
        else:
            blocks.setdefault(header, []).append(command)
    return blocks


def _carries(lines: list[str], vlan: int) -> bool:
    for line in lines:
        match = re.fullmatch(r"switchport trunk allowed vlan (\S+)", line)
        if match and str(vlan) in match.group(1).split(","):
            return True
    return False


# --- the bindings ---------------------------------------------------------------

def test_it_binds_the_vlan_on_every_switch_its_gateway_and_its_devices() -> None:
    bindings = _bindings()

    assert bindings["target"] == bindings["gateway_node"] == "firewall"
    assert (bindings["vlan_segment"], bindings["vlan_id"]) == (SEGMENT, 170)
    assert (bindings["vlan_subnet"], bindings["vlan_gateway"]) == ("10.0.7.0/24", "10.0.7.1/24")
    assert (bindings["gateway_interface"], bindings["zone"], bindings["group_name"]) == ("bond0.170", "TRUST", "IOT")
    assert bindings["switches"] == SWITCHES
    assert bindings["affected_nodes"] == DEVICES
    assert bindings["access_ports"] == [f"{switch} Ethernet5 ({device})"
                                        for switch, device in zip(ACCESS_SWITCHES, DEVICES)]
    # Every uplink of an access switch, and both ends of each on the MLAG pair, with the
    # trunk to the firewall; the peer-link has no allowed list and carries every VLAN already.
    assert bindings["trunks"] == [
        *(f"{switch} Port-Channel1" for switch in ACCESS_SWITCHES),
        *(f"switch-aggregate-{pair} Port-Channel{n}" for pair in (1, 2) for n in range(1, 6)),
    ]
    assert bindings["dhcp_pools"] == ["KG_VLAN_170"]
    assert (bindings["resolver"], bindings["domain_name"]) == ("10.0.3.53", "campus.lab")
    assert bindings["reservations"][0] == "iot-access-1 (02:00:0a:00:07:97) at 10.0.7.151"
    assert bindings["reach_targets"] == ["dns-access-4", "external1", "web-dmz"]


def test_it_binds_one_broadcast_domain_and_a_closed_border_around_it() -> None:
    bindings = _bindings()

    assert bindings["same_segment_paths"] == [f"{a}->{b}" for a in DEVICES for b in DEVICES if a != b]
    # One host per foreign zone the policy keeps out of TRUST, and one desk of another
    # group of TRUST, both ways.
    assert bindings["isolated_paths"] == [
        path for device in DEVICES for path in (
            f"external1->{device}", f"web-dmz->{device}", f"srv-site->{device}",
            f"host-access-1->{device}", f"{device}->host-access-1")
    ]
    assert (bindings["probe_source"], bindings["probe_name"]) == ("iot-access-1", "host-access-1.campus.lab")


@pytest.mark.parametrize("seed", [0, 4, 42])
def test_it_draws_nothing(seed: int) -> None:
    assert _bindings(seed) == _bindings(1)


def test_the_devices_are_sources_only_so_their_numbering_is_free() -> None:
    """What lets the oracles ignore the VLAN ID and the subnet: no required path, no
    isolation requirement and no DNS record ends at a device, so no probe reads a device's
    declared address."""
    topology = _topology()

    for requirement in topology["connectivity_requirements"]:
        assert requirement["destination"] not in DEVICES, requirement
        if requirement["source"] in DEVICES:
            assert requirement.get("bidirectional") is False, requirement
    for requirement in topology.get("isolation_requirements") or []:
        assert not {requirement["source"], requirement["destination"]} & set(DEVICES), requirement
    zones = [service for service in topology["services"].values() if service.get("application") == "dns"]
    assert zones, "no DNS zone to check"
    for service in zones:
        assert not set(service.get("hosts") or []) & set(DEVICES), service["zone"]
        assert service.get("probe_record") not in DEVICES, service["zone"]
    # The zone files are rendered from the descriptor: none holds a device.
    zone_dir = REPOSITORY / "benchmarks/testbeds/containerlab/campus_medium_iot/dns"
    zone_files = sorted(zone_dir.rglob("db.*"))
    assert zone_files and not any(device in path.read_text(encoding="utf-8")
                                  for path in zone_files for device in DEVICES)


def test_the_binder_refuses_a_vlan_a_switch_carries_with_no_device_behind_it() -> None:
    topology = yaml.safe_load(TOPOLOGY.read_text(encoding="utf-8"))
    del topology["topology"]["nodes"]["switch-access-4"]["interfaces"]["Ethernet5"]
    topology["topology"]["segments"][SEGMENT]["members"].remove("iot-access-4")
    del topology["topology"]["nodes"]["iot-access-4"]
    topology["topology"]["connectivity_requirements"] = [
        requirement for requirement in topology["topology"]["connectivity_requirements"]
        if "iot-access-4" not in (requirement["source"], requirement["destination"])]
    for service in topology["topology"].get("services", {}).values():
        (service.get("pools") or {}).pop("iot-access-4", None)
    compiler = ScenarioCompiler(topology, seed=1)
    scenario = yaml.safe_load(SCENARIO.read_text(encoding="utf-8"))

    with pytest.raises(ValueError, match="switch-access-4"):
        compiler.compile_scenario("vlan", scenario, source_path=SCENARIO)


# --- where it is compiled, and what the subject reads ----------------------------

def test_it_is_compiled_on_campus_medium_iot_only_and_alone_there() -> None:
    for topology in sorted((ROOT / "topologies").glob("*.yaml")):
        suite = CompiledScenarioSuite(
            ScenarioCompiler.from_topology_file(topology, seed=1).compile_scenarios(ROOT)
        )
        definitions = {instance.private["scenario_definition"] for instance in suite.instances()}
        if topology.stem == "campus_medium_iot":
            assert definitions == {"vlan_rollout"}
            assert sorted(instance.id for instance in suite.instances()) == sorted(
                f"vlan.vlan_rollout.{variant}m1" for variant in ("high.", "low.", ""))
        else:
            assert "vlan_rollout" not in definitions, topology.stem


def test_only_the_precise_wording_names_the_vlan_id_and_the_subnet() -> None:
    instances = _instances()
    suite = CompiledScenarioSuite(
        ScenarioCompiler.from_topology_file(TOPOLOGY, seed=1).compile_scenarios(ROOT, domains={"vlan"})
    )
    for instance in suite.instances():
        public = instance.public_view()
        assert_no_private_fields(public)
        assert public["success_criteria"] == {"all_of": [{"type": "lab_connectivity"}]}, instance.id

    medium = instances["vlan.vlan_rollout.m1"]["public"]["intent"]
    assert "iot-access-1, iot-access-2, iot-access-3 and iot-access-4" in medium
    assert "dns-access-4, external1 and web-dmz" in medium
    assert "yours to choose" in medium
    for detail in ("170", "10.0.7", "bond0", "TRUST", "Ethernet5", "Port-Channel", "KG_VLAN"):
        assert detail not in medium, detail

    high = instances["vlan.vlan_rollout.high.m1"]["public"]["intent"]
    for fragment in ("Create VLAN 170 on every switch", "switch-aggregate-2 Port-Channel5",
                     "switch-access-4 Ethernet5 (iot-access-4)", "10.0.7.1/24 on bond0.170",
                     "add bond0.170 to zone TRUST", "iot-access-4 (02:00:0a:00:07:9a) at 10.0.7.154"):
        assert fragment in high, fragment

    low = instances["vlan.vlan_rollout.low.m1"]["public"]["intent"]
    assert "iot-access" not in low and "170" not in low and "switch" not in low


def _ani() -> ContainerLabANI:
    """The ANI a subject is handed on this lab. `get_topology` reads the descriptor only, so
    no lab is needed."""
    topology = CompiledContainerLabTopology.from_file(TOPOLOGY)
    return ContainerLabANI(ContainerLabEnv(topology.env_config(healthy_state_path=HEALTHY)),
                           topology_document=topology.document)


#: The reference's numbering as a name or an address shows it: 170 as a whole number
#: (`bond0.170`, `KG_VLAN_170`, `vlan 170`), or an address of 10.0.7.0/24.
REFERENCE_NUMBERING = re.compile(r"(?<!\d)170(?!\d)|(?<![\d.])10\.0\.7\.")


def test_nothing_the_subject_is_handed_gives_the_reference_vlan_id_or_subnet() -> None:
    """The task and the declared topology together, not the wording alone: the first run of
    the scenario (seed 745301852, 2026-12-17) read `firewall bond0.170` beside the devices'
    ports, took 170 from it and looked for a vif the fault had deleted. The devices' own
    state is the fault's to clean, and is checked below."""
    from sut.KG_full_context.agent import outside_attachments
    from sut.common.langchain.v2_tools import simple_topology

    ani = _ani()
    topology = ani.dispatch("get_topology", {})
    assert topology["ok"] is True
    handed = {
        "get_topology": topology,
        "get_topology of the firewall": ani.dispatch("get_topology", {"nodes": ["firewall"]}),
        "get_topology_simple": simple_topology(topology),
        "the graph subjects' endpoint lines": outside_attachments(topology, DEVICES),
        "the tools' descriptions": [ContainerLabANI.tool_contract(), ContainerLabANI.tool_schemas()],
    }
    for scenario_id in ("vlan.vlan_rollout.m1", "vlan.vlan_rollout.low.m1"):
        scenario = load_scenario(EXPERIMENT, scenario_id=scenario_id)
        handed[f"{scenario_id}, the task"] = _instances()[scenario_id]["public"]
        handed[f"{scenario_id}, the observation"] = public_observation(scenario.success_criteria, scenario.bindings)

    for source, content in handed.items():
        found = REFERENCE_NUMBERING.search(json.dumps(content))
        assert found is None, f"{source} gives {found.group(0)!r}"

    # What is there whatever the VLAN still shows: the port each device is cabled to.
    assert handed["the graph subjects' endpoint lines"] == [
        " | ".join([*(f"{device} eth1" for device in DEVICES),
                    *(f"{switch} Ethernet5" for switch in ACCESS_SWITCHES)])]
    # The search does find the numbering where it is given: in the precise wording.
    assert REFERENCE_NUMBERING.search(_instances()["vlan.vlan_rollout.high.m1"]["public"]["intent"])


# --- the fault and the restore ----------------------------------------------------

def test_the_fault_withdraws_the_vlan_from_every_switch_and_the_firewall() -> None:
    fault = load_scenario(EXPERIMENT, scenario_id="vlan.vlan_rollout.m1").fault
    topology = _topology()

    assert fault["change_request"] is False
    assert fault["expected_affected_nodes"] == DEVICES
    expected = [line for switch in SWITCHES
                for line in _lines(campus_vlan.switch_withdraw_commands(topology, SEGMENT, switch))]
    expected += _lines(campus_vlan.gateway_withdraw_commands(topology, SEGMENT))
    expected += [(device, "shell", dhcp_renew_shell()) for device in DEVICES]
    assert _lines(fault["commands"]) == expected
    assert [command for target, _mode, command in expected if target == "switch-access-1"] == [
        "interface Port-Channel1", "switchport trunk allowed vlan remove 170",
        "default interface Ethernet5", "no vlan 170",
    ]
    assert [command for target, _mode, command in expected if target == "firewall"] == [
        "delete firewall zone TRUST interface bond0.170",
        "delete service dhcp-server shared-network-name KG_VLAN_170",
        "delete interfaces bonding bond0 vif 170",
    ]


def test_the_fault_takes_away_every_line_of_the_vlan_the_reference_state_holds() -> None:
    """Nothing of the VLAN is left for the subject to find: every reference line that
    names it is undone by the withdrawal, and the withdrawal touches nothing else."""
    topology = _topology()
    reference = _reference()

    deleted = [command.removeprefix("delete ") for _t, _m, command in
               _lines(campus_vlan.gateway_withdraw_commands(topology, SEGMENT))]
    firewall = [command for target, mode, command in reference if target == "firewall" and mode == "vyos_cli"]
    of_the_vlan = [line for line in firewall if re.search(r"\b170\b|bond0\.170|KG_VLAN_170", line)]
    assert of_the_vlan and all(line.removeprefix("set ").startswith(tuple(deleted)) for line in of_the_vlan)
    assert all(line in of_the_vlan for line in firewall if line.removeprefix("set ").startswith(tuple(deleted)))

    for switch in SWITCHES:
        blocks = _switch_blocks(reference, switch)
        withdrawal = [command for _t, _m, command in
                      _lines(campus_vlan.switch_withdraw_commands(topology, SEGMENT, switch))]
        trunks = {header for header, line in zip(withdrawal, withdrawal[1:])
                  if header.startswith("interface ") and line == "switchport trunk allowed vlan remove 170"}
        defaulted = {"interface " + line.removeprefix("default interface ")
                     for line in withdrawal if line.startswith("default interface ")}
        assert trunks == {header for header, lines in blocks.items() if _carries(lines, 170)}, switch
        assert defaulted == {header for header, lines in blocks.items()
                             if "switchport access vlan 170" in lines}, switch
        assert blocks.get("vlan 170") == ["name KG_VLAN_170"] and "no vlan 170" in withdrawal, switch


def test_the_restore_writes_back_the_reference_state_of_the_vlan() -> None:
    fault = load_scenario(EXPERIMENT, scenario_id="vlan.vlan_rollout.m1").fault
    topology = _topology()
    reference = _reference()
    restore = _lines(fault["restore_commands"])

    expected = [line for switch in SWITCHES
                for line in _lines(campus_vlan.switch_restore_commands(topology, SEGMENT, switch))]
    expected += _lines(campus_vlan.gateway_commands(topology, SEGMENT))
    expected += [(device, "shell", dhcp_renew_shell()) for device in DEVICES]
    assert restore == expected

    # The firewall side is, line for line and in order, what the reference state holds of
    # the VLAN: the vif, its zone membership, the pool and its reservations.
    firewall = [line for line in restore if line[0] == "firewall"]
    assert firewall == [line for line in reference if line[0] == "firewall"
                        and re.search(r"vif 170\b|bond0\.170|KG_VLAN_170", line[2])]
    # Each device's access port is the block the reference state renders for it.
    for switch in ACCESS_SWITCHES:
        port = [(switch, "eos_cli", line) for line in access_port_lines(topology, switch, "Ethernet5")]
        start = reference.index(port[0])
        assert reference[start:start + len(port)] == port, switch
        assert all(line in restore for line in port), switch


def test_the_reference_state_serves_the_devices_their_reservations() -> None:
    firewall = {command for target, _mode, command in _reference() if target == "firewall"}
    pool = "set service dhcp-server shared-network-name KG_VLAN_170 subnet 10.0.7.0/24"

    assert "set interfaces bonding bond0 vif 170 address 10.0.7.1/24" in firewall
    assert "set firewall zone TRUST interface bond0.170" in firewall
    for line in ("subnet-id 170", "option default-router 10.0.7.1", "option name-server 10.0.3.53",
                 "static-mapping iot-access-4 mac 02:00:0a:00:07:9a",
                 "static-mapping iot-access-4 ip-address 10.0.7.154"):
        assert f"{pool} {line}" in firewall, line
    # The IoT subnet is in no group of TRUST-INTRA: the zone's default drop keeps it apart.
    assert not any(command.startswith("set firewall group") and "10.0.7." in command for command in firewall)
    for device in DEVICES:
        assert any(target == device and "udhcpc" in command for target, _mode, command in _reference()), device


def test_a_vlan_with_no_gateway_vif_is_refused() -> None:
    topology = _topology()
    del topology["nodes"]["firewall"]["interfaces"]["bond0.170"]
    topology["segments"][SEGMENT]["members"].remove("firewall")

    with pytest.raises(ValueError):
        campus_vlan.gateway_interface(topology, SEGMENT)


# --- the oracles and the judge ------------------------------------------------------

def test_the_oracles_resolve_and_read_neither_the_vlan_id_nor_the_subnet() -> None:
    scenario = load_scenario(EXPERIMENT, scenario_id="vlan.vlan_rollout.m1")
    for reference in scenario.oracles.values():
        text = (REPOSITORY / reference.path).read_text(encoding="utf-8")
        assert set(re.findall(r"\$\{bindings\.(\w+)\}", text)) <= ORACLE_BINDINGS, reference.path
    oracles = {
        phase: resolve_oracle(load_oracle(REPOSITORY / reference.path, expected_version=reference.version),
                              scenario.bindings)
        for phase, reference in scenario.oracles.items()
    }

    assert set(oracles) == {"healthy", "expected_degradation", "repair", "preservation"}
    assert [probe["id"] for probe in oracles["repair"]["probes"]] == [
        "affected_paths", "shared_broadcast_domain", "closed_border", "name_resolution"]
    repair = {probe["id"]: probe for probe in oracles["repair"]["probes"]}
    healthy = {probe["id"]: probe for probe in oracles["healthy"]["probes"]}
    for probes in (repair, healthy):
        assert probes["shared_broadcast_domain"]["paths"] == scenario.bindings["same_segment_paths"]
        assert probes["shared_broadcast_domain"]["ttl"] == 1
        assert probes["closed_border"]["paths"] == scenario.bindings["isolated_paths"]
        assert probes["closed_border"]["type"] == "isolation_matrix"
        # A device is pinged on the address it holds when measured, whatever the subject chose.
        assert {probes[key]["addressing"] for key in ("shared_broadcast_domain", "closed_border")} == {"live"}
        assert (probes["name_resolution"]["source"], probes["name_resolution"]["destination"]) == (
            "iot-access-1", "host-access-1.campus.lab")
    assert repair["affected_paths"]["affected_nodes"] == DEVICES

    degradation = oracles["expected_degradation"]["probes"]
    assert [(probe["scope"], probe["thresholds"]) for probe in degradation] == [
        ("affected", [{"metric": "passed_checks", "operator": "eq", "value": 0}])]
    preservation = {probe["id"]: probe for probe in oracles["preservation"]["probes"]}
    assert preservation["unaffected_paths"]["scope"] == "unaffected"
    assert preservation["denied_paths"]["destination"] == "isolation_requirements"


def test_the_judge_states_the_fault_as_a_vlan_to_create_under_any_id() -> None:
    scenario = load_scenario(EXPERIMENT, scenario_id="vlan.vlan_rollout.m1")
    text = describe_fault(scenario.method, scenario.bindings)

    assert text.startswith("VLAN 170, which served iot-access-1, iot-access-2, iot-access-3 and iot-access-4")
    assert "under any ID and in any subnet" in text
    for fragment in ("bond0.170 (10.0.7.1/24)", "zone TRUST", "DHCP pool KG_VLAN_170", "resolver 10.0.3.53"):
        assert fragment in text, fragment
