"""Generic rules (kgfv/rules/: topology, forwarding, firewall, addressing), decided by Z3.

Synthetic fixtures in the ontology's vocabulary exercise each rule; the
integration tests run on the real KG.
"""

from __future__ import annotations

import ipaddress
from pathlib import Path

import z3

from fol_fixtures import clause_status, fol, messages, requires_ontology, statuses

pytestmark = requires_ontology

# Two routers on a transit link, each defaulting to the other for 10.0.0.0/16:
# destinations of 10.0.0.0/16 that neither delivers loop.
LOOP_BODY = """
:chA a :PhysicalChassis ; rdfs:label "rA" .
:chB a :PhysicalChassis ; rdfs:label "rB" .
:osA a :VirtualMachine ; :hostedOn :chA .
:osB a :VirtualMachine ; :hostedOn :chB .
:ipA a :L3Address ; :hasIpValue "10.255.0.1" ; :ipAttachedTo :l3A ; :ipBelongsToSubnet :snT .
:ipB a :L3Address ; :hasIpValue "10.255.0.2" ; :ipAttachedTo :l3B ; :ipBelongsToSubnet :snT .
:l3A a :L3Interface ; :l3ManagedBy :osA .
:l3B a :L3Interface ; :l3ManagedBy :osB .
:snT a :Subnet ; rdfs:label "10.255.0.0/30" .
:snBig a :Subnet ; rdfs:label "10.0.0.0/16" .
:snDefault a :Subnet ; rdfs:label "0.0.0.0/0" .
:rtA a :Routing_Table ; :routingConfiguredOn :osA .
:rtB a :Routing_Table ; :routingConfiguredOn :osB .
:routeA a :Route ; :routePartOfTable :rtA ; :routeTargetSubnet :snDefault ; :routeNextHop :ipB .
:routeB a :Route ; :routePartOfTable :rtB ; :routeTargetSubnet :snBig ; :routeNextHop :ipA .
"""

DISCARD = """
:snNine a :Subnet ; rdfs:label "10.0.9.0/24" .
:routeNull a :Route ; :routePartOfTable :rtA ; :routeTargetSubnet :snNine ; :routeDiscard true .
"""

CONNECTED = """
:ipC a :L3Address ; :hasIpValue "10.0.9.1" ; :ipAttachedTo :l3C ; :ipBelongsToSubnet :snC .
:l3C a :L3Interface ; :l3ManagedBy :osA .
:snC a :Subnet ; rdfs:label "10.0.9.0/24" .
"""


def test_forwarding_loop_detected(tmp_path: Path):
    result, run = fol(tmp_path, LOOP_BODY, only={"DP_FORWARDING_LOOP"})
    assert run.records["DP_FORWARDING_LOOP"].status == "fail"
    cx = next(cx for cx in result.counterexamples if cx.rule_id == "DP_FORWARDING_LOOP")
    assert {cx.model["c0"], cx.model["c1"]} == {"chA", "chB"}
    assert cx.model["x"].startswith("10.0.")


def test_a_loop_is_reported_from_z3_s_witness(tmp_path: Path):
    """The reports read the loop from Z3's model (x, c0, c1, ..., r0, ...): `verify` used to stop on
    writing REPORT_KO.md, after deciding every rule, whenever the KG held a loop."""
    from fol_fixtures import write_kg
    from kgfv.cli import main
    from kgfv.reporting import loop_view

    out = tmp_path / "out"
    assert main(["verify", "--kg-dir", str(write_kg(tmp_path, LOOP_BODY)), "--out", str(out),
                 "--only", "DP_FORWARDING_LOOP", "--no-explain"]) == 0
    report = (out / "REPORT_KO.md").read_text(encoding="utf-8")
    assert ("`chA -> chB -> chA`" in report) or ("`chB -> chA -> chB`" in report)
    assert loop_view({"x": "10.0.0.1", "c0": "a", "c1": "b", "c2": "c", "c3": "b", "c4": "c",
                      "r0": "ra", "r1": "rb", "r2": "rc", "r3": "rb", "clause": "no-cycle"}) == (
        "10.0.0.1", ["a", "b", "c", "b"], ["ra", "rb", "rc"])


