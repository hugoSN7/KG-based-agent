"""The compiler on campus_small: each fault the update examples repair, compiled from the graph the fault leaves to
the healthy graph, against device records that show the same fault, gives the exact native repair and its rollback.

The records (tests/fixtures/campus_small_devices/, see its README) are what `get_running_config` returned on the lab.
A fault is injected twice, as it would be seen in an episode: into the graph by the update of `FAULTS`, into the
records by the mutation of `RECORD_FAULTS`. Graph and records must agree, or the compiler rightly refuses: it never
writes a repair the live device does not need. Two faults are the real ones the judge injected, records and all.
"""
from __future__ import annotations

import copy
import gzip
import json
from collections.abc import Callable
from pathlib import Path

import pytest

from sut.KG_sparql_full import sparql
from sut.KG_sparql_full.graph_management import working_graph as wg
from sut.KG_sparql_full.graph_management.kg2network.prepare import compile_graphs
from sut.KG_sparql_full.tests.test_update_examples import FAULTS, PREFIXES, replace

RECORDS = Path(__file__).parent / "fixtures" / "campus_small_devices"


def _load(directory: Path) -> dict[str, dict]:
    return {path.name.removesuffix(".json.gz"): json.loads(gzip.decompress(path.read_bytes()))
            for path in sorted(directory.glob("*.json.gz"))}


_HEALTHY_RECORDS = _load(RECORDS / "healthy")


def records(fault: str | None = None) -> dict[str, dict]:
    """A fresh copy of the healthy records, with a real fault's records in place of the healthy ones."""
    data = copy.deepcopy(_HEALTHY_RECORDS)
    if fault:
        data.update(_load(RECORDS / fault))
    return data


@pytest.fixture(scope="module")
def healthy():
    return sparql.read_turtle(sparql.HEALTHY)


def compile_edit(before, after, data):
    return compile_graphs(before, after, kinds={name: record["kind"] for name, record in data.items()},
                          device_data=data)


def changes(plan) -> list[tuple[str, list[str], list[str]]]:
    return [(change["target"], change["commands"], change["rollback_commands"]) for change in plan.to_ani()["changes"]]


def with_update(graph, update: str):
    edited = wg.copy_graph(graph)
    edited.update(PREFIXES + update)
    return edited


# -- the faults, as the records show them ---------------------------------------------------------------------------

def _firewall(data):
    return data["firewall"]["running"]


def _dns_dmz(data):
    return data["dns-dmz"]["running"]


def _ruleset(data):
    return _firewall(data)["firewall"]["ipv4"]["name"]["TRUST-DMZ"]


def _pool(data, network):
    subnets = _firewall(data)["service"]["dhcp-server"]["shared-network-name"][network]["subnet"]
    return next(iter(subnets.values()))


def _port(data, interface):
    return data["switch-access-1"]["running"]["cmds"][f"interface {interface}"]["cmds"]


def _swap(mapping, old, new):
    mapping.pop(old)
    mapping[new] = None


def _text(data, device, field, old, new):
    running = data[device]["running"]
    assert old in running[field], (device, field, old)
    running[field] = running[field].replace(old, new)


def _shaping(data, old, new):
    interface = data["wan-edge"]["running"]["interfaces"]["eth2"]
    assert old in interface["class"]
    interface["class"] = interface["class"].replace(old, new)


