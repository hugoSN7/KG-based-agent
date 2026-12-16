"""The flow rules decided as least fixpoints on the forwarding graph
(kgfv/logic/graph_rules.py, constrained Horn clauses solved by Spacer) give the
verdicts of the path encoding (kgfv/rules), tuple by tuple, and their
counterexamples say where the flow goes or stops.

Each scenario is a fault (or a repair) of a small network, with the verdict the
path encoding gives the rules it targets; both encodings must agree on it and on
the violating tuples. Most are faults of the HLD-compliant campus of
test_hld_compliance.py: users (VLANs 10 and 20) behind the user firewall fwU,
the edge firewall fwD with two DMZ subnets and the WAN, fwU masquerading the
users on its uplink. The forwarding loops are those of test_dataplane.py, and
one the campus itself has: fwU sends 10.1.0.0/16 to fwD by default, which sends
it back.
"""

from __future__ import annotations

import ipaddress

import pytest

from fol_fixtures import mutate, requires_ontology, without, write_kg
from kgfv.logic.graph_rules import compare
from test_dataplane import DISCARD as LOOP_DISCARD
from test_dataplane import LOOP_BODY
from test_hld_compliance import COMPLIANT, default
from test_hooks import ACL_ON_V20, DROP_FROM_V20, DROP_TCP_9999, base_chain, jump, rule

pytestmark = requires_ontology

DNS = "DHCP_DNS_UNREACHABLE"
ISOLATED = "HLD_P1_DMZ_ISOLATED_FROM_USERS"
GATEWAY = "HLD_USF_INTERNET_GATEWAY"
BOTH_FW = "HLD_DZF_USER_TO_DMZ_BOTH_FW"
LOOP_RULE = "DP_FORWARDING_LOOP"


def ip(text: str) -> int:
    return int(ipaddress.ip_address(text))


def within(value: int, prefix: str) -> bool:
    return ipaddress.ip_address(value) in ipaddress.ip_network(prefix)


# ---------------------------------------------------------------------- #
# Faults
# ---------------------------------------------------------------------- #
# pool20 hands out a public resolver, and fwU lets udp/53 out (U-OUT-20).
EXTERNAL_DNS = mutate(COMPLIANT, (':dhcp_dns_server "10.1.10.53" .\n:svcU', ':dhcp_dns_server "9.9.9.9" .\n:svcU')) + """
:fwUOut20 a :FirewallRule ; rdfs:label "U-OUT-20" ; :ruleInRuleset :rsUOut ;
    :fw_action "accept" ; :fw_flow "udp" ; :fwDestinationPort :port53 ; :fw_order 20 ; :fwSourceAddress :aoAny ; :fwDestinationAddress :aoAny .
"""


def edge_permit(source: str) -> str:
    """A policy of fwD from inside to the WAN accepting udp/53 from ``source``."""
    return f"""
:aoUplink a :AddressObject ; :addr_prefix "10.9.9.2/32" .
:polDEgress a :ZonePairPolicy ; :policyFromZone :zDTrust ; :policyToZone :zDUntrust ; :policyUsesRuleset :rsDEgress .
:rsDEgress a :FirewallRuleset ; rdfs:label "D-EGRESS" ; :rulesetDefaultAction "drop" .
:fwDEgress10 a :FirewallRule ; rdfs:label "D-EGRESS-10" ; :ruleInRuleset :rsDEgress ;
    :fw_action "accept" ; :fw_flow "udp" ; :fwDestinationPort :port53 ; :fw_order 10 ; :fwSourceAddress {source} ; :fwDestinationAddress :aoAny .
"""


def discard(name: str, table: str, subnet: str, label: str | None = None) -> str:
    """A discard route of :<table> to :<subnet> (declared with ``label`` when new)."""
    declared = f':{subnet} a :Subnet ; rdfs:label "{label}" .\n' if label else ""
    return f"\n{declared}:{name} a :Route ; :routePartOfTable :{table} ; :routeTargetSubnet :{subnet} ; :routeDiscard true .\n"


RD0 = ":rD0 a :Route ; :routePartOfTable :rtD ; :routeTargetSubnet :snDefault ; :routeNextHop :aIsp ; :routeExitInterface :dWan ."