def _loops_for(run, prefix: str) -> bool:
    """Is some destination of ``prefix`` forwarded A -> B -> A? (asked to Z3)."""
    N, P = run.network, run.prover
    net = ipaddress.ip_network(prefix)
    x = z3.BitVec("x", 32)
    A, B = run.theory.const["chA"], run.theory.const["chB"]
    return P.satisfiable(z3.And(z3.UGE(x, int(net.network_address)), z3.ULE(x, int(net.broadcast_address)),
                                N.Fwd(A, x, B), N.Fwd(B, x, A)))


def test_discard_route_breaks_the_loop(tmp_path: Path):
    _, run = fol(tmp_path, LOOP_BODY + DISCARD, only={"DP_FORWARDING_LOOP"})
    # A drops 10.0.9.0/24: those destinations no longer loop; the rest of 10.0.0.0/16 still does.
    assert not _loops_for(run, "10.0.9.0/24")
    assert _loops_for(run, "10.0.8.0/24")
    assert all(not m.startswith("Packets to 10.0.9.") for m in messages(run, "DP_FORWARDING_LOOP"))


def test_connected_destination_is_delivered_not_looped(tmp_path: Path):
    _, run = fol(tmp_path, LOOP_BODY + CONNECTED, only={"DP_FORWARDING_LOOP"})
    assert not _loops_for(run, "10.0.9.0/24")


def test_no_loop_without_routes_back(tmp_path: Path):
    body = LOOP_BODY.replace(":routeB a :Route ; :routePartOfTable :rtB ; :routeTargetSubnet :snBig ; :routeNextHop :ipA .\n", "")
    _, run = fol(tmp_path, body, only={"DP_FORWARDING_LOOP"})
    assert run.records["DP_FORWARDING_LOOP"].status == "pass"


# A firewall with zones in/out and one ruleset applied to in->out.
FW_HEAD = """
:chFW a :PhysicalChassis ; rdfs:label "fw" .
:osFW a :VirtualMachine ; :hostedOn :chFW ; :runsNetworkProcess :pFW .
:pFW a :TrafficFiltering .
:zIn a :SecurityZone ; rdfs:label "in" ; :zoneOnDevice :osFW .
:zOut a :SecurityZone ; rdfs:label "out" ; :zoneOnDevice :osFW .
:l3i a :L3Interface ; :l3ManagedBy :osFW ; :interfacePartOfZone :zIn .
:l3o a :L3Interface ; :l3ManagedBy :osFW ; :interfacePartOfZone :zOut .
:any a :AddressObject ; :addr_prefix "0.0.0.0/0" .
:p80 a :PortObject ; :port_spec "80" .
:p53 a :PortObject ; :port_spec "53" .
:pol a :ZonePairPolicy ; :policyFromZone :zIn ; :policyToZone :zOut ; :policyUsesRuleset :rs .
:rs a :FirewallRuleset ; :rulesetDefaultAction "drop" .
"""


def fw_rule(name: str, action: str, order: int | None, flow: str = "tcp", port: str | None = None, ruleset: str = "rs") -> str:
    parts = [f':{name} a :FirewallRule ; rdfs:label "{name}" ; :ruleInRuleset :{ruleset} ; :fw_action "{action}" ; :fw_flow "{flow}"',
             ":fwSourceAddress :any ; :fwDestinationAddress :any"]
    if port:
        parts.append(f":fwDestinationPort :p{port}")
    if order is not None:
        parts.append(f":fw_order {order}")
    return " ; ".join(parts) + " .\n"


FW_RULES = {"FW_ANY_ANY_PERMIT", "FW_POLICY_CONFLICT", "FW_RULE_SHADOWED", "FW_FIRST_MATCH_CONFLICT", "FW_ORDER_DEPENDENT"}


def fw_statuses(tmp_path: Path, body: str) -> dict[str, str]:
    _, run = fol(tmp_path, FW_HEAD + body, only=FW_RULES)
    return statuses(run)


def test_unordered_overlapping_opposite_rules_are_order_dependent(tmp_path: Path):
    result, run = fol(tmp_path, FW_HEAD + fw_rule("permitHttp", "permit", None, port="80") + fw_rule("denyAll", "deny", None, flow="any"),
                      only=FW_RULES)
    assert run.records["FW_ORDER_DEPENDENT"].status == "warn"
    cx = next(cx for cx in result.counterexamples if cx.rule_id == "FW_ORDER_DEPENDENT")
    assert cx.model["witness_packet"]["protocol"] == "tcp" and cx.model["witness_packet"]["port"] == 80


