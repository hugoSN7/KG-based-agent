"""Direct and integrated contracts for Hook/ZonePair native reconciliation."""
from __future__ import annotations

import shlex
import sys
from importlib import util as importlib_util
from pathlib import Path

import pytest
from rdflib import Graph

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sut.KG_sparql_full.graph_management.kg2network import GraphContext, compile_delta, diff, load  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.application_evidence import application_native_evidence  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.application_reconcile import (  # noqa: E402
    ApplicationNativeEvidence,
    SRLinuxHookSeat,
    SRLinuxHookValue,
    VyOSBaseChainSeat,
    VyOSBaseChainValue,
    VyOSHookSeat,
    VyOSHookValue,
    VyOSZonePairSeat,
    VyOSZonePairValue,
    application_lifecycle_commit,
    project_applications,
    reconcile_applications,
)
from sut.KG_sparql_full.graph_management.kg2network.firewall_reconcile import reconcile_firewall  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.tests.firewall_evidence_fixture import (  # noqa: E402
    fixture_firewall_evidence,
)
from sut.KG_sparql_full.graph_management.kg2network.model import NativeMutation, NativeSeat, Plan  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.order import FILTERING_CONTAINER, HOOK_BINDING, RULESET_RELEASE  # noqa: E402


PREFIXES = """\
@prefix : <http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .
"""


def _vyos_device(name: str) -> str:
    return f"""
:PhysicalChassis_{name} a :PhysicalChassis, owl:NamedIndividual ;
    rdfs:label "{name}"@en ; :factKind "configuration" .
:OS_{name} a :Device, owl:NamedIndividual ;
    rdfs:label "{name}_OS"@en ; :factKind "configuration" ;
    :hostedOn :PhysicalChassis_{name} .
:L3_{name}_eth1 a :L3Interface, owl:NamedIndividual ;
    rdfs:label "eth1"@en ; :factKind "configuration" ;
    :l3ManagedBy :OS_{name} ;
    :interfacePartOfZone :SecurityZone_{name}_A .
:L3_{name}_eth2 a :L3Interface, owl:NamedIndividual ;
    rdfs:label "eth2"@en ; :factKind "configuration" ;
    :l3ManagedBy :OS_{name} ;
    :interfacePartOfZone :SecurityZone_{name}_B .
:SecurityZone_{name}_A a :SecurityZone, owl:NamedIndividual ;
    rdfs:label "A"@en ; :factKind "configuration" ; :zoneOnDevice :OS_{name} .
:SecurityZone_{name}_B a :SecurityZone, owl:NamedIndividual ;
    rdfs:label "B"@en ; :factKind "configuration" ; :zoneOnDevice :OS_{name} .
:FWRuleset_{name}_GUARD a :FirewallRuleset, owl:NamedIndividual ;
    rdfs:label "GUARD"@en ; :factKind "configuration" ;
    :rulesetDefaultAction "drop" .
:FWRuleset_{name}_OTHER a :FirewallRuleset, owl:NamedIndividual ;
    rdfs:label "OTHER"@en ; :factKind "configuration" ;
    :rulesetDefaultAction "drop" .
"""


def _srl_device(name: str, *, ruleset_label: str = "WEB-IN-ipv4") -> str:
    return f"""
:PhysicalChassis_{name} a :PhysicalChassis, owl:NamedIndividual ;
    rdfs:label "{name}"@en ; :factKind "configuration" .
:OS_{name} a :Device, owl:NamedIndividual ;
    rdfs:label "{name}_SRL"@en ; :factKind "configuration" ;
    :hostedOn :PhysicalChassis_{name} .
:L3_{name}_e1 a :L3Interface, owl:NamedIndividual ;
    rdfs:label "ethernet-1/1.0"@en ; :factKind "configuration" ;
    :l3ManagedBy :OS_{name} .
:L3_{name}_e2 a :L3Interface, owl:NamedIndividual ;
    rdfs:label "ethernet-1/2.0"@en ; :factKind "configuration" ;
    :l3ManagedBy :OS_{name} .
:FWRuleset_{name}_WEB a :FirewallRuleset, owl:NamedIndividual ;
    rdfs:label "{ruleset_label}"@en ; :factKind "configuration" ;
    :rulesetDefaultAction "accept" .
"""


def _hook(owner: str, device: str, ruleset: str = "GUARD", *, order: int = 10,
          attachment: str | None = None, table: str = "filter") -> str:
    at = attachment or f":OS_{device}"
    return f"""
:{owner} a :HookPolicy, owl:NamedIndividual ;
    rdfs:label "forward-{table}-{order}"@en ; :factKind "configuration" ;
    :hookChain "forward" ; :hookTable "{table}" ;
    :hookOrder "{order}"^^xsd:integer ;
    :policyUsesRuleset :FWRuleset_{device}_{ruleset} ;
    :policyAppliesAt {at} .
"""


def _base_chain(owner: str, device: str, *, action: str = "drop") -> str:
    return f"""
:FWRuleset_{device}_forward_filter a :FirewallRuleset, owl:NamedIndividual ;
    rdfs:label "forward-filter"@en ; :factKind "configuration" ;
    :rulesetDefaultAction "{action}" .
:{owner} a :HookPolicy, owl:NamedIndividual ;
    rdfs:label "forward-filter"@en ; :factKind "configuration" ;
    :hookChain "forward" ; :hookTable "filter" ;
    :policyUsesRuleset :FWRuleset_{device}_forward_filter ;
    :policyAppliesAt :OS_{device} .
"""


def _srl_hook(owner: str, device: str, *, interface: str = "e1",
              ruleset_iri: str | None = None, order: int | None = None) -> str:
    rank = f'    :hookOrder "{order}"^^xsd:integer ;\n' if order is not None else ""
    reference = ruleset_iri or f":FWRuleset_{device}_WEB"
    return f"""
:{owner} a :HookPolicy, owl:NamedIndividual ;
    rdfs:label "ethernet-1/1.0-input-ipv4-WEB-IN"@en ;
    :factKind "configuration" ; :hookChain "input" ; :hookTable "ipv4" ;
{rank}    :policyUsesRuleset {reference} ;
    :policyAppliesAt :L3_{device}_{interface} .
"""


def _pair(owner: str, device: str, ruleset: str = "GUARD", *,
          from_ref: str | None = None, to_ref: str | None = None,
          label: bool = False) -> str:
    display = '    rdfs:label "agent pair"@en ;\n' if label else ""
    return f"""
:{owner} a :ZonePairPolicy, owl:NamedIndividual ;
{display}    :factKind "configuration" ;
    :policyFromZone {from_ref or f':SecurityZone_{device}_A'} ;
    :policyToZone {to_ref or f':SecurityZone_{device}_B'} ;
    :policyUsesRuleset :FWRuleset_{device}_{ruleset} .
"""


def _graphs(before: str, after: str, kinds: dict[str, str]):
    old = Graph().parse(data=before, format="turtle")
    new = Graph().parse(data=after, format="turtle")
    return (old, new, GraphContext(old, kinds=kinds),
            GraphContext(new, kinds=kinds))


def _reconcile(before: str, after: str, kinds: dict[str, str], *,
               evidence: ApplicationNativeEvidence | None = None):
    old, new, old_ctx, new_ctx = _graphs(before, after, kinds)
    return reconcile_applications(
        diff(old, new), old_ctx, new_ctx, evidence=evidence)


def _payload(result, kinds: dict[str, str]) -> dict:
    plan = Plan(mutations=list(result.mutations), commits=list(result.commits),
                target_kinds=dict(kinds))
    return plan.to_ani()


def _why(result) -> str:
    return "\n".join(item.why for item in result.unrepresentable)


@pytest.mark.parametrize("kind", ["vyos", "vyosnetworks_vyos"])
def test_unlabelled_zone_pair_projects_to_native_seat(kind: str) -> None:
    graph = Graph().parse(
        data=PREFIXES + _vyos_device("fw") + _pair("ZonePairPolicy_fw_A_B", "fw"),
        format="turtle")
    projection = project_applications(GraphContext(graph, kinds={"fw": kind}))

    assert projection.issues == []
    record = projection.records[":ZonePairPolicy_fw_A_B"]
    assert record.seat == VyOSZonePairSeat("fw", "B", "A")
    assert record.value == VyOSZonePairValue("GUARD")


@pytest.mark.parametrize("withdraw", [False, True])
def test_zone_pair_alias_add_or_withdraw_is_a_native_noop(withdraw: bool) -> None:
    base = PREFIXES + _vyos_device("fw")
    generated = _pair("ZonePairPolicy_fw_A_B", "fw")
    agent = _pair("ZonePairPolicy_agent_second", "fw", label=True)
    before, after = ((base + generated + agent, base + generated) if withdraw
                     else (base + generated, base + generated + agent))

    result = _reconcile(before, after, {"fw": "vyos"})

    assert result.unrepresentable == []
    assert result.mutations == [] and result.commits == []
    assert _payload(result, {"fw": "vyos"})["changes"] == []