# A partner prefix reached by the ISP: an external route left to fwD when its
# default route changes (it makes fwD the internet firewall, and the internet
# rules applicable).
PARTNER = """
:snPartner a :Subnet ; rdfs:label "198.51.100.0/24" .
:rDP a :Route ; :routePartOfTable :rtD ; :routeTargetSubnet :snPartner ; :routeNextHop :aIsp ; :routeExitInterface :dWan .
"""

# fwD's default route points back to fwU, and both accept what turns back on
# their uplink: packets to the internet go round fwU -> fwD -> fwU -> ...
LOOP = mutate(EXTERNAL_DNS, (RD0, RD0.replace(":aIsp ; :routeExitInterface :dWan", ":aULink ; :routeExitInterface :dLink"))) + PARTNER + """
:polDHair a :ZonePairPolicy ; :policyFromZone :zDTrust ; :policyToZone :zDTrust ; :policyUsesRuleset :rsDHair .
:rsDHair a :FirewallRuleset ; rdfs:label "D-HAIR" ; :rulesetDefaultAction "accept" .
:polUHair a :ZonePairPolicy ; :policyFromZone :zUUntrust ; :policyToZone :zUUntrust ; :policyUsesRuleset :rsUHair .
:rsUHair a :FirewallRuleset ; rdfs:label "U-HAIR" ; :rulesetDefaultAction "accept" .
"""

ALLOW_DNS = rule("allowDns", "rsAllowDns", "accept", 10, "udp", " ; :fwSourceAddress :aoAny ; :fwDestinationPort :port53")


def ssh_back(ruleset: str, label: str) -> str:
    """Ruleset :<ruleset> accepts tcp/22 from anywhere (its first rule)."""
    return f"""
:{ruleset}Ssh a :FirewallRule ; rdfs:label "{label}-SSH" ; :ruleInRuleset :{ruleset} ;
    :fw_action "accept" ; :fw_flow "tcp" ; :fwDestinationPort :port22 ; :fw_order 5 ; :fwSourceAddress :aoAny ; :fwDestinationAddress :aoAny .
"""


# fwU gets an address in the first DMZ subnet (on its management interface):
# users reach it without crossing fwD.
USER_FW_IN_DMZ = mutate(COMPLIANT, (":aSMgmt a :L3Address", ':aUDmz a :L3Address ; :hasIpValue "172.30.1.9" ; :ipAttachedTo :uMgmt ; '
                                                          ":ipBelongsToSubnet :snDmz1 .\n:aSMgmt a :L3Address"))
NO_LOOP_BACK = LOOP_BODY.replace(":routeB a :Route ; :routePartOfTable :rtB ; :routeTargetSubnet :snBig ; :routeNextHop :ipA .\n", "")

