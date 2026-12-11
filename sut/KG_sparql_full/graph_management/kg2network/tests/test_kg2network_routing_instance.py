""":routingAdminStatus must reach the device as the instance's own admin state.

The fault `set / network-instance default admin-state disable` leaves every static
route configured and removes every active one; with the state on the table, the
repair is one line and the routes that come back are the device's consequence.
Checked here: the syntax each backend writes, that a shut instance in the source
graph compiles to exactly one enable command judged on live evidence, that a live
value equal to the target is a no-op, that missing evidence refuses, and that the
evidence builder reads the SR Linux and VyOS shapes.
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from sut.KG_sparql_full.graph_management.kg2network import GraphContext, compile_delta, diff, load  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.backends import backend_for  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.order import ROUTING, ROUTING_INSTANCE  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.routing_instance_reconcile import (  # noqa: E402
    InstanceSeat, RoutingInstanceNativeEvidence, routing_instance_native_evidence)

KINDS = {"leaf1": "nokia_srlinux", "firewall": "vyosnetworks_vyos", "wan1": "linux"}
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


def graph_ttl(state: str, *, device: str = "leaf1", os: str = "SRLinux",
              vrf: str = "default") -> str:
    return HEADER + f"""
:RoutingTable_{device}_{vrf} a :Routing_Table, owl:NamedIndividual ;
    rdfs:label "RoutingTable_{device} ({vrf})"@en ; :factKind "configuration" ;
    :vrfName "{vrf}" ;
    :routingConfiguredOn :OS_{os}_{device} ;
    :routingAdminStatus "{state}" .
"""


def _plan(before_ttl: str, after_ttl: str, evidence):
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        (base / "before.ttl").write_text(before_ttl, encoding="utf-8")
        (base / "after.ttl").write_text(after_ttl, encoding="utf-8")
        before, after = load(base / "before.ttl"), load(base / "after.ttl")
        ctx_before = GraphContext(before, kinds=KINDS)
        ctx_after = GraphContext(after, kinds=KINDS)
        return compile_delta(diff(before, after), ctx_before, ctx_after,
                             routing_instance_evidence=evidence)


def test_backend_syntax() -> None:
    srl = backend_for("nokia_srlinux")
    assert srl.routing_instance_admin_state(vrf="default", enabled=True) == \
        "set / network-instance default admin-state enable"
    assert srl.routing_instance_admin_state(vrf="blue", enabled=False) == \
        "set / network-instance blue admin-state disable"
    vyos = backend_for("vyosnetworks_vyos")
    assert vyos.routing_instance_admin_state(vrf="default", enabled=False) == \
        "set system ip disable-forwarding"
    assert vyos.routing_instance_admin_state(vrf="default", enabled=True) == \
        "delete system ip disable-forwarding"
    # VyOS forwards or not as a whole; a named VRF has no such switch here.
    assert vyos.routing_instance_admin_state(vrf="blue", enabled=True) is None
    assert backend_for("linux").routing_instance_admin_state(vrf="default", enabled=True) is None
    for line in (srl.routing_instance_admin_state(vrf="default", enabled=True),
                 vyos.routing_instance_admin_state(vrf="default", enabled=True)):
        assert ";" not in line and "\n" not in line, line


def test_shut_instance_compiles_to_one_enable_before_any_route() -> None:
    evidence = RoutingInstanceNativeEvidence({InstanceSeat("leaf1", "default"): False})
    plan = _plan(graph_ttl("down"), graph_ttl("up"), evidence)
    assert plan.unrepresentable == [], plan.unrepresentable
    (mutation,) = plan.mutations
    assert mutation.target == "leaf1"
    assert mutation.seat.kind == "routing-instance" and mutation.seat.key == ("default",)
    assert mutation.forward == ("set / network-instance default admin-state enable",)
    assert mutation.rollback == ("set / network-instance default admin-state disable",)
    assert mutation.order == ROUTING_INSTANCE < ROUTING
    assert mutation.provenance == frozenset({":RoutingTable_leaf1_default"})


def _agent_named_table(state: str) -> str:
    """A table an agent minted: no device segment in the IRI, the link says it all."""
    return HEADER + f"""
:Table_leaf1 a :Routing_Table, owl:NamedIndividual ;
    rdfs:label "default"@en ; :factKind "configuration" ;
    :vrfName "default" ;
    :routingConfiguredOn :OS_SRLinux_leaf1 ;
    :routingAdminStatus "{state}" .
