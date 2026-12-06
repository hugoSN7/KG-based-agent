"""Hooks (:HookPolicy): rulesets consulted at a traversal point rather than on
a zone pair -- a VyOS base chain, device-wide, or an SR Linux ACL binding, on
one interface.

Every chain a packet traverses must let it through, the zone policy being one
more: a hook can only refuse. The fixtures add hooks to the HLD-compliant
campus of test_hld_compliance.py, on its user firewall (fwU, OS osU), and
check the two kinds of rule they change: the paths (DHCP_DNS_UNREACHABLE,
whose users of VLAN 20 reach the LAN resolver across fwU) and the compliance
of the policy itself (HLD_P1_PERMITS_ENFORCED).
"""

from __future__ import annotations

from pathlib import Path

from fol_fixtures import fol, messages, mutate, requires_ontology, write_kg
from kgfv.extractor import extract_facts
from kgfv.rdfutil import load_ttl_dir
from kgfv.validators import run_all_validations
from test_hld_compliance import COMPLIANT

pytestmark = requires_ontology

RULES = {"HLD_P1_PERMITS_ENFORCED", "DHCP_DNS_UNREACHABLE"}


def base_chain(chain: str, default: str, device: str = ":osU") -> str:
    """A VyOS base chain `firewall ipv4 <chain> filter default-action <default>`."""
    return (
        f':hk{chain} a :HookPolicy ; rdfs:label "{chain}-filter" ; :hookChain "{chain}" ; :hookTable "filter" ;\n'
        f"    :policyAppliesAt {device} ; :policyUsesRuleset :rs{chain} .\n"
        f':rs{chain} a :FirewallRuleset ; rdfs:label "{chain}-filter" ; :rulesetDefaultAction "{default}" .\n'
    )


def jump(order: int, ruleset: str, default: str, rules: str = "") -> str:
    """`firewall ipv4 forward filter rule <order> jump-target <ruleset>`, the
    ruleset declared under `firewall ipv4 name` with its default and rules."""
    return (
        f':hkJump{order} a :HookPolicy ; rdfs:label "forward-filter-{order}" ; :hookChain "forward" ; :hookTable "filter" ;\n'
        f"    :hookOrder {order} ; :policyAppliesAt :osU ; :policyUsesRuleset :{ruleset} .\n"
        f':{ruleset} a :FirewallRuleset ; rdfs:label "{ruleset}" ; :rulesetDefaultAction "{default}" .\n'
        + rules
    )


def rule(name: str, ruleset: str, action: str, order: int, flow: str, extra: str = "") -> str:
    return (
        f':{name} a :FirewallRule ; rdfs:label "{name}" ; :ruleInRuleset :{ruleset} ; :fw_action "{action}" ; '
        f":fw_flow \"{flow}\" ; :fw_order {order} ; :fwDestinationAddress :aoAny{extra} .\n"
    )


PORT_9999 = ':port9999 a :PortObject ; :port_spec "9999" .\n'
DROP_TCP_9999 = rule("guard101", "rsGuard", "drop", 101, "tcp", " ; :fwSourceAddress :aoAny ; :fwDestinationPort :port9999") + PORT_9999
DROP_FROM_V20 = rule("guard101", "rsGuard", "drop", 101, "any", " ; :fwSourceAddress :aoV20")


def verdicts(tmp_path: Path, body: str):
    _, run = fol(tmp_path, COMPLIANT + body, only=RULES)
    return {rid: run.records[rid].status for rid in RULES}, run


def test_the_compliant_campus_has_no_hook_and_passes(tmp_path: Path):
    s, _ = verdicts(tmp_path, "")
    assert s == {"HLD_P1_PERMITS_ENFORCED": "pass", "DHCP_DNS_UNREACHABLE": "pass"}