def test_zone_pair_tracks_byte_identical_ruleset_referrer_on_label_change() -> None:
    old_device = _vyos_device("fw")
    new_device = old_device.replace(
        'rdfs:label "GUARD"@en', 'rdfs:label "RENAMED"@en', 1)
    pair = _pair("ZonePairPolicy_fw_A_B", "fw")
    seat = VyOSZonePairSeat("fw", "B", "A")
    result = _reconcile(
        PREFIXES + old_device + pair,
        PREFIXES + new_device + pair,
        {"fw": "vyos"},
        evidence=ApplicationNativeEvidence(vyos_zone_pairs={
            seat: VyOSZonePairValue("GUARD")}))
    payload = _payload(result, {"fw": "vyos"})

    assert result.unrepresentable == []
    assert result.handled == {":ZonePairPolicy_fw_A_B"}
    assert payload["changes"][0]["commands"] == [
        "set firewall zone B from A firewall name RENAMED"]
    assert payload["changes"][0]["rollback_commands"] == [
        "set firewall zone B from A firewall name GUARD"]


def test_hook_iri_churn_and_alias_are_native_noops() -> None:
    base = PREFIXES + _vyos_device("fw")
    generated = _hook("HookPolicy_fw_forward_filter_10", "fw")
    churned = _hook("HookPolicy_agent_replacement", "fw")
    alias = _hook("HookPolicy_agent_alias", "fw")

    churn = _reconcile(base + generated, base + churned, {"fw": "vyos"})
    duplicate = _reconcile(base + generated, base + generated + alias,
                           {"fw": "vyos"})

    for result in (churn, duplicate):
        assert result.unrepresentable == []
        assert result.mutations == [] and result.commits == []


def test_config_to_observed_alias_is_carried_forward_before_vacancy() -> None:
    base = PREFIXES + _vyos_device("fw")
    changed = _hook("HookPolicy_changed", "fw")
    retained = _hook("HookPolicy_retained", "fw")
    observed = retained.replace(
        ':factKind "configuration"', ':factKind "observed"')

    result = _reconcile(
        base + changed + retained, base + observed, {"fw": "vyos"})

    assert result.unrepresentable == []
    assert result.mutations == [] and result.commits == []


def test_unchanged_malformed_occupant_withholds_alias_removal() -> None:
    base = PREFIXES + _vyos_device("fw")
    changed = _hook("HookPolicy_changed", "fw")
    malformed = _hook("HookPolicy_malformed", "fw").replace(
        ":policyUsesRuleset :FWRuleset_fw_GUARD",
        ":policyUsesRuleset :FWRuleset_fw_GUARD, :FWRuleset_fw_OTHER")

    result = _reconcile(
        base + changed + malformed, base + malformed, {"fw": "vyos"})

    assert result.mutations == [] and result.commits == []
    assert "unhandled malformed occupant :HookPolicy_malformed" in _why(result)
    assert ":HookPolicy_changed" in {item.iri for item in result.unrepresentable}


@pytest.mark.parametrize(
    ("needle", "replacement"),
    [
        (":policyFromZone :SecurityZone_fw_A ;",
         ':policyFromZone :SecurityZone_fw_A, "A" ;'),
        (":policyToZone :SecurityZone_fw_B ;",
         ':policyToZone :SecurityZone_fw_B, "B" ;'),
        (":policyUsesRuleset :FWRuleset_fw_GUARD .",
         ':policyUsesRuleset :FWRuleset_fw_GUARD, "GUARD" .'),
    ],
)
def test_semantically_duplicate_zone_pair_relations_coalesce(
        needle: str, replacement: str) -> None:
    base = PREFIXES + _vyos_device("fw")
    pair = _pair("ZonePairPolicy_agent", "fw").replace(needle, replacement)
    seat = VyOSZonePairSeat("fw", "B", "A")

    result = _reconcile(
        base, base + pair, {"fw": "vyos"},
        evidence=ApplicationNativeEvidence(vyos_zone_pairs={seat: None}))

    assert result.unrepresentable == []
    assert len(result.mutations) == 1


@pytest.mark.parametrize(
    ("needle", "replacement", "expected_class"),
    [
        (":policyFromZone :SecurityZone_fw_A",
         ":policyFromZone :FWRuleset_fw_GUARD", ":SecurityZone"),
        (":policyToZone :SecurityZone_fw_B",
         ":policyToZone :FWRuleset_fw_GUARD", ":SecurityZone"),
        (":policyUsesRuleset :FWRuleset_fw_GUARD",
         ":policyUsesRuleset :SecurityZone_fw_A", ":FirewallRuleset"),
    ],
)
def test_wrong_class_zone_pair_references_are_refused(
        needle: str, replacement: str, expected_class: str) -> None:
    base = PREFIXES + _vyos_device("fw")
    pair = _pair("ZonePairPolicy_agent", "fw").replace(needle, replacement)

    result = _reconcile(base, base + pair, {"fw": "vyos"})

    assert result.mutations == [] and result.commits == []
    assert f"is not a {expected_class}" in _why(result)


def test_empty_target_zone_is_refused_before_iri_churn_noop() -> None:
    base = PREFIXES + _vyos_device("fw")
    empty_target = base.replace(
        "    :l3ManagedBy :OS_fw ;\n"
        "    :interfacePartOfZone :SecurityZone_fw_B .",
        "    :l3ManagedBy :OS_fw .",
    )
    old = _pair("ZonePairPolicy_old", "fw")
    new = _pair("ZonePairPolicy_new", "fw")

    result = _reconcile(base + old, empty_target + new, {"fw": "vyos"})

    assert result.mutations == [] and result.commits == []
    assert "to zone 'B'" in _why(result)
    assert "no valid target-local native interface member" in _why(result)


@pytest.mark.parametrize("application", ["hook", "zone"])
def test_unchanged_occupant_conflict_is_refused(application: str) -> None:
    base = PREFIXES + _vyos_device("fw")
    if application == "hook":
        old = _hook("HookPolicy_fw_forward_filter_10", "fw")
        conflicting = _hook("HookPolicy_agent_conflict", "fw", "OTHER")
    else:
        old = _pair("ZonePairPolicy_fw_A_B", "fw")
        conflicting = _pair("ZonePairPolicy_agent_conflict", "fw", "OTHER")

    result = _reconcile(base + old, base + old + conflicting, {"fw": "vyos"})

    assert result.mutations == [] and result.commits == []
    assert "conflicting RDF owners" in _why(result)
    assert "one native seat holds one value" in _why(result)


@pytest.mark.parametrize("application", ["hook", "zone"])
def test_retained_old_object_plus_new_relationship_value_is_refused(
        application: str) -> None:
    base = PREFIXES + _vyos_device("fw")
    if application == "hook":
        old = _hook("HookPolicy_agent", "fw")
        broken = old.replace(
            ":policyUsesRuleset :FWRuleset_fw_GUARD",
            ":policyUsesRuleset :FWRuleset_fw_GUARD, :FWRuleset_fw_OTHER")
    else:
        old = _pair("ZonePairPolicy_agent", "fw")
        broken = old.replace(
            ":policyToZone :SecurityZone_fw_B",
            ":policyToZone :SecurityZone_fw_A, :SecurityZone_fw_B")

    result = _reconcile(base + old, base + broken, {"fw": "vyos"})

    assert result.mutations == [] and result.commits == []
    assert "conflicting canonical" in _why(result)


def test_validate_attachment_before_declaring_a_native_noop() -> None:
    base = PREFIXES + _vyos_device("fw")
    old = _hook("HookPolicy_agent", "fw")
    wrong = _hook(
        "HookPolicy_agent", "fw", attachment=":L3_fw_eth1")

    result = _reconcile(base + old, base + wrong, {"fw": "vyos"})

    assert result.mutations == [] and result.commits == []
    assert "must attach to its device" in _why(result)


def test_vyos_hook_at_its_chassis_is_refused() -> None:
    """A base chain is the device's own forwarding path; the chassis it attached at
    until 2026-10-29 names the hardware, and the refusal says where it goes."""
    base = PREFIXES + _vyos_device("fw")
    old = _hook("HookPolicy_agent", "fw")
    moved = _hook("HookPolicy_agent", "fw", attachment=":PhysicalChassis_fw")

    result = _reconcile(base + old, base + moved, {"fw": "vyos"})

    assert result.mutations == [] and result.commits == []
    assert "must attach to its device (:Device), not :PhysicalChassis" in _why(result)


def test_validate_backend_grammar_before_iri_churn_noop() -> None:
    base = PREFIXES + _vyos_device("fw")
    old = _hook("HookPolicy_old", "fw", table="bogus")
    new = _hook("HookPolicy_new", "fw", table="bogus")

    result = _reconcile(base + old, base + new, {"fw": "vyos"})

    assert result.mutations == [] and result.commits == []
    assert "holds no 'bogus' table" in _why(result)


def test_cross_device_zone_pair_is_refused_independently() -> None:
    base = PREFIXES + _vyos_device("fw-a") + _vyos_device("fw-b")
    crossing = _pair(
        "ZonePairPolicy_cross", "fw-a",
        from_ref=":SecurityZone_fw-a_A", to_ref=":SecurityZone_fw-b_B")

    result = _reconcile(base, base + crossing,
                        {"fw-a": "vyos", "fw-b": "vyos"})

    assert result.mutations == [] and result.commits == []
    assert "does not describe one device-local zone pair" in _why(result)
    assert "fw-a" in _why(result) and "fw-b" in _why(result)