"""


def test_a_table_whose_iri_names_no_device_resolves_through_its_own_link() -> None:
    """:routingConfiguredOn owns the table itself, not only the routes inside it."""
    evidence = RoutingInstanceNativeEvidence({InstanceSeat("leaf1", "default"): False})
    plan = _plan(_agent_named_table("down"), _agent_named_table("up"), evidence)
    assert plan.unrepresentable == [], plan.unrepresentable
    (mutation,) = plan.mutations
    assert mutation.target == "leaf1"
    assert mutation.seat.kind == "routing-instance" and mutation.seat.key == ("default",)
    assert mutation.forward == ("set / network-instance default admin-state enable",)
    assert mutation.rollback == ("set / network-instance default admin-state disable",)


def test_live_state_equal_to_the_target_is_a_no_op() -> None:
    evidence = RoutingInstanceNativeEvidence({InstanceSeat("leaf1", "default"): True})
    plan = _plan(graph_ttl("down"), graph_ttl("up"), evidence)
    assert plan.mutations == [] and plan.unrepresentable == [], plan


def test_missing_evidence_refuses_by_name() -> None:
    plan = _plan(graph_ttl("down"), graph_ttl("up"), RoutingInstanceNativeEvidence())
    assert plan.mutations == []
    (issue,) = plan.unrepresentable
    assert issue.iri == ":RoutingTable_leaf1_default"
    assert "no fresh configured evidence for the routing instance default on leaf1" in issue.why


def test_a_value_outside_the_vocabulary_is_refused() -> None:
    evidence = RoutingInstanceNativeEvidence({InstanceSeat("leaf1", "default"): False})
    plan = _plan(graph_ttl("down"), graph_ttl("enabled"), evidence)
    assert plan.mutations == []
    (issue,) = plan.unrepresentable
    assert "outside the vocabulary" in issue.why


def test_linux_has_no_native_command() -> None:
    header = HEADER.replace("leaf1", "wan1").replace("SRLinux", "Alpine_Linux")
    before = header + graph_ttl("down", device="wan1", os="Alpine_Linux")[len(HEADER):]
    after = header + graph_ttl("up", device="wan1", os="Alpine_Linux")[len(HEADER):]
    evidence = RoutingInstanceNativeEvidence({InstanceSeat("wan1", "default"): False})
    plan = _plan(before, after, evidence)
    (issue,) = plan.unrepresentable
    assert "linux has no native command" in issue.why


def _contexts(ttl: str) -> tuple[GraphContext, GraphContext]:
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "g.ttl"
        path.write_text(ttl, encoding="utf-8")
        graph = load(path)
    return GraphContext(graph, kinds=KINDS), GraphContext(graph, kinds=KINDS)


def test_evidence_reads_the_sr_linux_and_vyos_shapes() -> None:
    before, after = _contexts(graph_ttl("down"))
    device_data = {"leaf1": {"kind": "nokia_srlinux", "running": {
        "network-instance": [{"name": "default", "admin-state": "disable"},
                             {"name": "mgmt", "admin-state": "enable"}]}}}
    evidence = routing_instance_native_evidence(device_data, before, after)
    assert evidence.states == {InstanceSeat("leaf1", "default"): False}

    fw = HEADER.replace("leaf1", "firewall").replace("SRLinux", "VyOS")
    fw_ttl = fw + graph_ttl("up", device="firewall", os="VyOS")[len(HEADER):]
    before, after = _contexts(fw_ttl)
    forwarding = {"firewall": {"kind": "vyosnetworks_vyos", "running": {
        "system": {"host-name": "firewall"}}}}
    assert routing_instance_native_evidence(forwarding, before, after).states == {
        InstanceSeat("firewall", "default"): True}
    shut = {"firewall": {"kind": "vyosnetworks_vyos", "running": {
        "system": {"ip": {"disable-forwarding": {}}}}}}
    assert routing_instance_native_evidence(shut, before, after).states == {
        InstanceSeat("firewall", "default"): False}
    # A device whose read failed contributes nothing: unknown, not enabled.
    failed = {"firewall": {"ok": False, "kind": "vyosnetworks_vyos", "running": {}}}
    assert routing_instance_native_evidence(failed, before, after).states == {}


def test_named_vrf_compiles_to_its_own_instance_switch() -> None:
    """56120af: the command names the table's own VRF, not the default instance.

    The seat is (target, :vrfName) and SR Linux keys the switch by that name;
    a table for `blue` must write `set / network-instance blue admin-state ...`
    in both directions, judged on the evidence recorded under the blue seat.
    """
    evidence = RoutingInstanceNativeEvidence({InstanceSeat("leaf1", "blue"): False})
    plan = _plan(graph_ttl("down", vrf="blue"), graph_ttl("up", vrf="blue"), evidence)
    assert plan.unrepresentable == [], plan.unrepresentable
    (mutation,) = plan.mutations
    assert mutation.seat.key == ("blue",)
    assert mutation.forward == ("set / network-instance blue admin-state enable",)
    assert mutation.rollback == ("set / network-instance blue admin-state disable",)
    assert mutation.provenance == frozenset({":RoutingTable_leaf1_blue"})