SCENARIOS: dict[str, tuple[str, dict[str, str]]] = {
    # The campus: every flow rule holds; 10.1.0.0/16 outside the two VLANs loops.
    "compliant": (COMPLIANT, {DNS: "pass", ISOLATED: "pass", GATEWAY: "pass", BOTH_FW: "pass", LOOP_RULE: "fail"}),
    # DHCP_DNS_UNREACHABLE
    "firewall rule removed": (without(COMPLIANT, ":fwUIntra20"), {DNS: "fail"}),
    "discard route": (COMPLIANT + discard("rUX", "rtU", "snHole", "10.1.10.48/28"), {DNS: "fail"}),
    "external resolver, edge firewall without policy": (EXTERNAL_DNS, {DNS: "fail"}),
    "external resolver, edge permit on the users' addresses": (EXTERNAL_DNS + edge_permit(":aoUsers"), {DNS: "fail"}),
    "external resolver, edge permit on the translated source": (EXTERNAL_DNS + edge_permit(":aoUplink"), {DNS: "pass"}),
    "fwD's default route back to fwU": (LOOP, {DNS: "fail", GATEWAY: "fail"}),
    "hook: forward chain drops": (COMPLIANT + base_chain("forward", "drop"), {DNS: "fail"}),
    "hook: input chain drops": (COMPLIANT + base_chain("input", "drop"), {DNS: "pass"}),
    "hook: jump returning": (COMPLIANT + jump(10, "rsGuard", "return", DROP_TCP_9999), {DNS: "pass"}),
    "hook: jump dropping VLAN 20": (COMPLIANT + jump(10, "rsGuard", "return", DROP_FROM_V20), {DNS: "fail"}),
    "hook: accept udp/53, then drop": (COMPLIANT + jump(10, "rsAllowDns", "return", ALLOW_DNS) + jump(20, "rsDropAll", "drop"), {DNS: "pass"}),
    "hook: drop, then accept udp/53": (COMPLIANT + jump(10, "rsDropAll", "drop") + jump(20, "rsAllowDns", "return", ALLOW_DNS), {DNS: "fail"}),
    "hook: ACL on VLAN 20": (COMPLIANT + ACL_ON_V20, {DNS: "fail"}),
    # HLD_P1_DMZ_ISOLATED_FROM_USERS
    "both firewalls let DMZ ssh back to the users": (COMPLIANT + ssh_back("rsDBack", "D-BACK") + ssh_back("rsUIn", "U-IN"), {ISOLATED: "fail"}),
    "only fwD lets DMZ ssh back": (COMPLIANT + ssh_back("rsDBack", "D-BACK"), {ISOLATED: "pass"}),
    "both firewalls accept back by default": (mutate(COMPLIANT, default("rsDBack", "D-BACK", "accept"), default("rsUIn", "U-IN", "accept")),
                                              {ISOLATED: "fail"}),
    # HLD_USF_INTERNET_GATEWAY
    "no default route on fwU": (without(COMPLIANT, ":rU0"), {GATEWAY: "fail"}),
    "fwD discards the internet": (without(COMPLIANT, ":rD0") + discard("rDX", "rtD", "snDefault") + PARTNER, {GATEWAY: "fail"}),
    # HLD_DZF_USER_TO_DMZ_BOTH_FW
    "fwD accepts every user packet into the DMZ": (without(mutate(COMPLIANT, default("rsDIn", "D-IN", "accept")), ":fwDIn10"), {BOTH_FW: "fail"}),
    "no policy from inside to the DMZ on fwD": (without(COMPLIANT, ":polDIn"), {BOTH_FW: "fail"}),
    "fwU has an address in a DMZ subnet": (USER_FW_IN_DMZ, {BOTH_FW: "fail"}),
    "fwU discards a DMZ subnet": (COMPLIANT + discard("rUD", "rtU", "snDmz1"), {BOTH_FW: "fail"}),
    # DP_FORWARDING_LOOP
    "two routers default to each other": (LOOP_BODY, {LOOP_RULE: "fail"}),
    "two routers, one discarding a /24": (LOOP_BODY + LOOP_DISCARD, {LOOP_RULE: "fail"}),
    "two routers, no route back": (NO_LOOP_BACK, {LOOP_RULE: "pass"}),
    "campus with the users' summary discarded on fwU": (COMPLIANT + discard("rUS", "rtU", "snUsers"), {LOOP_RULE: "pass"}),
}


@pytest.fixture(scope="module")
def compared(tmp_path_factory):
    cache = {}

    def get(name: str):
        if name not in cache:
            body, expected = SCENARIOS[name]
            cache[name] = compare(write_kg(tmp_path_factory.mktemp("kg"), body), set(expected))
        return cache[name]

    return get


@pytest.mark.parametrize("name", list(SCENARIOS))
def test_the_graph_and_path_encodings_give_the_same_verdicts(compared, name: str):
    _, expected = SCENARIOS[name]
    found = compared(name)
    assert {rule_id: cmp.path_status for rule_id, cmp in found.items()} == expected
    for rule_id, cmp in found.items():
        assert cmp.graph.status == cmp.path_status, rule_id
        assert cmp.graph_keys == cmp.path_keys, rule_id


def outcome(compared, name: str, rule_id: str, clause: str):
    return next(o for o in compared(name)[rule_id].graph.outcomes if o.clause == clause)


def nodes(trace) -> list[tuple[str, str]]:
    return [f.node for f in trace]


# ---------------------------------------------------------------------- #
# DHCP_DNS_UNREACHABLE: pool20 only (pool10's resolver is in its own subnet)
# ---------------------------------------------------------------------- #
def dns_cut(compared, name: str):
    [w] = outcome(compared, name, DNS, "dns-reached").witnesses
    assert w.values["pool"] == "pool20"
    return w.cut


