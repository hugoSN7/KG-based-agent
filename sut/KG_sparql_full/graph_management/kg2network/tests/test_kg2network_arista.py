"""Arista EOS: the campus labs' switches, read from their running configuration and
written as modal blocks.

The evidence is the running configuration the ANI returns in JSON (`show
running-config | json`): every block keyed by the line opening it, its `cmds` the
lines beneath, a default never printed. A write is a block -- the interface line,
then the setting -- because the ANI applies a target's lines in order in one EOS
configuration session. The lines are the reference state's (benchmarks/testbeds/
campus_fabric.py), applied live on cEOS 4.36.1F.
"""
from __future__ import annotations

from pathlib import Path
import sys
import tempfile

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sut.KG_sparql_full.graph_management.kg2network import GraphContext, compile_delta, diff, load  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.backends import backend_for  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.interface_evidence import (  # noqa: E402
    AdminSeat,
    MtuSeat,
    _eos_admin_states,
    _eos_mtus,
    _eos_vlan_memberships,
    vlan_membership_native_evidence,
)
from sut.KG_sparql_full.graph_management.kg2network.tests.test_kg2network_interface_evidence import _admin_graph, _admin_plan  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.tests.test_kg2network_vlan_membership import vlan  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.vlan_reconcile import VlanSeat  # noqa: E402

#: What `show running-config | json` answers on switch-access-4 of campus_medium,
#: Ethernet5 added as an unconfigured port and Ethernet6 as a routed one.
RUNNING = {"cmds": {
    "vlan 130": {"cmds": {"name KG_VLAN_130": None}},
    "vlan 140": {"cmds": {"name KG_VLAN_140": None}},
    "interface Port-Channel1": {"cmds": {
        "description Trunk to switch-aggregate-1, switch-aggregate-2": None,
        "switchport trunk allowed vlan 130,140": None,
        "switchport mode trunk": None}},
    "interface Ethernet1": {"cmds": {"channel-group 1 mode active": None}},
    "interface Ethernet2": {"cmds": {"channel-group 1 mode active": None, "shutdown": None}},
    "interface Ethernet3": {"cmds": {"switchport access vlan 140": None, "mtu 9000": None}},
    "interface Ethernet4": {"cmds": {"switchport access vlan 130": None}},
    "interface Ethernet5": {"cmds": {}},
    "interface Ethernet6": {"cmds": {"no switchport": None}},
    "interface Port-Channel999": {"cmds": {"switchport mode trunk": None}},
}}


def test_a_setting_is_the_interface_line_then_the_setting():
    eos = backend_for("arista_ceos")
    assert eos.interface_admin_state(interface="Ethernet3", subinterface=None, enabled=False) == \
        ["interface Ethernet3", "shutdown"]
    assert eos.interface_admin_state(interface="Port-Channel1", subinterface=None, enabled=True) == \
        ["interface Port-Channel1", "no shutdown"]
    assert eos.interface_mtu(interface="Vlan4094", subinterface=None, layer="ip", mtu=1500) == \
        ["interface Vlan4094", "mtu 1500"]
    assert eos.interface_mtu(interface="Vlan4094", subinterface=None, layer="ip", mtu=None) == \
        ["interface Vlan4094", "no mtu"]
    assert eos.vlan_member(port="Port-Channel1", vlan=140, tagged=True) == \
        ["interface Port-Channel1", "switchport trunk allowed vlan add 140"]
    assert eos.delete_vlan_member(port="Port-Channel1", vlan=140, tagged=True) == \
        ["interface Port-Channel1", "switchport trunk allowed vlan remove 140"]
    assert eos.vlan_member(port="Ethernet3", vlan=140, tagged=False) == \
        ["interface Ethernet3", "switchport access vlan 140"]
    assert eos.delete_vlan_member(port="Ethernet3", vlan=140, tagged=False) == \
        ["interface Ethernet3", "no switchport access vlan"]


