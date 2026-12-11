"""Real dispatch-boundary gates for a rule that states a retracted zone property.

Unit checks prove the registry's grants; these prove the BOUNDARY: the full
pipeline (real diff, real compile, real `ani.submit`) must refuse before the ANI
sees a single dispatch. The reviewed reproduction dispatched on the pre-contract
compiler, which validated a rule-level `:fromZone`/`:toZone` copy against the
ZonePairPolicy and spared it as a rider. The ontology has since retracted both
properties from :FirewallRule, so there is no copy left to certify: registry.py
grants them nothing, and an edit touching one is refused by name.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from rdflib import Graph

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sut.KG_sparql_full.graph_management.kg2network import GraphContext, compile_delta, diff  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.ani import ANIError, submit  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.tests.firewall_evidence_fixture import (  # noqa: E402
    fixture_firewall_evidence,
)
from sut.KG_sparql_full.graph_management.kg2network.tests.route_evidence_fixture import (  # noqa: E402
    fixture_route_evidence,
)

PREFIXES = """\
@prefix : <http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .

:PhysicalChassis_fw a :PhysicalChassis, owl:NamedIndividual ;
    rdfs:label "fw"@en ; :factKind "configuration" .
:OS_fw a :Device, owl:NamedIndividual ;
    rdfs:label "fw_VyOS"@en ; :factKind "configuration" ;
    :hostedOn :PhysicalChassis_fw .
:SecurityZone_fw_A a :SecurityZone, owl:NamedIndividual ;
    rdfs:label "A"@en ; :factKind "configuration" ; :zoneOnDevice :OS_fw .
:SecurityZone_fw_B a :SecurityZone, owl:NamedIndividual ;
    rdfs:label "B"@en ; :factKind "configuration" ; :zoneOnDevice :OS_fw .
:FWRuleset_fw_R a :FirewallRuleset, owl:NamedIndividual ;
    rdfs:label "R"@en ; :factKind "configuration" ;
    :rulesetDefaultAction "drop" .
:ZonePairPolicy_fw_AB a :ZonePairPolicy, owl:NamedIndividual ;
    rdfs:label "A-TO-B"@en ; :factKind "configuration" ;
    :policyFromZone :SecurityZone_fw_A ;
    :policyToZone :SecurityZone_fw_B ;
    :policyUsesRuleset :FWRuleset_fw_R .
"""

RULE = """
:FWRule_fw_R_20 a :FirewallRule, owl:NamedIndividual ;
    rdfs:label "rule 20"@en ; :factKind "configuration" ;
    :ruleInRuleset :FWRuleset_fw_R ;
    :fw_order "20"^^xsd:integer ;
    :fw_action "{action}" {zones}.
