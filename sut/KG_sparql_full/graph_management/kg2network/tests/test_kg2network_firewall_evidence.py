"""Live native evidence guards destructive firewall seat transitions."""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sut.KG_sparql_full.graph_management.kg2network import GraphContext, compile_delta, diff, load  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.firewall_evidence import firewall_native_evidence  # noqa: E402


PREFIXES = """\
@prefix : <http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .

:PhysicalChassis_fw a :PhysicalChassis, owl:NamedIndividual ;
    rdfs:label "fw"@en ; :factKind "configuration" .
:OS_fw a :Device, owl:NamedIndividual ;
    rdfs:label "fw_OS"@en ; :factKind "configuration" ;
    :hostedOn :PhysicalChassis_fw .
"""


def _ruleset(iri: str = ":FirewallRuleset_fw_R", label: str = "R") -> str:
    return f"""
{iri} a :FirewallRuleset, owl:NamedIndividual ;
    rdfs:label "{label}"@en ; :factKind "configuration" ;
    :rulesetDefaultAction "drop" .
"""


def _rule(iri: str = ":FirewallRule_fw_R_10",
          ruleset: str = ":FirewallRuleset_fw_R", order: int = 10,
          action: str = "accept", protocol: str | None = "icmp",
          source: str | None = None, port: str | None = None) -> str:
    flow = f' ; :fw_flow "{protocol}"' if protocol else ""
    source_match = f' ; :fwSourceAddress "{source}"' if source else ""
    port_match = f' ; :fwDestinationPort :PortObject_{port}' if port else ""
    return f"""
{iri} a :FirewallRule, owl:NamedIndividual ;
    rdfs:label "rule"@en ; :factKind "configuration" ;
    :ruleInRuleset {ruleset} ; :fw_order "{order}"^^xsd:integer ;
    :fw_action "{action}"{flow}{source_match}{port_match} .
"""


#: A rule that matches on a port names a :PortObject; the spec is the number.
PORT_22 = """
:PortObject_22 a :PortObject, owl:NamedIndividual ;
    rdfs:label "22"@en ; :factKind "configuration" ; :port_spec "22" .
"""


def _running(*, names: dict) -> dict:
    return {"fw": {
        "running": {"firewall": {"ipv4": {"name": names}}},
        "state": {},
    }}


def _native_rule(action: str = "accept", *, description: str = "ping-rule",
                 icmp: bool = True, protocol: str = "icmp",
                 source: str | None = None) -> dict:
    node: dict = {"action": action, "protocol": protocol,
                  "description": description}
    if icmp:
        node["icmp"] = {"type-name": "echo-request"}
    if source is not None:
        node["source"] = {"address": source}
    return node


def _native_ruleset(*, description: str = "ruleset-description",
                    rules: dict | None = None) -> dict:
    node = {"default-action": "drop", "description": description}
    if rules is not None:
        node["rule"] = rules
    return node


def _contexts(before_ttl: str, after_ttl: str, *, kind: str = "vyos"):
    temporary = tempfile.TemporaryDirectory()
    root = Path(temporary.name)
    (root / "before.ttl").write_text(before_ttl, encoding="utf-8")
    (root / "after.ttl").write_text(after_ttl, encoding="utf-8")
    before, after = load(root / "before.ttl"), load(root / "after.ttl")
    return (temporary, before, after,
            GraphContext(before, kinds={"fw": kind}),
            GraphContext(after, kinds={"fw": kind}))


def _compile(before_ttl: str, after_ttl: str, device_data: dict | None,
             *, extract: bool = True, kind: str = "vyos"):
    temporary, before, after, before_ctx, after_ctx = _contexts(
        before_ttl, after_ttl, kind=kind)
    try:
        evidence = (firewall_native_evidence(
            device_data, before_ctx, after_ctx) if extract else None)
        return compile_delta(
            diff(before, after), before_ctx, after_ctx,
            firewall_evidence=evidence)
    finally:
        temporary.cleanup()


def _all(plan, key: str) -> list[str]:
    return [line for change in plan.to_ani()["changes"] for line in change[key]]


def test_unknown_target_vacancy_refuses_rule_addition() -> None:
    before = PREFIXES + _ruleset()
    after = before + _rule()
    plan = _compile(before, after, None, extract=False)
    assert plan.to_ani()["changes"] == []
    assert any("native vacancy" in item.why and "unknown" in item.why
               for item in plan.unrepresentable), plan.unrepresentable


def test_occupied_target_rule_is_not_overwritten() -> None:
    before = PREFIXES + _ruleset()
    after = before + _rule(action="accept")
    plan = _compile(before, after, _running(names={
        "R": _native_ruleset(rules={"10": _native_rule(action="drop")}),
    }))
    assert plan.to_ani()["changes"] == []
    assert any("occupied outside the source projection" in item.why
               for item in plan.unrepresentable), plan.unrepresentable


def test_source_rule_delete_restores_description_and_icmp_matcher() -> None:
    after = PREFIXES + _ruleset()
    before = after + _rule()
    plan = _compile(before, after, _running(names={
        "R": _native_ruleset(rules={
            "10": _native_rule(description="operator ping rule"),
        }),
    }))
    assert plan.unrepresentable == [], plan.unrepresentable
    assert _all(plan, "commands") == ["delete firewall ipv4 name R rule 10"]
    rollback = _all(plan, "rollback_commands")
    assert rollback == [
        "set firewall ipv4 name R rule 10 action accept",
        "set firewall ipv4 name R rule 10 description 'operator ping rule'",
        "set firewall ipv4 name R rule 10 icmp type-name echo-request",
        "set firewall ipv4 name R rule 10 protocol icmp",
    ]


def test_stable_rule_patch_never_touches_opaque_siblings() -> None:
    before = PREFIXES + _ruleset() + _rule(action="drop")
    after = PREFIXES + _ruleset() + _rule(action="accept")
    plan = _compile(before, after, _running(names={
        "R": _native_ruleset(rules={"10": _native_rule(action="drop")}),
    }))
    assert plan.unrepresentable == [], plan.unrepresentable
    assert _all(plan, "commands") == [
        "set firewall ipv4 name R rule 10 action accept",
        "set firewall ipv4 name R rule 10 protocol icmp",
    ]
    assert _all(plan, "rollback_commands") == [
        "set firewall ipv4 name R rule 10 action drop",
        "set firewall ipv4 name R rule 10 protocol icmp",
    ]