RECORD_FAULTS: dict[str, Callable[[dict], None]] = {
    "route_next_hop": lambda d: _firewall(d)["protocols"]["static"]["route"]["10.1.0.0/24"].update(
        {"next-hop": {"10.255.254.7": {}}}),
    "route_exit_interface": lambda d: _firewall(d)["protocols"]["static"]["route"]["10.1.0.0/24"].update(
        {"next-hop": {"10.0.0.9": {}}}),
    "route_delete": lambda d: _firewall(d)["protocols"]["static"]["route"].update({"10.0.3.53/32": {"blackhole": {}}}),
    "route_recreate_default": lambda d: _text(d, "dns-dmz", "route", "default via 172.16.3.254 dev eth1 \n", ""),
    "host_default_gateway": lambda d: _text(d, "dns-dmz", "route", "default via 172.16.3.254", "default via 172.16.3.9"),
    "port_admin_up": lambda d: _firewall(d)["interfaces"]["ethernet"]["eth1"].update({"disable": {}}),
    "vif_admin_up": lambda d: _firewall(d)["interfaces"]["ethernet"]["eth1"]["vif"]["100"].update({"disable": {}}),
    "interface_address_restore": lambda d: _dns_dmz(d).update(
        {"addr": "\n".join(line for line in _dns_dmz(d)["addr"].split("\n") if "172.16.3.53/24" not in line)}),
    "interface_address_change": lambda d: _text(d, "dns-dmz", "addr", "172.16.3.53/24", "172.16.3.99/24"),
    "interface_mtu": lambda d: _text(d, "dns-dmz", "link", "LOWER_UP> mtu 1500 qdisc noqueue state UP mode DEFAULT "
                                                     "group default \\    link/ether aa:c1",
                                     "LOWER_UP> mtu 576 qdisc noqueue state UP mode DEFAULT "
                                     "group default \\    link/ether aa:c1"),
    "vyos_forwarding": lambda d: _firewall(d)["system"].update({"ip": {"disable-forwarding": {}}}),
    "access_vlan": lambda d: _swap(_port(d, "Ethernet3"), "switchport access vlan 100", "switchport access vlan 110"),
    "trunk_vlan": lambda d: _swap(_port(d, "Ethernet1"), "switchport trunk allowed vlan 100,110",
                                  "switchport trunk allowed vlan 100"),
    "zone_pair_ruleset": lambda d: _firewall(d)["firewall"]["zone"]["DMZ"]["from"].pop("TRUST"),
    "interface_zone": lambda d: _firewall(d)["firewall"]["zone"]["TRUST"]["interface"].remove("eth1.100"),
    "rule_delete": lambda d: _ruleset(d)["rule"].update(
        {"5": {"action": "drop", "source": {"group": {"network-group": "CORP"}}}}),
    "rule_action": lambda d: _ruleset(d)["rule"]["10"].update({"action": "drop"}),
    "rule_order": lambda d: _ruleset(d)["rule"].update({"70": _ruleset(d)["rule"].pop("20")}),
    "ruleset_default_action": lambda d: _ruleset(d).update({"default-action": "accept"}),
    "rule_recreate": lambda d: _ruleset(d)["rule"].pop("20"),
    "dhcp_gateway": lambda d: _pool(d, "KG_VLAN_100")["option"].update({"default-router": "10.0.0.254"}),
    "dhcp_dns_server": lambda d: _pool(d, "KG_VLAN_100")["option"].pop("name-server"),
    "dhcp_pool_recreate": lambda d: _firewall(d)["service"]["dhcp-server"]["shared-network-name"].pop("KG_VLAN_110"),
    "dhcp_reservation_recreate": lambda d: _pool(d, "KG_VLAN_110").pop("static-mapping"),
    "qos_class_rate": lambda d: _shaping(d, "class htb 1:10 parent 1:1 prio 1 rate 8Mbit",
                                         "class htb 1:10 parent 1:1 prio 1 rate 1Mbit"),
}