"""

# Properties the ontology no longer declares on :FirewallRule. They appear here
# because an agent can still author them into a graph, and what this file pins is
# what happens when one does.
BOTH_ZONES = (";\n    :fromZone :SecurityZone_fw_A ;"
              "\n    :toZone :SecurityZone_fw_B ")
ONE_ZONE = ";\n    :fromZone :SecurityZone_fw_A "


class RecordingANI:
    def __init__(self):
        self.dispatches = []

    def dispatch(self, operation, payload, task=None):
        self.dispatches.append((operation, payload))
        return {"ok": True, "operation": operation, "changes": payload.get("changes", [])}


def _plan(before_ttl: str, after_ttl: str, kinds: dict[str, str]):
    before = Graph().parse(data=before_ttl, format="turtle")
    after = Graph().parse(data=after_ttl, format="turtle")
    before_ctx = GraphContext(before, kinds=kinds)
    after_ctx = GraphContext(after, kinds=kinds)
    return compile_delta(
        diff(before, after), before_ctx, after_ctx,
        firewall_evidence=fixture_firewall_evidence(before_ctx, after_ctx))


def _refused_with_zero_dispatch(plan, fragment: str) -> None:
    ani = RecordingANI()
    with pytest.raises(ANIError):
        submit(plan, ani)
    assert ani.dispatches == [], ani.dispatches
    assert any(fragment in item.why for item in plan.unrepresentable), (
        [item.why for item in plan.unrepresentable])


def test_retracted_zone_edit_never_dispatches_the_action_half() -> None:
    """Review repro 1: accept/A->B becomes drop/A-only; dispatch was 1, must be 0.

    The refusal names :toZone now, where it used to name the shortcut contract:
    the property left the ontology, so the compiler grants it nothing rather than
    certifying it against the ZonePairPolicy. The guarantee the repro is about --
    the action half never ships alone -- is unchanged.
    """
    before = PREFIXES + RULE.format(action="accept", zones=BOTH_ZONES)
    after = PREFIXES + RULE.format(action="drop", zones=ONE_ZONE)
    plan = _plan(before, after, {"fw": "vyos"})
    _refused_with_zero_dispatch(plan, ":toZone")


def test_retracted_zone_edit_alone_never_dispatches() -> None:
    """A retracted property as the ONLY edit reaches the boundary as a refusal.

    This is the case the old rider treatment could not report: :fromZone and
    :toZone were spared the veto because a ZonePairPolicy carried the same
    binding, so an agent editing only them got a zero-command no-op and no name.
    Nothing spares them now.
    """
    before = PREFIXES + RULE.format(action="accept", zones=BOTH_ZONES)
    after = PREFIXES + RULE.format(action="accept", zones=ONE_ZONE)
    plan = _plan(before, after, {"fw": "vyos"})
    assert plan.commands == [], plan.commands
    _refused_with_zero_dispatch(plan, ":toZone")


def test_ignored_observed_class_transition_never_dispatches() -> None:
    """Review item 2: ARPEntry observed -> MACTableEntry observed beside a valid
    route repair. Same reason string on both sides used to hide the transition."""
    header = (
        "@prefix : <http://www.semanticweb.org/ternardin/ontologies/2026/4/"
        "network-management#> .\n"
        "@prefix owl: <http://www.w3.org/2002/07/owl#> .\n"
        "@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .\n"
        ':PhysicalChassis_leaf1 a :PhysicalChassis, owl:NamedIndividual ;\n'
        '    rdfs:label "leaf1"@en ; :factKind "configuration" .\n'
        ':OS_leaf1 a :Device, owl:NamedIndividual ;\n'
        '    rdfs:label "leaf1_os"@en ; :factKind "configuration" ;\n'
        '    :hostedOn :PhysicalChassis_leaf1 .\n'
        ':RoutingTable_leaf1_d a :Routing_Table, owl:NamedIndividual ;\n'
        '    rdfs:label "default"@en ; :factKind "configuration" ;\n'
        '    :routingConfiguredOn :OS_leaf1 .\n'
        ':Subnet_S a :Subnet, owl:NamedIndividual ;\n'
        '    rdfs:label "10.0.0.0/16"@en ; :factKind "configuration" .\n'
        ':IP_a a :L3Address, owl:NamedIndividual ;\n'
        '    rdfs:label "10.255.0.2"@en ; :factKind "configuration" ; '
        ':hasIpValue "10.255.0.2" .\n'
        ':IP_b a :L3Address, owl:NamedIndividual ;\n'
        '    rdfs:label "10.255.0.6"@en ; :factKind "configuration" ; '
        ':hasIpValue "10.255.0.6" .\n'
    )
    route = (
        ':Route_leaf1 a :Route, owl:NamedIndividual ;\n'
        '    rdfs:label "r"@en ; :factKind "configuration" ;\n'
        '    :routePartOfTable :RoutingTable_leaf1_d ;\n'
        '    :routeTargetSubnet :Subnet_S ;\n'
        '    :routeProtocol "static" ;\n'
        '    :routeNextHop :IP_{tag} .\n'
    )
    noise = (
        ':Noise a :{cls}, owl:NamedIndividual ;\n'
        '    rdfs:label "noise"@en ; :factKind "observed" .\n'
    )
    before_ttl = header + route.format(tag="a") + noise.format(cls="ARPEntry")
    after_ttl = header + route.format(tag="b") + noise.format(cls="MACTableEntry")
    before = Graph().parse(data=before_ttl, format="turtle")
    after = Graph().parse(data=after_ttl, format="turtle")
    before_ctx = GraphContext(before, kinds={"leaf1": "nokia_srlinux"})
    after_ctx = GraphContext(after, kinds={"leaf1": "nokia_srlinux"})
    plan = compile_delta(
        diff(before, after), before_ctx, after_ctx,
        route_evidence=fixture_route_evidence(before_ctx, after_ctx))
    assert plan.commands or plan.mutations or plan.commits, "repair must render"
    _refused_with_zero_dispatch(plan, "could not judge")


def test_full_render_does_not_inherit_the_delta_refusals() -> None:
    """A FULL_RENDER compilation of the same graphs is a projection artifact:
    it must carry neither the unrepresented-fact nor the boundary refusals (it
    stays non-submittable through the purpose seal instead)."""
    from sut.KG_sparql_full.graph_management.kg2network.model import CompilePurpose

    before = Graph().parse(
        data=PREFIXES + RULE.format(action="accept", zones=BOTH_ZONES),
        format="turtle")
    after = Graph().parse(
        data=PREFIXES + RULE.format(action="drop", zones=ONE_ZONE),
        format="turtle")
    before_ctx = GraphContext(before, kinds={"fw": "vyos"})
    after_ctx = GraphContext(after, kinds={"fw": "vyos"})
    plan = compile_delta(
        diff(before, after), before_ctx, after_ctx,
        firewall_evidence=fixture_firewall_evidence(before_ctx, after_ctx),
        purpose=CompilePurpose.FULL_RENDER)
    assert not any(":toZone" in item.why
                   or "could not judge" in item.why
                   for item in plan.unrepresentable), (
        [item.why for item in plan.unrepresentable])
    ani = RecordingANI()
    with pytest.raises(ANIError, match="delta-apply"):
        submit(plan, ani)
    assert ani.dispatches == []


if __name__ == "__main__":
    test_retracted_zone_edit_never_dispatches_the_action_half()
    test_retracted_zone_edit_alone_never_dispatches()
    test_ignored_observed_class_transition_never_dispatches()
    print("\nzone contract boundary: every gate holds")