@pytest.mark.parametrize("call", [
    lambda eos: eos.interface_mtu(interface="Ethernet3", subinterface=None, layer="port", mtu=9000),
    lambda eos: eos.interface_admin_state(interface="Ethernet3", subinterface="0", enabled=True),
    lambda eos: eos.interface_address(interface="Vlan4094", address="172.31.0.1/30", subinterface=None),
    lambda eos: eos.static_route(prefix="0.0.0.0/0", next_hop="10.0.0.1", discard=False, group=None),
    lambda eos: eos.firewall_rule(ruleset="X", order=10, action="accept", protocol=None,
                                  destination_port=None, source=None, destination=None),
])
def test_what_one_line_cannot_carry_or_a_switch_does_not_hold_is_refused(call):
    with pytest.raises(ValueError):
        call(backend_for("arista_ceos"))


def test_admin_state_is_the_presence_of_shutdown():
    seats = {AdminSeat("sw", name, None) for name in ("Ethernet1", "Ethernet2", "Port-Channel1", "Ethernet9")}
    assert _eos_admin_states(RUNNING, seats) == {
        AdminSeat("sw", "Ethernet1", None): True,
        AdminSeat("sw", "Ethernet2", None): False,
        AdminSeat("sw", "Port-Channel1", None): True,
    }, "a port the configuration does not hold has no observed state"


def test_the_ip_mtu_is_the_mtu_line_and_the_default_without_one():
    seats = {MtuSeat("sw", "Ethernet3", None, "ip"), MtuSeat("sw", "Ethernet4", None, "ip"),
             MtuSeat("sw", "Ethernet4", None, "port")}
    assert _eos_mtus(RUNNING, seats) == {
        MtuSeat("sw", "Ethernet3", None, "ip"): 9000,
        MtuSeat("sw", "Ethernet4", None, "ip"): None,
    }


def test_vlan_membership_reads_trunks_access_ports_and_their_defaults():
    seats = {VlanSeat("sw", "Port-Channel1", 140), VlanSeat("sw", "Port-Channel1", 100),
             VlanSeat("sw", "Ethernet3", 140), VlanSeat("sw", "Ethernet4", 140),
             VlanSeat("sw", "Ethernet5", 1), VlanSeat("sw", "Ethernet6", 140),
             VlanSeat("sw", "Port-Channel999", 130)}
    observed = _eos_vlan_memberships(RUNNING, seats)
    view = {(seat.port, seat.vlan): (o.present, o.vlan_exists, o.tagged) for seat, o in observed.items()}
    assert view == {
        ("Port-Channel1", 140): (True, True, True),
        ("Port-Channel1", 100): (False, False, True),     # VLAN 100 is not declared here
        ("Ethernet3", 140): (True, True, False),
        ("Ethernet4", 140): (False, True, False),
        ("Ethernet5", 1): (True, True, False),             # no access vlan: VLAN 1
        ("Ethernet6", 140): (False, True, False),          # routed, no VLAN
        ("Port-Channel999", 130): (True, True, True),      # no allowed list: every VLAN
    }


ARISTA_HEADER = """\
@prefix : <http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .

:PhysicalChassis_sw a :PhysicalChassis, owl:NamedIndividual ;
    rdfs:label "sw"@en ; :factKind "configuration" .
:OS_sw a :Device, owl:NamedIndividual ;
    rdfs:label "sw_EOS"@en ; :factKind "configuration" ;
    :hostedOn :PhysicalChassis_sw .
:L2_sw_Po1 a :L2Interface, owl:NamedIndividual ;
    rdfs:label "Port-Channel1"@en ; :factKind "configuration" ;
    :interfaceAdminStatus "up" ; :l2ManagedBy :OS_sw .
:L2_sw_Et3 a :L2Interface, owl:NamedIndividual ;
    rdfs:label "Ethernet3"@en ; :factKind "configuration" ;
    :interfaceAdminStatus "up" ; :l2ManagedBy :OS_sw .
:L2_sw_Et4 a :L2Interface, owl:NamedIndividual ;
    rdfs:label "Ethernet4"@en ; :factKind "configuration" ;
    :interfaceAdminStatus "up" ; :l2ManagedBy :OS_sw .
"""