def test_forward_base_chain_dropping_by_default_overrides_every_transit_permit(tmp_path: Path):
    # `set firewall ipv4 forward filter default-action drop` on fw-user.
    s, run = verdicts(tmp_path, base_chain("forward", "drop"))
    assert s == {"HLD_P1_PERMITS_ENFORCED": "fail", "DHCP_DNS_UNREACHABLE": "fail"}
    found = messages(run, "HLD_P1_PERMITS_ENFORCED")
    # One finding per zone policy of fwU that permits transit traffic; the
    # management access to fwU itself (input chain) and fwD are untouched.
    assert len(found) == 2
    assert all(m.startswith("On fwU, hook forward-filter (forward chain) drops traffic") for m in found)
    assert any("'U-INTRA-" in m for m in found) and any("'U-OUT-10'" in m for m in found)
    assert any("10.1.20.0/24" in m for m in messages(run, "DHCP_DNS_UNREACHABLE"))


def test_forward_base_chain_accepting_by_default_changes_nothing(tmp_path: Path):
    s, _ = verdicts(tmp_path, base_chain("forward", "accept"))
    assert s == {"HLD_P1_PERMITS_ENFORCED": "pass", "DHCP_DNS_UNREACHABLE": "pass"}


def test_input_base_chain_only_meets_traffic_for_the_device(tmp_path: Path):
    # The input chain drops the management access fwU's zone policy permits
    # (oob -> self), not the users' traffic it routes.
    s, run = verdicts(tmp_path, base_chain("input", "drop"))
    assert s == {"HLD_P1_PERMITS_ENFORCED": "fail", "DHCP_DNS_UNREACHABLE": "pass"}
    found = messages(run, "HLD_P1_PERMITS_ENFORCED")
    assert len(found) == 1 and "oob->self" in found[0] and "'U-MGMT-10'" in found[0]


def test_hook_on_another_device_does_not_apply(tmp_path: Path):
    s, _ = verdicts(tmp_path, base_chain("forward", "drop", device=":osS"))
    assert s == {"HLD_P1_PERMITS_ENFORCED": "pass", "DHCP_DNS_UNREACHABLE": "pass"}


def test_jump_ruleset_returning_hands_unmatched_traffic_back_to_the_chain(tmp_path: Path):
    # rule 10 jump-target GUARD, GUARD drops tcp/9999 and returns the rest: no
    # permit of fwU covers tcp/9999, so nothing it permits is dropped.
    s, _ = verdicts(tmp_path, jump(10, "rsGuard", "return", DROP_TCP_9999))
    assert s == {"HLD_P1_PERMITS_ENFORCED": "pass", "DHCP_DNS_UNREACHABLE": "pass"}
    # The same ruleset ending in drop swallows every forwarded packet.
    s, _ = verdicts(tmp_path / "drop", jump(10, "rsGuard", "drop", DROP_TCP_9999))
    assert s == {"HLD_P1_PERMITS_ENFORCED": "fail", "DHCP_DNS_UNREACHABLE": "fail"}


def test_jump_ruleset_dropping_a_population_overrides_its_permits(tmp_path: Path):
    # The subnet guard of the bench: everything from 10.1.20.0/24 dropped.
    s, run = verdicts(tmp_path, jump(10, "rsGuard", "return", DROP_FROM_V20))
    assert s == {"HLD_P1_PERMITS_ENFORCED": "fail", "DHCP_DNS_UNREACHABLE": "fail"}
    for cx in run.records["HLD_P1_PERMITS_ENFORCED"].outcomes[0].witnesses:
        assert cx.packet["source_ip"].startswith("10.1.20.")


