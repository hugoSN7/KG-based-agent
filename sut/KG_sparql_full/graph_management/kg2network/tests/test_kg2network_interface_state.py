""":interfaceAdminStatus must reach the device, and its compensation must undo it.

The property is the one thing an interface individual configures on its own, and it is
the reason the three interface classes have an emitter at all. What is checked here:

  - the syntax each backend writes, port-level and subinterface-level;
  - that a shut port in the faulty graph compiles to exactly one enable command;
  - that L1 and L2 describing the same physical port -- which is what an SR Linux
    shutdown produces, one `admin-state` leaf read into both layers -- do not submit the
    same line twice;
  - that a change touching an interface without touching its admin state emits nothing;
  - that a value outside the SHACL vocabulary is refused rather than coerced.

The graph fixtures are written inline rather than loaded from `faulty_graph/`: the
shipped snapshots predate the property and carry no admin state at all.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

# tests/ -> kg2network/ -> graph_management/: the package is imported by name.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sut.KG_sparql_full.graph_management.kg2network import GraphContext, compile_delta, diff, load  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.backends import backend_for  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.order import INTERFACE  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.tests.interface_evidence_fixture import (  # noqa: E402
    fixture_admin_evidence,
)

KINDS = {"leaf1": "nokia_srlinux"}

HEADER = """\
@prefix : <http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .

:PhysicalChassis_leaf1 a :PhysicalChassis, owl:NamedIndividual ;
    rdfs:label "leaf1"@en ; :factKind "configuration" .

:OS_SRLinux_leaf1 a :Device, owl:NamedIndividual ;
    rdfs:label "leaf1_SRLinux"@en ; :factKind "configuration" ;
    :hostedOn :PhysicalChassis_leaf1 .
"""

# One physical port and the L3 interface above it, each with its own admin state --
# the shape `generate_rml_L1/L2/L3` produce for a routed SR Linux port.
def graph_ttl(*, l1: str, l2: str, l3: str, vlan: str | None = None) -> str:
    onvlan = f" ;\n    :onVlan :VLANid_{vlan}" if vlan else ""
    return HEADER + f"""
:L1_leaf1_ethernet-1_30 a :L1Interface, owl:NamedIndividual ;
    rdfs:label "ethernet-1/30"@en ; :factKind "configuration" ;
    :belongsTo :PhysicalChassis_leaf1 ;
    :interfaceAdminStatus "{l1}" .

:L2_leaf1_ethernet-1_30 a :L2Interface, owl:NamedIndividual ;
    rdfs:label "ethernet-1/30"@en ; :factKind "configuration" ;
    :l2ManagedBy :OS_SRLinux_leaf1 ;
    :logicallyBoundTo :L1_leaf1_ethernet-1_30 ;
    :interfaceAdminStatus "{l2}" .

:L3_leaf1_ethernet-1_10_0 a :L3Interface, owl:NamedIndividual ;
    rdfs:label "ethernet-1/10.0"@en ; :factKind "configuration" ;
    :l3ManagedBy :OS_SRLinux_leaf1 ;
    :interfaceAdminStatus "{l3}"{onvlan} .
