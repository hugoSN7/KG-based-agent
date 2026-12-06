"""HLD configuration-compliance rules (kgfv/rules/hld_*.py), decided by Z3.

``COMPLIANT`` is a small two-firewall campus, written in the ontology's
vocabulary, in which every HLD rule holds except one known gap (the switch's
management interface has no represented access control). Zone labels are
deliberately unconventional ("inside", "services", "wan", "oob") so the tests
prove that roles are derived from structure, not from names. Each mutation
edits one fact and must give its target rule the expected verdict under the
closed world: what the KG does not state is false.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from fol_fixtures import (
    clause_status,
    fol,
    messages,
    mutate,
    requires_kg,
    requires_ontology,
    statuses,
    without,
)

pytestmark = requires_ontology

COMPLIANT = """

:fwU a :PhysicalChassis ; rdfs:label "fw-user" .
:fwD a :PhysicalChassis ; rdfs:label "fw-edge" .
:sw a :PhysicalChassis ; rdfs:label "sw" .
:osU a :VirtualMachine ; :hostedOn :fwU ; :runsNetworkProcess :pU3, :pUf ; :runsNetworkService :svcU ; :hasARPTable :arpU .
:osD a :VirtualMachine ; :hostedOn :fwD ; :runsNetworkProcess :pD3, :pDf .
:osS a :VirtualMachine ; :hostedOn :sw ; :runsNetworkProcess :pS2 .
:pU3 a :ForwardingL3 . :pUf a :TrafficFiltering .
:pD3 a :ForwardingL3 . :pDf a :TrafficFiltering .
:pS2 a :ForwardingL2 .

:vlan10 a :VLANid ; rdfs:label "10" ; :vlanNumber 10 .
:vlan20 a :VLANid ; rdfs:label "20" ; :vlanNumber 20 .

:uV10 a :L3Interface ; rdfs:label "v10" ; :l3ManagedBy :osU ; :onVlan :vlan10 ; :interfacePartOfZone :zUTrust .
:uV20 a :L3Interface ; rdfs:label "v20" ; :l3ManagedBy :osU ; :onVlan :vlan20 ; :interfacePartOfZone :zUTrust .
:uLink a :L3Interface ; rdfs:label "up" ; :l3ManagedBy :osU ; :interfacePartOfZone :zUUntrust ; :boundToL2 :l2ULink .
:uMgmt a :L3Interface ; rdfs:label "m0" ; :l3ManagedBy :osU ; :interfacePartOfZone :zUMgmt .
:dLink a :L3Interface ; rdfs:label "down" ; :l3ManagedBy :osD ; :interfacePartOfZone :zDTrust ; :boundToL2 :l2DLink .
:dDmz1 a :L3Interface ; rdfs:label "s1" ; :l3ManagedBy :osD ; :interfacePartOfZone :zDDmz .
:dDmz2 a :L3Interface ; rdfs:label "s2" ; :l3ManagedBy :osD ; :interfacePartOfZone :zDDmz .
:dWan a :L3Interface ; rdfs:label "wan0" ; :l3ManagedBy :osD ; :interfacePartOfZone :zDUntrust .
:dMgmt a :L3Interface ; rdfs:label "m0" ; :l3ManagedBy :osD ; :interfacePartOfZone :zDMgmt .
:sMgmt a :L3Interface ; rdfs:label "m0" ; :l3ManagedBy :osS .

:l2ULink a :L2Interface ; :l2ManagedBy :osU ; :logicallyBoundTo :l1ULink .
:l2DLink a :L2Interface ; :l2ManagedBy :osD ; :logicallyBoundTo :l1DLink .
:l1ULink a :L1Interface ; :belongsTo :fwU ; :isWiredTo :l1DLink .
:l1DLink a :L1Interface ; :belongsTo :fwD ; :isWiredTo :l1ULink .

:snV10 a :Subnet ; rdfs:label "10.1.10.0/24" .
:snV20 a :Subnet ; rdfs:label "10.1.20.0/24" .
:snUsers a :Subnet ; rdfs:label "10.1.0.0/16" .
:snLink a :Subnet ; rdfs:label "10.9.9.0/30" .
:snDmz1 a :Subnet ; rdfs:label "172.30.1.0/24" .
:snDmz2 a :Subnet ; rdfs:label "172.30.2.0/24" .
:snWan a :Subnet ; rdfs:label "203.0.113.0/30" .
:snMgmt a :Subnet ; rdfs:label "192.0.2.0/24" .
:snDefault a :Subnet ; rdfs:label "0.0.0.0/0" .

:aV10 a :L3Address ; rdfs:label "10.1.10.1" ; :hasIpValue "10.1.10.1" ; :ipAttachedTo :uV10 ; :ipBelongsToSubnet :snV10 .
:aV20 a :L3Address ; rdfs:label "10.1.20.1" ; :hasIpValue "10.1.20.1" ; :ipAttachedTo :uV20 ; :ipBelongsToSubnet :snV20 .
:aULink a :L3Address ; rdfs:label "10.9.9.2" ; :hasIpValue "10.9.9.2" ; :ipAttachedTo :uLink ; :ipBelongsToSubnet :snLink .
:aDLink a :L3Address ; rdfs:label "10.9.9.1" ; :hasIpValue "10.9.9.1" ; :ipAttachedTo :dLink ; :ipBelongsToSubnet :snLink .
:aDmz1 a :L3Address ; rdfs:label "172.30.1.1" ; :hasIpValue "172.30.1.1" ; :ipAttachedTo :dDmz1 ; :ipBelongsToSubnet :snDmz1 .
:aDmz2 a :L3Address ; rdfs:label "172.30.2.1" ; :hasIpValue "172.30.2.1" ; :ipAttachedTo :dDmz2 ; :ipBelongsToSubnet :snDmz2 .
:aWan a :L3Address ; rdfs:label "203.0.113.2" ; :hasIpValue "203.0.113.2" ; :ipAttachedTo :dWan ; :ipBelongsToSubnet :snWan .
:aIsp a :L3Address ; rdfs:label "203.0.113.1" ; :hasIpValue "203.0.113.1" ; :ipBelongsToSubnet :snWan .
:aUMgmt a :L3Address ; rdfs:label "192.0.2.1" ; :hasIpValue "192.0.2.1" ; :ipAttachedTo :uMgmt ; :ipBelongsToSubnet :snMgmt .
:aDMgmt a :L3Address ; rdfs:label "192.0.2.2" ; :hasIpValue "192.0.2.2" ; :ipAttachedTo :dMgmt ; :ipBelongsToSubnet :snMgmt .
:aSMgmt a :L3Address ; rdfs:label "192.0.2.3" ; :hasIpValue "192.0.2.3" ; :ipAttachedTo :sMgmt ; :ipBelongsToSubnet :snMgmt .

