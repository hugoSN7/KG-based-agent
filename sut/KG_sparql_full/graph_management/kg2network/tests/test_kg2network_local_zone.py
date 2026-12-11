"""A zone the graph shows without a member: running-state evidence vouches for it.

The campus firewalls carry a LOCAL zone (`set firewall zone LOCAL local-zone`), which has
no interface, and a MGMT zone whose only interface is the management port the graph
leaves out. Both are bound to other zones. The graph holds them as member-less
SecurityZones, and every projection of the firewall's zone policy refused their pairs as
malformed occupants, so no apply touching that policy could be sent (E19
zone_policy_enforcement m1, m3).
"""
from __future__ import annotations

import sys
from pathlib import Path

from rdflib import Graph

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from sut.KG_sparql_full.graph_management.kg2network import GraphContext, diff  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.application_evidence import vyos_native_zones  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.application_reconcile import (  # noqa: E402
    ApplicationNativeEvidence,
    VyOSZonePairSeat,
    VyOSZonePairValue,
    project_applications,
    reconcile_applications,
)
from sut.KG_sparql_full.graph_management.kg2network.model import Plan  # noqa: E402
from sut.KG_sparql_full.graph_management.kg2network.tests.test_kg2network_application_reconcile import (  # noqa: E402
    PREFIXES,
    _pair,
    _vyos_device,
)

MEMBERLESS_ZONES = """
:SecurityZone_fw_LOCAL a :SecurityZone, owl:NamedIndividual ;
    rdfs:label "LOCAL"@en ; :factKind "configuration" ; :zoneDefaultAction "drop" ;
    :zoneOnDevice :OS_fw .
:SecurityZone_fw_MGMT a :SecurityZone, owl:NamedIndividual ;
    rdfs:label "MGMT"@en ; :factKind "configuration" ; :zoneDefaultAction "drop" ;
    :zoneOnDevice :OS_fw .
"""
BASE = PREFIXES + _vyos_device("fw") + MEMBERLESS_ZONES
TO_LOCAL = _pair("ZonePairPolicy_fw_A_LOCAL", "fw", to_ref=":SecurityZone_fw_LOCAL")
LOCAL_TO_MGMT = _pair("ZonePairPolicy_fw_LOCAL_MGMT", "fw", from_ref=":SecurityZone_fw_LOCAL",
                      to_ref=":SecurityZone_fw_MGMT")
KINDS = {"fw": "vyos"}
NATIVE = {"fw": {"LOCAL", "MGMT"}}


def _contexts(before: str, after: str, native_zones=None):
    old = Graph().parse(data=before, format="turtle")
    new = Graph().parse(data=after, format="turtle")
    return (old, new, GraphContext(old, kinds=KINDS, native_zones=native_zones),
            GraphContext(new, kinds=KINDS, native_zones=native_zones))


def _why(result) -> str:
    return "\n".join(item.why for item in result.unrepresentable)


def test_a_local_zone_pair_without_evidence_stays_refused():
    old, new, old_ctx, new_ctx = _contexts(BASE, BASE + TO_LOCAL)

    result = reconcile_applications(diff(old, new), old_ctx, new_ctx, evidence=None)

    assert result.mutations == [] and result.commits == []
    assert "to zone 'LOCAL' on fw has no valid target-local native interface member" in _why(result)


def test_a_local_zone_pair_with_evidence_compiles_to_its_binding():
    old, new, old_ctx, new_ctx = _contexts(BASE, BASE + TO_LOCAL, NATIVE)
    vacant = ApplicationNativeEvidence(vyos_zone_pairs={VyOSZonePairSeat("fw", "LOCAL", "A"): None})

    result = reconcile_applications(diff(old, new), old_ctx, new_ctx, evidence=vacant)

    assert result.unrepresentable == []
    plan = Plan(mutations=list(result.mutations), commits=list(result.commits), target_kinds=dict(KINDS))
    change = plan.to_ani()["changes"][0]
    assert change["commands"] == ["set firewall zone LOCAL from A firewall name GUARD"]
    assert change["rollback_commands"] == ["delete firewall zone LOCAL from A"]


def test_standing_local_and_mgmt_pairs_no_longer_block_an_edit_elsewhere():
    """The E19 failure, and the one the lab then showed: an edit elsewhere in the zone
    policy was refused because the complete projection met the LOCAL and MGMT pairs
    the firewall already had."""
    standing = BASE + TO_LOCAL + LOCAL_TO_MGMT
    edited = standing + _pair("ZonePairPolicy_fw_A_B", "fw")
    evidence = ApplicationNativeEvidence(vyos_zone_pairs={
        VyOSZonePairSeat("fw", "LOCAL", "A"): VyOSZonePairValue("GUARD"),
        VyOSZonePairSeat("fw", "MGMT", "LOCAL"): VyOSZonePairValue("GUARD"),
        VyOSZonePairSeat("fw", "B", "A"): None,
    })

    old, new, before, after = _contexts(standing, edited)
    refused = reconcile_applications(diff(old, new), before, after, evidence=evidence)
    old, new, before, after = _contexts(standing, edited, {"fw": {"LOCAL"}})
    mgmt_unknown = reconcile_applications(diff(old, new), before, after, evidence=evidence)
    old, new, before, after = _contexts(standing, edited, NATIVE)
    compiled = reconcile_applications(diff(old, new), before, after, evidence=evidence)

    assert refused.mutations == [] and refused.commits == []
    assert "malformed occupant :ZonePairPolicy_fw_A_LOCAL" in _why(refused)
    assert mgmt_unknown.mutations == [] and mgmt_unknown.commits == []
    assert "malformed occupant :ZonePairPolicy_fw_LOCAL_MGMT" in _why(mgmt_unknown)
    assert compiled.unrepresentable == []
    plan = Plan(mutations=list(compiled.mutations), commits=list(compiled.commits),
                target_kinds=dict(KINDS))
    assert [change["commands"] for change in plan.to_ani()["changes"]] == [
        ["set firewall zone B from A firewall name GUARD"]]
    seats = {record.seat for record in project_applications(after).records.values()}
    assert {VyOSZonePairSeat("fw", "LOCAL", "A"), VyOSZonePairSeat("fw", "MGMT", "LOCAL")} <= seats


def test_native_zones_are_read_from_the_running_configuration():
    device_data = {
        "fw": {"running": {"data": {"firewall": {"zone": {
            "LOCAL": {"default-action": "drop", "from": {"DMZ": {"firewall": {"name": "DMZ-LOCAL"}}},
                      "local-zone": {}},
            "MGMT": {"default-action": "drop", "interface": ["eth0"]},
            "DMZ": {"default-action": "drop", "interface": "eth3"},
            "EMPTY": {"default-action": "drop"},
        }}}}},
        "leaf": {"running": {"data": {"interface": {}}}},
        "broken": {"running": None},
    }

    assert vyos_native_zones(device_data) == {"fw": frozenset({"LOCAL", "MGMT", "DMZ"})}
    assert vyos_native_zones(None) == {}