def test_disjoint_rules_are_not_order_dependent(tmp_path: Path):
    s = fw_statuses(tmp_path, fw_rule("permitHttp", "permit", None, port="80") + fw_rule("denyDns", "deny", None, port="53"))
    assert s["FW_ORDER_DEPENDENT"] == "pass"


def test_later_rule_covered_by_opposite_rule_is_a_policy_conflict(tmp_path: Path):
    s = fw_statuses(tmp_path, fw_rule("allowTcp", "accept", 10) + fw_rule("dropWeb", "drop", 20, port="80"))
    assert s["FW_POLICY_CONFLICT"] == "fail"
    # One pair, one category.
    assert s["FW_FIRST_MATCH_CONFLICT"] == s["FW_RULE_SHADOWED"] == "pass"


def test_later_rule_covered_by_same_action_rule_is_shadowed(tmp_path: Path):
    s = fw_statuses(tmp_path, fw_rule("allowTcp", "accept", 10) + fw_rule("allowWeb", "accept", 20, port="80"))
    assert s["FW_RULE_SHADOWED"] == "warn"
    assert s["FW_POLICY_CONFLICT"] == s["FW_FIRST_MATCH_CONFLICT"] == "pass"


def test_partial_opposite_overlap_is_only_a_first_match_conflict(tmp_path: Path):
    s = fw_statuses(tmp_path, fw_rule("allowWeb", "accept", 10, port="80") + fw_rule("dropTcp", "drop", 20))
    assert s["FW_FIRST_MATCH_CONFLICT"] == "warn"
    assert s["FW_POLICY_CONFLICT"] == "pass"


def test_unordered_same_action_overlap_is_not_order_dependent(tmp_path: Path):
    s = fw_statuses(tmp_path, fw_rule("allowTcp", "accept", None) + fw_rule("allowWeb", "accept", None, port="80"))
    assert s["FW_ORDER_DEPENDENT"] == "pass"


def test_rule_matching_every_packet_is_any_any_permit(tmp_path: Path):
    assert fw_statuses(tmp_path, fw_rule("allowAll", "accept", 10, flow="any"))["FW_ANY_ANY_PERMIT"] == "warn"


def test_rules_of_different_rulesets_are_separate_first_match_lists(tmp_path: Path):
    body = (
        ":polB a :ZonePairPolicy ; :policyFromZone :zOut ; :policyToZone :zIn ; :policyUsesRuleset :rsB .\n"
        ':rsB a :FirewallRuleset ; :rulesetDefaultAction "drop" .\n'
        + fw_rule("allowTcp", "accept", 10)
        + fw_rule("dropWeb", "drop", 20, port="80", ruleset="rsB")
    )
    s = fw_statuses(tmp_path, body)
    assert s["FW_POLICY_CONFLICT"] == s["FW_FIRST_MATCH_CONFLICT"] == s["FW_RULE_SHADOWED"] == "pass"


# A hub with a single spoke cable.
SPOF_BODY = """
:chH a :PhysicalChassis ; rdfs:label "hub" .
:chS a :PhysicalChassis ; rdfs:label "spoke" .
:pH a :L1Interface ; :belongsTo :chH ; :isWiredTo :pS .
:pS a :L1Interface ; :belongsTo :chS ; :isWiredTo :pH .
"""

REDUNDANT_BODY = SPOF_BODY + """
:pH2 a :L1Interface ; :belongsTo :chH ; :isWiredTo :pS2 .
:pS2 a :L1Interface ; :belongsTo :chS ; :isWiredTo :pH2 .
"""


def test_single_cable_failure_detected(tmp_path: Path):
    _, run = fol(tmp_path, SPOF_BODY, only={"DP_SINGLE_FAILURE"})
    assert clause_status(run, "DP_SINGLE_FAILURE")["cable-failure"] == "violated"


def test_redundant_cables_are_not_a_single_point_of_failure(tmp_path: Path):
    _, run = fol(tmp_path, REDUNDANT_BODY, only={"DP_SINGLE_FAILURE"})
    assert clause_status(run, "DP_SINGLE_FAILURE")["cable-failure"] == "pass"