:rtU a :Routing_Table ; :routingConfiguredOn :osU .
:rtD a :Routing_Table ; :routingConfiguredOn :osD .
:rU0 a :Route ; :routePartOfTable :rtU ; :routeTargetSubnet :snDefault ; :routeNextHop :aDLink ; :routeExitInterface :uLink .
:rD0 a :Route ; :routePartOfTable :rtD ; :routeTargetSubnet :snDefault ; :routeNextHop :aIsp ; :routeExitInterface :dWan .
:rDU a :Route ; :routePartOfTable :rtD ; :routeTargetSubnet :snUsers ; :routeNextHop :aULink ; :routeExitInterface :dLink .

:zUTrust a :SecurityZone ; rdfs:label "inside" ; :zoneOnDevice :osU .
:zUUntrust a :SecurityZone ; rdfs:label "uplink" ; :zoneOnDevice :osU .
:zUMgmt a :SecurityZone ; rdfs:label "oob" ; :zoneOnDevice :osU .
:zULocal a :SecurityZone ; rdfs:label "self" ; :zoneOnDevice :osU .
:zDTrust a :SecurityZone ; rdfs:label "inside" ; :zoneOnDevice :osD .
:zDDmz a :SecurityZone ; rdfs:label "services" ; :zoneOnDevice :osD .
:zDUntrust a :SecurityZone ; rdfs:label "wan" ; :zoneOnDevice :osD .
:zDMgmt a :SecurityZone ; rdfs:label "oob" ; :zoneOnDevice :osD .
:zDLocal a :SecurityZone ; rdfs:label "self" ; :zoneOnDevice :osD .

:aoAny a :AddressObject ; :addr_prefix "0.0.0.0/0" .
:aoV10 a :AddressObject ; :addr_prefix "10.1.10.0/24" .
:aoV20 a :AddressObject ; :addr_prefix "10.1.20.0/24" .
:aoUsers a :AddressObject ; :addr_prefix "10.1.0.0/16" .
:aoBastion a :AddressObject ; :addr_prefix "192.0.2.10/32" .
:aoDns a :AddressObject ; :addr_prefix "10.1.10.53" .

:polUIntra a :ZonePairPolicy ; :policyFromZone :zUTrust ; :policyToZone :zUTrust ; :policyUsesRuleset :rsUIntra .
:rsUIntra a :FirewallRuleset ; rdfs:label "U-INTRA" ; :rulesetDefaultAction "drop" .
:fwUIntra10 a :FirewallRule ; rdfs:label "U-INTRA-10" ; :ruleInRuleset :rsUIntra ;
    :fw_action "accept" ; :fw_flow "tcp" ; :fwDestinationPort :port443 ; :fw_order 10 ; :fwSourceAddress :aoV10 ; :fwDestinationAddress :aoV20 .
:fwUIntra20 a :FirewallRule ; rdfs:label "U-INTRA-20" ; :ruleInRuleset :rsUIntra ;
    :fw_action "accept" ; :fw_flow "udp" ; :fwDestinationPort :port53 ; :fw_order 20 ; :fwSourceAddress :aoAny ; :fwDestinationAddress :aoDns .
:polUOut a :ZonePairPolicy ; :policyFromZone :zUTrust ; :policyToZone :zUUntrust ; :policyUsesRuleset :rsUOut .
:rsUOut a :FirewallRuleset ; rdfs:label "U-OUT" ; :rulesetDefaultAction "drop" .
:fwUOut10 a :FirewallRule ; rdfs:label "U-OUT-10" ; :ruleInRuleset :rsUOut ;
    :fw_action "accept" ; :fw_flow "tcp" ; :fwDestinationPort :port443 ; :fw_order 10 ; :fwSourceAddress :aoAny ; :fwDestinationAddress :aoAny .
:polUIn a :ZonePairPolicy ; :policyFromZone :zUUntrust ; :policyToZone :zUTrust ; :policyUsesRuleset :rsUIn .
:rsUIn a :FirewallRuleset ; rdfs:label "U-IN" ; :rulesetDefaultAction "drop" .
:polUMgmt a :ZonePairPolicy ; :policyFromZone :zUMgmt ; :policyToZone :zULocal ; :policyUsesRuleset :rsUMgmt .
:rsUMgmt a :FirewallRuleset ; rdfs:label "U-MGMT" ; :rulesetDefaultAction "drop" .
:fwUMgmt10 a :FirewallRule ; rdfs:label "U-MGMT-10" ; :ruleInRuleset :rsUMgmt ;
    :fw_action "accept" ; :fw_flow "tcp" ; :fwDestinationPort :port22 ; :fw_order 10 ; :fwSourceAddress :aoBastion ; :fwDestinationAddress :aoAny .
:polUTrustMgmt a :ZonePairPolicy ; :policyFromZone :zUTrust ; :policyToZone :zUMgmt ; :policyUsesRuleset :rsUDeny .
:polUUntrustMgmt a :ZonePairPolicy ; :policyFromZone :zUUntrust ; :policyToZone :zUMgmt ; :policyUsesRuleset :rsUDeny .
:rsUDeny a :FirewallRuleset ; rdfs:label "U-DENY" ; :rulesetDefaultAction "drop" .

:polDIn a :ZonePairPolicy ; :policyFromZone :zDTrust ; :policyToZone :zDDmz ; :policyUsesRuleset :rsDIn .
:rsDIn a :FirewallRuleset ; rdfs:label "D-IN" ; :rulesetDefaultAction "drop" .
:fwDIn10 a :FirewallRule ; rdfs:label "D-IN-10" ; :ruleInRuleset :rsDIn ;
    :fw_action "accept" ; :fw_flow "tcp" ; :fwDestinationPort :port80 ; :fw_order 10 ; :fwSourceAddress :aoAny ; :fwDestinationAddress :aoAny .
:polDOut a :ZonePairPolicy ; :policyFromZone :zDDmz ; :policyToZone :zDUntrust ; :policyUsesRuleset :rsDOut .
:rsDOut a :FirewallRuleset ; rdfs:label "D-OUT" ; :rulesetDefaultAction "drop" .
:fwDOut10 a :FirewallRule ; rdfs:label "D-OUT-10" ; :ruleInRuleset :rsDOut ;
    :fw_action "accept" ; :fw_flow "tcp" ; :fwDestinationPort :port443 ; :fw_order 10 ; :fwSourceAddress :aoAny ; :fwDestinationAddress :aoAny .