def test_icmp_source_patch_is_allowed_and_leaves_opaque_icmp_matcher_alone() -> None:
    before = PREFIXES + _ruleset() + _rule(source="10.0.0.0/8")
    after = PREFIXES + _ruleset() + _rule(source="192.0.2.0/24")
    plan = _compile(before, after, _running(names={
        "R": _native_ruleset(rules={
            "10": _native_rule(source="10.0.0.0/8"),
        }),
    }))
    assert plan.unrepresentable == [], plan.unrepresentable
    assert _all(plan, "commands") == [
        "set firewall ipv4 name R rule 10 action accept",
        "set firewall ipv4 name R rule 10 protocol icmp",
        "set firewall ipv4 name R rule 10 source address 192.0.2.0/24",
    ]
    assert all("description" not in line and "icmp type-name" not in line
               for line in _all(plan, "commands"))


def test_protocol_change_away_from_icmp_refuses_to_orphan_opaque_matcher() -> None:
    before = PREFIXES + _ruleset() + _rule(protocol="icmp")
    after = PREFIXES + _ruleset() + _rule(protocol="tcp")
    plan = _compile(before, after, _running(names={
        "R": _native_ruleset(rules={"10": _native_rule()}),
    }))
    assert plan.to_ani()["changes"] == []
    assert any("opaque ICMP matcher" in item.why
               for item in plan.unrepresentable), plan.unrepresentable


def test_occupied_owner_replacement_retains_opaque_seat_and_rolls_back_exactly() -> None:
    before = (PREFIXES + _ruleset()
              + _rule(iri=":FirewallRule_fw_old", action="drop"))
    after = (PREFIXES + _ruleset()
             + _rule(iri=":FirewallRule_fw_new", action="accept"))
    plan = _compile(before, after, _running(names={
        "R": _native_ruleset(rules={"10": _native_rule(action="drop")}),
    }))
    assert plan.unrepresentable == [], plan.unrepresentable
    assert _all(plan, "commands") == [
        "delete firewall ipv4 name R rule 10",
        "set firewall ipv4 name R rule 10 action accept",
        "set firewall ipv4 name R rule 10 protocol icmp",
        "set firewall ipv4 name R rule 10 description ping-rule",
        "set firewall ipv4 name R rule 10 icmp type-name echo-request",
    ]
    assert _all(plan, "rollback_commands") == [
        "delete firewall ipv4 name R rule 10",
        "set firewall ipv4 name R rule 10 action drop",
        "set firewall ipv4 name R rule 10 description ping-rule",
        "set firewall ipv4 name R rule 10 icmp type-name echo-request",
        "set firewall ipv4 name R rule 10 protocol icmp",
    ]


def test_rank_rekey_carries_opaque_children_and_restores_source_exactly() -> None:
    before = PREFIXES + _ruleset() + _rule(order=10)
    after = PREFIXES + _ruleset() + _rule(order=20)
    plan = _compile(before, after, _running(names={
        "R": _native_ruleset(rules={"10": _native_rule()}),
    }))
    assert plan.unrepresentable == [], plan.unrepresentable
    forward = _all(plan, "commands")
    assert forward == [
        "set firewall ipv4 name R rule 20 action accept",
        "set firewall ipv4 name R rule 20 protocol icmp",
        "set firewall ipv4 name R rule 20 description ping-rule",
        "set firewall ipv4 name R rule 20 icmp type-name echo-request",
        "delete firewall ipv4 name R rule 10",
    ]
    rollback = _all(plan, "rollback_commands")
    assert rollback == [
        "set firewall ipv4 name R rule 10 action accept",
        "set firewall ipv4 name R rule 10 description ping-rule",
        "set firewall ipv4 name R rule 10 icmp type-name echo-request",
        "set firewall ipv4 name R rule 10 protocol icmp",
        "delete firewall ipv4 name R rule 20",
    ]


def test_occupied_rank_swap_moves_each_complete_opaque_child_set() -> None:
    before = (PREFIXES + _ruleset()
              + _rule(iri=":FirewallRule_fw_A", order=10, action="accept")
              + _rule(iri=":FirewallRule_fw_B", order=20, action="drop"))
    after = (PREFIXES + _ruleset()
             + _rule(iri=":FirewallRule_fw_A", order=20, action="accept")
             + _rule(iri=":FirewallRule_fw_B", order=10, action="drop"))
    plan = _compile(before, after, _running(names={
        "R": _native_ruleset(rules={
            "10": _native_rule(action="accept", description="rule-a"),
            "20": _native_rule(action="drop", description="rule-b"),
        }),
    }))
    assert plan.unrepresentable == [], plan.unrepresentable
    forward = _all(plan, "commands")
    assert forward[:2] == [
        "delete firewall ipv4 name R rule 10",
        "delete firewall ipv4 name R rule 20",
    ]
    assert "set firewall ipv4 name R rule 10 description rule-b" in forward
    assert "set firewall ipv4 name R rule 20 description rule-a" in forward
    assert "set firewall ipv4 name R rule 10 icmp type-name echo-request" in forward
    assert "set firewall ipv4 name R rule 20 icmp type-name echo-request" in forward
    rollback = _all(plan, "rollback_commands")
    assert rollback[:2] == [
        "delete firewall ipv4 name R rule 20",
        "delete firewall ipv4 name R rule 10",
    ]
    assert "set firewall ipv4 name R rule 10 description rule-a" in rollback
    assert "set firewall ipv4 name R rule 20 description rule-b" in rollback


def test_malformed_rule_json_is_unknown_not_a_destructive_preimage() -> None:
    after = PREFIXES + _ruleset()
    before = after + _rule()
    malformed = _native_rule()
    malformed["action"] = {"unexpected": "accept"}
    plan = _compile(before, after, _running(names={
        "R": _native_ruleset(rules={"10": malformed}),
    }))
    assert plan.to_ani()["changes"] == []
    assert any("no complete native preimage" in item.why
               for item in plan.unrepresentable), plan.unrepresentable


def test_failed_running_config_record_is_never_treated_as_complete() -> None:
    after = PREFIXES + _ruleset()
    before = after + _rule()
    failed = _running(names={
        "R": _native_ruleset(rules={"10": _native_rule()}),
    })
    failed["fw"]["ok"] = False
    plan = _compile(before, after, failed)
    assert plan.to_ani()["changes"] == []
    assert any("no complete native preimage" in item.why
               for item in plan.unrepresentable), plan.unrepresentable