def _vlan_plan(before_ttl: str, after_ttl: str):
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "b.ttl").write_text(before_ttl, encoding="utf-8")
        (base / "a.ttl").write_text(after_ttl, encoding="utf-8")
        before, after = load(base / "b.ttl"), load(base / "a.ttl")
        kinds = {"sw": "arista_ceos"}
        old_ctx, new_ctx = GraphContext(before, kinds=kinds), GraphContext(after, kinds=kinds)
        evidence = vlan_membership_native_evidence(
            {"sw": {"kind": "arista_ceos", "running": RUNNING}}, old_ctx, new_ctx)
        return compile_delta(diff(before, after), old_ctx, new_ctx,
                             vlan_membership_evidence=evidence)


def test_a_vlan_leaves_a_trunk_through_its_allowed_list():
    before = ARISTA_HEADER + vlan(130, "L2_sw_Po1", "L2_sw_Et4") + vlan(140, "L2_sw_Po1", "L2_sw_Et3")
    after = ARISTA_HEADER + vlan(130, "L2_sw_Po1", "L2_sw_Et4") + vlan(140, "L2_sw_Et3")
    plan = _vlan_plan(before, after)
    assert plan.unrepresentable == []
    (change,) = plan.to_ani()["changes"]
    assert change["target"] == "sw"
    assert change["commands"] == ["interface Port-Channel1", "switchport trunk allowed vlan remove 140"]
    assert change["rollback_commands"] == ["interface Port-Channel1", "switchport trunk allowed vlan add 140"]


def test_an_access_port_moves_by_leaving_then_joining_in_one_session():
    """The leave alone would put the port in VLAN 1; the join after it, in the same
    session, is what the port ends up with."""
    before = ARISTA_HEADER + vlan(130, "L2_sw_Po1", "L2_sw_Et4") + vlan(140, "L2_sw_Po1", "L2_sw_Et3")
    after = ARISTA_HEADER + vlan(130, "L2_sw_Po1", "L2_sw_Et4", "L2_sw_Et3") + vlan(140, "L2_sw_Po1")
    plan = _vlan_plan(before, after)
    assert plan.unrepresentable == []
    (change,) = plan.to_ani()["changes"]
    assert change["commands"] == ["interface Ethernet3", "no switchport access vlan",
                                  "interface Ethernet3", "switchport access vlan 130"]
    assert change["rollback_commands"] == ["interface Ethernet3", "no switchport access vlan",
                                           "interface Ethernet3", "switchport access vlan 140"]


def test_joining_a_vlan_the_switch_does_not_declare_is_refused():
    before = ARISTA_HEADER + vlan(140, "L2_sw_Po1", "L2_sw_Et3") + vlan(100)
    after = ARISTA_HEADER + vlan(140, "L2_sw_Po1", "L2_sw_Et3") + vlan(100, "L2_sw_Po1")
    plan = _vlan_plan(before, after)
    assert plan.to_ani()["changes"] == []
    assert any("VLAN 100" in item.why for item in plan.unrepresentable), plan.unrepresentable


def test_a_shut_port_is_reopened_from_its_live_shutdown():
    before = _admin_graph("sw", {"Ethernet2": "down"})
    after = _admin_graph("sw", {"Ethernet2": "up"})
    plan, evidence, _old, _new = _admin_plan(
        before, after, {"sw": {"kind": "arista_ceos", "running": RUNNING}},
        device="sw", kind="arista_ceos")
    assert evidence.states == {AdminSeat("sw", "Ethernet2", None): False}
    (change,) = plan.to_ani()["changes"]
    assert change["commands"] == ["interface Ethernet2", "no shutdown"]
    assert change["rollback_commands"] == ["interface Ethernet2", "shutdown"]