def test_partitioned_network_fails_the_baseline(tmp_path: Path):
    body = SPOF_BODY + ':chX a :PhysicalChassis ; rdfs:label "alone" .\n'
    _, run = fol(tmp_path, body, only={"DP_SINGLE_FAILURE"})
    assert clause_status(run, "DP_SINGLE_FAILURE")["connected-baseline"] == "violated"


# Two switches each host an SVI of VLAN 50, but their only cable carries VLAN 60.
VLAN_SPLIT_BODY = """
:chX a :PhysicalChassis ; rdfs:label "swx" .
:chY a :PhysicalChassis ; rdfs:label "swy" .
:osX a :VirtualMachine ; :hostedOn :chX .
:osY a :VirtualMachine ; :hostedOn :chY .
:vlan50 a :VLANid ; :vlanNumber 50 .
:vlan60 a :VLANid ; :vlanNumber 60 ; :taggedWith :l2x, :l2y .
:sviX a :L3Interface ; :l3ManagedBy :osX ; :onVlan :vlan50 .
:sviY a :L3Interface ; :l3ManagedBy :osY ; :onVlan :vlan50 .
:l2x a :L2Interface ; :l2ManagedBy :osX ; :logicallyBoundTo :p_x .
:l2y a :L2Interface ; :l2ManagedBy :osY ; :logicallyBoundTo :p_y .
:p_x a :L1Interface ; :belongsTo :chX ; :isWiredTo :p_y .
:p_y a :L1Interface ; :belongsTo :chY ; :isWiredTo :p_x .
"""


def test_vlan_discontinuity_detected(tmp_path: Path):
    _, run = fol(tmp_path, VLAN_SPLIT_BODY, only={"DP_VLAN_DISCONTINUITY", "DP_EXPLICIT_TOPOLOGY_INCOMPLETE"})
    assert run.records["DP_VLAN_DISCONTINUITY"].status == "warn"
    assert any(m.startswith("VLAN 50 is split") for m in messages(run, "DP_VLAN_DISCONTINUITY"))
    # Every active port is cabled.
    assert run.records["DP_EXPLICIT_TOPOLOGY_INCOMPLETE"].status == "pass"


def test_vlan_carried_by_the_cable_is_continuous(tmp_path: Path):
    body = VLAN_SPLIT_BODY.replace(":vlan50 a :VLANid ; :vlanNumber 50 .", ":vlan50 a :VLANid ; :vlanNumber 50 ; :taggedWith :l2x, :l2y .")
    _, run = fol(tmp_path, body, only={"DP_VLAN_DISCONTINUITY"})
    assert run.records["DP_VLAN_DISCONTINUITY"].status == "pass"


def test_unwired_active_port_is_reported(tmp_path: Path):
    body = VLAN_SPLIT_BODY + ":l2z a :L2Interface ; :l2ManagedBy :osX ; :logicallyBoundTo :p_z .\n:p_z a :L1Interface ; :belongsTo :chX .\n:vlan60 :taggedWith :l2z .\n"
    _, run = fol(tmp_path, body, only={"DP_EXPLICIT_TOPOLOGY_INCOMPLETE"})
    assert run.records["DP_EXPLICIT_TOPOLOGY_INCOMPLETE"].status == "warn"
    assert "p_z" in messages(run, "DP_EXPLICIT_TOPOLOGY_INCOMPLETE")[0]


# Two SVIs on two chassis hold 10.9.0.1 and are tagged with one MLAG ID: MLAG
# peers sharing their gateway address on purpose.
MLAG_SHARED_BODY = """
:ch1 a :PhysicalChassis ; rdfs:label "sw1" .
:ch2 a :PhysicalChassis ; rdfs:label "sw2" .
:os1 a :VirtualMachine ; :hostedOn :ch1 .
:os2 a :VirtualMachine ; :hostedOn :ch2 .
:mlag1 a :MlagId .
:mlag2 a :MlagId .
:l2a a :L2Interface ; :l2ManagedBy :os1 ; :interfaceTaggedWithMlag :mlag1 .
:l2b a :L2Interface ; :l2ManagedBy :os2 ; :interfaceTaggedWithMlag :mlag1 .
:svi1 a :L3Interface ; :l3ManagedBy :os1 ; :boundToL2 :l2a .
:svi2 a :L3Interface ; :l3ManagedBy :os2 ; :boundToL2 :l2b .
:sn a :Subnet ; rdfs:label "10.9.0.0/24" .
:ipGw a :L3Address ; :hasIpValue "10.9.0.1" ; :ipAttachedTo :svi1, :svi2 ; :ipBelongsToSubnet :sn .
"""