:polDIntra a :ZonePairPolicy ; :policyFromZone :zDDmz ; :policyToZone :zDDmz ; :policyUsesRuleset :rsDIntra .
:rsDIntra a :FirewallRuleset ; rdfs:label "D-INTRA" ; :rulesetDefaultAction "drop" .
:polDBack a :ZonePairPolicy ; :policyFromZone :zDDmz ; :policyToZone :zDTrust ; :policyUsesRuleset :rsDBack .
:rsDBack a :FirewallRuleset ; rdfs:label "D-BACK" ; :rulesetDefaultAction "drop" .
:polDMgmt a :ZonePairPolicy ; :policyFromZone :zDMgmt ; :policyToZone :zDLocal ; :policyUsesRuleset :rsDMgmt .
:rsDMgmt a :FirewallRuleset ; rdfs:label "D-MGMT" ; :rulesetDefaultAction "drop" .
:fwDMgmt10 a :FirewallRule ; rdfs:label "D-MGMT-10" ; :ruleInRuleset :rsDMgmt ;
    :fw_action "accept" ; :fw_flow "tcp" ; :fwDestinationPort :port22 ; :fw_order 10 ; :fwSourceAddress :aoBastion ; :fwDestinationAddress :aoAny .
:polDTrustMgmt a :ZonePairPolicy ; :policyFromZone :zDTrust ; :policyToZone :zDMgmt ; :policyUsesRuleset :rsDDeny .
:polDDmzMgmt a :ZonePairPolicy ; :policyFromZone :zDDmz ; :policyToZone :zDMgmt ; :policyUsesRuleset :rsDDeny .
:polDUntrustMgmt a :ZonePairPolicy ; :policyFromZone :zDUntrust ; :policyToZone :zDMgmt ; :policyUsesRuleset :rsDDeny .
:rsDDeny a :FirewallRuleset ; rdfs:label "D-DENY" ; :rulesetDefaultAction "drop" .

:nat1 a :NATRule ; :nat_type "source" ; :natSourceAddress :aoUsers ; :natOutboundInterface :uLink ; :hasNATAction :natMasq .
:natMasq a :NATAction ; rdfs:label "masquerade" .
:qos1 a :QoSRule ; :activatedOnL3 :uV10 .

:pool10 a :DHCPPool ; :managesSubnet :snV10 ; :assignsDefaultGateway :aV10 ;
    :dhcp_range_low "10.1.10.100" ; :dhcp_range_high "10.1.10.199" ; :dhcp_dns_server "10.1.10.53" .
:pool20 a :DHCPPool ; :managesSubnet :snV20 ; :assignsDefaultGateway :aV20 ;
    :dhcp_range_low "10.1.20.100" ; :dhcp_range_high "10.1.20.199" ; :dhcp_dns_server "10.1.10.53" .
:svcU a :DHCPService ; :managesPool :pool10, :pool20 .
:arpU a :ARPTable ; :hasARPEntry :arpDns .
:arpDns a :ARPEntry ; :ip_address "10.1.10.53" ; :factKind "observed" .