def test_real_scn_559_cross_device_pairs_have_own_diagnostics() -> None:
    bench = Path(__file__).resolve().parents[5]
    scenario = "scn_559cc10b977eda18a954117c"
    source = bench / "sut" / "kg_constraint_agentic_ai"
    if not (source / "faulty_graph" / scenario).is_dir():
        pytest.skip(f"optional corpus fixture is not present: {source / 'faulty_graph' / scenario}")
    before = load(source / "faulty_graph" / scenario)
    after = load(source / "resolv_graph" / scenario / "instances_resolved.ttl")
    kinds = {
        "fw-ext": "vyosnetworks_vyos", "fw-int": "vyosnetworks_vyos",
        "leaf1": "nokia_srlinux", "leaf2": "nokia_srlinux",
        "spine1": "nokia_srlinux",
    }

    result = reconcile_applications(
        diff(before, after), GraphContext(before, kinds=kinds),
        GraphContext(after, kinds=kinds))

    failures = {item.iri: item.why for item in result.unrepresentable}
    assert {":ZonePairPolicy_DMZ_TO_GUEST", ":ZonePairPolicy_GUEST_TO_DMZ"} \
        <= set(failures)
    assert all("device-local zone pair" in failures[iri] for iri in failures)
    assert result.mutations == [] and result.commits == []


def test_pure_literals_stay_ambiguous_despite_an_inferred_owner_iri() -> None:
    base = PREFIXES + _vyos_device("fw-a") + _vyos_device("fw-b")
    local = """
:ZonePairPolicy_fw-a_literal a :ZonePairPolicy, owl:NamedIndividual ;
    rdfs:label "agent pair"@en ; :factKind "configuration" ;
    :policyFromZone "A" ; :policyToZone "B" ;
    :policyUsesRuleset "GUARD" .
"""
    result = _reconcile(
        base, base + local, {"fw-a": "vyos", "fw-b": "vyos"})

    assert result.mutations == [] and result.commits == []
    assert "target is ambiguous" in _why(result)


def test_explicit_zone_refs_disambiguate_a_target_local_ruleset_literal() -> None:
    base = PREFIXES + _vyos_device("fw-a") + _vyos_device("fw-b")
    local = _pair("ZonePairPolicy_agent", "fw-a").replace(
        ":policyUsesRuleset :FWRuleset_fw-a_GUARD",
        ':policyUsesRuleset "GUARD"')
    seat = VyOSZonePairSeat("fw-a", "B", "A")
    result = _reconcile(
        base, base + local, {"fw-a": "vyos", "fw-b": "vyos"},
        evidence=ApplicationNativeEvidence(vyos_zone_pairs={seat: None}))

    assert result.unrepresentable == []
    payload = _payload(result, {"fw-a": "vyos", "fw-b": "vyos"})
    assert payload["changes"] == [{
        "target": "fw-a",
        "commands": ["set firewall zone B from A firewall name GUARD"],
        "rollback_commands": ["delete firewall zone B from A"],
        "reason": f"install native ruleset application at vacant {seat}",
    }]


def test_hook_ruleset_literal_is_resolved_on_its_target() -> None:
    base = PREFIXES + _vyos_device("fw-a") + _vyos_device("fw-b")
    local = _hook("HookPolicy_fw-a_literal", "fw-a").replace(
        ":policyUsesRuleset :FWRuleset_fw-a_GUARD",
        ':policyUsesRuleset "GUARD"')
    seat = VyOSHookSeat("fw-a", "forward", "filter", 10)
    result = _reconcile(
        base, base + local, {"fw-a": "vyos", "fw-b": "vyos"},
        evidence=ApplicationNativeEvidence(vyos_hooks={seat: None}))

    assert result.unrepresentable == []
    change = _payload(result, {"fw-a": "vyos", "fw-b": "vyos"})["changes"][0]
    assert change["target"] == "fw-a"
    assert change["commands"][-1].endswith("jump-target GUARD")


def test_full_render_context_is_not_claimed_before_compile_integration() -> None:
    base = PREFIXES + _vyos_device("fw")
    hook = _hook("HookPolicy_agent", "fw")
    old, new, _old_ctx, new_ctx = _graphs(
        base, base + hook, {"fw": "vyos"})

    result = reconcile_applications(diff(old, new), new_ctx, new_ctx)

    assert result.handled == set()
    assert result.mutations == [] and result.commits == []
    assert result.unrepresentable == []


def test_before_class_union_keeps_a_lost_hook_class_handled() -> None:
    base = PREFIXES + _vyos_device("fw")
    old = _hook("HookPolicy_agent", "fw")
    new = old.replace(
        "a :HookPolicy, owl:NamedIndividual",
        "a :IntentArtifact, owl:NamedIndividual").replace(
        ':hookOrder "10"^^xsd:integer', ':hookOrder "11"^^xsd:integer')
    seat = VyOSHookSeat("fw", "forward", "filter", 10)

    result = _reconcile(
        base + old, base + new, {"fw": "vyos"},
        evidence=ApplicationNativeEvidence(
            vyos_hooks={seat: VyOSHookValue("GUARD")}))

    assert result.handled == {":HookPolicy_agent"}
    assert result.unrepresentable == []
    assert result.mutations[0].forward == (
        "delete firewall ipv4 forward filter rule 10",)


def test_unrenderable_source_cannot_acquire_a_delete_rollback() -> None:
    base = PREFIXES + _vyos_device("fw")
    invalid = _hook("HookPolicy_agent", "fw").replace(
        ":policyUsesRuleset :FWRuleset_fw_GUARD",
        ":policyUsesRuleset :FWRuleset_fw_GUARD, :FWRuleset_fw_OTHER")
    repaired = _hook("HookPolicy_agent", "fw")
    seat = VyOSHookSeat("fw", "forward", "filter", 10)

    result = _reconcile(
        base + invalid, base + repaired, {"fw": "vyos"},
        evidence=ApplicationNativeEvidence(vyos_hooks={seat: None}))

    assert result.mutations == [] and result.commits == []
    assert "conflicting canonical" in _why(result)


@pytest.mark.parametrize("kind", ["vyos", "vyosnetworks_vyos"])
def test_vyos_hook_addition_requires_proven_vacancy(kind: str) -> None:
    base = PREFIXES + _vyos_device("fw")
    hook = _hook("HookPolicy_agent", "fw")
    seat = VyOSHookSeat("fw", "forward", "filter", 10)

    unknown = _reconcile(base, base + hook, {"fw": kind})
    proven = _reconcile(
        base, base + hook, {"fw": kind},
        evidence=ApplicationNativeEvidence(vyos_hooks={seat: None}))

    assert "vacancy" in _why(unknown) and unknown.mutations == []
    assert proven.unrepresentable == []
    payload = _payload(proven, {"fw": kind})["changes"][0]
    assert payload["commands"] == [
        "set firewall ipv4 forward filter rule 10 action jump",
        "set firewall ipv4 forward filter rule 10 jump-target GUARD",
    ]
    assert payload["rollback_commands"] == [
        "delete firewall ipv4 forward filter rule 10"]


def test_hidden_hook_occupant_and_extra_source_leaves_fail_closed() -> None:
    base = PREFIXES + _vyos_device("fw")
    hook = _hook("HookPolicy_agent", "fw")
    seat = VyOSHookSeat("fw", "forward", "filter", 10)
    hidden = _reconcile(
        base, base + hook, {"fw": "vyos"},
        evidence=ApplicationNativeEvidence(vyos_hooks={
            seat: VyOSHookValue("OTHER")}))
    extra = _reconcile(
        base + hook, base, {"fw": "vyos"},
        evidence=ApplicationNativeEvidence(vyos_hooks={
            seat: VyOSHookValue(
                "GUARD", extra_leaves=(("source/address", "10.0.0.0/8"),))}))

    assert "occupied outside the source projection" in _why(hidden)
    assert "unmodelled native leaves source/address" in _why(extra)
    assert hidden.mutations == [] and extra.mutations == []


def test_in_place_hook_retarget_preserves_evidenced_sibling_leaves() -> None:
    base = PREFIXES + _vyos_device("fw")
    old = _hook("HookPolicy_agent", "fw")
    new = _hook("HookPolicy_agent", "fw", "OTHER")
    seat = VyOSHookSeat("fw", "forward", "filter", 10)
    evidence = ApplicationNativeEvidence(vyos_hooks={
        seat: VyOSHookValue(
            "GUARD", extra_leaves=(("description", "operator-owned"),))})

    result = _reconcile(base + old, base + new, {"fw": "vyos"},
                        evidence=evidence)

    assert result.unrepresentable == []
    change = _payload(result, {"fw": "vyos"})["changes"][0]
    assert change["commands"][-1].endswith("jump-target OTHER")
    assert change["rollback_commands"][-1].endswith("jump-target GUARD")
    assert not any(line.startswith("delete") for line in change["commands"])


def test_authoritative_vacancy_makes_stale_graph_removal_a_noop() -> None:
    base = PREFIXES + _vyos_device("fw")
    hook = _hook("HookPolicy_agent", "fw")
    seat = VyOSHookSeat("fw", "forward", "filter", 10)

    result = _reconcile(
        base + hook, base, {"fw": "vyos"},
        evidence=ApplicationNativeEvidence(vyos_hooks={seat: None}))

    assert result.unrepresentable == []
    assert result.mutations == [] and result.commits == []