def test_ruleset_rekey_with_malformed_child_withholds_the_entire_transaction() -> None:
    before = PREFIXES + _ruleset(label="OLD") + _rule()
    after = PREFIXES + _ruleset(label="NEW") + _rule()
    malformed = _native_rule()
    malformed["action"] = {"unexpected": "accept"}
    plan = _compile(before, after, _running(names={
        "OLD": _native_ruleset(rules={"10": malformed}),
    }))
    assert plan.to_ani()["changes"] == []
    assert any("no complete native preimage" in item.why
               for item in plan.unrepresentable), plan.unrepresentable


def test_unsupported_platform_refusal_names_the_evidence_boundary() -> None:
    from sut.KG_sparql_full.graph_management.kg2network.firewall_reconcile import _require_evidence_platform
    temporary, _, _, before_ctx, after_ctx = _contexts(PREFIXES, PREFIXES, kind="linux")
    try:
        _require_evidence_platform("fw", before_ctx, after_ctx, "firewall rule")
    except ValueError as exc:
        assert "implemented only for VyOS and SR Linux" in str(exc) and "linux" in str(exc)
    else:
        raise AssertionError("a platform without an evidence parser must be refused")
    finally:
        temporary.cleanup()
    for kind in ("vyos", "nokia_srlinux"):
        temporary, _, _, before_ctx, after_ctx = _contexts(PREFIXES, PREFIXES, kind=kind)
        try:
            _require_evidence_platform("fw", before_ctx, after_ctx, "firewall rule")
        finally:
            temporary.cleanup()


# --- SR Linux ACL evidence ---------------------------------------------------------
# The drop_traffic faults install `acl acl-filter ibn-subnet-guard type ipv4` on a
# leaf with one drop entry per matched prefix and bind it to the client's
# subinterface. The security parser states the filter as a ruleset labelled
# `<name>-<type>` (`ibn-subnet-guard-ipv4`, policies.py filter_key) with the
# implicit "accept" default and each entry as a rule; the compiler splits that
# label back into the native name and family (backends.srlinux.srl_filter_identity).

def _srl_ruleset(iri: str = ":FirewallRuleset_fw_R", label: str = "R-ipv4") -> str:
    return f"""
{iri} a :FirewallRuleset, owl:NamedIndividual ;
    rdfs:label "{label}"@en ; :factKind "configuration" ;
    :rulesetDefaultAction "accept" .
"""


def _srl_running(entries: list[dict], *, name: str = "R", family: str = "ipv4",
                 ok: bool = True) -> dict:
    return {"fw": {"kind": "nokia_srlinux", "ok": ok, "running": {
        "srl_nokia-acl:acl": {"acl-filter": [{"name": name, "type": family, "entry": entries}]}}}}


def _srl_entry(order: int = 100, action: str = "drop", source: str | None = "10.10.20.0/24",
               protocol: str | None = None) -> dict:
    match: dict = {"ipv4": {}}
    if source:
        match["ipv4"]["source-ip"] = {"prefix": source}
    if protocol:
        match["ipv4"]["protocol"] = protocol
    return {"sequence-id": order, "match": match, "action": {action: {}}}


def test_srlinux_evidence_reads_the_filter_and_its_entries() -> None:
    from sut.KG_sparql_full.graph_management.kg2network.firewall_reconcile import RuleSeat, RulesetSeat
    before = PREFIXES + _srl_ruleset() + _rule(order=100, action="drop", protocol=None,
                                                source="10.10.20.0/24")
    temporary, _, _, before_ctx, after_ctx = _contexts(before, PREFIXES, kind="nokia_srlinux")
    try:
        evidence = firewall_native_evidence(
            _srl_running([_srl_entry(), _srl_entry(order=200, source="10.10.30.0/24", protocol="icmp")]),
            before_ctx, after_ctx)
    finally:
        temporary.cleanup()
    ruleset = evidence.rulesets[RulesetSeat("fw", "R-ipv4")]
    assert ruleset.default_action == "accept" and ruleset.rule_orders == frozenset({100, 200})
    assert ruleset.leaves == ()
    rule = evidence.rules[RuleSeat("fw", "R-ipv4", 100)]
    assert rule.value.action == "drop" and rule.value.source == "10.10.20.0/24"
    assert rule.value.protocol is None and rule.value.state == ()
    assert (("action", "drop"), None) in rule.leaves
    assert (("match", "ipv4", "source-ip", "prefix"), "10.10.20.0/24") in rule.leaves


def test_srlinux_subnet_guard_removal_compiles_with_an_exact_rollback() -> None:
    """drop_traffic repaired from the graph: the entry goes, then the filter.

    The rollback rebuilds both from the device's own leaves: the entry with its
    action and match, the filter as its container.
    """
    before = PREFIXES + _srl_ruleset() + _rule(order=100, action="drop", protocol=None,
                                                source="10.10.20.0/24")
    plan = _compile(before, PREFIXES, _srl_running([_srl_entry()]), kind="nokia_srlinux")
    assert plan.unrepresentable == [], plan.unrepresentable
    forward = _all(plan, "commands")
    assert forward == [
        "delete / acl acl-filter R type ipv4 entry 100",
        "delete / acl acl-filter R type ipv4",
    ], forward
    rollback = _all(plan, "rollback_commands")
    assert "set / acl acl-filter R type ipv4" in rollback
    assert "set / acl acl-filter R type ipv4 entry 100 action drop" in rollback
    assert "set / acl acl-filter R type ipv4 entry 100 match ipv4 source-ip prefix 10.10.20.0/24" in rollback


def test_srlinux_filter_with_an_unseen_entry_refuses_the_whole_delete() -> None:
    before = PREFIXES + _srl_ruleset() + _rule(order=100, action="drop", protocol=None,
                                                source="10.10.20.0/24")
    plan = _compile(before, PREFIXES,
                    _srl_running([_srl_entry(), _srl_entry(order=200, source="10.0.0.0/8")]),
                    kind="nokia_srlinux")
    assert plan.to_ani()["changes"] == []
    assert any("child rule orders" in item.why for item in plan.unrepresentable), plan.unrepresentable


