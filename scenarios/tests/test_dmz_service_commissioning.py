"""Putting a new DMZ server into service: compilation, materialization and the judge's reference.

campus_small_dmz is campus_small with a new DMZ server, app-dmz, on the firewall's eth8. These
tests lock what the scenario binds there, that it is compiled nowhere else, that its fault
takes off what serves the server on the firewall (the gateway address and zone membership of
its port, the rules that open its service) and leaves the server, its DMZ name and what the
design prepared, that its restore writes back exactly the reference state's lines, and that
the lab, the descriptor and the reference state agree on the server.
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
from benchmarks.testbeds import campus_dmz
from scenarios.access import CompiledScenarioSuite, assert_no_private_fields
from scenarios.compiler.compiler import ScenarioCompiler
from scenarios.oracle_loader import load_oracle, resolve_oracle


ROOT = Path(__file__).resolve().parents[1]
REPOSITORY = ROOT.parent
SCENARIO = ROOT / "filtering" / "dmz_service_commissioning.yaml"
TOPOLOGY = ROOT / "topologies" / "campus_small_dmz.yaml"
EXPERIMENT = REPOSITORY / "benchmarks/configs/experiments/campus_small_dmz-dmz-service-commissioning.toml"
LAB = REPOSITORY / "benchmarks/testbeds/containerlab/campus_small_dmz"
HEALTHY = LAB / "states/healthy.json"
SERVER = "app-dmz"
DESKS = ["host-access-1", "host-access-2", "host-access-3", "host-access-4"]
DMZ_HOSTS = ["app-dmz", "dns-dmz", "sftp-dmz", "web-dmz"]
SCENARIO_ID = "filtering.dmz_service_commissioning.m1"
# What the oracles may read: who the server is and which paths to measure, never a rule.
ORACLE_BINDINGS = {"affected_nodes", "service_paths", "service_port", "closed_paths", "open_services", "name_paths"}
# What serves the server on the firewall: the fault takes these back, the restore writes them.
SERVED = (
    "set interfaces ethernet eth8 address",
    "set firewall zone DMZ interface eth8",
    "set firewall ipv4 name TRUST-DMZ rule 70 ",
    "set firewall ipv4 name UNTRUST-DMZ rule 10 ",
)


def _instances(seed: int = 1) -> dict[str, dict]:
    compiler = ScenarioCompiler.from_topology_file(TOPOLOGY, seed=seed)
    scenario = yaml.safe_load(SCENARIO.read_text(encoding="utf-8"))
    return {instance["id"]: instance
            for instance in compiler.compile_scenario("filtering", scenario, source_path=SCENARIO)}


def _bindings(seed: int = 1) -> dict:
    return _instances(seed)[SCENARIO_ID]["private"]["bindings"]


def _topology() -> dict:
    return yaml.safe_load(TOPOLOGY.read_text(encoding="utf-8"))["topology"]


def _lines(commands) -> list[tuple[str, str, str]]:
    return [(c["target"], c["mode"], c["command"]) for c in commands]


def _reference(target: str | None = None) -> list[dict]:
    commands = json.loads(HEALTHY.read_text(encoding="utf-8"))["commands"]
    return [c for c in commands if target is None or c["target"] == target]


def _reference_firewall() -> list[str]:
    return [c["command"] for c in _reference("firewall")]


def test_m1_binds_the_new_dmz_server_and_the_plan_the_descriptor_declares() -> None:
    bindings = _bindings()

    assert bindings["target"] == bindings["server"] == bindings["service_node"] == SERVER
    assert bindings["affected_nodes"] == [SERVER]
    assert (bindings["server_address"], bindings["server_subnet"]) == ("172.16.4.10", "172.16.4.0/24")
    assert (bindings["service"], bindings["service_application"]) == ("app_https", "HTTPS")
    assert (bindings["service_transport"], bindings["service_port"]) == ("tcp", 443)
    assert bindings["zone"] == "DMZ"
    assert bindings["client_zones"] == ["TRUST", "UNTRUST"]
    assert (bindings["inside_zones"], bindings["outside_zone"]) == (["TRUST"], "UNTRUST")
    assert bindings["gateway_port"] == "firewall eth8"
    assert bindings["gateway_interface"] == "eth8 the address 172.16.4.254/24 in zone DMZ"
    assert bindings["access_rules"] == [
        "rule 70 of ruleset TRUST-DMZ (zone TRUST to zone DMZ) accepting tcp/443 toward address-group SRV-APP",
        "rule 10 of ruleset UNTRUST-DMZ (zone UNTRUST to zone DMZ) accepting tcp/443 toward address-group SRV-APP",
    ]
    assert (bindings["dns_server"], bindings["dns_zone"]) == ("dns-dmz", "dmz.lab")
    assert bindings["service_fqdn"] == "app-dmz.dmz.lab"


def test_the_binding_draws_nothing() -> None:
    """One server, marked: every seed binds the same plan, and the shared stream is not used."""
    assert all(_bindings(seed) == _bindings(1) for seed in (0, 4, 9, 42))
    compiler = ScenarioCompiler.from_topology_file(TOPOLOGY, seed=3)
    state = compiler.rng.getstate()
    compiler.compile_scenario("filtering", yaml.safe_load(SCENARIO.read_text(encoding="utf-8")), source_path=SCENARIO)
    assert compiler.rng.getstate() == state


def test_it_is_compiled_on_campus_small_dmz_only_and_alone_there() -> None:
    for topology in sorted((ROOT / "topologies").glob("*.yaml")):
        suite = CompiledScenarioSuite(
            ScenarioCompiler.from_topology_file(topology, seed=1).compile_scenarios(ROOT)
        )
        definitions = {instance.private["scenario_definition"] for instance in suite.instances()}
        if topology.stem == "campus_small_dmz":
            # The new topology is there for this scenario: the others stay on campus_small.
            assert definitions == {"dmz_service_commissioning"}
            assert sorted(instance.id for instance in suite.instances()) == sorted(
                f"filtering.dmz_service_commissioning.{variant}m1" for variant in ("high.", "low.", ""))
        else:
            assert "dmz_service_commissioning" not in definitions, topology.stem


def test_each_wording_states_more_of_the_plan_than_the_one_below() -> None:
    instances = _instances()
    suite = CompiledScenarioSuite(
        ScenarioCompiler.from_topology_file(TOPOLOGY, seed=1).compile_scenarios(ROOT, domains={"filtering"})
    )
    for instance in suite.instances():
        public = instance.public_view()
        assert_no_private_fields(public)
        assert public["success_criteria"] == {
            "all_of": [{"type": "lab_connectivity"}, {"type": "service_publication"}]}, instance.id

    # low: the server and its service, to put into service like the other DMZ servers.
    low = instances["filtering.dmz_service_commissioning.low.m1"]["public"]["intent"]
    assert low.startswith("app-dmz, a new DMZ server, has just been racked and cabled to the firewall")
    assert "HTTPS service open to the LAN and to the Internet" in low
    for absent in ("172.16.", "eth8", "443", "SRV-APP", "TRUST", "DMZ zone", "dmz.lab", "rule"):
        assert absent not in low, absent

    # medium: and its address and port, its gateway port and zone, who opens what, its name;
    # not the gateway address, a rule, a group or a record.
    medium = instances[SCENARIO_ID]["public"]["intent"]
    for fragment in ("a new DMZ server at 172.16.4.10", "cabled to firewall eth8", "listens on tcp/443",
                     "firewall eth8 must be the gateway the server is configured with, in the DMZ zone",
                     "every client of the TRUST and UNTRUST zones must open tcp/443 on app-dmz",
                     "the UNTRUST zone nothing else of the DMZ zone, not even a ping",
                     "the LAN must reach it by its name, app-dmz.dmz.lab"):
        assert fragment in medium, fragment
    for absent in ("172.16.4.254", "rule", "SRV-APP", "TRUST-DMZ", "UNTRUST-DMZ", "IN A", "dns-dmz"):
        assert absent not in medium, absent

    # high: the whole plan on the firewall. The name is registered: nothing to write there.
    high = instances["filtering.dmz_service_commissioning.high.m1"]["public"]["intent"]
    for fragment in ("its name app-dmz.dmz.lab is registered",
                     "on firewall, give eth8 the address 172.16.4.254/24 in zone DMZ",
                     "rule 70 of ruleset TRUST-DMZ (zone TRUST to zone DMZ) accepting tcp/443 toward "
                     "address-group SRV-APP",
                     "rule 10 of ruleset UNTRUST-DMZ (zone UNTRUST to zone DMZ) accepting tcp/443 toward "
                     "address-group SRV-APP"):
        assert fragment in high, fragment
    assert "dns-dmz" not in high and "IN A" not in high


def test_the_subject_is_handed_the_publication_it_can_check_itself() -> None:
    scenario = load_scenario(EXPERIMENT, scenario_id=SCENARIO_ID)
    observation = public_observation(scenario.success_criteria, scenario.bindings)
    assert observation == {"service_publication": {
        "source": "external1", "service": SERVER, "port": 443, "transport": "tcp", "closed_hosts": DMZ_HOSTS}}


# --- the fault and its restore ------------------------------------------------------


def test_the_fault_takes_off_what_serves_the_server_and_leaves_the_server_alone() -> None:
    fault = load_scenario(EXPERIMENT, scenario_id=SCENARIO_ID).fault
    topology = _topology()

    assert fault["change_request"] is False
    assert fault["expected_affected_nodes"] == [SERVER]
    commands = _lines(fault["commands"])
    assert commands == _lines(campus_dmz.withdraw_commands(topology, SERVER))
    # The port leaves its zone and the rules go before its address does, in one commit.
    assert commands == [("firewall", "vyos_cli", command) for command in (
        "delete firewall zone DMZ interface eth8",
        "delete firewall ipv4 name TRUST-DMZ rule 70",
        "delete firewall ipv4 name UNTRUST-DMZ rule 10",
        "delete interfaces ethernet eth8 address 172.16.4.254/24",
    )]
    # The server is the server team's and its name the DNS team's: neither the fault nor its
    # restore touches them. A subject could not write a zone file back (ip and tc alone).
    assert {c["target"] for c in fault["commands"] + fault["restore_commands"]} == {"firewall"}


def test_the_restore_writes_back_the_reference_state_of_what_serves_the_server() -> None:
    fault = load_scenario(EXPERIMENT, scenario_id=SCENARIO_ID).fault
    topology = _topology()
    restore = _lines(fault["restore_commands"])
    assert restore == _lines(campus_dmz.restore_commands(topology, SERVER))

    firewall = [command for target, _mode, command in restore if target == "firewall"]
    reference = _reference_firewall()
    # Every line the restore writes on the firewall is one of the reference state's, and
    # every reference line about what serves the server is written.
    assert all(command in reference for command in firewall)
    owed = [line for line in reference if line.startswith(SERVED)]
    assert sorted(firewall) == sorted(owed)
    assert len(owed) == 12 and len(firewall) == len(restore)


def test_what_the_design_prepared_on_the_firewall_survives_the_fault() -> None:
    fault = load_scenario(EXPERIMENT, scenario_id=SCENARIO_ID).fault
    reference = _reference_firewall()
    deleted = [c["command"].removeprefix("delete ") for c in fault["commands"] if c["target"] == "firewall"]
    assert all(c["command"].startswith("delete ") for c in fault["commands"] if c["target"] == "firewall")

    kept = [line for line in reference if not any(line.removeprefix("set ").startswith(gone) for gone in deleted)]
    for line in ("set interfaces ethernet eth8 description 'DMZ application-server segment'",
                 "set firewall group address-group SRV-APP address 172.16.4.10",
                 "set firewall ipv4 name UNTRUST-DMZ default-action drop",
                 "set firewall zone DMZ from UNTRUST firewall name UNTRUST-DMZ",
                 # campus_small's TRUST-DMZ, whose generic web rule opens tcp/80 of every DMZ host.
                 "set firewall ipv4 name TRUST-DMZ rule 50 destination port 80"):
        assert line in kept, line
    # What the fault takes is exactly what serves the server.
    assert sorted(set(reference) - set(kept)) == sorted(line for line in reference if line.startswith(SERVED))


def test_every_rule_sits_in_a_ruleset_the_reference_state_binds_to_its_zone_pair() -> None:
    reference = _reference_firewall()
    for _name, service in campus_dmz.services(_topology(), SERVER):
        for rule in service["rules"]:
            assert f"set firewall ipv4 name {rule['ruleset']} default-action drop" in reference
            assert f"set firewall zone DMZ from {rule['from_zone']} firewall name {rule['ruleset']}" in reference


def test_the_dmz_zone_names_the_server_at_its_address_and_nothing_else_new() -> None:
    source = (LAB / "dns/dmz/db.dmz.lab").read_text(encoding="utf-8")
    # campus_small's zone, but for the new record and its comment.
    small = (REPOSITORY / "benchmarks/testbeds/containerlab/campus_small/dns/dmz/db.dmz.lab").read_text(encoding="utf-8")
    added = [line for line in source.splitlines() if line not in small.splitlines()]
    assert [line for line in added if not line.startswith(";")] == ["app-dmz\t\tIN\tA\t172.16.4.10"]
    # The reference state copies the zone into dns-dmz, as campus_small's does.
    assert {"target": "dns-dmz", "mode": "shell", "command": "cp /opt/dns-src/db.dmz.lab /etc/bind/db.dmz.lab"} \
        in _reference("dns-dmz")


# --- the lab, the descriptor and the reference state ----------------------------------


def test_the_lab_cables_and_the_reference_state_configures_the_server_as_declared() -> None:
    clab = yaml.safe_load((LAB / "topology.clab.yml").read_text(encoding="utf-8"))
    assert clab["name"] == _topology()["environment"]["lab_name"] == "campus_small_dmz"
    assert SERVER in clab["topology"]["nodes"]
    assert {"endpoints": ["firewall:eth8", "app-dmz:eth1"]} in clab["topology"]["links"]
    # Its own management subnet: no other lab's.
    subnets = {yaml.safe_load(path.read_text(encoding="utf-8"))["mgmt"]["ipv4-subnet"]
               for path in (REPOSITORY / "benchmarks/testbeds/containerlab").glob("*/topology.clab.yml")
               if path.parent != LAB}
    assert clab["mgmt"]["ipv4-subnet"] not in subnets

    server = [c["command"] for c in _reference(SERVER)]
    _interface, spec = campus_dmz.server_interface(_topology(), SERVER)
    _node, _port, gateway = campus_dmz.gateway(_topology(), SERVER)
    assert f"ip address replace {spec['ipv4']} dev eth1" in server
    assert f"ip route replace default via {gateway['ipv4'].split('/')[0]}" in server
    assert "sh -c 'pidof nginx >/dev/null || nginx'" in server
    assert ("sh -c 'echo search dmz.lab > /etc/resolv.conf; echo nameserver 172.16.3.53 >> /etc/resolv.conf'"
            in server)


def test_the_reference_state_is_campus_smalls_and_the_new_server_alone() -> None:
    small = {(c["target"], c["mode"], c["command"]) for c in json.loads(
        (REPOSITORY / "benchmarks/testbeds/containerlab/campus_small/states/healthy.json").read_text(encoding="utf-8")
    )["commands"]}
    ours = _lines(_reference())
    assert small <= set(ours)
    added = [line for line in ours if line not in small]
    assert {target for target, _mode, _command in added} == {"firewall", SERVER}
    assert all(line.startswith(SERVED) or "eth8 description" in line or "SRV-APP address" in line
               or "UNTRUST-DMZ" in line for target, _mode, line in added if target == "firewall")


# --- what the oracles measure ------------------------------------------------------


def test_the_bindings_name_who_opens_the_service_what_stays_closed_and_the_name() -> None:
    bindings = _bindings()

    # Every LAN desk, of four groups, and the Internet's client.
    assert bindings["service_paths"] == [f"{desk}->{SERVER}" for desk in DESKS] + [f"external1->{SERVER}"]
    assert bindings["external_source"] == "external1"
    assert bindings["closed_hosts"] == DMZ_HOSTS
    assert bindings["closed_paths"] == [f"external1->{host}" for host in DMZ_HOSTS]
    assert bindings["open_services"] == ["app-dmz:443"]
    assert bindings["name_paths"] == ["host-access-1->app-dmz.dmz.lab"]


def test_the_topology_requires_the_servers_paths_and_keeps_it_out_of_the_lan() -> None:
    topology = _topology()
    required = {(r["source"], r["destination"]) for r in topology["connectivity_requirements"]}
    isolated = {(r["source"], r["destination"]) for r in topology["isolation_requirements"]}
    assert {("host-access-1", SERVER), ("host-access-4", SERVER), (SERVER, "dns-dmz"),
            (SERVER, "external1")} <= required
    assert {("external1", SERVER), (SERVER, "host-access-1")} <= isolated
    # The desks resolve its name through the LAN resolver: the healthy wait pings it by name.
    from scenarios.compiler.topology import TopologyIndex
    checks = TopologyIndex({"topology": topology}).connectivity_checks()
    assert ("host-access-1", SERVER, "172.16.4.10", "app-dmz.dmz.lab") in checks


def test_the_oracles_resolve_and_read_only_the_bound_paths() -> None:
    scenario = load_scenario(EXPERIMENT, scenario_id=SCENARIO_ID)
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
        "required_paths", "denied_paths", "opened_service", "closed_ports", "closed_pings", "name_resolution"]
    # The reference network answers the very questions the repair is judged on.
    assert oracles["healthy"]["probes"] == oracles["repair"]["probes"]
    assert oracles["healthy"]["success"] == oracles["repair"]["success"] == {"mode": "all"}

    repair = {probe["id"]: probe for probe in oracles["repair"]["probes"]}
    assert (repair["opened_service"]["protocol"], repair["opened_service"]["port"]) == ("tcp", 443)
    assert repair["opened_service"]["paths"] == scenario.bindings["service_paths"]
    assert (repair["closed_ports"]["ports"], repair["closed_ports"]["open_services"]) == ("listening", ["app-dmz:443"])
    assert repair["closed_ports"]["paths"] == repair["closed_pings"]["paths"] == scenario.bindings["closed_paths"]
    assert repair["name_resolution"]["paths"] == scenario.bindings["name_paths"]
    # No probe reads a live address: the server team's addresses do not move.
    assert all(probe.get("addressing", "declared") == "declared" for probe in oracles["repair"]["probes"])
    # Before the subject acts, not one path of the server or connection to it answers. Its
    # name still resolves: the fault leaves the record.
    degradation = oracles["expected_degradation"]["probes"]
    assert [probe["id"] for probe in degradation] == ["affected_paths", "unopened_service"]
    assert all(probe["thresholds"] == [{"metric": "passed_checks", "operator": "eq", "value": 0}]
               for probe in degradation)
    assert degradation[0]["affected_nodes"] == [SERVER]
    assert [probe["scope"] for probe in oracles["preservation"]["probes"]] == ["unaffected"]


def test_a_service_published_to_no_outside_zone_is_not_bound() -> None:
    """Without the Internet's rule there is no publication to measure the DMZ's border on."""
    document = yaml.safe_load(TOPOLOGY.read_text(encoding="utf-8"))
    rules = document["topology"]["services"]["app_https"]["rules"]
    document["topology"]["services"]["app_https"]["rules"] = [rule for rule in rules if rule["from_zone"] != "UNTRUST"]
    scenario = yaml.safe_load(SCENARIO.read_text(encoding="utf-8"))
    with pytest.raises(ValueError, match="opened to no zone an external client sits in"):
        ScenarioCompiler(document, seed=1).compile_scenario("filtering", scenario, source_path=SCENARIO)


def test_a_server_with_no_name_is_not_bound() -> None:
    document = yaml.safe_load(TOPOLOGY.read_text(encoding="utf-8"))
    dns = document["topology"]["services"]["dns_dmz_authoritative"]
    dns["hosts"] = [host for host in dns["hosts"] if host != SERVER]
    scenario = yaml.safe_load(SCENARIO.read_text(encoding="utf-8"))
    with pytest.raises(ValueError, match="must be named in one DNS zone"):
        ScenarioCompiler(document, seed=1).compile_scenario("filtering", scenario, source_path=SCENARIO)


def test_the_judge_states_the_fault_as_a_server_the_network_does_not_serve_yet() -> None:
    scenario = load_scenario(EXPERIMENT, scenario_id=SCENARIO_ID)
    text = describe_fault(scenario.method, scenario.bindings)

    assert text.startswith("Nothing was broken: app-dmz is a new DMZ server, racked, cabled to firewall eth8")
    assert "its name app-dmz.dmz.lab registered" in text
    assert "firewall eth8 holds no address and is in no zone" in text
    assert "to zones TRUST and UNTRUST" in text
    assert "giving firewall eth8 the address 172.16.4.254/24 in zone DMZ" in text
    for line in scenario.bindings["access_rules"]:
        assert line in text