DUP = {"IP_DUPLICATE_ASSIGNMENT"}


def test_mlag_peers_share_an_address(tmp_path: Path):
    _, run = fol(tmp_path, MLAG_SHARED_BODY, only=DUP)
    assert run.records["IP_DUPLICATE_ASSIGNMENT"].status == "pass"


def test_an_address_on_two_interfaces_without_a_common_mlag_id_is_a_duplicate(tmp_path: Path):
    body = MLAG_SHARED_BODY.replace(":l2b a :L2Interface ; :l2ManagedBy :os2 ; :interfaceTaggedWithMlag :mlag1 .",
                                    ":l2b a :L2Interface ; :l2ManagedBy :os2 ; :interfaceTaggedWithMlag :mlag2 .")
    _, run = fol(tmp_path, body, only=DUP)
    assert run.records["IP_DUPLICATE_ASSIGNMENT"].status == "fail"
    assert messages(run, "IP_DUPLICATE_ASSIGNMENT") == [
        "IP address 10.9.0.1 is held by the L3 interfaces svi1, svi2, of which svi1 and svi2 are not MLAG peers "
        "(no common MLAG ID on two different OSes)."
    ]


def test_one_os_holding_an_address_twice_is_no_mlag_semantics(tmp_path: Path):
    body = MLAG_SHARED_BODY.replace(":svi2 a :L3Interface ; :l3ManagedBy :os2 ;", ":svi2 a :L3Interface ; :l3ManagedBy :os1 ;")
    _, run = fol(tmp_path, body, only=DUP)
    assert run.records["IP_DUPLICATE_ASSIGNMENT"].status == "fail"


def test_two_address_nodes_of_one_value_are_one_duplicate(tmp_path: Path):
    """A third interface holds 10.9.0.1 through another address node: the value
    is duplicated, the MLAG pair notwithstanding, and reported once."""
    body = MLAG_SHARED_BODY + (
        ":svi3 a :L3Interface ; :l3ManagedBy :os1 .\n"
        ':ipCopy a :L3Address ; :hasIpValue "10.9.0.1" ; :ipAttachedTo :svi3 ; :ipBelongsToSubnet :sn .\n'
    )
    _, run = fol(tmp_path, body, only=DUP)
    assert run.records["IP_DUPLICATE_ASSIGNMENT"].status == "fail"
    [message] = messages(run, "IP_DUPLICATE_ASSIGNMENT")
    assert message.startswith("IP address 10.9.0.1 is held by the L3 interfaces svi1, svi2, svi3,")


def test_distinct_addresses_are_no_duplicate(tmp_path: Path):
    body = MLAG_SHARED_BODY + (
        ":svi3 a :L3Interface ; :l3ManagedBy :os1 .\n"
        ':ip3 a :L3Address ; :hasIpValue "10.9.0.3" ; :ipAttachedTo :svi3 ; :ipBelongsToSubnet :sn .\n'
    )
    _, run = fol(tmp_path, body, only=DUP)
    assert run.records["IP_DUPLICATE_ASSIGNMENT"].status == "pass"


def test_duplicate_address_native_quantifiers_agree_with_the_ground_unfolding(tmp_path: Path):
    duplicated = MLAG_SHARED_BODY.replace(":svi2 a :L3Interface ; :l3ManagedBy :os2 ;", ":svi2 a :L3Interface ; :l3ManagedBy :os1 ;")
    for name, body in (("shared", MLAG_SHARED_BODY), ("duplicated", duplicated)):
        _, ground = fol(tmp_path / name / "ground", body, only=DUP)
        _, native = fol(tmp_path / name / "native", body, only=DUP, mode="native")
        assert statuses(ground) == statuses(native), name