def test_srlinux_filter_of_another_family_is_a_vacant_seat() -> None:
    from sut.KG_sparql_full.graph_management.kg2network.firewall_reconcile import RulesetSeat
    before = PREFIXES + _srl_ruleset()
    temporary, _, _, before_ctx, after_ctx = _contexts(before, PREFIXES, kind="nokia_srlinux")
    try:
        evidence = firewall_native_evidence(
            _srl_running([_srl_entry()], family="ipv6"), before_ctx, after_ctx)
    finally:
        temporary.cleanup()
    assert evidence.rulesets[RulesetSeat("fw", "R-ipv4")] is None


def test_srlinux_graph_label_is_split_into_the_native_name_and_family() -> None:
    """The drop_traffic shape as the lab reports it: the graph says
    `ibn-subnet-guard-ipv4`, the device holds `acl-filter ibn-subnet-guard type ipv4`."""
    before = PREFIXES + _srl_ruleset(iri=":FirewallRuleset_fw_guard", label="ibn-subnet-guard-ipv4") \
        + _rule(order=100, action="drop", protocol=None, source="10.10.20.0/24",
                ruleset=":FirewallRuleset_fw_guard")
    plan = _compile(before, PREFIXES, _srl_running([_srl_entry()], name="ibn-subnet-guard"),
                    kind="nokia_srlinux")
    assert plan.unrepresentable == [], plan.unrepresentable
    assert _all(plan, "commands") == [
        "delete / acl acl-filter ibn-subnet-guard type ipv4 entry 100",
        "delete / acl acl-filter ibn-subnet-guard type ipv4",
    ]
    rollback = _all(plan, "rollback_commands")
    assert "set / acl acl-filter ibn-subnet-guard type ipv4" in rollback
    assert "set / acl acl-filter ibn-subnet-guard type ipv4 entry 100 action drop" in rollback
    assert not any("ibn-subnet-guard-ipv4" in line for line in _all(plan, "commands") + rollback)


def test_srlinux_filter_named_like_the_graph_label_is_not_the_seat() -> None:
    """A device filter literally named `R-ipv4` is a different object from the
    ruleset the graph labels `R-ipv4` (native `R` of type ipv4)."""
    from sut.KG_sparql_full.graph_management.kg2network.firewall_reconcile import RulesetSeat
    before = PREFIXES + _srl_ruleset()
    temporary, _, _, before_ctx, after_ctx = _contexts(before, PREFIXES, kind="nokia_srlinux")
    try:
        evidence = firewall_native_evidence(
            _srl_running([_srl_entry()], name="R-ipv4"), before_ctx, after_ctx)
    finally:
        temporary.cleanup()
    assert evidence.rulesets[RulesetSeat("fw", "R-ipv4")] is None


def test_srlinux_ruleset_without_a_family_suffix_is_refused_by_name() -> None:
    from sut.KG_sparql_full.graph_management.kg2network.backends import backend_for
    srl = backend_for("nokia_srlinux")
    for spelling in ("R", "-ipv4", "R-ipv5"):
        try:
            srl.firewall_ruleset_path(ruleset=spelling)
        except ValueError as exc:
            assert "'<name>-<type>' form" in str(exc), str(exc)
        else:
            raise AssertionError(f"{spelling!r} must be refused")
    before = PREFIXES + _srl_ruleset(label="R") + _rule(order=100, action="drop", protocol=None,
                                                         source="10.10.20.0/24")
    plan = _compile(before, PREFIXES, _srl_running([_srl_entry()]), kind="nokia_srlinux")
    assert plan.to_ani()["changes"] == []
    assert any("'<name>-<type>' form" in item.why for item in plan.unrepresentable), \
        plan.unrepresentable


def test_srlinux_ipv6_filter_entries_are_refused_by_name() -> None:
    from sut.KG_sparql_full.graph_management.kg2network.backends import backend_for
    srl = backend_for("nokia_srlinux")
    assert srl.delete_firewall_ruleset(ruleset="R-ipv6") == "delete / acl acl-filter R type ipv6"
    assert srl.delete_firewall_rule(ruleset="R-ipv6", order=100) == [
        "delete / acl acl-filter R type ipv6 entry 100"]
    try:
        srl.firewall_rule(ruleset="R-ipv6", order=100, action="drop", protocol=None,
                          destination_port=None, source="2001:db8::/32", destination=None)
    except ValueError as exc:
        assert "ipv4 filters only" in str(exc)
    else:
        raise AssertionError("ipv6 entry matchers are not modelled and must be refused")


def test_srlinux_entry_added_to_an_existing_filter_renders_the_native_name() -> None:
    before = PREFIXES + _srl_ruleset() + _rule(order=100, action="drop", protocol=None,
                                                source="10.10.20.0/24")
    after = before + _rule(iri=":FirewallRule_fw_R_200", order=200, action="drop",
                           protocol=None, source="10.10.30.0/24")
    plan = _compile(before, after, _srl_running([_srl_entry()]), kind="nokia_srlinux")
    assert plan.unrepresentable == [], plan.unrepresentable
    assert _all(plan, "commands") == [
        "set / acl acl-filter R type ipv4 entry 200 action drop",
        "set / acl acl-filter R type ipv4 entry 200 match ipv4 source-ip prefix 10.10.30.0/24",
    ]
    assert _all(plan, "rollback_commands") == ["delete / acl acl-filter R type ipv4 entry 200"]


def test_srlinux_filter_node_without_a_type_is_not_evidence() -> None:
    from sut.KG_sparql_full.graph_management.kg2network.firewall_reconcile import RulesetSeat
    before = PREFIXES + _srl_ruleset()
    temporary, _, _, before_ctx, after_ctx = _contexts(before, PREFIXES, kind="nokia_srlinux")
    try:
        running = {"fw": {"kind": "nokia_srlinux", "ok": True, "running": {
            "srl_nokia-acl:acl": {"acl-filter": [{"name": "R", "entry": [_srl_entry()]}]}}}}
        evidence = firewall_native_evidence(running, before_ctx, after_ctx)
    finally:
        temporary.cleanup()
    assert RulesetSeat("fw", "R-ipv4") not in evidence.rulesets


def test_srlinux_rekey_with_an_action_change_writes_the_target_action_last() -> None:
    """A rename plus drop -> accept on the same entry: the old action must not be
    re-applied after the new one from the entry's own leaves."""
    before = PREFIXES + _srl_ruleset() + _rule(order=100, action="drop", protocol=None,
                                                source="10.10.20.0/24")
    after = PREFIXES + _srl_ruleset(iri=":FirewallRuleset_fw_G", label="G-ipv4") \
        + _rule(order=100, action="accept", protocol=None, source="10.10.20.0/24",
                ruleset=":FirewallRuleset_fw_G")
    plan = _compile(before, after, _srl_running([_srl_entry()]), kind="nokia_srlinux")
    assert plan.unrepresentable == [], plan.unrepresentable
    forward = _all(plan, "commands")
    assert "set / acl acl-filter G type ipv4 entry 100 action accept" in forward, forward
    assert not any("entry 100 action drop" in line for line in forward), forward
    assert "delete / acl acl-filter R type ipv4 entry 100" in forward