def test_external_equal_hook_binding_cannot_be_adopted_without_ownership() -> None:
    base = PREFIXES + _vyos_device("fw")
    hook = _hook("HookPolicy_agent", "fw")
    seat = VyOSHookSeat("fw", "forward", "filter", 10)

    result = _reconcile(
        base, base + hook, {"fw": "vyos"},
        evidence=ApplicationNativeEvidence(vyos_hooks={
            seat: VyOSHookValue(
                "GUARD", extra_leaves=(("description", "operator"),))}))

    assert "persistent ownership metadata is unavailable" in _why(result)
    assert result.mutations == [] and result.commits == []


def test_external_equal_zone_pair_cannot_be_adopted_without_ownership() -> None:
    base = PREFIXES + _vyos_device("fw")
    pair = _pair("ZonePairPolicy_agent", "fw")
    seat = VyOSZonePairSeat("fw", "B", "A")

    result = _reconcile(
        base, base + pair, {"fw": "vyos"},
        evidence=ApplicationNativeEvidence(vyos_zone_pairs={
            seat: VyOSZonePairValue("GUARD")}))

    assert "persistent ownership metadata is unavailable" in _why(result)
    assert result.mutations == [] and result.commits == []


def test_zone_parent_delete_requires_complete_subtree_evidence() -> None:
    base = PREFIXES + _vyos_device("fw")
    pair = _pair("ZonePairPolicy_fw_A_B", "fw")
    seat = VyOSZonePairSeat("fw", "B", "A")
    unknown = _reconcile(base + pair, base, {"fw": "vyos"})
    extra = _reconcile(
        base + pair, base, {"fw": "vyos"},
        evidence=ApplicationNativeEvidence(vyos_zone_pairs={
            seat: VyOSZonePairValue(
                "GUARD", extra_leaves=(("firewall/ipv6-name", "V6"),))}))
    complete = _reconcile(
        base + pair, base, {"fw": "vyos"},
        evidence=ApplicationNativeEvidence(vyos_zone_pairs={
            seat: VyOSZonePairValue("GUARD")}))

    assert "no complete native evidence" in _why(unknown)
    assert "unmodelled native leaves firewall/ipv6-name" in _why(extra)
    assert complete.unrepresentable == []
    change = _payload(complete, {"fw": "vyos"})["changes"][0]
    assert change["commands"] == ["delete firewall zone B from A"]
    assert change["rollback_commands"] == [
        "set firewall zone B from A firewall name GUARD"]


def test_srl_graph_identity_is_split_into_native_filter_name_and_family() -> None:
    base = PREFIXES + _srl_device("leaf1")
    hook = _srl_hook("HookPolicy_agent", "leaf1")
    seat = SRLinuxHookSeat(
        "leaf1", "ethernet-1/1.0", "input", "ipv4", "WEB-IN")
    # The interface already carries an `acl interface` entry, so the binding is the
    # one filter line and this test stays about the name/family split.
    result = _reconcile(
        base, base + hook, {"leaf1": "nokia_srlinux"},
        evidence=ApplicationNativeEvidence(
            srlinux_hooks={seat: None},
            srlinux_acl_interfaces={("leaf1", "ethernet-1/1.0"): True}))

    assert result.unrepresentable == []
    assert result.mutations[0].seat == NativeSeat(
        "srl-acl-binding",
        ("ethernet-1/1.0", "input", "WEB-IN", "ipv4"))
    change = _payload(result, {"leaf1": "nokia_srlinux"})["changes"][0]
    assert change["commands"] == [
        "set / acl interface ethernet-1/1.0 input acl-filter WEB-IN type ipv4"]
    assert change["rollback_commands"] == [
        "delete / acl interface ethernet-1/1.0 input acl-filter WEB-IN type ipv4"]


def test_srl_addition_needs_vacancy_and_refuses_external_equal_binding() -> None:
    base = PREFIXES + _srl_device("leaf1")
    hook = _srl_hook("HookPolicy_agent", "leaf1")
    seat = SRLinuxHookSeat(
        "leaf1", "ethernet-1/1.0", "input", "ipv4", "WEB-IN")

    entries = {("leaf1", "ethernet-1/1.0"): True}
    unknown = _reconcile(base, base + hook, {"leaf1": "nokia_srlinux"})
    vacant = _reconcile(
        base, base + hook, {"leaf1": "nokia_srlinux"},
        evidence=ApplicationNativeEvidence(srlinux_hooks={seat: None},
                                           srlinux_acl_interfaces=entries))
    existing = _reconcile(
        base, base + hook, {"leaf1": "nokia_srlinux"},
        evidence=ApplicationNativeEvidence(
            srlinux_hooks={seat: SRLinuxHookValue()},
            srlinux_acl_interfaces=entries))

    assert "vacancy" in _why(unknown)
    assert vacant.unrepresentable == [] and len(vacant.mutations) == 1
    assert "persistent ownership metadata is unavailable" in _why(existing)
    assert existing.mutations == [] and existing.commits == []


def test_srl_removal_requires_an_observed_preimage() -> None:
    base = PREFIXES + _srl_device("leaf1")
    hook = _srl_hook("HookPolicy_agent", "leaf1")
    seat = SRLinuxHookSeat(
        "leaf1", "ethernet-1/1.0", "input", "ipv4", "WEB-IN")

    unknown = _reconcile(base + hook, base, {"leaf1": "nokia_srlinux"})
    observed = _reconcile(
        base + hook, base, {"leaf1": "nokia_srlinux"},
        evidence=ApplicationNativeEvidence(
            srlinux_hooks={seat: SRLinuxHookValue()}))

    assert "no complete native evidence" in _why(unknown)
    assert observed.unrepresentable == []
    assert observed.mutations[0].forward == (
        "delete / acl interface ethernet-1/1.0 input acl-filter WEB-IN type ipv4",)


def test_srl_running_extra_leaf_blocks_non_exact_delete_rollback() -> None:
    base = PREFIXES + _srl_device("leaf1")
    hook = _srl_hook("HookPolicy_agent", "leaf1")
    old, new, old_ctx, new_ctx = _graphs(
        base + hook, base, {"leaf1": "nokia_srlinux"})
    seat = SRLinuxHookSeat(
        "leaf1", "ethernet-1/1.0", "input", "ipv4", "WEB-IN")
    device_data = {"leaf1": {"running": {
        "srl_nokia-acl:acl": {"interface": [{
            "interface-id": "ethernet-1/1.0",
            "input": {"acl-filter": [{
                "name": "WEB-IN", "type": "ipv4",
                "description": "operator-owned",
            }]},
        }]},
    }}}
    evidence = application_native_evidence(
        device_data, old_ctx, new_ctx)

    assert evidence.srlinux_hooks[seat] == SRLinuxHookValue(
        extra_leaves=(("description", "operator-owned"),))
    result = reconcile_applications(
        diff(old, new), old_ctx, new_ctx, evidence=evidence)
    assert result.mutations == [] and result.commits == []
    assert "unmodelled native leaves description" in _why(result)


def test_srl_rekey_requires_old_preimage_and_new_vacancy_in_one_commit() -> None:
    base = PREFIXES + _srl_device("leaf1")
    old = _srl_hook("HookPolicy_agent", "leaf1", interface="e1")
    new = _srl_hook("HookPolicy_agent", "leaf1", interface="e2")
    old_seat = SRLinuxHookSeat(
        "leaf1", "ethernet-1/1.0", "input", "ipv4", "WEB-IN")
    new_seat = SRLinuxHookSeat(
        "leaf1", "ethernet-1/2.0", "input", "ipv4", "WEB-IN")
    # Both ports already carry an `acl interface` entry, so the move is one filter
    # line each way and this test stays about the single commit.
    evidence = ApplicationNativeEvidence(
        srlinux_hooks={old_seat: SRLinuxHookValue(), new_seat: None},
        srlinux_acl_interfaces={("leaf1", "ethernet-1/1.0"): True,
                                ("leaf1", "ethernet-1/2.0"): True})

    result = _reconcile(
        base + old, base + new, {"leaf1": "nokia_srlinux"},
        evidence=evidence)
    payload = _payload(result, {"leaf1": "nokia_srlinux"})

    assert result.unrepresentable == []
    assert result.mutations == [] and len(result.commits) == 1
    commands = payload["changes"][0]["commands"]
    assert commands == [
        "set / acl interface ethernet-1/2.0 input acl-filter WEB-IN type ipv4",
        "delete / acl interface ethernet-1/1.0 input acl-filter WEB-IN type ipv4",
    ]


def test_srl_unencoded_name_and_ignored_rank_are_refused() -> None:
    unencoded_base = PREFIXES + _srl_device("leaf1", ruleset_label="WEB-IN")
    encoded_base = PREFIXES + _srl_device("leaf1")
    unencoded = _reconcile(
        unencoded_base, unencoded_base + _srl_hook("HookPolicy_agent", "leaf1"),
        {"leaf1": "nokia_srlinux"})
    ranked = _reconcile(
        encoded_base, encoded_base + _srl_hook(
            "HookPolicy_agent", "leaf1", order=10),
        {"leaf1": "nokia_srlinux"})

    assert "does not prove a native filter name" in _why(unencoded)
    assert "ACL binding has no rank" in _why(ranked)
    assert unencoded.mutations == [] and ranked.mutations == []