:port22 a :PortObject ; :port_spec "22" .
:port443 a :PortObject ; :port_spec "443" .
:port53 a :PortObject ; :port_spec "53" .
:port80 a :PortObject ; :port_spec "80" .
"""

ZU_TRUST = ':zUTrust a :SecurityZone ; rdfs:label "inside" ; :zoneOnDevice :osU .'
ZD_TRUST = ':zDTrust a :SecurityZone ; rdfs:label "inside" ; :zoneOnDevice :osD .'
ZD_UNTRUST = ':zDUntrust a :SecurityZone ; rdfs:label "wan" ; :zoneOnDevice :osD .'


def default(ruleset: str, label: str, action: str) -> tuple[str, str]:
    """Set the default action of ruleset :<ruleset> (label <label>)."""
    old = f':{ruleset} a :FirewallRuleset ; rdfs:label "{label}" ; :rulesetDefaultAction "drop"'
    return old, old.replace('"drop"', f'"{action}"')


def zone_default(zone: str, action: str) -> tuple[str, str]:
    return zone, zone.replace(" .", f' ; :zoneDefaultAction "{action}" .')


@pytest.fixture(scope="module")
def compliant_run(tmp_path_factory):
    return fol(tmp_path_factory.mktemp("compliant"), COMPLIANT)


def test_roles_are_derived_from_structure_not_names(compliant_run):
    _, run = compliant_run
    roles = run.roles
    assert roles["user_services_firewall"] == "fwU"
    assert roles["dmz_internet_firewall"] == "fwD"
    assert roles["population_vlans"] == ["10", "20"]
    assert roles["population_subnets"] == ["10.1.10.0/24", "10.1.20.0/24"]
    assert roles["management_subnets"] == ["192.0.2.0/24"]
    assert roles["inter_firewall_subnets"] == ["10.9.9.0/30"]
    assert roles["dmz_subnets"] == ["172.30.1.0/24", "172.30.2.0/24"]
    assert roles["internet_zones"] == ["zDUntrust"]
    assert roles["local_zones"] == ["zDLocal", "zULocal"]


def test_compliant_campus_passes_every_hld_rule_but_the_switch_management(compliant_run):
    _, run = compliant_run
    hld = {rid: s for rid, s in statuses(run).items() if rid.startswith("HLD_")}
    assert len(hld) == 23
    assert {rid: s for rid, s in hld.items() if s != "pass"} == {"HLD_P1_MGMT_CONTROLLED": "fail"}
    # Closed world: no control is represented for the switch's management
    # interface, so the rule fails on that clause only.
    failed = {name for name, status in clause_status(run, "HLD_P1_MGMT_CONTROLLED").items() if status != "pass"}
    assert failed == {"management-only-on-firewalls"}


def test_every_rule_records_its_formula_and_source(compliant_run):
    result, _ = compliant_run
    rules = result.analysis["hld_compliance"]["rules"]
    assert all(r["source_rule"] for r in rules.values())
    assert all(c["formula"] and not c["formula"].startswith("<") for r in rules.values() for c in r["clauses"])


MUTATIONS = [
    # Separation of functions: a DMZ interface placed in the internet zone.
    ("HLD_SEPARATION_OF_FUNCTIONS", "fail", [(":dDmz1 a :L3Interface ; rdfs:label \"s1\" ; :l3ManagedBy :osD ; :interfacePartOfZone :zDDmz", ":dDmz1 a :L3Interface ; rdfs:label \"s1\" ; :l3ManagedBy :osD ; :interfacePartOfZone :zDUntrust")], []),
    # The user firewall's ruleset toward the inter-firewall link accepts by
    # default: the edge firewall, the exit, polices what it passes.
    ("HLD_P1_DEFAULT_DENY", "pass", [default("rsUOut", "U-OUT", "accept")], []),
    # ... but not the edge firewall's own ruleset toward the DMZ.
    ("HLD_P1_DEFAULT_DENY", "fail", [default("rsDIn", "D-IN", "accept")], []),
    # Inter-population traffic accepted by default: DEFAULT_DENY's finding, the policy still exists.
    ("HLD_P1_DEFAULT_DENY", "fail", [default("rsUIntra", "U-INTRA", "accept")], []),
    ("HLD_P1_POPULATIONS_EXPLICIT", "pass", [default("rsUIntra", "U-INTRA", "accept")], []),
    # No policy at all between populations: the control does not exist.
    ("HLD_P1_POPULATIONS_EXPLICIT", "fail", [], [":polUIntra"]),
    # Broad permit between populations.
    ("HLD_P1_LEAST_PRIVILEGE_BROAD", "warn", [(':fw_flow "tcp" ; :fwDestinationPort :port443 ; :fw_order 10 ; :fwSourceAddress :aoV10', ':fw_flow "any" ; :fw_order 10 ; :fwSourceAddress :aoV10')], []),
    # DMZ -> users: one drop policy left on the path proves isolation.
    ("HLD_P1_DMZ_ISOLATED_FROM_USERS", "pass", [], [":polDBack"]),
    # No policy on either firewall: closed world, nothing accepts -> isolated.
    ("HLD_P1_DMZ_ISOLATED_FROM_USERS", "pass", [], [":polDBack", ":polUIn"]),
    # Accepting policies on both firewalls break isolation.
    ("HLD_P1_DMZ_ISOLATED_FROM_USERS", "fail", [default("rsDBack", "D-BACK", "accept"), default("rsUIn", "U-IN", "accept")], []),
    # The same gaps when the destination zones state their default.
    ("HLD_P1_DMZ_ISOLATED_FROM_USERS", "pass", [zone_default(ZU_TRUST, "drop"), zone_default(ZD_TRUST, "drop")], [":polDBack", ":polUIn"]),
    ("HLD_P1_DMZ_ISOLATED_FROM_USERS", "fail", [zone_default(ZU_TRUST, "accept"), zone_default(ZD_TRUST, "accept")], [":polDBack", ":polUIn"]),
    # A zone that accepts what no zone pair covers breaks default deny.
    ("HLD_P1_DEFAULT_DENY", "fail", [zone_default(ZD_TRUST, "accept")], []),
    # No DMZ-to-internet policy: the internet zone's default decides.
    ("HLD_DZF_DMZ_TO_INTERNET_EXPLICIT", "pass", [zone_default(ZD_UNTRUST, "drop")], [":polDOut"]),
    ("HLD_DZF_DMZ_TO_INTERNET_EXPLICIT", "fail", [zone_default(ZD_UNTRUST, "accept")], [":polDOut"]),
    # ... and without default the closed world refuses it.
    ("HLD_DZF_DMZ_TO_INTERNET_EXPLICIT", "pass", [], [":polDOut"]),
    # Management reachable from any source.
    ("HLD_P1_MGMT_CONTROLLED", "fail", [(':fwDestinationPort :port22 ; :fw_order 10 ; :fwSourceAddress :aoBastion ; :fwDestinationAddress :aoAny .\n:polUTrustMgmt', ':fwDestinationPort :port22 ; :fw_order 10 ; :fwSourceAddress :aoAny ; :fwDestinationAddress :aoAny .\n:polUTrustMgmt')], []),
    # The user firewall gets an address inside a DMZ subnet.
    ("HLD_RAT_SECURITY_ISOLATION", "fail", [(":aSMgmt a :L3Address", ":aUDmz a :L3Address ; :hasIpValue \"172.30.1.9\" ; :ipAttachedTo :uMgmt ; :ipBelongsToSubnet :snDmz1 .\n:aSMgmt a :L3Address")], []),
    # DHCP hands out a gateway that is not the user firewall.
    ("HLD_USF_DEFAULT_GATEWAY", "fail", [(":managesSubnet :snV10 ; :assignsDefaultGateway :aV10 ;", ":managesSubnet :snV10 ; :assignsDefaultGateway :aOther ;"), (":aIsp a :L3Address", ":aOther a :L3Address ; :hasIpValue \"10.1.10.254\" ; :ipBelongsToSubnet :snV10 .\n:aIsp a :L3Address")], []),
    # The switch routes between the two populations.
    ("HLD_USF_INTER_POP_ROUTING", "fail", [(":pS2 a :ForwardingL2 .", ":pS2 a :ForwardingL3 .\n:sV10 a :L3Interface ; :l3ManagedBy :osS ; :onVlan :vlan10 .\n:sV20 a :L3Interface ; :l3ManagedBy :osS ; :onVlan :vlan20 .\n:aSV10 a :L3Address ; :hasIpValue \"10.1.10.2\" ; :ipAttachedTo :sV10 ; :ipBelongsToSubnet :snV10 .\n:aSV20 a :L3Address ; :hasIpValue \"10.1.20.2\" ; :ipAttachedTo :sV20 ; :ipBelongsToSubnet :snV20 .")], []),
    # A single user host routed away from the user firewall: every host is checked.
    ("HLD_USF_INTER_POP_ROUTING", "fail", [(":rDU a :Route ;", ":snHost a :Subnet ; rdfs:label \"10.1.20.200/32\" .\n:rUH a :Route ; :routePartOfTable :rtU ; :routeTargetSubnet :snHost ; :routeNextHop :aDLink ; :routeExitInterface :uLink .\n:rDU a :Route ;")], []),
    # No default route on the user firewall: users never reach the internet.
    ("HLD_USF_INTERNET_GATEWAY", "fail", [], [":rU0"]),
    # QoS enforced on the edge firewall instead: none on the user firewall.
    ("HLD_USF_QOS", "fail", [(":qos1 a :QoSRule ; :activatedOnL3 :uV10 .", ":qos1 a :QoSRule ; :activatedOnL3 :dLink .")], []),
    # QoS on the edge firewall as well: allowed by the HLD, and not reported.
    ("HLD_USF_QOS", "pass", [(":qos1 a :QoSRule ; :activatedOnL3 :uV10 .", ":qos1 a :QoSRule ; :activatedOnL3 :uV10 .\n:qos2 a :QoSRule ; :activatedOnL3 :dLink .")], []),
    # NAT performed by the edge firewall, at the exit: as good.
    ("HLD_USF_NAT", "pass", [(":natOutboundInterface :uLink", ":natOutboundInterface :dWan")], []),
    # No NAT at all.
    ("HLD_USF_NAT", "fail", [], [":nat1"]),
    # A DMZ interface placed in the management zone mixes two domains.
    ("HLD_SEPARATION_OF_FUNCTIONS", "fail", [(":dDmz2 a :L3Interface ; rdfs:label \"s2\" ; :l3ManagedBy :osD ; :interfacePartOfZone :zDDmz", ":dDmz2 a :L3Interface ; rdfs:label \"s2\" ; :l3ManagedBy :osD ; :interfacePartOfZone :zDMgmt")], []),
    ("HLD_DZF_DMZ_TERMINATION", "pass", [(":dDmz2 a :L3Interface ; rdfs:label \"s2\" ; :l3ManagedBy :osD ; :interfacePartOfZone :zDDmz", ":dDmz2 a :L3Interface ; rdfs:label \"s2\" ; :l3ManagedBy :osD ; :interfacePartOfZone :zDMgmt")], []),
    # The inter-firewall link interface placed in the DMZ zone.
    ("HLD_DZF_DMZ_TERMINATION", "fail", [(":interfacePartOfZone :zDTrust ; :boundToL2 :l2DLink", ":interfacePartOfZone :zDDmz ; :boundToL2 :l2DLink")], []),
    # The switch routes inside a DMZ, beside the edge firewall.
    ("HLD_DZF_DMZ_TERMINATION", "fail", [(":pS2 a :ForwardingL2 .", ":pS2 a :ForwardingL3 .\n:sDmz a :L3Interface ; :l3ManagedBy :osS .\n:aSDmz a :L3Address ; :hasIpValue \"172.30.1.2\" ; :ipAttachedTo :sDmz ; :ipBelongsToSubnet :snDmz1 .")], []),
    # A second internet route on the user firewall.
    ("HLD_DZF_INTERNET_EDGE", "fail", [(":rDU a :Route ;", ":rUX a :Route ; :routePartOfTable :rtU ; :routeTargetSubnet :snWan ; :routeNextHop :aIsp ; :routeExitInterface :uLink .\n:rDU a :Route ;")], []),
    # No policy between the DMZs.
    ("HLD_DZF_INTER_DMZ_ENFORCEMENT", "fail", [], [":polDIntra"]),
    ("HLD_P1_DEFAULT_DENY", "fail", [default("rsDIntra", "D-INTRA", "accept")], []),
    ("HLD_DZF_INTER_DMZ_ENFORCEMENT", "pass", [default("rsDIntra", "D-INTRA", "accept")], []),
    # Two DMZ subnets carried by one interface.
    ("HLD_DZF_DEDICATED_DMZ_INTERFACE", "fail", [(':ipAttachedTo :dDmz2 ; :ipBelongsToSubnet :snDmz2', ':ipAttachedTo :dDmz1 ; :ipBelongsToSubnet :snDmz2')], []),
    # The edge firewall sends one user host to the ISP instead of back.
    ("HLD_DZF_INTER_FW_LINK", "fail", [(":rDU a :Route ;", ":snHost a :Subnet ; rdfs:label \"10.1.10.200/32\" .\n:rDH a :Route ; :routePartOfTable :rtD ; :routeTargetSubnet :snHost ; :routeNextHop :aIsp ; :routeExitInterface :dWan .\n:rDU a :Route ;")], []),
    # The inter-firewall cable is not declared: closed world, not cabled.
    ("HLD_DZF_INTER_FW_LINK", "fail", [(":belongsTo :fwU ; :isWiredTo :l1DLink", ":belongsTo :fwU"), (":belongsTo :fwD ; :isWiredTo :l1ULink", ":belongsTo :fwD")], []),
    # An internet interface inside the management zone mixes two domains.
    ("HLD_SEPARATION_OF_FUNCTIONS", "fail", [(":interfacePartOfZone :zDUntrust .", ":interfacePartOfZone :zDMgmt .")], []),
    ("HLD_DZF_MGMT_INTERFACE", "pass", [(":interfacePartOfZone :zDUntrust .", ":interfacePartOfZone :zDMgmt .")], []),
    # The inter-firewall link interface inside the management zone.
    ("HLD_DZF_MGMT_INTERFACE", "fail", [(":interfacePartOfZone :zDTrust ; :boundToL2 :l2DLink", ":interfacePartOfZone :zDMgmt ; :boundToL2 :l2DLink")], []),
    # The user firewall lets everything out: the edge firewall still refuses part of it.
    ("HLD_DZF_USER_TO_DMZ_BOTH_FW", "pass", [default("rsUOut", "U-OUT", "accept")], [":fwUOut10"]),
    # The edge firewall lets every user packet into the DMZ: nothing controls it at the exit.
    ("HLD_DZF_USER_TO_DMZ_BOTH_FW", "fail", [default("rsDIn", "D-IN", "accept")], [":fwDIn10"]),
    # DMZ to internet accepted by default.
    ("HLD_P1_DEFAULT_DENY", "fail", [default("rsDOut", "D-OUT", "accept")], []),
    # DNS only referenced (no ARP entry, no interface): closed world, absent.
    ("HLD_LAN_DNS_PRESENT", "fail", [(":arpU a :ARPTable ; :hasARPEntry :arpDns .", ":arpU a :ARPTable .")], []),
    # DNS handed out lies outside the user network.
    ("HLD_LAN_DNS_PRESENT", "fail", [(':dhcp_dns_server "10.1.10.53" .\n:pool20', ':dhcp_dns_server "172.30.1.53" .\n:pool20'), (':dhcp_dns_server "10.1.10.53" .\n:svcU', ':dhcp_dns_server "172.30.1.53" .\n:svcU')], []),
    # One population subnet without DHCP.
    ("HLD_LAN_DHCP_ENABLED", "fail", [(":managesPool :pool10, :pool20 .", ":managesPool :pool10 .")], []),
    # The subnet of the DNS server keeps a pool no service serves: DHCP was meant to run.
    ("HLD_LAN_DHCP_ENABLED", "fail", [(":managesPool :pool10, :pool20 .", ":managesPool :pool20 .")], []),
    # ... without any pool, and with a server addressed in it, it is a server subnet: reported, not failed.
    ("HLD_LAN_DHCP_ENABLED", "warn", [(":managesPool :pool10, :pool20 .", ":managesPool :pool20 ."),
                                      (":pS2 a :ForwardingL2 .", ":pS2 a :ForwardingL2 .\n:srv a :PhysicalChassis ; rdfs:label \"srv\" .\n"
                                       ":osSrv a :VirtualMachine ; :hostedOn :srv .\n:iSrv a :L3Interface ; :l3ManagedBy :osSrv .\n"
                                       ":aSrv a :L3Address ; :hasIpValue \"10.1.10.53\" ; :ipAttachedTo :iSrv ; :ipBelongsToSubnet :snV10 .")],
     [":pool10"]),
    # ... without any pool and with nothing but the gateway in it: a user subnet left without DHCP.
    ("HLD_LAN_DHCP_ENABLED", "fail", [(":managesPool :pool10, :pool20 .", ":managesPool :pool20 .")], [":pool10"]),
]


def build(edits, removed) -> str:
    body = mutate(COMPLIANT, *edits)
    for subject in removed:
        body = without(body, subject)
    return body


@pytest.mark.parametrize(
    "rule_id, expected, edits, removed",
    MUTATIONS,
    ids=[f"{rule_id}-{expected}-{i}" for i, (rule_id, expected, _, _) in enumerate(MUTATIONS)],
)
def test_mutation_gives_the_targeted_rule_its_verdict(tmp_path: Path, rule_id: str, expected: str, edits, removed):
    _, run = fol(tmp_path, build(edits, removed), only={rule_id})
    assert run.records[rule_id].status == expected, messages(run, rule_id)


def test_kg_without_firewall_makes_hld_rules_not_applicable(tmp_path: Path):
    body = """