def test_srlinux_matcher_edit_in_place_is_a_patch_not_a_refusal() -> None:
    before = PREFIXES + _srl_ruleset() + _rule(order=100, action="drop", protocol=None,
                                                source="10.10.20.0/24")
    after = PREFIXES + _srl_ruleset() + _rule(order=100, action="drop", protocol=None,
                                               source="10.10.30.0/24")
    plan = _compile(before, after, _srl_running([_srl_entry()]), kind="nokia_srlinux")
    assert plan.unrepresentable == [], plan.unrepresentable
    forward = _all(plan, "commands")
    assert any("entry 100 match ipv4 source-ip prefix 10.10.30.0/24" in line for line in forward), forward
    assert not any("10.10.20.0/24" in line for line in forward), forward
    assert any("10.10.20.0/24" in line for line in _all(plan, "rollback_commands"))


def test_srlinux_entry_with_an_unmodelled_leaf_still_refuses_a_matcher_edit() -> None:
    before = PREFIXES + _srl_ruleset() + _rule(order=100, action="drop", protocol=None,
                                                source="10.10.20.0/24")
    after = PREFIXES + _srl_ruleset() + _rule(order=100, action="drop", protocol=None,
                                               source="10.10.30.0/24")
    entry = _srl_entry()
    entry["match"]["ipv4"]["fragment"] = True
    plan = _compile(before, after, _srl_running([entry]), kind="nokia_srlinux")
    assert plan.to_ani()["changes"] == []
    assert any("opaque native matcher" in item.why for item in plan.unrepresentable), \
        plan.unrepresentable


def test_srlinux_ruleset_without_rules_and_without_a_suffix_is_refused_by_name() -> None:
    for before, after in ((PREFIXES + _srl_ruleset(label="R"), PREFIXES),
                          (PREFIXES, PREFIXES + _srl_ruleset(label="R"))):
        plan = _compile(before, after, _srl_running([_srl_entry()]), kind="nokia_srlinux")
        assert plan.to_ani()["changes"] == []
        assert any("'<name>-<type>' form" in item.why for item in plan.unrepresentable), \
            plan.unrepresentable


def test_srlinux_action_only_entry_renders_on_an_ipv6_filter() -> None:
    from sut.KG_sparql_full.graph_management.kg2network.backends import backend_for
    srl = backend_for("nokia_srlinux")
    assert srl.firewall_rule(ruleset="R-ipv6", order=100, action="drop", protocol=None,
                             destination_port=None, source=None, destination=None) == [
        "set / acl acl-filter R type ipv6 entry 100 action drop"]


def _srl_entry_with_policer(order: int = 100) -> dict:
    """The lab's own spelling of an accepted entry: a policer below the choice."""
    return {"sequence-id": order,
            "match": {"ipv4": {"source-ip": {"prefix": "10.10.20.0/24"}}},
            "action": {"accept": {"rate-limit": {"system-cpu-policer": "icmp"}}}}


def test_srlinux_leaves_below_the_action_choice_ride_along_when_the_action_stays() -> None:
    before = PREFIXES + _srl_ruleset() + _rule(order=100, action="accept", protocol=None,
                                                source="10.10.20.0/24")
    after = PREFIXES + _srl_ruleset(iri=":FirewallRuleset_fw_G", label="G-ipv4") \
        + _rule(order=100, action="accept", protocol=None, source="10.10.20.0/24",
                ruleset=":FirewallRuleset_fw_G")
    plan = _compile(before, after, _srl_running([_srl_entry_with_policer()]),
                    kind="nokia_srlinux")
    assert plan.unrepresentable == [], plan.unrepresentable
    forward = _all(plan, "commands")
    assert "set / acl acl-filter G type ipv4 entry 100 action accept" in forward, forward
    assert "set / acl acl-filter G type ipv4 entry 100 action accept rate-limit " \
           "system-cpu-policer icmp" in forward, forward
    # The retired seat is restored from its own complete leaves, policer included.
    rollback = _all(plan, "rollback_commands")
    assert "set / acl acl-filter R type ipv4 entry 100 action accept rate-limit " \
           "system-cpu-policer icmp" in rollback, rollback
    assert "set / acl acl-filter R type ipv4 entry 100 match ipv4 source-ip prefix " \
           "10.10.20.0/24" in rollback, rollback


def test_srlinux_action_change_over_leaves_below_the_choice_is_refused_by_name() -> None:
    running = _srl_running([_srl_entry_with_policer()])
    before = PREFIXES + _srl_ruleset() + _rule(order=100, action="accept", protocol=None,
                                                source="10.10.20.0/24")
    in_place = PREFIXES + _srl_ruleset() + _rule(order=100, action="drop", protocol=None,
                                                  source="10.10.20.0/24")
    rekeyed = PREFIXES + _srl_ruleset(iri=":FirewallRuleset_fw_G", label="G-ipv4") \
        + _rule(order=100, action="drop", protocol=None, source="10.10.20.0/24",
                ruleset=":FirewallRuleset_fw_G")
    for after in (in_place, rekeyed):
        plan = _compile(before, after, running, kind="nokia_srlinux")
        assert plan.to_ani()["changes"] == []
        assert any("action/accept/rate-limit/system-cpu-policer" in item.why
                   and "previous action choice" in item.why
                   for item in plan.unrepresentable), plan.unrepresentable


def test_srlinux_rekey_of_a_rule_less_unsuffixed_ruleset_is_refused_by_name() -> None:
    # The target label sorts before the source, so the added seat is planned first
    # and reaches the source's preimage through the rekey pairing.
    before = PREFIXES + _srl_ruleset(label="R")
    after = PREFIXES + _srl_ruleset(label="G-ipv4")
    plan = _compile(before, after, _srl_running([]), kind="nokia_srlinux")
    assert plan.to_ani()["changes"] == []
    assert any("'<name>-<type>' form" in item.why for item in plan.unrepresentable), \
        plan.unrepresentable