def test_unsupported_platform_forms_are_explicit_refusals() -> None:
    linux = (PREFIXES + _vyos_device("host")).replace(
        ":OS_host a :Device", ":OS_host a :Device")
    hook = _hook("HookPolicy_agent", "host")
    linux_result = _reconcile(linux, linux + hook, {"host": "linux"})

    srl = PREFIXES + _srl_device("leaf1")
    # A zone pair cannot be constructed from the SR fixture, so the platform boundary
    # is reached with explicit zone nodes owned by its OS.
    srl_zones = """
:SecurityZone_leaf1_A a :SecurityZone, owl:NamedIndividual ;
    rdfs:label "A"@en ; :factKind "configuration" ; :zoneOnDevice :OS_leaf1 .
:SecurityZone_leaf1_B a :SecurityZone, owl:NamedIndividual ;
    rdfs:label "B"@en ; :factKind "configuration" ; :zoneOnDevice :OS_leaf1 .
"""
    pair = """
:ZonePairPolicy_leaf1_A_B a :ZonePairPolicy, owl:NamedIndividual ;
    :factKind "configuration" ; :policyFromZone :SecurityZone_leaf1_A ;
    :policyToZone :SecurityZone_leaf1_B ;
    :policyUsesRuleset :FWRuleset_leaf1_WEB .
"""
    zone_result = _reconcile(
        srl + srl_zones, srl + srl_zones + pair,
        {"leaf1": "nokia_srlinux"})

    assert "filtering on a Linux endpoint is not modelled" in _why(linux_result)
    assert "zones are not modelled for SR Linux" in _why(zone_result)


NativeState = dict[tuple[str, ...], str]


def _delete_prefix(state: NativeState, prefix: tuple[str, ...]) -> None:
    for seat in [seat for seat in state if seat[:len(prefix)] == prefix]:
        del state[seat]


def _apply_line(state: NativeState, target: str, line: str) -> None:
    words = shlex.split(line)
    if (words[1:3] == ["firewall", "ipv4"]
            and words[5:6] == ["default-action"]):
        base = (target, "base-chain", words[3], words[4], "default-action")
        if words[0] == "delete":
            _delete_prefix(state, base)
        else:
            state[base] = words[6]
        return
    if words[1:3] == ["firewall", "ipv4"] and words[5:6] == ["rule"]:
        base = (target, "hook", words[3], words[4], words[6])
        if words[0] == "delete":
            _delete_prefix(state, base)
        else:
            state[base + (words[7],)] = words[8]
        return
    if words[1:3] == ["firewall", "zone"]:
        zone = words[3]
        if words[4:5] == ["from"]:
            base = (target, "zone", zone, "from", words[5])
            if words[0] == "delete":
                _delete_prefix(state, base)
            else:
                state[base] = words[-1]
            return
        if words[4:5] == ["intra-zone-filtering"]:
            base = (target, "zone", zone, "intra")
            if words[0] == "delete":
                _delete_prefix(state, base)
            else:
                state[base] = words[-1]
            return
    if len(words) >= 10 and words[1:4] == ["/", "acl", "interface"]:
        base = (target, "srl-binding", *words[4:])
        if words[0] == "set":
            state[base] = "present"
        else:
            _delete_prefix(state, base)
        return
    raise AssertionError(f"unsupported test command: {line}")


def _apply_changes(initial: NativeState, changes: list[dict], *,
                   rollback: bool = False) -> NativeState:
    state = dict(initial)
    stream = reversed(changes) if rollback else changes
    field = "rollback_commands" if rollback else "commands"
    for change in stream:
        for line in change[field]:
            _apply_line(state, change["target"], line)
    return state


def _assert_every_prefix_restores(initial: NativeState, changes: list[dict]) -> None:
    for count in range(len(changes) + 1):
        confirmed = changes[:count]
        ended = _apply_changes(initial, confirmed)
        restored = _apply_changes(ended, confirmed, rollback=True)
        assert restored == initial, (count, ended, restored)


def test_hook_move_is_one_commit_and_every_confirmed_prefix_restores() -> None:
    base = PREFIXES + _vyos_device("fw")
    old = _hook("HookPolicy_agent", "fw", order=10)
    new = _hook("HookPolicy_agent", "fw", order=20)
    old_seat = VyOSHookSeat("fw", "forward", "filter", 10)
    new_seat = VyOSHookSeat("fw", "forward", "filter", 20)
    evidence = ApplicationNativeEvidence(vyos_hooks={
        old_seat: VyOSHookValue("GUARD"), new_seat: None})

    result = _reconcile(base + old, base + new, {"fw": "vyos"},
                        evidence=evidence)
    payload = _payload(result, {"fw": "vyos"})

    assert result.unrepresentable == []
    assert result.mutations == [] and len(result.commits) == 1
    commands = payload["changes"][0]["commands"]
    assert commands.index(
        "set firewall ipv4 forward filter rule 20 action jump") \
        < commands.index("delete firewall ipv4 forward filter rule 10")

    initial: NativeState = {
        ("fw", "hook", "forward", "filter", "10", "action"): "jump",
        ("fw", "hook", "forward", "filter", "10", "jump-target"): "GUARD",
    }
    expected: NativeState = {
        ("fw", "hook", "forward", "filter", "20", "action"): "jump",
        ("fw", "hook", "forward", "filter", "20", "jump-target"): "GUARD",
    }
    assert _apply_changes(initial, payload["changes"]) == expected
    _assert_every_prefix_restores(initial, payload["changes"])


def test_base_chain_add_uses_default_leaf_and_exact_delete_rollback() -> None:
    base = PREFIXES + _vyos_device("fw")
    chain = _base_chain("HookPolicy_fw_forward_filter", "fw")
    seat = VyOSBaseChainSeat("fw", "forward", "filter")
    result = _reconcile(
        base, base + chain, {"fw": "vyos"},
        evidence=ApplicationNativeEvidence(vyos_base_chains={seat: None}))
    payload = _payload(result, {"fw": "vyos"})

    assert result.unrepresentable == []
    assert payload["changes"][0]["commands"] == [
        "set firewall ipv4 forward filter default-action drop"]
    assert payload["changes"][0]["rollback_commands"] == [
        "delete firewall ipv4 forward filter default-action"]
    assert all(" ipv4 name " not in line
               for line in payload["changes"][0]["commands"])
    _assert_every_prefix_restores({}, payload["changes"])


def test_base_chain_default_change_is_one_exact_leaf_rewrite() -> None:
    base = PREFIXES + _vyos_device("fw")
    old = _base_chain("HookPolicy_fw_forward_filter", "fw", action="drop")
    new = _base_chain("HookPolicy_fw_forward_filter", "fw", action="accept")
    seat = VyOSBaseChainSeat("fw", "forward", "filter")
    evidence = ApplicationNativeEvidence(vyos_base_chains={
        seat: VyOSBaseChainValue("drop")})
    result = _reconcile(
        base + old, base + new, {"fw": "vyos"}, evidence=evidence)
    payload = _payload(result, {"fw": "vyos"})

    assert result.unrepresentable == []
    assert payload["changes"][0]["commands"] == [
        "set firewall ipv4 forward filter default-action accept"]
    assert payload["changes"][0]["rollback_commands"] == [
        "set firewall ipv4 forward filter default-action drop"]
    initial = {("fw", "base-chain", "forward", "filter", "default-action"): "drop"}
    expected = {("fw", "base-chain", "forward", "filter", "default-action"): "accept"}
    assert _apply_changes(initial, payload["changes"]) == expected
    _assert_every_prefix_restores(initial, payload["changes"])


def test_literal_base_chain_dependency_tracks_ruleset_default_change() -> None:
    base = PREFIXES + _vyos_device("fw")
    old = _base_chain(
        "HookPolicy_fw_forward_filter", "fw", action="drop").replace(
            ":policyUsesRuleset :FWRuleset_fw_forward_filter",
            ':policyUsesRuleset "forward-filter"')
    new = old.replace(
        ':rulesetDefaultAction "drop"', ':rulesetDefaultAction "accept"')
    seat = VyOSBaseChainSeat("fw", "forward", "filter")
    result = _reconcile(
        base + old, base + new, {"fw": "vyos"},
        evidence=ApplicationNativeEvidence(vyos_base_chains={
            seat: VyOSBaseChainValue("drop")}))

    assert result.handled == {":HookPolicy_fw_forward_filter"}
    assert result.unrepresentable == []
    change = _payload(result, {"fw": "vyos"})["changes"][0]
    assert change["commands"] == [
        "set firewall ipv4 forward filter default-action accept"]
    assert change["rollback_commands"] == [
        "set firewall ipv4 forward filter default-action drop"]


@pytest.mark.parametrize("literal", [False, True])
def test_compile_base_chain_default_dependency_is_not_silently_dropped(
        literal: bool) -> None:
    base = PREFIXES + _vyos_device("fw")
    old = _base_chain(
        "HookPolicy_fw_forward_filter", "fw", action="drop")
    if literal:
        old = old.replace(
            ":policyUsesRuleset :FWRuleset_fw_forward_filter",
            ':policyUsesRuleset "forward-filter"')
    new = old.replace(
        ':rulesetDefaultAction "drop"', ':rulesetDefaultAction "accept"')
    old_graph, new_graph, old_ctx, new_ctx = _graphs(
        base + old, base + new, {"fw": "vyos"})
    seat = VyOSBaseChainSeat("fw", "forward", "filter")
    plan = compile_delta(
        diff(old_graph, new_graph), old_ctx, new_ctx,
        application_evidence=ApplicationNativeEvidence(vyos_base_chains={
            seat: VyOSBaseChainValue("drop")}))

    assert plan.unrepresentable == []
    changes = plan.to_ani()["changes"]
    assert len(changes) == 1 and changes[0]["target"] == "fw"
    assert changes[0]["commands"] == [
        "set firewall ipv4 forward filter default-action accept"]
    assert changes[0]["rollback_commands"] == [
        "set firewall ipv4 forward filter default-action drop"]
    assert all(" ipv4 name " not in line for line in changes[0]["commands"])