#: The native plan of each fault's repair: per device, the commands and their rollback.
EXPECTED = {
    'route_next_hop': [
        ('firewall',
         ['delete protocols static route 10.1.0.0/24',
          'set protocols static route 10.1.0.0/24 next-hop 10.255.254.1'],
         ['delete protocols static route 10.1.0.0/24',
          'set protocols static route 10.1.0.0/24 next-hop 10.255.254.7']),
    ],
    'route_exit_interface': [
        ('firewall',
         ['delete protocols static route 10.1.0.0/24',
          'set protocols static route 10.1.0.0/24 next-hop 10.255.254.1'],
         ['delete protocols static route 10.1.0.0/24',
          'set protocols static route 10.1.0.0/24 next-hop 10.0.0.9']),
    ],
    'route_delete': [
        ('firewall',
         ['delete protocols static route 10.0.3.53/32'],
         ['set protocols static route 10.0.3.53/32 blackhole']),
    ],
    'route_recreate_default': [
        ('dns-dmz',
         ['ip route replace default via 172.16.3.254'],
         ['ip route del default']),
    ],
    'host_default_gateway': [
        ('dns-dmz',
         ['ip route replace default via 172.16.3.254 dev eth1'],
         ['ip route replace default via 172.16.3.9 dev eth1']),
    ],
    'port_admin_up': [
        ('firewall',
         ['delete interfaces ethernet eth1 disable'],
         ['set interfaces ethernet eth1 disable']),
    ],
    'vif_admin_up': [
        ('firewall',
         ['delete interfaces ethernet eth1 vif 100 disable'],
         ['set interfaces ethernet eth1 vif 100 disable']),
    ],
    'interface_address_restore': [
        ('dns-dmz',
         ['ip address replace 172.16.3.53/24 dev eth1'],
         ['ip address del 172.16.3.53/24 dev eth1']),
    ],
    'interface_address_change': [
        ('dns-dmz',
         ['ip address replace 172.16.3.53/24 dev eth1'],
         ['ip address del 172.16.3.53/24 dev eth1']),
        ('dns-dmz',
         ['ip address del 172.16.3.99/24 dev eth1'],
         ['ip address replace 172.16.3.99/24 dev eth1 label eth1 scope global valid_lft forever preferred_lft forever']),
    ],
    'interface_mtu': [
        ('dns-dmz',
         ['ip link set eth1 mtu 1500'],
         ['ip link set eth1 mtu 576']),
    ],
    'vyos_forwarding': [
        ('firewall',
         ['delete system ip disable-forwarding'],
         ['set system ip disable-forwarding']),
    ],
    'access_vlan': [
        ('switch-access-1',
         ['interface Ethernet3',
          'no switchport access vlan',
          'interface Ethernet3',
          'switchport access vlan 100'],
         ['interface Ethernet3',
          'no switchport access vlan',
          'interface Ethernet3',
          'switchport access vlan 110']),
    ],
    'trunk_vlan': [
        ('switch-access-1',
         ['interface Ethernet1',
          'switchport trunk allowed vlan add 110'],
         ['interface Ethernet1',
          'switchport trunk allowed vlan remove 110']),
    ],
    'zone_pair_ruleset': [
        ('firewall',
         ['set firewall zone DMZ from TRUST firewall name TRUST-DMZ'],
         ['delete firewall zone DMZ from TRUST']),
    ],
    'interface_zone': [
        ('firewall',
         ['set firewall zone TRUST interface eth1.100'],
         ['delete firewall zone TRUST interface eth1.100']),
    ],
    'rule_delete': [
        ('firewall',
         ['delete firewall ipv4 name TRUST-DMZ rule 5'],
         ['set firewall ipv4 name TRUST-DMZ rule 5 action drop',
          'set firewall ipv4 name TRUST-DMZ rule 5 source group network-group CORP']),
    ],
    'rule_action': [
        ('firewall',
         ['set firewall ipv4 name TRUST-DMZ rule 10 action accept',
          'set firewall ipv4 name TRUST-DMZ rule 10 protocol tcp',
          'set firewall ipv4 name TRUST-DMZ rule 10 destination port 21',
          'set firewall ipv4 name TRUST-DMZ rule 10 destination group address-group SRV-FTP'],
         ['set firewall ipv4 name TRUST-DMZ rule 10 action drop',
          'set firewall ipv4 name TRUST-DMZ rule 10 protocol tcp',
          'set firewall ipv4 name TRUST-DMZ rule 10 destination port 21',
          'set firewall ipv4 name TRUST-DMZ rule 10 destination group address-group SRV-FTP']),
    ],
    'rule_order': [
        ('firewall',
         ['set firewall ipv4 name TRUST-DMZ rule 20 action accept',
          'set firewall ipv4 name TRUST-DMZ rule 20 protocol icmp',
          'set firewall ipv4 name TRUST-DMZ rule 20 destination group address-group SRV-FTP',
          "set firewall ipv4 name TRUST-DMZ rule 20 description 'ACCES-FTP-junos-ping dst=SRV-FTP'",
          'delete firewall ipv4 name TRUST-DMZ rule 70'],
         ['set firewall ipv4 name TRUST-DMZ rule 70 action accept',
          "set firewall ipv4 name TRUST-DMZ rule 70 description 'ACCES-FTP-junos-ping dst=SRV-FTP'",
          'set firewall ipv4 name TRUST-DMZ rule 70 destination group address-group SRV-FTP',
          'set firewall ipv4 name TRUST-DMZ rule 70 protocol icmp',
          'delete firewall ipv4 name TRUST-DMZ rule 20']),
    ],
    'ruleset_default_action': [
        ('firewall',
         ['set firewall ipv4 name TRUST-DMZ default-action drop'],
         ['set firewall ipv4 name TRUST-DMZ default-action accept']),
    ],
    'rule_recreate': [
        ('firewall',
         ['set firewall ipv4 name TRUST-DMZ rule 20 action accept',
          'set firewall ipv4 name TRUST-DMZ rule 20 protocol icmp',
          'set firewall ipv4 name TRUST-DMZ rule 20 destination group address-group SRV-FTP'],
         ['delete firewall ipv4 name TRUST-DMZ rule 20']),
    ],
    'dhcp_gateway': [
        ('firewall',
         ['set service dhcp-server shared-network-name KG_VLAN_100 subnet 10.0.0.0/24 option default-router 10.0.0.1'],
         ['set service dhcp-server shared-network-name KG_VLAN_100 subnet 10.0.0.0/24 option default-router 10.0.0.254']),
    ],
    'dhcp_dns_server': [
        ('firewall',
         ['set service dhcp-server shared-network-name KG_VLAN_100 subnet 10.0.0.0/24 option name-server 10.0.3.53'],
         ['delete service dhcp-server shared-network-name KG_VLAN_100 subnet 10.0.0.0/24 option name-server']),
    ],
    'dhcp_pool_recreate': [
        ('firewall',
         ['set service dhcp-server shared-network-name KG_VLAN_110 subnet 10.0.1.0/24 subnet-id 110',
          'set service dhcp-server shared-network-name KG_VLAN_110 subnet 10.0.1.0/24 option default-router 10.0.1.1',
          'set service dhcp-server shared-network-name KG_VLAN_110 subnet 10.0.1.0/24 option name-server 10.0.3.53',
          'set service dhcp-server shared-network-name KG_VLAN_110 subnet 10.0.1.0/24 option domain-name campus.lab',
          'set service dhcp-server shared-network-name KG_VLAN_110 subnet 10.0.1.0/24 lease 86400',
          'set service dhcp-server shared-network-name KG_VLAN_110 subnet 10.0.1.0/24 static-mapping host-access-2 mac 02:00:0a:00:01:96',
          'set service dhcp-server shared-network-name KG_VLAN_110 subnet 10.0.1.0/24 static-mapping host-access-2 ip-address 10.0.1.150'],
         ['delete service dhcp-server shared-network-name KG_VLAN_110']),
    ],
    'dhcp_reservation_recreate': [
        ('firewall',
         ['set service dhcp-server shared-network-name KG_VLAN_110 subnet 10.0.1.0/24 static-mapping host-access-2 mac 02:00:0a:00:01:96',
          'set service dhcp-server shared-network-name KG_VLAN_110 subnet 10.0.1.0/24 static-mapping host-access-2 ip-address 10.0.1.150'],
         ['delete service dhcp-server shared-network-name KG_VLAN_110 subnet 10.0.1.0/24 static-mapping host-access-2']),
    ],
    'qos_class_rate': [
        ('wan-edge',
         ['tc class replace dev eth2 parent 1:1 classid 1:10 htb rate 8mbit ceil 10mbit prio 1 burst 1600b cburst 1600b'],
         ['tc class replace dev eth2 parent 1:1 classid 1:10 htb rate 1mbit ceil 10mbit prio 1 burst 1600b cburst 1600b']),
    ],
}