def test_srlinux_matcher_edit_keeps_the_leaves_below_an_unchanged_action() -> None:
    """A source edit on an entry carrying a policer below `action accept`: the
    policer is not a matcher, so the patch compiles and names no matcher."""
    before = PREFIXES + _srl_ruleset() + _rule(order=100, action="accept", protocol=None,
                                                source="10.10.20.0/24")
    after = PREFIXES + _srl_ruleset() + _rule(order=100, action="accept", protocol=None,
                                               source="10.10.30.0/24")
    plan = _compile(before, after, _srl_running([_srl_entry_with_policer()]),
                    kind="nokia_srlinux")
    assert plan.unrepresentable == [], plan.unrepresentable
    forward = _all(plan, "commands")
    assert any("entry 100 match ipv4 source-ip prefix 10.10.30.0/24" in line for line in forward), forward
    assert not any("rate-limit" in line for line in forward), forward


def _srl_entry_with_log(order: int = 100, source: str = "10.10.20.0/24") -> dict:
    """The device's own spelling of a logged drop: ``action { log true; drop { } }``.

    ``log`` is a sibling of the choice case, not a key below it; every shipped SR
    Linux config ends its cpm filter this way, in both families.
    """
    return {"sequence-id": order, "description": "Drop all else",
            "match": {"ipv4": {"source-ip": {"prefix": source}}},
            "action": {"log": True, "drop": {}}}


def test_srlinux_logged_drop_is_read_as_a_drop_with_log_riding_along() -> None:
    from sut.KG_sparql_full.graph_management.kg2network.firewall_reconcile import RuleSeat
    before = PREFIXES + _srl_ruleset() + _rule(order=100, action="drop", protocol=None,
                                                source="10.10.20.0/24")
    temporary, _, _, before_ctx, after_ctx = _contexts(before, PREFIXES, kind="nokia_srlinux")
    try:
        evidence = firewall_native_evidence(
            _srl_running([_srl_entry_with_log()]), before_ctx, after_ctx)
    finally:
        temporary.cleanup()
    rule = evidence.rules[RuleSeat("fw", "R-ipv4", 100)]
    assert rule is not None and rule.value.action == "drop"
    assert (("action", "drop"), None) in rule.leaves, rule.leaves
    assert (("action", "log"), "true") in rule.opaque_leaves, rule.opaque_leaves


def test_srlinux_logged_drop_guard_removal_compiles_with_an_exact_rollback() -> None:
    """The drop_traffic repair over the platform's own action spelling.

    The entry reads as a drop and the sibling ``log`` is restored from the seat's
    own leaves, so the rollback puts back the entry the device carried.
    """
    before = PREFIXES + _srl_ruleset(iri=":FirewallRuleset_fw_guard",
                                     label="ibn-subnet-guard-ipv4") \
        + _rule(order=100, action="drop", protocol=None, source="10.10.20.0/24",
                ruleset=":FirewallRuleset_fw_guard")
    plan = _compile(before, PREFIXES,
                    _srl_running([_srl_entry_with_log()], name="ibn-subnet-guard"),
                    kind="nokia_srlinux")
    assert plan.unrepresentable == [], plan.unrepresentable
    assert _all(plan, "commands") == [
        "delete / acl acl-filter ibn-subnet-guard type ipv4 entry 100",
        "delete / acl acl-filter ibn-subnet-guard type ipv4",
    ], _all(plan, "commands")
    rollback = _all(plan, "rollback_commands")
    assert "set / acl acl-filter ibn-subnet-guard type ipv4 entry 100 action drop" in rollback, rollback
    assert "set / acl acl-filter ibn-subnet-guard type ipv4 entry 100 action log true" in rollback, rollback


def test_srlinux_action_container_naming_no_choice_is_still_unknown() -> None:
    """``log`` alone is not an action: nothing proves what the entry does."""
    from sut.KG_sparql_full.graph_management.kg2network.firewall_reconcile import RuleSeat
    before = PREFIXES + _srl_ruleset() + _rule(order=100, action="drop", protocol=None,
                                                source="10.10.20.0/24")
    entry = _srl_entry_with_log()
    entry["action"] = {"log": True}
    temporary, _, _, before_ctx, after_ctx = _contexts(before, PREFIXES, kind="nokia_srlinux")
    try:
        evidence = firewall_native_evidence(
            _srl_running([entry]), before_ctx, after_ctx)
    finally:
        temporary.cleanup()
    assert RuleSeat("fw", "R-ipv4", 100) not in evidence.rules


def _srl_ssh_entry(order: int = 100, source: str = "10.10.20.0/24",
                   operator: str = "eq") -> dict:
    """A port match as `info from running | as json` returns it: an operator
    beside the value, which is how the device writes the equality the graph means."""
    return {"sequence-id": order,
            "match": {"ipv4": {"protocol": "tcp", "source-ip": {"prefix": source}},
                      "transport": {"destination-port": {"operator": operator,
                                                         "value": 22}}},
            "action": {"drop": {}}}


def _srl_icmp_entry(order: int = 100, source: str = "10.10.20.0/24") -> dict:
    """`match ipv4 icmp type ...` beside the modelled matchers, as the shipped
    SR Linux configs spell an ICMP entry."""
    return {"sequence-id": order,
            "match": {"ipv4": {"protocol": "icmp",
                               "icmp": {"type": "dest-unreachable"},
                               "source-ip": {"prefix": source}}},
            "action": {"drop": {}}}


def _srl_ssh_graph(source: str) -> str:
    return PREFIXES + PORT_22 + _srl_ruleset() \
        + _rule(order=100, action="drop", protocol="tcp", source=source, port="22")


def test_srlinux_port_operator_does_not_block_an_unrelated_matcher_edit() -> None:
    """`operator eq` is a leaf of the destination-port matcher the backend renders,
    not an unknown one: a source-prefix edit leaves it standing untouched."""
    plan = _compile(_srl_ssh_graph("10.10.20.0/24"), _srl_ssh_graph("10.10.30.0/24"),
                    _srl_running([_srl_ssh_entry()]), kind="nokia_srlinux")
    assert plan.unrepresentable == [], plan.unrepresentable
    forward = _all(plan, "commands")
    assert "set / acl acl-filter R type ipv4 entry 100 match ipv4 source-ip prefix " \
           "10.10.30.0/24" in forward, forward
    # The port matcher is restated, never cleared, so `operator eq` stays put.
    assert not any(line.startswith("delete") for line in forward), forward
    assert "set / acl acl-filter R type ipv4 entry 100 match transport " \
           "destination-port value 22" in forward, forward
    assert any("10.10.20.0/24" in line for line in _all(plan, "rollback_commands"))


