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
    _eos_port_modes,
    _eos_vlan_memberships,
    vlan_membership_native_evidence,
)
from sut.KG_sparql_full.graph_management.kg2network.tests.test_kg2network_interface_evidence import _admin_graph, _admin_plan  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.tests.test_kg2network_vlan_membership import vlan  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.vlan_reconcile import PortModeObservation, VlanSeat  # noqa: E402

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


def test_joining_a_vlan_the_switch_does_not_declare_declares_it_first():
    """VLAN 100 is in no `vlan` block of the switch: the join needs it declared, in the same
    session, and the rollback deletes it once the trunk no longer allows it."""
    before = ARISTA_HEADER + vlan(140, "L2_sw_Po1", "L2_sw_Et3") + vlan(100)
    after = ARISTA_HEADER + vlan(140, "L2_sw_Po1", "L2_sw_Et3") + vlan(100, "L2_sw_Po1")
    plan = _vlan_plan(before, after)
    assert plan.unrepresentable == []
    (change,) = plan.to_ani()["changes"]
    assert change["commands"] == ["vlan 100", "interface Port-Channel1", "switchport trunk allowed vlan add 100"]
    assert change["rollback_commands"] == ["interface Port-Channel1", "switchport trunk allowed vlan remove 100",
                                           "no vlan 100"]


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


# -- a switch's VLAN database and a port's mode --------------------------------------

def test_a_port_mode_and_a_vlan_declaration_are_blocks_of_their_own():
    eos = backend_for("arista_ceos")
    assert eos.vlan_declaration(vlan=200) == ["vlan 200"]
    assert eos.delete_vlan_declaration(vlan=200) == ["no vlan 200"]
    # A trunk made from a port with no allowed list would carry every VLAN: pinned empty.
    assert eos.port_mode(port="Ethernet1", trunk=True, implicit_allowed=True) == \
        ["interface Ethernet1", "switchport mode trunk", "switchport trunk allowed vlan none"]
    assert eos.revert_port_mode(port="Ethernet1", trunk=True, implicit_allowed=True) == \
        ["interface Ethernet1", "switchport mode access", "no switchport trunk allowed vlan"]
    assert eos.port_mode(port="Ethernet1", trunk=True, implicit_allowed=False) == \
        ["interface Ethernet1", "switchport mode trunk"]
    assert eos.revert_port_mode(port="Ethernet1", trunk=True, implicit_allowed=False) == \
        ["interface Ethernet1", "switchport mode access"]
    assert eos.port_mode(port="Port-Channel1", trunk=False, implicit_allowed=True) == \
        ["interface Port-Channel1", "switchport mode access"]
    assert eos.revert_port_mode(port="Port-Channel1", trunk=False, implicit_allowed=True) == \
        ["interface Port-Channel1", "switchport mode trunk"]


#: RUNNING with Ethernet7, an access port of VLAN 140 that kept the allowed list of an
#: earlier trunk.
MODE_RUNNING = {"cmds": {**RUNNING["cmds"], "interface Ethernet7": {"cmds": {
    "switchport access vlan 140": None, "switchport trunk allowed vlan 130": None}}}}


def test_a_ports_mode_is_read_with_the_vlans_it_keeps_in_either_mode():
    ports = {"Port-Channel1", "Ethernet3", "Ethernet5", "Ethernet6", "Ethernet7", "Ethernet9",
             "Port-Channel999"}
    assert _eos_port_modes(MODE_RUNNING, ports) == {
        "Port-Channel1": PortModeObservation(True, 1, frozenset({130, 140})),
        "Ethernet3": PortModeObservation(False, 140, None),
        "Ethernet5": PortModeObservation(False, 1, None),          # no line: access, VLAN 1
        "Ethernet6": PortModeObservation(None),                    # routed: no mode
        "Ethernet7": PortModeObservation(False, 140, frozenset({130})),
        "Ethernet9": PortModeObservation(None),                    # not configured
        "Port-Channel999": PortModeObservation(True, 1, None),     # no list: every VLAN
    }