def test_every_fault_has_its_record_fault_and_its_plan() -> None:
    faults = {name for name, update in FAULTS.items() if update}
    assert set(RECORD_FAULTS) == faults == set(EXPECTED)


def test_the_healthy_graph_against_itself_compiles_to_nothing(healthy) -> None:
    compiled = compile_edit(healthy, healthy, records())
    assert compiled.delta.changes == []
    assert compiled.plan.unrepresentable == [] and changes(compiled.plan) == []


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_a_fault_compiles_to_its_native_repair_and_rollback(healthy, name: str) -> None:
    data = records()
    RECORD_FAULTS[name](data)
    compiled = compile_edit(with_update(healthy, FAULTS[name]), healthy, data)
    assert compiled.plan.unrepresentable == [], [(item.iri, item.why) for item in compiled.plan.unrepresentable]
    assert changes(compiled.plan) == EXPECTED[name]


@pytest.mark.parametrize("name", ["route_next_hop", "rule_action", "dhcp_gateway", "access_vlan", "qos_class_rate"])
def test_a_device_that_already_holds_the_repair_gets_nothing(healthy, name: str) -> None:
    """The records are healthy: the graph's repair is already on the device, so nothing is written (and nothing
    refused: the compiler compares the target with the device, not the device with the source graph)."""
    compiled = compile_edit(with_update(healthy, FAULTS[name]), healthy, records())
    assert changes(compiled.plan) == []


#: The two remove_ip faults the judge injected on campus_small (reports 6271 and ca35): the graph as the episode's
#: first build had it, against the records the judge saw before the subject ran.
REAL_FAULTS = {
    "remove_ip_firewall_eth2_140": (
        "DELETE DATA { :L3Interface_firewall_eth2_140 :interfaceAddress \"10.0.4.1/24\" ; "
        ":interfaceInSubnet :Subnet_10_0_4_0_24 }",
        [("firewall", ["set interfaces ethernet eth2 vif 140 address 10.0.4.1/24"],
          ["delete interfaces ethernet eth2 vif 140 address 10.0.4.1/24"])]),
    "remove_ip_wan-edge_eth2": (
        "DELETE DATA { :L3Interface_wan-edge_eth2 :interfaceAddress \"10.1.0.1/24\" ; "
        ":interfaceInSubnet :Subnet_10_1_0_0_24 }",
        [("wan-edge", ["ip address replace 10.1.0.1/24 dev eth2"], ["ip address del 10.1.0.1/24 dev eth2"])]),
}