def test_running_evidence_extracts_all_vyos_application_seats() -> None:
    base = PREFIXES + _vyos_device("fw")
    graph = Graph().parse(
        data=(base
              + _hook("HookPolicy_fw_jump", "fw")
              + _base_chain("HookPolicy_fw_forward_filter", "fw")
              + _pair("ZonePairPolicy_fw_A_B", "fw")),
        format="turtle")
    ctx = GraphContext(graph, kinds={"fw": "vyosnetworks_vyos"})
    device_data = {"fw": {"running": {"data": {"firewall": {
        "ipv4": {"forward": {"filter": {
            "default-action": "drop",
            "rule": {"10": {
                "action": "jump", "jump-target": "GUARD",
                "description": "operator"}},
        }}},
        "zone": {"B": {"from": {"A": {
            "firewall": {"name": "GUARD"}}}}},
    }}}}}

    evidence = application_native_evidence(device_data, ctx, ctx)

    hook_seat = VyOSHookSeat("fw", "forward", "filter", 10)
    assert evidence.vyos_hooks[hook_seat] == VyOSHookValue(
        "GUARD", extra_leaves=(("description", "operator"),))
    assert evidence.vyos_base_chains[
        VyOSBaseChainSeat("fw", "forward", "filter")
    ] == VyOSBaseChainValue("drop")
    assert evidence.vyos_zone_pairs[
        VyOSZonePairSeat("fw", "B", "A")
    ] == VyOSZonePairValue("GUARD")


def test_running_evidence_proves_vacancy_but_conflict_becomes_unknown() -> None:
    base = PREFIXES + _vyos_device("fw")
    hook = _hook("HookPolicy_agent", "fw")
    old, new, old_ctx, new_ctx = _graphs(
        base, base + hook, {"fw": "vyos"})
    seat = VyOSHookSeat("fw", "forward", "filter", 10)
    vacant = application_native_evidence(
        {"fw": {"running": {"firewall": {}}}}, old_ctx, new_ctx)
    conflict = application_native_evidence(
        {"fw": {
            "running": {"firewall": {"ipv4": {"forward": {"filter": {
                "rule": {"10": {"action": "jump", "jump-target": "GUARD"}}
            }}}}},
            "state": {"firewall": {"ipv4": {"forward": {"filter": {
                "rule": {"10": {"action": "jump", "jump-target": "OTHER"}}
            }}}}},
        }}, old_ctx, new_ctx)

    assert vacant.vyos_hooks[seat] is None
    assert seat not in conflict.vyos_hooks


def _ruleset_lifecycle(name: str, *, default: str = "drop") -> str:
    return f"""
:FWRuleset_fw_POLICY a :FirewallRuleset, owl:NamedIndividual ;
    rdfs:label "{name}"@en ; :factKind "configuration" ;
    :rulesetDefaultAction "{default}" .
:FirewallRule_fw_POLICY_10 a :FirewallRule, owl:NamedIndividual ;
    rdfs:label "10"@en ; :factKind "configuration" ;
    :ruleInRuleset :FWRuleset_fw_POLICY ;
    :fw_order "10"^^xsd:integer ; :fw_action "drop" .
:HookPolicy_fw_POLICY a :HookPolicy, owl:NamedIndividual ;
    rdfs:label "forward-filter-10"@en ; :factKind "configuration" ;
    :hookChain "forward" ; :hookTable "filter" ;
    :hookOrder "10"^^xsd:integer ;
    :policyUsesRuleset :FWRuleset_fw_POLICY ;
    :policyAppliesAt :OS_fw .
"""


def _compile_ruleset_lifecycle(evidence: ApplicationNativeEvidence, *,
                               new_default: str = "drop"):
    base = PREFIXES + _vyos_device("fw")
    old_graph, new_graph, old_ctx, new_ctx = _graphs(
        base + _ruleset_lifecycle("OLD"),
        base + _ruleset_lifecycle("NEW", default=new_default),
        {"fw": "vyos"})
    return compile_delta(
        diff(old_graph, new_graph), old_ctx, new_ctx,
        application_evidence=evidence,
        firewall_evidence=fixture_firewall_evidence(old_ctx, new_ctx))


def _compile_without_application_evidence(
        before_ttl: str, after_ttl: str, kinds: dict[str, str]):
    before, after, before_ctx, after_ctx = _graphs(before_ttl, after_ttl, kinds)
    delta = diff(before, after)
    assert delta.changes
    return compile_delta(
        delta, before_ctx, after_ctx, application_evidence=None)


def _assert_graph_only_application_refusal(plan) -> None:
    assert plan.unrepresentable
    assert plan.to_ani()["changes"] == []


def test_graph_only_ordered_hook_add_does_not_assume_vacancy() -> None:
    base = PREFIXES + _vyos_device("fw")
    plan = _compile_without_application_evidence(
        base, base + _hook("HookPolicy_agent", "fw"), {"fw": "vyos"})
    _assert_graph_only_application_refusal(plan)
    assert "vacancy" in _why(plan)


def test_graph_only_attack_a_base_chain_delete_requires_preimage() -> None:
    base = PREFIXES + _vyos_device("fw")
    chain = _base_chain("HookPolicy_fw_forward_filter", "fw")
    plan = _compile_without_application_evidence(
        base + chain, base, {"fw": "vyos"})
    _assert_graph_only_application_refusal(plan)
    assert "complete native evidence" in _why(plan)


def test_graph_only_attack_b_rekey_cannot_overwrite_unchanged_rank() -> None:
    base = PREFIXES + _vyos_device("fw")
    occupant = _hook("HookPolicy_operator", "fw", order=20)
    old = _hook("HookPolicy_agent", "fw", order=10)
    moved = _hook("HookPolicy_agent", "fw", order=20)
    plan = _compile_without_application_evidence(
        base + occupant + old, base + occupant + moved, {"fw": "vyos"})
    _assert_graph_only_application_refusal(plan)
    assert "unchanged owners" in _why(plan)


def test_graph_only_same_seat_retarget_requires_preimage() -> None:
    base = PREFIXES + _vyos_device("fw")
    plan = _compile_without_application_evidence(
        base + _hook("HookPolicy_agent", "fw", "GUARD"),
        base + _hook("HookPolicy_agent", "fw", "OTHER"),
        {"fw": "vyos"})
    _assert_graph_only_application_refusal(plan)
    assert "complete native evidence" in _why(plan)


def test_graph_only_attack_c_ruleset_rename_referrer_requires_preimage() -> None:
    base = PREFIXES + _vyos_device("fw")
    plan = _compile_without_application_evidence(
        base + _ruleset_lifecycle("OLD"),
        base + _ruleset_lifecycle("NEW"), {"fw": "vyos"})
    _assert_graph_only_application_refusal(plan)
    assert "complete native evidence" in _why(plan)


@pytest.mark.parametrize("grammar", ["hook", "zone-pair"])
def test_graph_only_attack_d_ghost_ref_blocks_ruleset_lifecycle(
        grammar: str) -> None:
    base = PREFIXES + _vyos_device("fw")
    old_ruleset = """
:FWRuleset_fw_POLICY a :FirewallRuleset, owl:NamedIndividual ;
    rdfs:label "OLD"@en ; :factKind "configuration" ;
    :rulesetDefaultAction "drop" .
"""
    new_ruleset = old_ruleset.replace('"OLD"@en', '"NEW"@en')
    ghost = (_hook("HookPolicy_ghost", "fw") if grammar == "hook"
             else _pair("ZonePairPolicy_ghost", "fw"))
    ghost = ghost.replace(
        ":FWRuleset_fw_GUARD", ":FWRuleset_fw_GHOST")
    plan = _compile_without_application_evidence(
        base + old_ruleset + ghost,
        base + new_ruleset + ghost, {"fw": "vyos"})
    _assert_graph_only_application_refusal(plan)
    assert ":FWRuleset_fw_GHOST is not a :FirewallRuleset" in _why(plan)


def test_graph_only_attack_e_zone_pair_add_does_not_assume_vacancy() -> None:
    base = PREFIXES + _vyos_device("fw")
    plan = _compile_without_application_evidence(
        base, base + _pair("ZonePairPolicy_agent", "fw"), {"fw": "vyos"})
    _assert_graph_only_application_refusal(plan)
    assert "vacancy" in _why(plan)


def test_graph_only_attack_f_failed_zone_membership_withholds_pair() -> None:
    device = _vyos_device("fw")
    bare = device.replace(
        '    :l3ManagedBy :OS_fw ;\n'
        '    :interfacePartOfZone :SecurityZone_fw_A .',
        '    :l3ManagedBy :OS_fw .').replace(
        '    :l3ManagedBy :OS_fw ;\n'
        '    :interfacePartOfZone :SecurityZone_fw_B .',
        '    :l3ManagedBy :OS_fw .')
    invalid_members = bare.replace(
        '    :l3ManagedBy :OS_fw .',
        '    :l3ManagedBy :OS_fw ;\n'
        '    :interfacePartOfZone :SecurityZone_fw_A, :SecurityZone_fw_B .',
        1)
    plan = _compile_without_application_evidence(
        PREFIXES + bare,
        PREFIXES + invalid_members + _pair("ZonePairPolicy_agent", "fw"),
        {"fw": "vyos"})
    _assert_graph_only_application_refusal(plan)
    assert "more than one zone" in _why(plan) or "empty zone" in _why(plan)