def test_a_removed_permit_is_refused_by_the_user_firewall(compared):
    [cut] = dns_cut(compared, "firewall rule removed")
    assert (cut.kind, cut.node, cut.edge.egress) == ("refuse", ("fwU", "uV20"), "uV10")
    assert (cut.trace[-1].proto, cut.trace[-1].port, cut.trace[-1].dst) == (17, 53, ip("10.1.10.53"))


def test_a_discard_route_drops_where_it_is(compared):
    [cut] = dns_cut(compared, "discard route")
    assert (cut.kind, cut.node) == ("drop", ("fwU", "uV20"))
    assert "rUX" in cut.reason and "discard" in cut.reason


def test_the_edge_firewall_refuses_the_translated_packet(compared):
    for name in ("external resolver, edge firewall without policy", "external resolver, edge permit on the users' addresses"):
        [cut] = dns_cut(compared, name)
        assert (cut.kind, cut.node, cut.edge.egress) == ("refuse", ("fwD", "dLink"), "dWan")
        # The witness leaves VLAN 20 and reaches fwD behind fwU's masquerade.
        first, last = cut.trace[0], cut.trace[-1]
        assert first.node == ("fwU", "uV20") and within(first.src, "10.1.20.0/24")
        assert last.node == ("fwD", "dLink") and last.src == ip("10.9.9.2")


def test_the_repaired_edge_policy_lets_the_translated_packet_out(compared):
    out = outcome(compared, "external resolver, edge permit on the translated source", DNS, "dns-reached")
    [w] = out.evidence
    assert nodes(w.trace) == [("fwU", "uV20"), ("fwD", "dLink")]
    assert w.trace[-1].src == ip("10.9.9.2")
    assert w.end == "fwD sends it out of the network by rD0"


def test_a_dns_packet_going_round_needs_no_unrolling_bound(compared):
    [cut] = dns_cut(compared, "fwD's default route back to fwU")
    assert cut.kind == "loop"
    assert set(cut.reason.split(", ")) == {"fwD[dLink]", "fwU[uLink]"}


def test_a_hook_dropping_vlan_20_refuses_at_the_hooked_hop(compared):
    [cut] = dns_cut(compared, "hook: jump dropping VLAN 20")
    assert (cut.kind, cut.node) == ("refuse", ("fwU", "uV20"))


# ---------------------------------------------------------------------- #
# HLD_P1_DMZ_ISOLATED_FROM_USERS
# ---------------------------------------------------------------------- #
def test_ssh_opened_on_both_firewalls_reaches_the_users(compared):
    out = outcome(compared, "both firewalls let DMZ ssh back to the users", ISOLATED, "no-accepted-dmz-to-user")
    assert out.keys == {(d, u) for d in ("snDmz1", "snDmz2") for u in ("snV10", "snV20")}
    for w in out.witnesses:
        first, last = w.trace[0], w.trace[-1]
        assert first.node[0] == "fwD" and within(first.src, "172.30.0.0/16")
        assert (first.proto, first.port) == (6, 22)  # only ssh is open
        assert last.node == ("fwU", "uLink") and within(last.dst, "10.1.0.0/16")
        assert w.end.startswith("fwU delivers it")


def test_one_firewall_still_refusing_keeps_the_dmz_isolated(compared):
    out = outcome(compared, "only fwD lets DMZ ssh back", ISOLATED, "no-accepted-dmz-to-user")
    assert not out.witnesses and len(out.evidence) == 4
    for w in out.evidence:
        # Packets to the users stop at two places: fwD refuses all but ssh, fwU refuses ssh.
        assert {(c.kind, c.node[0]) for c in w.cut} == {("refuse", "fwD"), ("refuse", "fwU")}
        [at_fwu] = [c for c in w.cut if c.node[0] == "fwU"]
        assert at_fwu.node == ("fwU", "uLink") and (at_fwu.trace[0].proto, at_fwu.trace[0].port) == (6, 22)
        assert all(within(c.trace[0].dst, "10.1.0.0/16") for c in w.cut)


# ---------------------------------------------------------------------- #
# HLD_USF_INTERNET_GATEWAY
# ---------------------------------------------------------------------- #
def test_without_default_route_the_user_firewall_drops_internet_traffic(compared):
    out = outcome(compared, "no default route on fwU", GATEWAY, "exits-to-internet")
    assert out.keys == {("snV10",), ("snV20",)}
    for w in out.witnesses:
        assert nodes(w.trace)[-1][0] == "fwU" and w.end == "fwU drops it"