MODE_HEADER = ARISTA_HEADER + """\
:L2_sw_Et5 a :L2Interface, owl:NamedIndividual ;
    rdfs:label "Ethernet5"@en ; :factKind "configuration" ;
    :interfaceAdminStatus "up" ; :l2ManagedBy :OS_sw .
:L2_sw_Et7 a :L2Interface, owl:NamedIndividual ;
    rdfs:label "Ethernet7"@en ; :factKind "configuration" ;
    :interfaceAdminStatus "up" ; :l2ManagedBy :OS_sw .
""" + "".join(vlan(number) for number in (1, 130, 140))


def _port(iri: str, mode: str, *, access: int | None = None, trunk: tuple[int, ...] = ()) -> str:
    """A port's mode and VLANs, stated as generate_rml_L2 states them."""
    lines = [f':{iri} :interfaceMode "{mode}" .']
    if access is not None:
        lines.append(f":{iri} :accessVlan :VLANid_{access} .")
    lines += [f":{iri} :trunkAllowedVlan :VLANid_{number} ." for number in trunk]
    return "\n".join(lines) + "\n"


def _mode_plan(before_ttl: str, after_ttl: str, running=MODE_RUNNING, switches=("sw",)):
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "b.ttl").write_text(before_ttl, encoding="utf-8")
        (base / "a.ttl").write_text(after_ttl, encoding="utf-8")
        before, after = load(base / "b.ttl"), load(base / "a.ttl")
        kinds = {switch: "arista_ceos" for switch in switches}
        old_ctx, new_ctx = GraphContext(before, kinds=kinds), GraphContext(after, kinds=kinds)
        data = ({switch: {"kind": "arista_ceos", "running": running} for switch in switches}
                if running is not None else {})
        evidence = vlan_membership_native_evidence(data, old_ctx, new_ctx)
        return compile_delta(diff(before, after), old_ctx, new_ctx,
                             vlan_membership_evidence=evidence)


def test_an_access_port_becomes_a_trunk_carrying_exactly_its_stated_vlans():
    """Ethernet5 names no allowed list: the trunk is pinned to none, then allows 130 and
    140. VLAN 1, which a trunk no longer states, is left by no line: the port is in it by
    naming no access VLAN, and still names none as a trunk. The rollback returns it to
    the access port of VLAN 1 it was, with no allowed list."""
    plan = _mode_plan(MODE_HEADER + _port("L2_sw_Et5", "access", access=1),
                      MODE_HEADER + _port("L2_sw_Et5", "trunk", trunk=(130, 140)))
    assert plan.unrepresentable == []
    (change,) = plan.to_ani()["changes"]
    assert change["commands"] == [
        "interface Ethernet5", "switchport mode trunk", "switchport trunk allowed vlan none",
        "interface Ethernet5", "switchport trunk allowed vlan add 130",
        "interface Ethernet5", "switchport trunk allowed vlan add 140"]
    assert change["rollback_commands"] == [
        "interface Ethernet5", "switchport trunk allowed vlan remove 140",
        "interface Ethernet5", "switchport trunk allowed vlan remove 130",
        "interface Ethernet5", "switchport mode access", "no switchport trunk allowed vlan"]


def test_a_trunk_made_from_a_port_keeps_the_allowed_list_it_held():
    """Ethernet7 kept `allowed vlan 130`: as a trunk it carries 130 already, so only 140
    is added -- and VLAN 140, its access VLAN until now, changes form on the same port."""
    plan = _mode_plan(MODE_HEADER + _port("L2_sw_Et7", "access", access=140),
                      MODE_HEADER + _port("L2_sw_Et7", "trunk", trunk=(130, 140)))
    assert plan.unrepresentable == []
    (change,) = plan.to_ani()["changes"]
    assert change["commands"] == [
        "interface Ethernet7", "switchport mode trunk",
        "interface Ethernet7", "no switchport access vlan",
        "interface Ethernet7", "switchport trunk allowed vlan add 140"]
    assert change["rollback_commands"] == [
        "interface Ethernet7", "switchport trunk allowed vlan remove 140",
        "interface Ethernet7", "switchport access vlan 140",
        "interface Ethernet7", "switchport mode access"]