:c1 a :PhysicalChassis ; rdfs:label "a" .
:p1 a :L1Interface ; :belongsTo :c1 .
"""
    _, run = fol(tmp_path, body)
    assert {s for rid, s in statuses(run).items() if rid.startswith("HLD_")} == {"info"}


# One chassis for both firewall functions: fw terminates the population VLAN,
# holds the DMZ and the internet route, and reaches a remote site through a
# router behind a /31. The unaddressed switch keeps the /31 from being the
# management network (a subnet every chassis has an address in).
COLLAPSED = """
:fw a :PhysicalChassis ; rdfs:label "fw" .
:rtr a :PhysicalChassis ; rdfs:label "rtr" .
:sw a :PhysicalChassis ; rdfs:label "sw" .
:os a :VirtualMachine ; :hostedOn :fw ; :runsNetworkProcess :p3, :pf .
:osR a :VirtualMachine ; :hostedOn :rtr ; :runsNetworkProcess :pR3 .
:p3 a :ForwardingL3 . :pf a :TrafficFiltering . :pR3 a :ForwardingL3 .

:vlan10 a :VLANid ; rdfs:label "10" ; :vlanNumber 10 .
:iV10 a :L3Interface ; rdfs:label "v10" ; :l3ManagedBy :os ; :onVlan :vlan10 ; :interfacePartOfZone :zTrust .
:iDmz a :L3Interface ; rdfs:label "s1" ; :l3ManagedBy :os ; :interfacePartOfZone :zDmz .
:iWan a :L3Interface ; rdfs:label "wan0" ; :l3ManagedBy :os ; :interfacePartOfZone :zUntrust .
:iSite a :L3Interface ; rdfs:label "site" ; :l3ManagedBy :os ; :interfacePartOfZone :zSite .
:iR a :L3Interface ; rdfs:label "up" ; :l3ManagedBy :osR .