"""


def _plan(before_ttl: str, after_ttl: str):
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "before.ttl").write_text(before_ttl, encoding="utf-8")
        (base / "after.ttl").write_text(after_ttl, encoding="utf-8")
        before, after = load(base / "before.ttl"), load(base / "after.ttl")
        ctx_before = GraphContext(before, kinds=KINDS)
        ctx_after = GraphContext(after, kinds=KINDS)
        return compile_delta(
            diff(before, after), ctx_before, ctx_after,
            admin_evidence=fixture_admin_evidence(ctx_before, ctx_after))


def test_backend_syntax() -> None:
    srl = backend_for("nokia_srlinux")
    assert srl.interface_admin_state(interface="ethernet-1/30", subinterface=None,
                                     enabled=True) == \
        "set / interface ethernet-1/30 admin-state enable"
    assert srl.interface_admin_state(interface="ethernet-1/10", subinterface="0",
                                     enabled=False) == \
        "set / interface ethernet-1/10 subinterface 0 admin-state disable"

    # VyOS has no admin-state leaf: the state is the presence of a `disable` node, so
    # enabling is a delete. A `set ... disable false` would be rejected by the parser.
    vyos = backend_for("vyosnetworks_vyos")
    assert vyos.interface_admin_state(interface="eth0", subinterface=None,
                                      enabled=False) == "set interfaces ethernet eth0 disable"
    # The subinterface is a vif node, matching the applied states (`set interfaces
    # ethernet eth1 vif 10 ...`); the dotted spelling is not in the config tree.
    assert vyos.interface_admin_state(interface="eth1", subinterface="10",
                                      enabled=True) == \
        "delete interfaces ethernet eth1 vif 10 disable"
    # A bundle lives under `interfaces bonding`, as the campus labs' firewall-interne
    # holds its LAN VLANs (`set interfaces bonding bond0 vif 100 ...`); VyOS has no
    # `interfaces ethernet bond0`.
    assert vyos.interface_admin_state(interface="bond0", subinterface="100",
                                      enabled=True) == \
        "delete interfaces bonding bond0 vif 100 disable"
    assert vyos.interface_address(interface="bond0", subinterface="120",
                                  address="10.0.2.1/24") == \
        "set interfaces bonding bond0 vif 120 address 10.0.2.1/24"

    linux = backend_for("linux")
    assert linux.interface_admin_state(interface="eth0", subinterface=None,
                                       enabled=True) == "ip link set eth0 up"
    # No `dev` keyword: all 24 interface lines in the shipped states spell it
    # this way, and a compiled plan is compared against those.

    # ANI takes one native command per entry.
    for backend in (srl, vyos, linux):
        line = backend.interface_admin_state(interface="eth0", subinterface=None, enabled=True)
        assert ";" not in line and "\n" not in line, line
    print("  backend syntax     : SR Linux / VyOS / Linux, ANI-safe")


def test_shut_port_compiles_to_one_enable() -> None:
    """The realistic SR Linux fault: one leaf read into both L1 and L2.

    Two individuals change, and they are the same object on the device. One command is
    the right answer; two would be a no-op repeat that the benchmark still counts.
    """
    plan = _plan(graph_ttl(l1="down", l2="down", l3="up"),
                 graph_ttl(l1="up", l2="up", l3="up"))
    assert plan.unrepresentable == [], plan.unrepresentable
    payload = plan.to_ani()
    assert payload["changes"] == [{
        "target": "leaf1",
        "commands": ["set / interface ethernet-1/30 admin-state enable"],
        "rollback_commands": ["set / interface ethernet-1/30 admin-state disable"],
        "reason": "ethernet-1/30 is administratively up in the target graph",
    }], payload
    assert all(c.order == INTERFACE for c in plan.commands), \
        "interface state must run before addressing and routing"
    print("  shut port          : one enable, one compensation, band 10")


def test_l3_shutdown_addresses_the_subinterface() -> None:
    """An L3 interface shut over a live port is a normal configuration, not a conflict.

    It must reach the subinterface leaf, not the port: enabling the port instead would
    report a repair while the interface the graph named stays down.
    """
    plan = _plan(graph_ttl(l1="up", l2="up", l3="down"),
                 graph_ttl(l1="up", l2="up", l3="up"))
    payload = plan.to_ani()
    assert payload["changes"][0]["commands"] == [
        "set / interface ethernet-1/10 subinterface 0 admin-state enable"], payload
    print("  L3 shutdown        : lands on the subinterface, not the port")


def test_port_and_its_subinterface_reconcile_in_one_device_projection() -> None:
    """Optional subinterface keys must sort deterministically, not compare None to str."""
    before = graph_ttl(l1="down", l2="down", l3="down").replace(
        "ethernet-1/10.0", "ethernet-1/30.0")
    after = graph_ttl(l1="up", l2="up", l3="up").replace(
        "ethernet-1/10.0", "ethernet-1/30.0")

    plan = _plan(before, after)

    assert plan.unrepresentable == [], plan.unrepresentable
    changes = plan.to_ani()["changes"]
    assert [line for change in changes for line in change["commands"]] == [
        "set / interface ethernet-1/30 admin-state enable",
        "set / interface ethernet-1/30 subinterface 0 admin-state enable",
    ]


def test_rollback_restores_the_previous_state() -> None:
    """Both directions, so the compensation is the inverse and not a fixed 'enable'."""
    plan = _plan(graph_ttl(l1="up", l2="up", l3="up"),
                 graph_ttl(l1="down", l2="down", l3="up"))
    change = plan.to_ani()["changes"][0]
    assert change["commands"] == ["set / interface ethernet-1/30 admin-state disable"], change
    assert change["rollback_commands"] == [
        "set / interface ethernet-1/30 admin-state enable"], change
    print("  rollback           : the inverse of the forward, both ways")


def test_change_that_is_not_the_admin_state_emits_nothing() -> None:
    """A VLAN move re-asserts no admin state, and since 2026-08-31 is named.

    VLAN membership is operational and has no emitter yet (the KNOWN GAP note in
    emitters/__init__.py). The old expectation here -- silence with no coverage
    gap -- was exactly the campaign wall: an edit the ontology permits vanishing
    without a word. The admin state must still not be touched.
    """
    plan = _plan(graph_ttl(l1="up", l2="up", l3="up", vlan="10"),
                 graph_ttl(l1="up", l2="up", l3="up", vlan="20"))
    assert plan.to_ani()["changes"] == [], plan.to_ani()
    named = [u for u in plan.unrepresentable if ":onVlan" in u.why]
    assert named and "not represented by this compiler" in named[0].why, (
        plan.unrepresentable)
    print("  unrelated change   : no command, the unread predicate is named")


def test_repair_beside_an_unread_edit_must_not_dispatch_alone() -> None:
    """Cross-subject atomicity: an admin repair next to an :onVlan move.

    The repair renders, but the plan carries the named refusal, and a plan with
    unrepresentable differences is refused at the apply boundary -- dispatching
    the repair while the VLAN move evaporates would land the network in a state
    neither graph describes.
    """
    plan = _plan(graph_ttl(l1="down", l2="down", l3="up", vlan="10"),
                 graph_ttl(l1="up", l2="up", l3="up", vlan="20"))
    assert plan.mutations or plan.commands, "the admin repair must still render"
    assert any(":onVlan" in u.why for u in plan.unrepresentable), (
        plan.unrepresentable)
    print("  cross-subject      : repair rendered, veto rides beside it")


def test_value_outside_the_vocabulary_is_refused() -> None:
    """SHACL closes the property to 'up'/'down'; a third value must not be coerced.

    Mapping "shutdown" onto "down" would emit the opposite of what a typo asked for. It
    surfaces as an Unrepresentable, which the caller sees, instead.
    """
    plan = _plan(graph_ttl(l1="up", l2="up", l3="up"),
                 graph_ttl(l1="shutdown", l2="up", l3="up"))
    assert plan.to_ani()["changes"] == [], plan.to_ani()
    assert len(plan.unrepresentable) == 1, plan.unrepresentable
    assert "interfaceAdminStatus" in plan.unrepresentable[0].why, plan.unrepresentable[0].why
    print("  bad value          : reported, not coerced")


def test_removed_interface_is_reported_not_shut() -> None:
    """An interface leaving the graph must not compile into an outage."""
    after = HEADER + """
:L2_leaf1_ethernet-1_30 a :L2Interface, owl:NamedIndividual ;
    rdfs:label "ethernet-1/30"@en ; :factKind "configuration" ;
    :l2ManagedBy :OS_SRLinux_leaf1 ;
    :interfaceAdminStatus "up" .
"""
    plan = _plan(graph_ttl(l1="up", l2="up", l3="up"), after)
    assert plan.to_ani()["changes"] == [], plan.to_ani()
    whys = {u.iri: u.why for u in plan.unrepresentable}
    # The unique L3 seat is unknown in the target and remains a visible refusal.
    assert ":L3_leaf1_ethernet-1_10_0" in whys, whys
    # The surviving L2 lost its :logicallyBoundTo link. That used to pass as an
    # alias no-op; since 2026-08-31 it is a named refusal -- the link is the only
    # graph representation of LAG membership, no projector reads it, and treating
    # its loss as harmless would silently drop a bond-membership edit.
    assert ":L2_leaf1_ethernet-1_30" in whys, whys
    assert ":logicallyBoundTo" in whys[":L2_leaf1_ethernet-1_30"], whys
    print("  removed interface  : both gaps reported by name, no shutdown emitted")


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
    print("\ninterface admin-state: every check passed")