def test_a_trunk_becomes_an_access_port():
    plan = _mode_plan(MODE_HEADER + _port("L2_sw_Po1", "trunk", trunk=(130, 140)),
                      MODE_HEADER + _port("L2_sw_Po1", "access", access=130))
    assert plan.unrepresentable == []
    (change,) = plan.to_ani()["changes"]
    assert change["commands"] == [
        "interface Port-Channel1", "switchport mode access",
        "interface Port-Channel1", "switchport trunk allowed vlan remove 130",
        "interface Port-Channel1", "switchport trunk allowed vlan remove 140",
        "interface Port-Channel1", "switchport access vlan 130"]
    assert change["rollback_commands"] == [
        "interface Port-Channel1", "no switchport access vlan",
        "interface Port-Channel1", "switchport trunk allowed vlan add 140",
        "interface Port-Channel1", "switchport trunk allowed vlan add 130",
        "interface Port-Channel1", "switchport mode trunk"]


def test_a_port_already_in_the_mode_and_the_vlans_gets_nothing():
    plan = _mode_plan(MODE_HEADER + _port("L2_sw_Po1", "access"),
                      MODE_HEADER + _port("L2_sw_Po1", "trunk", trunk=(130, 140)))
    assert plan.unrepresentable == [] and plan.to_ani()["changes"] == []


def test_a_mode_change_without_the_live_mode_is_refused():
    plan = _mode_plan(MODE_HEADER + _port("L2_sw_Et5", "access", access=1),
                      MODE_HEADER + _port("L2_sw_Et5", "trunk", trunk=(130,)), running=None)
    assert plan.mutations == []
    assert [item.why for item in plan.unrepresentable] == [
        "the live mode of Ethernet5 on sw is unknown, so its change to 'trunk' cannot be "
        "judged; graph state is not device evidence"]


def test_the_same_vlan_in_the_other_form_without_a_mode_change_is_refused():
    """Ethernet3 carries VLAN 140 untagged; stating it tagged, the mode left "access", is
    no membership change and was compiled to nothing before the seat's form was read."""
    plan = _mode_plan(MODE_HEADER + _port("L2_sw_Et3", "access", access=140),
                      MODE_HEADER + ':L2_sw_Et3 :interfaceMode "access" ; :trunkAllowedVlan :VLANid_140 .\n')
    assert plan.mutations == []
    assert any("is an access port on sw" in item.why and ":interfaceMode" in item.why
               for item in plan.unrepresentable), plan.unrepresentable


def test_a_vlan_created_with_the_ports_that_join_it_compiles_and_one_no_port_carries_does_not():
    created = vlan(200) + ':L2_sw_Et5 :interfaceMode "access" ; :accessVlan :VLANid_200 .\n'
    plan = _mode_plan(MODE_HEADER + _port("L2_sw_Et5", "access", access=1),
                      MODE_HEADER.replace(vlan(1), "") + created)
    assert plan.unrepresentable == []
    (change,) = plan.to_ani()["changes"]
    assert change["commands"] == ["vlan 200", "interface Ethernet5", "switchport access vlan 200"]
    assert change["rollback_commands"] == ["interface Ethernet5", "no switchport access vlan",
                                           "no vlan 200"]

    plan = _mode_plan(MODE_HEADER, MODE_HEADER + vlan(200))
    assert any("no port carries" in item.why for item in plan.unrepresentable), plan.unrepresentable


# -- the default access VLAN: VLAN 1, the access VLAN of a port that names none ---------

#: A second switch beside sw, read from the same running configuration: its Ethernet5 too
#: an unconfigured port, so an access port of VLAN 1.
SECOND_SWITCH = """\
:PhysicalChassis_sw2 a :PhysicalChassis, owl:NamedIndividual ;
    rdfs:label "sw2"@en ; :factKind "configuration" .
:OS_sw2 a :Device, owl:NamedIndividual ;
    rdfs:label "sw2_EOS"@en ; :factKind "configuration" ;
    :hostedOn :PhysicalChassis_sw2 .
:L2_sw2_Et5 a :L2Interface, owl:NamedIndividual ;
    rdfs:label "Ethernet5"@en ; :factKind "configuration" ;
    :interfaceAdminStatus "up" ; :l2ManagedBy :OS_sw2 .
"""