def test_ruleset_prepare_bind_retire_is_one_exact_lifecycle_commit() -> None:
    seat = VyOSHookSeat("fw", "forward", "filter", 10)
    plan = _compile_ruleset_lifecycle(
        ApplicationNativeEvidence(vyos_hooks={seat: VyOSHookValue("OLD")}))

    assert plan.unrepresentable == []
    assert len(plan.commits) == 1
    changes = plan.to_ani()["changes"]
    assert len(changes) == 1
    commands = changes[0]["commands"]
    assert commands.index("set firewall ipv4 name NEW default-action drop") \
        < commands.index("set firewall ipv4 name NEW rule 10 action drop") \
        < commands.index(
            "set firewall ipv4 forward filter rule 10 jump-target NEW") \
        < commands.index("delete firewall ipv4 name OLD rule 10") \
        < commands.index("delete firewall ipv4 name OLD")
    rollback = changes[0]["rollback_commands"]
    assert rollback.index("set firewall ipv4 name OLD default-action drop") \
        < rollback.index("set firewall ipv4 name OLD rule 10 action drop") \
        < rollback.index(
            "set firewall ipv4 forward filter rule 10 jump-target OLD") \
        < rollback.index("delete firewall ipv4 name NEW rule 10") \
        < rollback.index("delete firewall ipv4 name NEW")


@pytest.mark.parametrize("mode", ["missing", "wrong"])
def test_application_preflight_failure_withholds_firewall_lifecycle(
        mode: str) -> None:
    seat = VyOSHookSeat("fw", "forward", "filter", 10)
    evidence = (ApplicationNativeEvidence() if mode == "missing"
                else ApplicationNativeEvidence(vyos_hooks={
                    seat: VyOSHookValue("OTHER")}))
    plan = _compile_ruleset_lifecycle(evidence)

    assert plan.unrepresentable
    assert plan.to_ani()["changes"] == []


def test_firewall_preflight_failure_withholds_application_retarget() -> None:
    seat = VyOSHookSeat("fw", "forward", "filter", 10)
    plan = _compile_ruleset_lifecycle(
        ApplicationNativeEvidence(vyos_hooks={seat: VyOSHookValue("OLD")}),
        new_default="bogus")

    assert plan.unrepresentable
    assert plan.to_ani()["changes"] == []


def test_zone_membership_preflight_failure_withholds_pair_binding() -> None:
    device = _vyos_device("fw")
    bare = device.replace(
        '    :l3ManagedBy :OS_fw ;\n'
        '    :interfacePartOfZone :SecurityZone_fw_A .',
        '    :l3ManagedBy :OS_fw .').replace(
        '    :l3ManagedBy :OS_fw ;\n'
        '    :interfacePartOfZone :SecurityZone_fw_B .',
        '    :l3ManagedBy :OS_fw .')
    invalid_members = bare.replace(
        '    :l3ManagedBy :OS_fw .',
        '    :l3ManagedBy :OS_fw ;\n'
        '    :interfacePartOfZone :SecurityZone_fw_A, :SecurityZone_fw_B .',
        1,
    )
    before, after, before_ctx, after_ctx = _graphs(
        PREFIXES + bare,
        PREFIXES + invalid_members + _pair("ZonePairPolicy_agent", "fw"),
        {"fw": "vyos"})
    seat = VyOSZonePairSeat("fw", "B", "A")
    plan = compile_delta(
        diff(before, after), before_ctx, after_ctx,
        application_evidence=ApplicationNativeEvidence(vyos_zone_pairs={
            seat: None}))

    assert plan.unrepresentable
    assert any("more than one zone" in item.why or "empty zone" in item.why
               for item in plan.unrepresentable)
    assert plan.to_ani()["changes"] == []


def test_external_equal_base_chain_cannot_be_adopted_without_ownership() -> None:
    base = PREFIXES + _vyos_device("fw")
    chain = _base_chain("HookPolicy_fw_forward_filter", "fw")
    seat = VyOSBaseChainSeat("fw", "forward", "filter")
    result = _reconcile(
        base, base + chain, {"fw": "vyos"},
        evidence=ApplicationNativeEvidence(vyos_base_chains={
            seat: VyOSBaseChainValue("drop")}))

    assert result.mutations == [] and result.commits == []
    assert "persistent ownership metadata is unavailable" in _why(result)


def test_rankless_hook_without_base_chain_signature_is_refused() -> None:
    base = PREFIXES + _vyos_device("fw")
    invalid = _base_chain("HookPolicy_agent", "fw").replace(
        'rdfs:label "forward-filter"@en ; :factKind "configuration" ;\n    '
        ':hookChain',
        'rdfs:label "different-display"@en ; :factKind "configuration" ;\n    '
        ':hookChain',
        1,
    )
    result = _reconcile(base, base + invalid, {"fw": "vyos"})

    assert result.mutations == [] and result.commits == []
    assert "equal-name signature" in _why(result)


def test_firewall_reconciler_does_not_claim_base_chain_as_named_ruleset() -> None:
    base = PREFIXES + _vyos_device("fw")
    chain = _base_chain("HookPolicy_fw_forward_filter", "fw")
    old, new, old_ctx, new_ctx = _graphs(
        base, base + chain, {"fw": "vyos"})

    result = reconcile_firewall(diff(old, new), old_ctx, new_ctx)

    assert result.handled == {":FWRuleset_fw_forward_filter"}
    assert result.mutations == []
    assert result.unrepresentable == []


def test_collapsed_base_chain_and_named_ruleset_identity_is_refused() -> None:
    base = PREFIXES + _vyos_device("fw")
    chain = _base_chain("HookPolicy_fw_forward_filter", "fw")
    named_user = _hook(
        "HookPolicy_fw_forward_filter_10", "fw", order=10).replace(
            ":FWRuleset_fw_GUARD", ":FWRuleset_fw_forward_filter")
    old, new, old_ctx, new_ctx = _graphs(
        base, base + chain + named_user, {"fw": "vyos"})

    result = reconcile_firewall(diff(old, new), old_ctx, new_ctx)

    assert result.mutations == []
    assert "cannot also be projected into the 'ipv4 name' namespace" in _why(result)
    assert ":HookPolicy_fw_forward_filter_10" in _why(result)


def test_hook_rekey_onto_an_unchanged_occupied_rank_is_refused() -> None:
    base = PREFIXES + _vyos_device("fw")
    moving = _hook("HookPolicy_moving", "fw", order=10)
    occupant = _hook("HookPolicy_occupant", "fw", "OTHER", order=20)
    moved = _hook("HookPolicy_moving", "fw", order=20)

    result = _reconcile(
        base + moving + occupant, base + moved + occupant, {"fw": "vyos"})

    assert result.mutations == [] and result.commits == []
    assert "conflicting RDF owners" in _why(result)
    assert ":HookPolicy_occupant" in _why(result)


def test_hook_rekey_onto_equal_unchanged_occupied_rank_is_refused() -> None:
    base = PREFIXES + _vyos_device("fw")
    moving = _hook("HookPolicy_moving", "fw", order=10)
    occupant = _hook("HookPolicy_occupant", "fw", order=20)
    moved = _hook("HookPolicy_moving", "fw", order=20)
    old_seat = VyOSHookSeat("fw", "forward", "filter", 10)
    occupied_seat = VyOSHookSeat("fw", "forward", "filter", 20)
    evidence = ApplicationNativeEvidence(vyos_hooks={
        old_seat: VyOSHookValue("GUARD"),
        occupied_seat: VyOSHookValue("GUARD"),
    })

    result = _reconcile(
        base + moving + occupant, base + moved + occupant, {"fw": "vyos"},
        evidence=evidence)

    assert result.mutations == [] and result.commits == []
    assert "already claimed by unchanged owners" in _why(result)
    assert ":HookPolicy_occupant" in _why(result)


def test_hook_rekey_onto_equal_evidence_only_occupant_is_refused() -> None:
    base = PREFIXES + _vyos_device("fw")
    old = _hook("HookPolicy_moving", "fw", order=10)
    new = _hook("HookPolicy_moving", "fw", order=20)
    old_seat = VyOSHookSeat("fw", "forward", "filter", 10)
    occupied_seat = VyOSHookSeat("fw", "forward", "filter", 20)
    result = _reconcile(
        base + old, base + new, {"fw": "vyos"},
        evidence=ApplicationNativeEvidence(vyos_hooks={
            old_seat: VyOSHookValue("GUARD"),
            occupied_seat: VyOSHookValue("GUARD"),
        }))

    assert result.mutations == [] and result.commits == []
    assert "persistent ownership metadata is unavailable" in _why(result)