:snV10 a :Subnet ; rdfs:label "10.1.10.0/24" .
:snDmz a :Subnet ; rdfs:label "172.30.1.0/24" .
:snWan a :Subnet ; rdfs:label "203.0.113.0/30" .
:snSite a :Subnet ; rdfs:label "10.255.254.0/31" .
:snRemote a :Subnet ; rdfs:label "10.2.0.0/24" .
:snDefault a :Subnet ; rdfs:label "0.0.0.0/0" .

:aV10 a :L3Address ; rdfs:label "10.1.10.1" ; :hasIpValue "10.1.10.1" ; :ipAttachedTo :iV10 ; :ipBelongsToSubnet :snV10 .
:aDmz a :L3Address ; rdfs:label "172.30.1.1" ; :hasIpValue "172.30.1.1" ; :ipAttachedTo :iDmz ; :ipBelongsToSubnet :snDmz .
:aWan a :L3Address ; rdfs:label "203.0.113.2" ; :hasIpValue "203.0.113.2" ; :ipAttachedTo :iWan ; :ipBelongsToSubnet :snWan .
:aIsp a :L3Address ; rdfs:label "203.0.113.1" ; :hasIpValue "203.0.113.1" ; :ipBelongsToSubnet :snWan .
:aSite a :L3Address ; rdfs:label "10.255.254.0" ; :hasIpValue "10.255.254.0" ; :ipAttachedTo :iSite ; :ipBelongsToSubnet :snSite .
:aR a :L3Address ; rdfs:label "10.255.254.1" ; :hasIpValue "10.255.254.1" ; :ipAttachedTo :iR ; :ipBelongsToSubnet :snSite .

:rt a :Routing_Table ; :routingConfiguredOn :os .
:r0 a :Route ; :routePartOfTable :rt ; :routeTargetSubnet :snDefault ; :routeNextHop :aIsp ; :routeExitInterface :iWan .
:rSite a :Route ; :routePartOfTable :rt ; :routeTargetSubnet :snRemote ; :routeNextHop :aR ; :routeExitInterface :iSite .

:zTrust a :SecurityZone ; rdfs:label "inside" ; :zoneOnDevice :os .
:zDmz a :SecurityZone ; rdfs:label "services" ; :zoneOnDevice :os .
:zUntrust a :SecurityZone ; rdfs:label "wan" ; :zoneOnDevice :os .
:zSite a :SecurityZone ; rdfs:label "branch" ; :zoneOnDevice :os .
:zLocal a :SecurityZone ; rdfs:label "self" ; :zoneOnDevice :os .