def test_hooks_of_one_chain_are_consulted_in_order(tmp_path: Path):
    allow_dns = rule("allowDns", "rsAllowDns", "accept", 10, "udp", " ; :fwSourceAddress :aoAny ; :fwDestinationPort :port53")
    # First a ruleset accepting udp/53 (and returning the rest), then one dropping everything.
    s, run = verdicts(tmp_path, jump(10, "rsAllowDns", "return", allow_dns) + jump(20, "rsDropAll", "drop"))
    assert s == {"HLD_P1_PERMITS_ENFORCED": "fail", "DHCP_DNS_UNREACHABLE": "pass"}
    for cx in run.records["HLD_P1_PERMITS_ENFORCED"].outcomes[0].witnesses:
        assert not (cx.packet["protocol"] == "udp" and cx.packet["port"] == 53)
    # The other way round, udp/53 is dropped before it reaches the accept.
    s, _ = verdicts(tmp_path / "reversed", jump(10, "rsDropAll", "drop") + jump(20, "rsAllowDns", "return", allow_dns))
    assert s == {"HLD_P1_PERMITS_ENFORCED": "fail", "DHCP_DNS_UNREACHABLE": "fail"}


def own_chain(default: str | None, rules: str) -> str:
    """`firewall ipv4 forward filter` with rules of its own: the ruleset the
    rankless hook applies, as the parser writes it."""
    stated = f' ; :rulesetDefaultAction "{default}"' if default else ""
    return (
        ':hkChain a :HookPolicy ; rdfs:label "forward-filter" ; :hookChain "forward" ; :hookTable "filter" ;\n'
        "    :policyAppliesAt :osU ; :policyUsesRuleset :rsChain .\n"
        f':rsChain a :FirewallRuleset ; rdfs:label "forward-filter"{stated} .\n'
        + rules
    )


ACCEPT_UDP = lambda order: rule(f"own{order}", "rsChain", "accept", order, "udp", " ; :fwSourceAddress :aoAny")  # noqa: E731
DROP_ALL = lambda order: rule(f"own{order}", "rsChain", "drop", order, "any", " ; :fwSourceAddress :aoAny")  # noqa: E731


def test_own_rules_of_a_chain_are_consulted_by_number_with_its_jumps(tmp_path: Path):
    # rule 5 accepts udp before the jump at 10 into a guard dropping 10.1.20.0/24.
    s, run = verdicts(tmp_path, own_chain(None, ACCEPT_UDP(5)) + jump(10, "rsGuard", "return", DROP_FROM_V20))
    assert s == {"HLD_P1_PERMITS_ENFORCED": "fail", "DHCP_DNS_UNREACHABLE": "pass"}
    for cx in run.records["HLD_P1_PERMITS_ENFORCED"].outcomes[0].witnesses:
        assert cx.packet["protocol"] != "udp"
    # Numbered after the jump, the same rule comes too late for VLAN 20's DNS.
    s, _ = verdicts(tmp_path / "late", own_chain(None, ACCEPT_UDP(20)) + jump(10, "rsGuard", "return", DROP_FROM_V20))
    assert s == {"HLD_P1_PERMITS_ENFORCED": "fail", "DHCP_DNS_UNREACHABLE": "fail"}


def test_an_own_rule_after_an_accepting_jump_only_drops_what_returns(tmp_path: Path):
    allow_dns = rule("allowDns", "rsAllowDns", "accept", 10, "udp", " ; :fwSourceAddress :aoAny ; :fwDestinationPort :port53")
    s, run = verdicts(tmp_path, jump(10, "rsAllowDns", "return", allow_dns) + own_chain(None, DROP_ALL(20)))
    assert s == {"HLD_P1_PERMITS_ENFORCED": "fail", "DHCP_DNS_UNREACHABLE": "pass"}
    assert all("forward-filter (forward chain)" in m for m in messages(run, "HLD_P1_PERMITS_ENFORCED"))


def test_an_accept_rule_of_the_chain_repairs_its_default_drop(tmp_path: Path):
    # The repair an agent writes for `default-action drop`: `rule 10 action accept`.
    every = rule("own10", "rsChain", "accept", 10, "any", " ; :fwSourceAddress :aoAny")
    s, _ = verdicts(tmp_path, own_chain("drop", every))
    assert s == {"HLD_P1_PERMITS_ENFORCED": "pass", "DHCP_DNS_UNREACHABLE": "pass"}
    # Without the rule the chain drops everything it forwards.
    s, _ = verdicts(tmp_path / "bare", own_chain("drop", ""))
    assert s == {"HLD_P1_PERMITS_ENFORCED": "fail", "DHCP_DNS_UNREACHABLE": "fail"}