def test_srlinux_port_operator_other_than_eq_still_refuses_the_edit() -> None:
    """`ge` is a span the projection cannot state, so the value read off the entry
    is not what the entry matches and the edit is refused by name."""
    plan = _compile(_srl_ssh_graph("10.10.20.0/24"), _srl_ssh_graph("10.10.30.0/24"),
                    _srl_running([_srl_ssh_entry(operator="ge")]), kind="nokia_srlinux")
    assert plan.to_ani()["changes"] == []
    assert any("match/transport/destination-port/operator" in item.why
               and "opaque native matcher" in item.why
               for item in plan.unrepresentable), plan.unrepresentable


def test_srlinux_clearing_the_port_matcher_over_an_operator_is_refused() -> None:
    """Clearing the matcher deletes the container the operator lives in, and the
    patch route restores no opaque leaf, so the rollback would not be exact."""
    before = _srl_ssh_graph("10.10.20.0/24")
    after = PREFIXES + PORT_22 + _srl_ruleset() \
        + _rule(order=100, action="drop", protocol="tcp", source="10.10.20.0/24")
    plan = _compile(before, after, _srl_running([_srl_ssh_entry()]), kind="nokia_srlinux")
    assert plan.to_ani()["changes"] == []
    assert any("match/transport/destination-port/operator" in item.why
               for item in plan.unrepresentable), plan.unrepresentable


def _srl_icmp_graph(source: str, protocol: str = "icmp") -> str:
    return PREFIXES + _srl_ruleset() \
        + _rule(order=100, action="drop", protocol=protocol, source=source)


def test_srlinux_icmp_matcher_rides_along_an_address_edit() -> None:
    """The ICMP type matcher is opaque on this platform too, and a source edit does
    not disturb it -- the VyOS exemption was spelled in VyOS paths and never fired here."""
    plan = _compile(_srl_icmp_graph("10.10.20.0/24"), _srl_icmp_graph("10.10.30.0/24"),
                    _srl_running([_srl_icmp_entry()]), kind="nokia_srlinux")
    assert plan.unrepresentable == [], plan.unrepresentable
    forward = _all(plan, "commands")
    assert "set / acl acl-filter R type ipv4 entry 100 match ipv4 source-ip prefix " \
           "10.10.30.0/24" in forward, forward
    # `protocol icmp` is the modelled matcher and is restated; the opaque type leaf
    # is never named, which is the point -- it stays as the device has it.
    assert not any("icmp type" in line for line in forward), forward
    assert not any(line.startswith("delete") for line in forward), forward


def test_srlinux_protocol_moved_off_icmp_over_an_icmp_matcher_is_refused() -> None:
    plan = _compile(_srl_icmp_graph("10.10.20.0/24"),
                    _srl_icmp_graph("10.10.20.0/24", protocol="tcp"),
                    _srl_running([_srl_icmp_entry()]), kind="nokia_srlinux")
    assert plan.to_ani()["changes"] == []
    assert any("opaque ICMP matcher" in item.why for item in plan.unrepresentable), \
        plan.unrepresentable


def test_fixture_srlinux_ruleset_preimage_carries_no_default_action_leaf() -> None:
    from sut.KG_sparql_full.graph_management.kg2network.tests.firewall_evidence_fixture import fixture_firewall_evidence
    from sut.KG_sparql_full.graph_management.kg2network.firewall_reconcile import RulesetSeat
    before = PREFIXES + _srl_ruleset() + _rule(order=100, action="drop", protocol=None,
                                                source="10.10.20.0/24")
    temporary, _, _, before_ctx, after_ctx = _contexts(before, PREFIXES, kind="nokia_srlinux")
    try:
        evidence = fixture_firewall_evidence(before_ctx, after_ctx)
    finally:
        temporary.cleanup()
    assert evidence.rulesets[RulesetSeat("fw", "R-ipv4")].leaves == ()


def test_srlinux_action_flip_without_a_preimage_is_refused_by_name() -> None:
    """The patch route: with no evidence for the seat a VyOS action leaf can be
    patched, but an SR Linux action choice cannot be switched blind."""
    before = PREFIXES + _srl_ruleset() + _rule(order=100, action="accept", protocol=None,
                                                source="10.10.20.0/24")
    after = PREFIXES + _srl_ruleset() + _rule(order=100, action="drop", protocol=None,
                                               source="10.10.20.0/24")
    for running in (None, _srl_running([_srl_entry_with_policer()], ok=False)):
        plan = _compile(before, after, running, kind="nokia_srlinux")
        assert plan.to_ani()["changes"] == []
        assert any("no complete native preimage for firewall rule" in item.why
                   and "action choice" in item.why for item in plan.unrepresentable), \
            plan.unrepresentable
    # With a plain entry evidenced, the same flip is an in-place patch.
    plan = _compile(before, after, _srl_running([_srl_entry(action="accept")]),
                    kind="nokia_srlinux")
    assert plan.unrepresentable == [], plan.unrepresentable
    assert "set / acl acl-filter R type ipv4 entry 100 action drop" in _all(plan, "commands")


def test_srlinux_rekey_whose_source_seat_stays_occupied_is_refused_by_name() -> None:
    """Owner A moves from entry 100 to 200 while owner B takes entry 100 at the same
    value: the policer below entry 100 belongs to the entry that stays."""
    before = PREFIXES + _srl_ruleset() + _rule(iri=":FirewallRule_fw_R_A", order=100,
                                                action="accept", protocol=None,
                                                source="10.10.20.0/24")
    after = PREFIXES + _srl_ruleset() \
        + _rule(iri=":FirewallRule_fw_R_A", order=200, action="accept", protocol=None,
                source="10.10.20.0/24") \
        + _rule(iri=":FirewallRule_fw_R_B", order=100, action="accept", protocol=None,
                source="10.10.20.0/24")
    plan = _compile(before, after, _srl_running([_srl_entry_with_policer()]),
                    kind="nokia_srlinux")
    assert plan.to_ani()["changes"] == []
    assert any("stays occupied at an equal value by another owner" in item.why
               for item in plan.unrepresentable), plan.unrepresentable
    # Without opaque leaves on the staying entry the move compiles as an addition.
    plan = _compile(before, after, _srl_running([_srl_entry(action="accept")]),
                    kind="nokia_srlinux")
    assert plan.unrepresentable == [], plan.unrepresentable
    forward = _all(plan, "commands")
    assert "set / acl acl-filter R type ipv4 entry 200 action accept" in forward, forward
    assert not any("delete" in line and "entry 100" in line for line in forward), forward