@pytest.mark.parametrize("fault", sorted(REAL_FAULTS))
def test_a_real_remove_ip_fault_compiles_to_the_restore(healthy, fault: str) -> None:
    update, expected = REAL_FAULTS[fault]
    compiled = compile_edit(with_update(healthy, update), healthy, records(fault))
    assert compiled.plan.unrepresentable == []
    assert changes(compiled.plan) == expected


#: Edits the compiler refuses by name, each with a phrase of the refusal: what it cannot write, it does not approximate.
REFUSED = {
    # VyOS shapes with a `qos policy shaper`; the compiler writes Linux HTB classes only.
    "vyos_shaping": (replace(":ShapingRate_firewall_eth1", ":rateValue", '"1gbit"', '"10mbit"'),
                     "supported only on Linux"),
    # A Linux host forwards by its role, not by a leaf of its configuration.
    "linux_forwarding": (replace(":Device_wan-edge", ":ipForwarding", "true", "false"),
                         "not a leaf this compiler writes"),
    "vlan_creation": ('INSERT DATA { :VLANid_150 a :VLANid, owl:NamedIndividual ; :factKind "configuration" ; '
                      'rdfs:label "VLANid_150" ; :vlanNumber 150 } ; '
                      + replace(":L2Interface_switch-access-1_Ethernet3", ":accessVlan", ":VLANid_100",
                                ":VLANid_150"),
                      "VLAN lifecycle is not modelled"),
    "access_port_made_trunk": (
        "DELETE DATA { :L2Interface_switch-access-1_Ethernet3 :accessVlan :VLANid_100 } ; "
        "INSERT DATA { :L2Interface_switch-access-1_Ethernet3 :trunkAllowedVlan :VLANid_110 }",
        "changing a port between access and trunk"),
    "subnet_not_the_address_network": (
        replace(":L3Interface_dns-dmz_eth1", ":interfaceInSubnet", ":Subnet_172_16_3_0_24", ":Subnet_10_0_0_0_24"),
        "the network of none of its :interfaceAddress values"),
    "duplicate_address": ('INSERT DATA { :L3Interface_firewall_eth3 :interfaceAddress "172.16.1.254/24" }',
                          "duplicate-IP"),
}

#: Repairs of a shaping policy the device lost whole (tc shows no HTB hierarchy on wan-edge's eth2), from the graph
#: that lost the same nodes: the classes install under a root qdisc the graph does not own, so neither the whole
#: policy nor one class of it compiles.
_WAN_EDGE_SHAPING = ("QoSRule_wan-edge_eth2", "ShapingRate_wan-edge_eth2", "TransmitRate_wan-edge_eth2",
                     "Discriminant_wan-edge_eth2")
ROOTLESS = {
    "whole_policy": "DELETE { ?s ?p ?o } WHERE { ?s ?p ?o . FILTER("
                    + " || ".join(f'STRSTARTS(STR(?s), STR(:{name}))' for name in _WAN_EDGE_SHAPING) + ") }",
    "one_class": "DELETE { ?s ?p ?o } WHERE { ?s ?p ?o . FILTER(STRSTARTS(STR(?s), STR(:QoSRule_wan-edge_eth2_1_10))) }",
}


def _refused_whole(compiled, phrase: str) -> None:
    assert any(phrase in item.why for item in compiled.plan.unrepresentable), \
        [(item.iri, item.why) for item in compiled.plan.unrepresentable]
    assert changes(compiled.plan) == [], "a refused edit ships no half of itself"


@pytest.mark.parametrize("name", sorted(REFUSED))
def test_an_edit_the_compiler_cannot_write_is_refused_whole(healthy, name: str) -> None:
    update, phrase = REFUSED[name]
    _refused_whole(compile_edit(healthy, with_update(healthy, update), records()), phrase)


@pytest.mark.parametrize("name", sorted(ROOTLESS))
def test_shaping_classes_are_not_installed_without_their_root(healthy, name: str) -> None:
    data = records()
    data["wan-edge"]["running"]["interfaces"]["eth2"].update(
        {"class": "", "filter": "", "qdisc": "qdisc noqueue 0: root refcnt 2\n"})
    _refused_whole(compile_edit(with_update(healthy, ROOTLESS[name]), healthy, data), "root qdisc")