def test_a_chain_without_default_accepts_what_its_rules_leave(tmp_path: Path):
    s, _ = verdicts(tmp_path, own_chain(None, rule("own10", "rsChain", "drop", 10, "tcp",
                                                       " ; :fwSourceAddress :aoAny ; :fwDestinationPort :port9999") + PORT_9999))
    assert s == {"HLD_P1_PERMITS_ENFORCED": "pass", "DHCP_DNS_UNREACHABLE": "pass"}


# An SR Linux ACL binding: `acl interface <if> input acl-filter GUARD type ipv4`,
# whose last entry drops every packet.
ACL_ON_V20 = (
    ':hkAcl a :HookPolicy ; rdfs:label "v20-input-ipv4-guard" ; :hookChain "input" ; :hookTable "ipv4" ;\n'
    "    :policyAppliesAt :uV20 ; :policyUsesRuleset :rsAcl .\n"
    ':rsAcl a :FirewallRuleset ; rdfs:label "guard-ipv4" ; :rulesetDefaultAction "accept" .\n'
    + rule("acl65535", "rsAcl", "drop", 65535, "any", " ; :fwSourceAddress :aoAny")
)


def test_interface_binding_filters_what_enters_by_that_interface(tmp_path: Path):
    s, run = verdicts(tmp_path, ACL_ON_V20)
    assert s == {"HLD_P1_PERMITS_ENFORCED": "fail", "DHCP_DNS_UNREACHABLE": "fail"}
    # Traffic entering by uV20 only: U-OUT-10 still passes from VLAN 10.
    for cx in run.records["HLD_P1_PERMITS_ENFORCED"].outcomes[0].witnesses:
        assert cx.values["i"] == "uV20"


def test_binding_of_another_family_does_not_filter_ipv4(tmp_path: Path):
    s, _ = verdicts(tmp_path, ACL_ON_V20.replace(':hookTable "ipv4"', ':hookTable "mac"'))
    assert s == {"HLD_P1_PERMITS_ENFORCED": "pass", "DHCP_DNS_UNREACHABLE": "pass"}


def test_a_device_with_a_binding_filters_without_being_a_firewall(tmp_path: Path):
    body = COMPLIANT + ACL_ON_V20.replace(":policyAppliesAt :uV20", ":policyAppliesAt :sMgmt")
    _, run = fol(tmp_path, body, only=set())
    assert sorted(run.network.firewalls()) == ["fwD", "fwU"]
    assert sorted(run.network.filtering_devices()) == ["fwD", "fwU", "sw"]


def test_rules_reached_from_a_hook_have_no_zone_by_design(tmp_path: Path):
    kg_dir = write_kg(tmp_path, COMPLIANT + ACL_ON_V20)
    graph, files = load_ttl_dir(kg_dir)
    facts = extract_facts(graph, kg_dir, files)
    assert facts.hook_policies["hkAcl"]["chain"] == ["input"]
    assert facts.firewall_rules["acl65535"]["hooks"] == ["hkAcl"]
    found = {f.rule_id for f in run_all_validations(facts).findings}
    assert not {"FW_MISSING_FROM_ZONE", "FW_MISSING_TO_ZONE"} & found
    # A ruleset nothing applies still has its rules reported.
    orphan = mutate(COMPLIANT + ACL_ON_V20, ("    :policyAppliesAt :uV20 ; :policyUsesRuleset :rsAcl .", "    :policyAppliesAt :uV20 ."))
    kg_dir = write_kg(tmp_path / "orphan", orphan)
    graph, files = load_ttl_dir(kg_dir)
    found = {f.rule_id for f in run_all_validations(extract_facts(graph, kg_dir, files)).findings}
    assert {"FW_MISSING_FROM_ZONE", "FW_MISSING_TO_ZONE"} <= found