def test_srlinux_default_other_than_accept_is_refused_by_name() -> None:
    from sut.KG_sparql_full.graph_management.kg2network.backends import backend_for
    srl = backend_for("nokia_srlinux")
    assert srl.firewall_ruleset(ruleset="R-ipv4", default_action="accept") == "set / acl acl-filter R type ipv4"
    try:
        srl.firewall_ruleset(ruleset="R-ipv4", default_action="drop")
    except ValueError as exc:
        assert "not modelled" in str(exc)
    else:
        raise AssertionError("a drop default must be refused")


def test_ruleset_rekey_preserves_parent_and_child_opaque_preimages() -> None:
    before = PREFIXES + _ruleset(label="OLD") + _rule()
    after = PREFIXES + _ruleset(label="NEW") + _rule()
    plan = _compile(before, after, _running(names={
        "OLD": _native_ruleset(
            description="old-parent", rules={"10": _native_rule()}),
    }))
    assert plan.unrepresentable == [], plan.unrepresentable
    assert _all(plan, "commands") == [
        "set firewall ipv4 name NEW default-action drop",
        "set firewall ipv4 name NEW description old-parent",
        "set firewall ipv4 name NEW rule 10 action accept",
        "set firewall ipv4 name NEW rule 10 protocol icmp",
        "set firewall ipv4 name NEW rule 10 description ping-rule",
        "set firewall ipv4 name NEW rule 10 icmp type-name echo-request",
        "delete firewall ipv4 name OLD rule 10",
        "delete firewall ipv4 name OLD",
    ]
    assert _all(plan, "rollback_commands") == [
        "set firewall ipv4 name OLD default-action drop",
        "set firewall ipv4 name OLD description old-parent",
        "set firewall ipv4 name OLD rule 10 action accept",
        "set firewall ipv4 name OLD rule 10 description ping-rule",
        "set firewall ipv4 name OLD rule 10 icmp type-name echo-request",
        "set firewall ipv4 name OLD rule 10 protocol icmp",
        "delete firewall ipv4 name NEW rule 10",
        "delete firewall ipv4 name NEW",
    ]


def test_ruleset_rekey_off_a_seat_another_owner_takes_over_is_refused() -> None:
    """Owner A moves R -> G while owner B takes over the native name R.

    The source ruleset is not vacated, so its description belongs to the ruleset
    that stays; copying it onto the newly created one would attribute an operator's
    leaf to an object the graph asked to create empty.
    """
    before = PREFIXES + _ruleset(iri=":FWRuleset_fw_A", label="R") \
        + _ruleset(iri=":FWRuleset_fw_B", label="S")
    after = PREFIXES + _ruleset(iri=":FWRuleset_fw_A", label="G") \
        + _ruleset(iri=":FWRuleset_fw_B", label="R")
    plan = _compile(before, after, _running(names={
        "R": _native_ruleset(description="belongs-to-R"),
        "S": {"default-action": "drop"},
    }))
    assert plan.to_ani()["changes"] == []
    assert any("stays occupied by another owner" in item.why
               for item in plan.unrepresentable), plan.unrepresentable


def test_ruleset_rekey_off_a_bare_seat_another_owner_takes_over_still_compiles() -> None:
    """Nothing opaque on the seat that stays, so nothing can be misattributed."""
    before = PREFIXES + _ruleset(iri=":FWRuleset_fw_A", label="R") \
        + _ruleset(iri=":FWRuleset_fw_B", label="S")
    after = PREFIXES + _ruleset(iri=":FWRuleset_fw_A", label="G") \
        + _ruleset(iri=":FWRuleset_fw_B", label="R")
    plan = _compile(before, after, _running(names={
        "R": {"default-action": "drop"},
        "S": {"default-action": "drop"},
    }))
    assert plan.unrepresentable == [], plan.unrepresentable
    forward = _all(plan, "commands")
    assert "set firewall ipv4 name G default-action drop" in forward, forward
    assert not any("description" in line for line in forward), forward


def test_ruleset_delete_refuses_an_unmodelled_native_child_rule() -> None:
    before = PREFIXES + _ruleset() + _rule()
    after = PREFIXES
    plan = _compile(before, after, _running(names={
        "R": _native_ruleset(rules={
            "10": _native_rule(),
            "20": _native_rule(description="operator-only"),
        }),
    }))
    assert plan.to_ani()["changes"] == []
    assert any("child rule orders [10, 20]" in item.why
               for item in plan.unrepresentable), plan.unrepresentable


def test_srlinux_subnet_guard_removal_round_trips_through_the_native_reducer() -> None:
    """Forward then rollback of the drop_traffic repair leaves the reduced device
    state byte-identical, container creation included."""
    from sut.KG_sparql_full.graph_management.kg2network.tests.native_state_reducer import apply_changes, apply_line, state_bytes
    before = PREFIXES + _srl_ruleset(iri=":FirewallRuleset_fw_guard", label="ibn-subnet-guard-ipv4") \
        + _rule(order=100, action="drop", protocol=None, source="10.10.20.0/24",
                ruleset=":FirewallRuleset_fw_guard")
    plan = _compile(before, PREFIXES, _srl_running([_srl_entry()], name="ibn-subnet-guard"),
                    kind="nokia_srlinux")
    assert plan.unrepresentable == [], plan.unrepresentable
    initial: dict = {}
    for line in ("set / acl acl-filter ibn-subnet-guard type ipv4",
                 "set / acl acl-filter ibn-subnet-guard type ipv4 entry 100 action drop",
                 "set / acl acl-filter ibn-subnet-guard type ipv4 entry 100 match ipv4 "
                 "source-ip prefix 10.10.20.0/24"):
        apply_line(initial, "fw", line)
    changes = plan.to_ani()["changes"]
    forward = apply_changes(initial, changes)
    assert not any(seat[:3] == ("fw", "srl-acl", "ibn-subnet-guard") for seat in forward), forward
    restored = apply_changes(forward, changes, rollback=True)
    assert state_bytes(restored) == state_bytes(initial)