:aoAny a :AddressObject ; :addr_prefix "0.0.0.0/0" .
:port80 a :PortObject ; :port_spec "80" .
:polIn a :ZonePairPolicy ; :policyFromZone :zTrust ; :policyToZone :zDmz ; :policyUsesRuleset :rsIn .
:rsIn a :FirewallRuleset ; rdfs:label "IN" ; :rulesetDefaultAction "drop" .
:fwIn10 a :FirewallRule ; rdfs:label "IN-10" ; :ruleInRuleset :rsIn ;
    :fw_action "accept" ; :fw_flow "tcp" ; :fwDestinationPort :port80 ; :fw_order 10 ; :fwSourceAddress :aoAny ; :fwDestinationAddress :aoAny .
"""
COLLAPSED_RULES = {"HLD_RAT_SECURITY_ISOLATION", "HLD_DZF_INTER_FW_LINK", "HLD_DZF_DMZ_TERMINATION",
                   "HLD_DZF_USER_TO_DMZ_BOTH_FW"}


def test_one_chassis_for_both_functions(tmp_path: Path):
    _, run = fol(tmp_path, COLLAPSED, only=COLLAPSED_RULES)
    roles = run.roles
    assert roles["user_services_firewall"] == roles["dmz_internet_firewall"] == "fw"
    # The /31 carries the next hop of the route to the remote site: a transit link, not a DMZ.
    assert roles["dmz_subnets"] == ["172.30.1.0/24"]
    # The rules relating two firewalls do not apply, the others read for the one firewall.
    assert statuses(run) == {
        "HLD_RAT_SECURITY_ISOLATION": "info",
        "HLD_DZF_INTER_FW_LINK": "info",
        "HLD_DZF_DMZ_TERMINATION": "pass",
        "HLD_DZF_USER_TO_DMZ_BOTH_FW": "pass",
    }
    assert "one chassis (fw)" in run.records["HLD_DZF_INTER_FW_LINK"].reason


def test_a_router_in_a_subnet_without_transit_route_is_a_dmz_bypass(tmp_path: Path):
    # Without the route through it, the /31 is one more subnet of the firewall,
    # so a DMZ, and the router in it routes a DMZ beside the firewall.
    _, run = fol(tmp_path, without(COLLAPSED, ":rSite"), only={"HLD_DZF_DMZ_TERMINATION"})
    assert sorted(run.roles["dmz_subnets"]) == ["10.255.254.0/31", "172.30.1.0/24"]
    assert run.records["HLD_DZF_DMZ_TERMINATION"].status == "fail"
    assert messages(run, "HLD_DZF_DMZ_TERMINATION") == ["DMZ subnet 10.255.254.0/31 is also routed by rtr, bypassing the DMZ/Internet firewall."]


def test_one_firewall_that_refuses_nothing_controls_no_user_to_dmz_flow(tmp_path: Path):
    body = without(mutate(COLLAPSED, default("rsIn", "IN", "accept")), ":fwIn10")
    _, run = fol(tmp_path, body, only={"HLD_DZF_USER_TO_DMZ_BOTH_FW"})
    assert run.records["HLD_DZF_USER_TO_DMZ_BOTH_FW"].status == "fail"
    assert all(m.endswith("so the DMZ/Internet firewall does not control the flow.") for m in messages(run, "HLD_DZF_USER_TO_DMZ_BOTH_FW"))


def test_dhcp_dns_reachability_follows_the_crossed_policy(tmp_path: Path):
    # Users of VLAN 20 reach the LAN DNS through U-INTRA-20 (udp/53).
    _, ok = fol(tmp_path / "ok", COMPLIANT, only={"DHCP_DNS_UNREACHABLE"})
    assert ok.records["DHCP_DNS_UNREACHABLE"].status == "pass"
    # Without that rule, U-INTRA drops every udp/53 packet from VLAN 20.
    _, blocked = fol(tmp_path / "blocked", without(COMPLIANT, ":fwUIntra20"), only={"DHCP_DNS_UNREACHABLE"})
    assert blocked.records["DHCP_DNS_UNREACHABLE"].status == "fail"
    assert any("10.1.20.0/24" in m for m in messages(blocked, "DHCP_DNS_UNREACHABLE"))


def test_missing_default_action_is_a_refusal_in_the_closed_world(tmp_path: Path):
    body = mutate(COMPLIANT, (':rsDIn a :FirewallRuleset ; rdfs:label "D-IN" ; :rulesetDefaultAction "drop" .', ':rsDIn a :FirewallRuleset ; rdfs:label "D-IN" .'))
    _, run = fol(tmp_path, body, only={"HLD_P1_DEFAULT_DENY", "HLD_DZF_USER_TO_DMZ_BOTH_FW"})
    # No stated default deny: least privilege by default is not shown.
    assert run.records["HLD_P1_DEFAULT_DENY"].status == "fail"
    # ... but the missing default refuses unmatched packets: the edge firewall still refuses part of the traffic.
    assert run.records["HLD_DZF_USER_TO_DMZ_BOTH_FW"].status == "pass"


# --------------------------------------------------------------------------- #
# Flow rules: every address of a subnet, NAT applied
# --------------------------------------------------------------------------- #
# fw-edge drops 10.1.10.0/30, which holds the first free host of 10.1.10.0/24.
DISCARD_FIRST_HOSTS = (
    ":rDU a :Route ;",
    ':snHole a :Subnet ; rdfs:label "10.1.10.0/30" .\n'
    ':rDX a :Route ; :routePartOfTable :rtD ; :routeTargetSubnet :snHole ; :routeDiscard true .\n:rDU a :Route ;',
)


def test_dmz_isolation_covers_addresses_a_representative_would_miss(tmp_path: Path):
    # Both firewalls accept DMZ-to-user traffic by default. The first free host
    # of 10.1.10.0/24 is discarded on fw-edge, but the rest of the subnet is not.
    body = mutate(COMPLIANT, DISCARD_FIRST_HOSTS, default("rsDBack", "D-BACK", "accept"), default("rsUIn", "U-IN", "accept"))
    _, run = fol(tmp_path, body, only={"HLD_P1_DMZ_ISOLATED_FROM_USERS"})
    found = messages(run, "HLD_P1_DMZ_ISOLATED_FROM_USERS")
    assert run.records["HLD_P1_DMZ_ISOLATED_FROM_USERS"].status == "fail"
    assert any("172.30.1.0/24->10.1.10.0/24" in m for m in found)
    assert any("172.30.2.0/24->10.1.10.0/24" in m for m in found)
    # The witness packets avoid the discarded hosts.
    for cx in run.records["HLD_P1_DMZ_ISOLATED_FROM_USERS"].outcomes[0].witnesses:
        assert cx.packet["destination_ip"] not in {"10.1.10.1", "10.1.10.2", "10.1.10.3"}


# fw-edge accepts user-to-DMZ traffic by default and drops only tcp/80 from user addresses.
EDGE_DROPS_USER_SOURCES = (
    default("rsDIn", "D-IN", "accept"),
    (':fw_action "accept" ; :fw_flow "tcp" ; :fwDestinationPort :port80 ; :fw_order 10 ; :fwSourceAddress :aoAny',
     ':fw_action "drop" ; :fw_flow "tcp" ; :fwDestinationPort :port80 ; :fw_order 10 ; :fwSourceAddress :aoUsers'),
)


def test_edge_firewall_is_judged_on_the_translated_source(tmp_path: Path):
    # fw-user masquerades users behind 10.9.9.2, so fw-edge never sees a user address.
    _, run = fol(tmp_path, mutate(COMPLIANT, *EDGE_DROPS_USER_SOURCES), only={"HLD_DZF_USER_TO_DMZ_BOTH_FW"})
    assert run.records["HLD_DZF_USER_TO_DMZ_BOTH_FW"].status == "fail"
    assert any(m.startswith("fwD only relays user-to-DMZ traffic") for m in messages(run, "HLD_DZF_USER_TO_DMZ_BOTH_FW"))


def test_without_nat_the_same_edge_rule_refuses_user_traffic(tmp_path: Path):
    body = without(mutate(COMPLIANT, *EDGE_DROPS_USER_SOURCES), ":nat1")
    _, run = fol(tmp_path, body, only={"HLD_DZF_USER_TO_DMZ_BOTH_FW"})
    assert run.records["HLD_DZF_USER_TO_DMZ_BOTH_FW"].status == "pass"


# --------------------------------------------------------------------------- #
# The generated KG (containerlab2kg/data/knowledge_graph)
# --------------------------------------------------------------------------- #
# Where the previous engine concluded, the verdicts are the same; its UNKNOWNs
# are decided by the closed world (SEMANTICS.md §5): DHCP_DNS_UNREACHABLE and
# HLD_DZF_INTER_FW_LINK fail (no policy for DMZ-to-DMZ traffic, no cable
# between the firewalls), the uncabled ports and the VLANs they split are
# warnings, and the separation rules and the default gateway hold. VLAN 130,
# which holds the LAN resolver and has no pool, is a server subnet (warning).
# firewall-interne's default-accept TRUST-TRANSIT and the users' NAT on
# firewall-DMZ-internet are judged at the exit, which polices and translates.
REAL_KG_VERDICTS = {
    "DP_EXPLICIT_TOPOLOGY_INCOMPLETE": "warn",
    "DP_FORWARDING_LOOP": "pass",
    "DHCP_DNS_UNREACHABLE": "fail",
    "FW_ANY_ANY_PERMIT": "pass",
    "FW_POLICY_CONFLICT": "pass",
    "FW_RULE_SHADOWED": "pass",
    "FW_FIRST_MATCH_CONFLICT": "pass",
    "FW_ORDER_DEPENDENT": "pass",
    "DP_SINGLE_FAILURE": "warn",
    "DP_VLAN_DISCONTINUITY": "warn",
    "IP_DUPLICATE_ASSIGNMENT": "pass",
    "HLD_SEPARATION_OF_FUNCTIONS": "pass",
    "HLD_P1_DEFAULT_DENY": "pass",
    "HLD_P1_POPULATIONS_EXPLICIT": "pass",
    "HLD_P1_LEAST_PRIVILEGE_BROAD": "warn",
    "HLD_P1_PERMITS_ENFORCED": "pass",
    "HLD_P1_DMZ_ISOLATED_FROM_USERS": "pass",
    "HLD_P1_MGMT_CONTROLLED": "fail",
    "HLD_RAT_SECURITY_ISOLATION": "pass",
    "HLD_USF_DEFAULT_GATEWAY": "pass",
    "HLD_USF_INTER_POP_ROUTING": "pass",
    "HLD_USF_INTERNET_GATEWAY": "pass",
    "HLD_USF_QOS": "pass",
    "HLD_USF_NAT": "pass",
    "HLD_DZF_DMZ_TERMINATION": "pass",
    "HLD_DZF_INTERNET_EDGE": "pass",
    "HLD_DZF_INTER_DMZ_ENFORCEMENT": "fail",
    "HLD_DZF_DEDICATED_DMZ_INTERFACE": "pass",
    "HLD_DZF_INTER_FW_LINK": "fail",
    "HLD_DZF_MGMT_INTERFACE": "pass",
    "HLD_DZF_USER_TO_DMZ_BOTH_FW": "pass",
    "HLD_DZF_DMZ_TO_INTERNET_EXPLICIT": "pass",
    "HLD_LAN_DNS_PRESENT": "pass",
    "HLD_LAN_DHCP_ENABLED": "warn",
}


@requires_kg
def test_generated_kg_verdicts_and_roles():
    from fol_fixtures import CURRENT_KG
    from kgfv.logic.run import verify_kg
    from kgfv.model import ValidationResult

    run = verify_kg(CURRENT_KG, ValidationResult(), explain=False)
    assert run.consistent and not run.horn_violations and not run.violations
    roles = run.roles
    assert roles["user_services_firewall"] == "PhysicalChassis_firewall-interne"
    assert roles["dmz_internet_firewall"] == "PhysicalChassis_firewall-DMZ-internet"
    assert roles["population_subnets"] == [f"10.0.{n}.0/24" for n in range(5)]
    assert roles["management_subnets"] == ["172.20.20.0/24"]
    assert roles["inter_firewall_subnets"] == ["10.255.255.0/30"]
    assert roles["dmz_subnets"] == ["172.16.1.0/24", "172.16.2.0/24", "172.16.3.0/24"]
    assert roles["path_bound"] == 7
    assert statuses(run) == REAL_KG_VERDICTS
    # firewall-interne relays user-to-DMZ traffic without refusing any of it;
    # firewall-DMZ-internet, the exit, refuses part of it.
    assert clause_status(run, "HLD_DZF_USER_TO_DMZ_BOTH_FW")["dmz-firewall-refuses"] == "pass"