def test_the_edge_firewall_discarding_the_internet_drops_it(compared):
    out = outcome(compared, "fwD discards the internet", GATEWAY, "exits-to-internet")
    for w in out.witnesses:
        assert nodes(w.trace)[-1] == ("fwD", "dLink") and w.end == "fwD drops it"


def test_internet_traffic_going_round_is_a_counterexample(compared):
    out = outcome(compared, "fwD's default route back to fwU", GATEWAY, "exits-to-internet")
    assert out.keys == {("snV10",), ("snV20",)}
    for w in out.witnesses:
        assert w.end.endswith("goes round for ever")
        assert {f.node for f in w.trace if f.origin is not None} <= {("fwD", "dLink"), ("fwU", "uLink")}


def test_compliant_internet_traffic_leaves_by_the_isp(compared):
    out = outcome(compared, "compliant", GATEWAY, "exits-to-internet")
    assert not out.witnesses


# ---------------------------------------------------------------------- #
# HLD_DZF_USER_TO_DMZ_BOTH_FW
# ---------------------------------------------------------------------- #
def test_an_edge_firewall_accepting_everything_into_the_dmz_refuses_nothing(compared):
    out = outcome(compared, "fwD accepts every user packet into the DMZ", BOTH_FW, "dmz-firewall-refuses")
    assert out.keys == {("fwD", u, d) for u in ("snV10", "snV20") for d in ("snDmz1", "snDmz2")}
    assert "refuses no packet it sees" in out.witnesses[0].message


def test_a_missing_policy_on_the_edge_firewall_is_found_on_the_way(compared):
    out = outcome(compared, "no policy from inside to the DMZ on fwD", BOTH_FW, "policy-on-each-firewall")
    assert {key[0] for key in out.keys} == {"fwD"}
    for w in out.witnesses:
        assert nodes(w.trace)[-1] == ("fwD", "dLink") and w.end.startswith("fwD delivers it")


def test_users_reaching_the_dmz_through_the_user_firewall_alone(compared):
    out = outcome(compared, "fwU has an address in a DMZ subnet", BOTH_FW, "crosses-both-firewalls")
    assert out.keys == {(u, "snDmz1") for u in ("snV10", "snV20")}
    for w in out.witnesses:
        assert [c for c, _ in nodes(w.trace)] == ["fwU"] and within(w.trace[-1].dst, "172.30.1.0/24")


def test_a_discarded_dmz_subnet_is_not_delivered(compared):
    out = outcome(compared, "fwU discards a DMZ subnet", BOTH_FW, "delivered")
    assert out.keys == {(u, "snDmz1") for u in ("snV10", "snV20")}
    for w in out.witnesses:
        [cut] = w.cut
        assert (cut.kind, cut.node[0]) == ("drop", "fwU") and within(cut.trace[0].dst, "172.30.1.0/24")
        assert "rUD" in cut.reason and "discard" in cut.reason


# ---------------------------------------------------------------------- #
# DP_FORWARDING_LOOP
# ---------------------------------------------------------------------- #
def loop_witnesses(compared, name: str):
    return outcome(compared, name, LOOP_RULE, "no-cycle").witnesses


def test_two_routers_defaulting_to_each_other_loop(compared):
    [w] = loop_witnesses(compared, "two routers default to each other")
    assert set(w.values["cycle"]) == {"chA", "chB"} and within(w.values["x"], "10.0.0.0/16")


def test_a_discarded_destination_does_not_loop(compared):
    [w] = loop_witnesses(compared, "two routers, one discarding a /24")
    assert within(w.values["x"], "10.0.0.0/16") and not within(w.values["x"], "10.0.9.0/24")


def test_the_campus_loops_on_the_unassigned_users_space(compared):
    [w] = loop_witnesses(compared, "compliant")
    assert set(w.values["cycle"]) == {"fwU", "fwD"}
    x = w.values["x"]
    assert within(x, "10.1.0.0/16") and not within(x, "10.1.10.0/24") and not within(x, "10.1.20.0/24")
    assert "rU0" in w.message and "rDU" in w.message
