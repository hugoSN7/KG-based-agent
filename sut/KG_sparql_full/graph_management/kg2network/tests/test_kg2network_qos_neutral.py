"""A QoS rule pulled into a delta by its interface's admin state renders nothing.

`diff` pulls an unchanged individual in when one it points at changed. A QoS rule
activated on a vif is pulled in when the vif's administrative state moves -- the
repair of `disable_interface.m1` on campus_medium, whose vif `bond0.110` carries the
VOIP class. Nothing the rule states changed and no shaping configuration depends on
an admin state, so the QoS reconciler claims it with nothing to emit. Before, it
projected the rule, found a VyOS shaper it cannot write, and refused the plan: the
interface repair with it.
"""
from __future__ import annotations

from pathlib import Path
import sys

from rdflib import Graph

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sut.KG_sparql_full.graph_management.kg2network.context import GraphContext  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.model import Change, ChangeKind, Delta, Individual  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.qos_reconcile import _shaping_neutral, reconcile_qos  # noqa: E402

NS = "http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#"
VIF = ":L3_firewall-interne_bond0_110"


def _vif(**properties) -> Individual:
    return Individual(VIF, frozenset({":L3Interface"}), {
        "http://www.w3.org/2000/01/rdf-schema#label": ("bond0.110",),
        ":interfaceAdminStatus": ("up",), **properties})


def _rule() -> Individual:
    return Individual(":QoSRule_firewall-interne_bond0_VOIP", frozenset({":QoSRule"}), {
        ":activatedOnL3": (NS + VIF[1:],), ":setPriority": ("1",)})


def _delta(vif_after: Individual) -> Delta:
    rule = _rule()
    return Delta(changes=[Change(ChangeKind.MODIFIED, _vif(), vif_after),
                          Change(ChangeKind.MODIFIED, rule, rule)])


def test_a_rule_pulled_in_by_an_admin_state_is_claimed_with_nothing_to_emit():
    delta = _delta(_vif(**{":interfaceAdminStatus": ("down",)}))
    result = reconcile_qos(delta, GraphContext(Graph(), kinds={}), GraphContext(Graph(), kinds={}))
    assert result.handled == {":QoSRule_firewall-interne_bond0_VOIP"}
    assert result.mutations == [] and result.unrepresentable == []


def test_a_renamed_interface_still_reaches_the_rule():
    """A name is what the shaper is attached by: that change is the reconciler's."""
    changes = {c.subject.iri: c for c in _delta(_vif(**{
        "http://www.w3.org/2000/01/rdf-schema#label": ("bond0.111",)})).changes}
    assert not _shaping_neutral(changes, ":QoSRule_firewall-interne_bond0_VOIP")


def test_a_rule_whose_own_triples_changed_is_not_neutral():
    rule = _rule()
    changed = Individual(rule.iri, rule.classes, {**rule.properties, ":setPriority": ("2",)})
    vif = Change(ChangeKind.MODIFIED, _vif(), _vif(**{":interfaceAdminStatus": ("down",)}))
    changes = {VIF: vif, rule.iri: Change(ChangeKind.MODIFIED, rule, changed)}
    assert not _shaping_neutral(changes, rule.iri)


def _target(kind: str) -> GraphContext:
    """The graph a commissioning edit leaves: the rule's vif exists, on a device of `kind`."""
    from rdflib import RDF, RDFS, Literal, URIRef
    graph = Graph()
    node = lambda name: URIRef(NS + name)  # noqa: E731
    graph.add((node(VIF[1:]), RDF.type, node("L3Interface")))
    graph.add((node(VIF[1:]), node("l3ManagedBy"), node("Device_firewall-interne")))
    graph.add((node("Device_firewall-interne"), RDF.type, node("Device")))
    graph.add((node("Device_firewall-interne"), RDFS.label, Literal("firewall-interne")))
    graph.add((node("QoSRule_firewall-interne_bond0_VOIP"), node("activatedOnL3"), node(VIF[1:])))
    return GraphContext(graph, kinds={"firewall-interne": kind})


def test_a_rule_whose_vyos_vif_is_created_is_claimed_with_nothing_to_emit():
    """vlan/switch_commissioning: the shaper class matches VLAN 110 by its tag, and the generator names the vif from
    the class whether the vif exists or not. Creating the vif pulls the unchanged rule in, which shapes nothing new."""
    rule = _rule()
    changes = {VIF: Change(ChangeKind.ADDED, None, _vif()), rule.iri: Change(ChangeKind.MODIFIED, rule, rule)}
    assert _shaping_neutral(changes, rule.iri, _target("vyos"))
    # Elsewhere, or with no target graph to tell the platform, an interface appearing is no admin-state move.
    assert not _shaping_neutral(changes, rule.iri, _target("linux"))
    assert not _shaping_neutral(changes, rule.iri)