def test_changed_identity_cross_target_move_is_refused_despite_value_change() -> None:
    base = PREFIXES + _vyos_device("fw-a") + _vyos_device("fw-b")
    old = _hook("HookPolicy_old", "fw-a", "GUARD", order=10)
    new = _hook("HookPolicy_new", "fw-b", "OTHER", order=20)
    old_seat = VyOSHookSeat("fw-a", "forward", "filter", 10)
    new_seat = VyOSHookSeat("fw-b", "forward", "filter", 20)
    result = _reconcile(
        base + old, base + new, {"fw-a": "vyos", "fw-b": "vyos"},
        evidence=ApplicationNativeEvidence(vyos_hooks={
            old_seat: VyOSHookValue("GUARD"), new_seat: None}))

    assert result.mutations == [] and result.commits == []
    assert "remove/add application transactions are refused" in _why(result)


@pytest.mark.parametrize("grammar", ["ordered", "base-chain", "zone-pair"])
def test_external_equal_claim_cannot_advance_into_a_destructive_second_episode(
        grammar: str) -> None:
    base = PREFIXES + _vyos_device("fw")
    if grammar == "ordered":
        claim = _hook("HookPolicy_agent", "fw")
        seat = VyOSHookSeat("fw", "forward", "filter", 10)
        evidence = ApplicationNativeEvidence(vyos_hooks={
            seat: VyOSHookValue("GUARD")})
    elif grammar == "base-chain":
        claim = _base_chain("HookPolicy_fw_forward_filter", "fw")
        seat = VyOSBaseChainSeat("fw", "forward", "filter")
        evidence = ApplicationNativeEvidence(vyos_base_chains={
            seat: VyOSBaseChainValue("drop")})
    else:
        claim = _pair("ZonePairPolicy_agent", "fw")
        seat = VyOSZonePairSeat("fw", "B", "A")
        evidence = ApplicationNativeEvidence(vyos_zone_pairs={
            seat: VyOSZonePairValue("GUARD")})

    adopt = _reconcile(base, base + claim, {"fw": "vyos"}, evidence=evidence)
    assert adopt.unrepresentable
    assert adopt.mutations == [] and adopt.commits == []

    # The graph store advances only after a representable plan.  Because adoption was
    # refused, episode two starts from the original graph and cannot acquire a delete.
    accepted_graph = base if adopt.unrepresentable else base + claim
    withdraw = _reconcile(
        accepted_graph, base, {"fw": "vyos"}, evidence=evidence)
    assert withdraw.mutations == [] and withdraw.commits == []


def test_same_target_hook_commit_stays_sealed_beside_unrelated_target_work() -> None:
    base = PREFIXES + _vyos_device("fw-a") + _vyos_device("fw-b")
    old = _hook("HookPolicy_move", "fw-a", order=10)
    moved = _hook("HookPolicy_move", "fw-a", order=20)
    independent = _hook("HookPolicy_independent", "fw-b", order=30)
    old_seat = VyOSHookSeat("fw-a", "forward", "filter", 10)
    new_seat = VyOSHookSeat("fw-a", "forward", "filter", 20)
    other_seat = VyOSHookSeat("fw-b", "forward", "filter", 30)
    evidence = ApplicationNativeEvidence(vyos_hooks={
        old_seat: VyOSHookValue("GUARD"), new_seat: None, other_seat: None})

    result = _reconcile(
        base + old, base + moved + independent,
        {"fw-a": "vyos", "fw-b": "vyos"}, evidence=evidence)
    payload = _payload(result, {"fw-a": "vyos", "fw-b": "vyos"})

    assert result.unrepresentable == []
    assert len(result.commits) == 1 and len(result.mutations) == 1
    fw_a = [change for change in payload["changes"]
            if change["target"] == "fw-a"]
    fw_b = [change for change in payload["changes"]
            if change["target"] == "fw-b"]
    assert len(fw_a) == 1 and len(fw_b) == 1
    assert len(fw_a[0]["commands"]) == 3
    assert fw_a[0]["commands"][-1] == (
        "delete firewall ipv4 forward filter rule 10")


def test_zone_move_is_one_commit_and_exact_both_directions() -> None:
    base = PREFIXES + _vyos_device("fw")
    old = _pair("ZonePairPolicy_agent", "fw")
    new = _pair(
        "ZonePairPolicy_agent", "fw",
        from_ref=":SecurityZone_fw_B", to_ref=":SecurityZone_fw_A")
    old_seat = VyOSZonePairSeat("fw", "B", "A")
    new_seat = VyOSZonePairSeat("fw", "A", "B")
    evidence = ApplicationNativeEvidence(vyos_zone_pairs={
        old_seat: VyOSZonePairValue("GUARD"), new_seat: None})
    result = _reconcile(base + old, base + new, {"fw": "vyos"},
                        evidence=evidence)
    payload = _payload(result, {"fw": "vyos"})

    assert result.unrepresentable == [] and len(result.commits) == 1
    initial = {("fw", "zone", "B", "from", "A"): "GUARD"}
    expected = {("fw", "zone", "A", "from", "B"): "GUARD"}
    assert _apply_changes(initial, payload["changes"]) == expected
    _assert_every_prefix_restores(initial, payload["changes"])


def test_cross_device_hook_move_is_refused_not_split() -> None:
    before_base = PREFIXES + _srl_device("leaf1") + _srl_device("leaf2")
    old = _srl_hook("HookPolicy_agent", "leaf1")
    # Use the target-local ruleset after the move; the stable application owner is the
    # correlation that proves this is one distributed transition.
    new = _srl_hook(
        "HookPolicy_agent", "leaf2", ruleset_iri=":FWRuleset_leaf2_WEB")
    result = _reconcile(
        before_base + old, before_base + new,
        {"leaf1": "nokia_srlinux", "leaf2": "nokia_srlinux"})

    assert result.mutations == [] and result.commits == []
    assert "NativeCommit cannot span devices" in _why(result)


def test_lifecycle_commit_keeps_prepare_bind_retire_and_reverse_rollback() -> None:
    def mutation(kind: str, forward: str, rollback: str, order: int) -> NativeMutation:
        return NativeMutation(
            target="fw", seat=NativeSeat(kind, (kind,)),
            forward=(forward,), rollback=(rollback,), reason=kind, order=order)

    prepare = mutation("ruleset-new", "prepare-new", "remove-new",
                       FILTERING_CONTAINER)
    bind = mutation("application", "bind-new", "bind-old", HOOK_BINDING)
    retire = mutation("ruleset-old", "retire-old", "restore-old", RULESET_RELEASE)
    commit = application_lifecycle_commit(
        target="fw", prepare=(prepare,), applications=(bind,), retire=(retire,))
    payload = Plan(commits=[commit], target_kinds={"fw": "vyos"}).to_ani()

    assert payload["changes"][0]["commands"] == [
        "prepare-new", "bind-new", "retire-old"]
    assert payload["changes"][0]["rollback_commands"] == [
        "restore-old", "bind-old", "remove-new"]


def test_lifecycle_commit_rejects_a_foreign_target() -> None:
    foreign = NativeMutation(
        target="fw-b", seat=NativeSeat("application", ("x",)),
        forward=("bind",), rollback=("unbind",), reason="foreign",
        order=HOOK_BINDING)
    with pytest.raises(ValueError, match="other targets"):
        application_lifecycle_commit(target="fw-a", applications=(foreign,))


def test_one_owner_cannot_select_both_application_grammars() -> None:
    base = PREFIXES + _vyos_device("fw")
    hybrid = _hook("Application_hybrid", "fw").replace(
        "a :HookPolicy, owl:NamedIndividual",
        "a :HookPolicy, :ZonePairPolicy, owl:NamedIndividual").replace(
        ":policyAppliesAt :OS_fw .",
        ":policyAppliesAt :OS_fw ;\n"
        "    :policyFromZone :SecurityZone_fw_A ;\n"
        "    :policyToZone :SecurityZone_fw_B .")
    result = _reconcile(base, base + hybrid, {"fw": "vyos"})

    assert result.mutations == [] and result.commits == []
    assert "two native application grammars" in _why(result)


def test_named_ruleset_and_base_chain_keep_distinct_generated_identity() -> None:
    from generation.src.parser.security.firewall_vyos.rulesets import parse_rulesets

    rows = parse_rulesets({
        "machine": "fw",
        "data": {"firewall": {"ipv4": {
            "name": {"forward-filter": {"default-action": "accept"}},
            "forward": {"filter": {"default-action": "drop"}},
        }}},
    })
    assert {(row["ruleset_name"], row["ruleset_kind"],
             row["default_action"]) for row in rows} == {
        ("forward-filter", "named", "accept"),
        ("forward-filter", "base-chain", "drop"),
    }

    generator_path = (
        Path(__file__).resolve().parents[2]
        / "generation/src/knowledge_graph_generation/generate_rml_L4.py")
    sys.path.insert(0, str(generator_path.parent))
    try:
        spec = importlib_util.spec_from_file_location(
            "_application_identity_generate_rml_L4", generator_path)
        assert spec is not None and spec.loader is not None
        module = importlib_util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        sys.path.pop(0)

    named = module.ruleset_native_key("forward-filter", "named")
    base_chain = module.ruleset_native_key("forward-filter", "base-chain")
    assert named != base_chain
    assert module.hook_ruleset_native_key(
        hook_name="forward-filter", ruleset_name="forward-filter",
        attach_kind="device", order="") == base_chain
    assert module.hook_ruleset_native_key(
        hook_name="forward-filter", ruleset_name="forward-filter",
        attach_kind="device", order="10") == named