def test_a_port_leaves_vlan_1_by_its_join_alone_when_the_switches_runs_interleave():
    """vlan.vlan_rollout.m1, 2026-12-17: the IoT ports, unconfigured, joined VLAN 170 on
    every switch. With several switches the plan's runs interleave -- every switch's
    declaration, then every switch's leave, then every join -- so a port's leave of
    VLAN 1 was a session of its own: `no switchport access vlan` on a port that names no
    access VLAN, which EOS answered with no difference, and the ANI failed the change and
    rolled the whole apply back. No run may be such a no-op: the move out of VLAN 1 is
    the join alone, and its rollback lands the port back in VLAN 1."""
    header = MODE_HEADER + SECOND_SWITCH
    plan = _mode_plan(
        header + _port("L2_sw_Et5", "access", access=1) + _port("L2_sw2_Et5", "access", access=1),
        header + vlan(200) + _port("L2_sw_Et5", "access", access=200)
        + _port("L2_sw2_Et5", "access", access=200),
        switches=("sw", "sw2"))
    assert plan.unrepresentable == []
    assert [(change["target"], change["commands"], change["rollback_commands"])
            for change in plan.to_ani()["changes"]] == [
        ("sw", ["vlan 200"], ["no vlan 200"]),
        ("sw2", ["vlan 200"], ["no vlan 200"]),
        ("sw", ["interface Ethernet5", "switchport access vlan 200"],
         ["interface Ethernet5", "no switchport access vlan"]),
        ("sw2", ["interface Ethernet5", "switchport access vlan 200"],
         ["interface Ethernet5", "no switchport access vlan"]),
    ]


def test_a_port_moves_into_vlan_1_by_its_leave_alone():
    """Ethernet3 leaves VLAN 140 for VLAN 1: the leave puts it there, and a join of VLAN 1
    after it (`switchport access vlan 1`) would write nothing, a no-op in a session of its
    own. The rollback gives the port its VLAN 140 back."""
    plan = _mode_plan(MODE_HEADER + _port("L2_sw_Et3", "access", access=140),
                      MODE_HEADER + _port("L2_sw_Et3", "access", access=1))
    assert plan.unrepresentable == []
    (change,) = plan.to_ani()["changes"]
    assert change["commands"] == ["interface Ethernet3", "no switchport access vlan"]
    assert change["rollback_commands"] == ["interface Ethernet3", "switchport access vlan 140"]


def test_leaving_vlan_1_for_no_other_vlan_is_refused():
    """An access port is always in a VLAN: one that names none is in VLAN 1, and no line
    takes it out. Dropping its VLAN 1, the port still an access port joining no other
    VLAN, is refused by name rather than sent as a line the switch answers with no
    difference."""
    plan = _mode_plan(MODE_HEADER + _port("L2_sw_Et5", "access", access=1),
                      MODE_HEADER + _port("L2_sw_Et5", "access"))
    assert plan.mutations == []
    assert [item.why for item in plan.unrepresentable] == [
        "Ethernet5 on sw leaves VLAN 1, the VLAN an access port of 'arista_ceos' is in when it "
        "names none: no command takes the port out of it. State the VLAN the port moves to, "
        "or make it a trunk"]


def test_a_vlan_deleted_while_something_still_names_it_is_refused():
    svi = (":L3_sw_Vlan140 a :L3Interface, owl:NamedIndividual ; rdfs:label \"Vlan140\"@en ; "
           ":factKind \"configuration\" ; :l3ManagedBy :OS_sw ; :onVlan :VLANid_140 .\n")
    plan = _mode_plan(MODE_HEADER + svi + _port("L2_sw_Et3", "access", access=140),
                      MODE_HEADER.replace(vlan(140), "") + svi + _port("L2_sw_Et3", "access", access=1))
    assert plan.mutations == []
    assert any("something still names" in item.why and ":L3_sw_Vlan140" in item.why
               for item in plan.unrepresentable), plan.unrepresentable
