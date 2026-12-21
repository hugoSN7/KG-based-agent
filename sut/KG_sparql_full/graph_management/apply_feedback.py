"""What a refused `apply_graph_to_network` tells the model: which of its edits, and what is wrong with it.

The compiler (`kg2network`) refuses a difference by name: an `Unrepresentable` with the node and a reason written
for whoever maintains the compiler ("native admin seat", "preimage"). This module states each problem in the
graph's terms, beside the model's own edit of the node, and files it under a kind the record counts
(`apply_call_record`). It says what is wrong, never what to do instead: ported from ibn-agentic-ai-eval's
`apply_feedback` as its v2 subject keeps it (`kg_constraint_agentic_ai_v2.refusals`), the problem without the
correction, in baseV2 terms (`:interfaceAddress` and `:interfaceInSubnet` for an address, `:Device` for a device).

Each rule matches one family of the compiler's reasons by a fragment its source writes literally (`anchor`):
`tests/test_apply_feedback.py` fails when the compiler's wording moves away from a rule. A reason no rule knows is
passed through as an `unclassified` problem, in the compiler's own words.

Nothing here may break the apply: the caller falls back to the compiler's own message when it raises.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Callable, Iterable

from .kg2network.model import ChangeKind
from .kg2network.registry import METADATA, UNSUPPORTED, role_of

NS = "http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#"

#: The edited graph is incomplete or inconsistent.
GRAPH_ERROR = "graph_error"
#: The compiler writes no command for this edit.
UNSUPPORTED_EDIT = "unsupported_edit"
#: The change cannot reach the device through the graph, whatever the edit: outside the compiler's scope
#: (kg2network/README.md, "What is refused").
NOT_EXPRESSIBLE = "not_expressible"
#: The device no longer matches the graph the apply compares with.
DEVICE_CHANGED = "device_changed"
#: Nothing wrong with this node: it waits on another problem.
BLOCKED = "blocked"
#: A reason no rule knows, in the compiler's words.
UNCLASSIFIED = "unclassified"
#: The device already holds the edit.
ALREADY_ON_DEVICE = "already_on_device"
#: An edit of a fact no device configuration carries.
NOT_CONFIGURATION = "not_configuration"
#: An edit that compiled to nothing for a reason the compiler does not report.
NO_COMMAND = "no_command"

#: What became of one apply call, as the record files it (`graph_apply`).
APPLY_OUTCOMES = (
    "applied",            # sent, and every change confirmed by the platform
    "device_failed",      # sent, and the platform reported a failure (compensated when it could be)
    "previewed",          # a dry run that compiled
    "compiler_refused",   # the compiler refused the edits: `kinds` says why
    "nothing_new",        # the edited graph differs from the graph it started from in no configuration fact
    "not_edited",         # no write was kept on the graph it started from, or none since a device failed the same
    "already_applied",    # every application the episode allows was made
    "not_validated",      # no execute_validation since the last application that changed the network
    "not_rebuilt",        # the graph is not yet, or could not be, rebuilt from the devices after an application
    "no_graph",           # no graph was loaded to apply
    "evidence_failed",    # the devices could not be read just before the compilation
    "ani_refused",        # the ANI refused the transaction before any device saw it (its interaction limit)
    "after_submission",   # called after submit_result: nothing was compiled
    "error",              # the graphs could not be read whole, or the plan is no legal ANI payload
)

#: The order problems are listed in: the graph's own errors first, the consequences of other problems last.
KIND_ORDER = (GRAPH_ERROR, UNSUPPORTED_EDIT, NOT_EXPRESSIBLE, DEVICE_CHANGED, ALREADY_ON_DEVICE, NOT_CONFIGURATION,
              NO_COMMAND, UNCLASSIFIED, BLOCKED)

#: Classes the network itself provides: the compiler never creates or deletes a node of one.
NETWORK_CLASSES = frozenset({":Device", ":PhysicalChassis", ":L1Interface", ":L2Interface", ":L3Interface"})

#: Why the compiler writes nothing for a predicate a model may edit (registry: UNSUPPORTED, or no entry).
PREDICATE_REASON = {
    ":isWiredTo": "it records a cable, and no command moves a cable",
    ":routeExitInterface": "the exit interface of a route is derived from its next hop",
    ":routeMetric": "a static route is written without a metric",
    ":routePreference": "a static route is written without a preference",
    ":hasShapingRateL2": "the circuit rate of the shaper is fixed",
    ":dhcp_range_low": "the compiler writes no DHCP range",
    ":dhcp_range_high": "the compiler writes no DHCP range",
}

#: What the graph the apply compares with is, as a problem names it: built before the first turn, or rebuilt from the
#: devices after the last application that changed the network (the apply tool's description says which).
REFERENCE = "the graph you started from"


def short(text: Any) -> str:
    """IRIs written the way the graph's answers name them (`:Local`)."""
    return str(text).replace(NS, ":")


def _shown(values: Iterable[str]) -> Any:
    shown = [short(value) for value in values]
    if not shown:
        return None
    return shown[0] if len(shown) == 1 else shown


def _quoted(values: Iterable[str]) -> str:
    shown = [short(value) for value in values]
    return ", ".join(value if value.startswith(":") else f"'{value}'" for value in shown) if shown else "nothing"


def _classes(classes: Iterable[str]) -> list[str]:
    return sorted(cls for cls in classes if str(cls).startswith(":"))


def describe_edit(change: Any) -> dict[str, Any] | None:
    """What the model did to one node, as the delta between the two graphs shows it; None for a node the delta lists
    without an edit of its own (a referrer the diff re-renders)."""
    if change is None:
        return None
    subject = change.subject
    entry: dict[str, Any] = {"node": short(subject.iri), "class": _classes(subject.classes),
                             "change": change.kind.value}
    if change.kind is ChangeKind.MODIFIED:
        changed = sorted(change.changed_predicates)
        if not changed:
            return None
        entry["changed"] = {short(key): {"was": _shown(change.before.properties.get(key, ())),
                                         "now": _shown(change.after.properties.get(key, ()))}
                            for key in changed}
    elif change.kind is ChangeKind.ADDED:
        entry["facts"] = {short(key): _shown(values) for key, values in sorted(change.after.properties.items())}
    return entry


@dataclass
class Case:
    """One refusal reason, the nodes that share it, and the model's changes it may look up."""

    nodes: list[str]
    match: re.Match[str]
    changes: dict[str, Any]

    @property
    def node(self) -> str:
        return self.nodes[0]

    def group(self, name: str) -> str:
        return short(self.match.group(name))

    def change(self, node: str | None = None) -> Any:
        return self.changes.get(node or self.node)

    def classes(self, node: str | None = None) -> list[str]:
        change = self.change(node)
        return _classes(change.subject.classes) if change else []

    def now(self, predicate: str, node: str | None = None) -> list[str]:
        change = self.change(node)
        if change is None or change.after is None:
            return []
        return [short(value) for value in change.after.properties.get(predicate, ())]


def _nodes(case: Case) -> str:
    return ", ".join(case.nodes[:4]) + (" ..." if len(case.nodes) > 4 else "")


def _predicates(text: str) -> list[str]:
    return [name.strip() for name in short(text).split(",") if name.strip()]


_RECORD = re.compile(r"(?P<name>\w+)\((?P<fields>[^()]*)\)")


def plain(text: str) -> str:
    """The compiler's record reprs read out: `RuleSeat(target='firewall', ruleset='TRUST-DMZ', order=10)` becomes
    `rule 10 of ruleset TRUST-DMZ on firewall`, any other record its fields."""
    def render(match: re.Match[str]) -> str:
        fields = dict(re.findall(r"(\w+)='?([^',]*)'?", match.group("fields")))
        if match.group("name") == "RuleSeat" and {"target", "ruleset", "order"} <= set(fields):
            return f"rule {fields['order']} of ruleset {fields['ruleset']} on {fields['target']}"
        return ", ".join(f"{key} {value}" for key, value in fields.items())
    return _RECORD.sub(render, short(text))


def reason_for(predicate: str) -> str:
    return PREDICATE_REASON.get(predicate, "the compiler writes no command for it")


# -- the statements, one per family of reasons the compiler's words do not state well -------------------------------

def _admin_conflict(case: Case) -> str:
    owners = _predicates(case.match.group("owners"))
    values = "; ".join(f"{owner} {_quoted(case.now(':interfaceAdminStatus', owner))}" for owner in owners)
    return (f"These are the layers of one interface, {case.group('seat')} on {case.group('device')}, and they "
            f"disagree on :interfaceAdminStatus ({values}).")


def _unsupported_modified(case: Case) -> str:
    reasons = "; ".join(f"{name}: {reason_for(name)}" for name in _predicates(case.match.group("predicates")))
    return f"The compiler writes nothing for this edit of {case.node} ({reasons})."


def _unsupported_alongside(case: Case) -> str:
    names = _predicates(case.match.group("predicates"))
    return f"The compiler would apply your other changes on {case.node} and drop {', '.join(names)}."


def _unsupported_added(case: Case) -> str:
    classes = [cls for cls in case.classes() if cls in NETWORK_CLASSES]
    if classes:
        return (f"The compiler does not create a {classes[0][1:]}: devices and interfaces come from the network, "
                f"and {case.node} is one you created.")
    names = _predicates(case.match.group("predicates"))
    reasons = "; ".join(f"{name}: {reason_for(name)}" for name in names)
    # "would create X without :attachTo" read as ":attachTo is missing" (the model added it again, campaign
    # test_full_sparql_kg-20261211T133209Z): the fact is there, and it is the one the compiler would drop.
    return (f"The compiler would create {case.node} and drop its {', '.join(names)}, which {case.node} holds "
            f"({reasons}).")


def _unsupported_removed(case: Case) -> str:
    cls = (case.classes() or [":node"])[0][1:]
    return f"The compiler cannot delete a {cls} as a whole, and {case.node} is one you deleted."


def _vlan_lifecycle(case: Case) -> str:
    return ("The compiler does not create, delete or renumber these VLANs, nor move a port into or out of a VLAN whose "
            f"creation or deletion it refuses: {_nodes(case)}. It creates or deletes a VLAN only with the ports that "
            "carry it, on switches that declare their own VLANs (Arista EOS) and on VyOS, where the VLAN is the vif "
            "of the port that carries it.")


def _interface_lifecycle(case: Case) -> str:
    return (f"The compiler does not create or delete interfaces, which come from the device: {_nodes(case)}. The one "
            "it creates is a VyOS vif, as its port's membership of the vif's VLAN (:trunkAllowedVlan on the port).")


def _local_route(case: Case) -> str:
    return (f"{case.group('node')} is a route the device installs itself, from an interface address, and you "
            f"changed its {case.group('predicate')}.")


def _gateway_off_link(case: Case) -> str:
    gateway, dev = case.match.group("gateway"), case.match.group("dev")
    return (f"{case.node} would reach {gateway} out of {dev}, which holds {case.match.group('held')}: {gateway} is "
            "in none of those subnets, so the device cannot reach it.")


def _next_hop_own_address(case: Case) -> str:
    hop, device = case.match.group("hop"), case.match.group("device")
    return (f"{hop} is {device}'s own address, on {case.match.group('iface')}: a route through it sends the "
            f"traffic back to {device}.")


def _next_hop_off_subnet(case: Case) -> str:
    hop, device = case.match.group("hop"), case.match.group("device")
    return (f"{hop} is on none of {device}'s subnets ({case.match.group('subnets')}), so {device} cannot reach it "
            "in one hop.")


def _preimage(case: Case) -> str:
    return (f"On the device, {plain(case.match.group('what'))} is {plain(case.match.group('observed'))}, while "
            f"{REFERENCE} says {plain(case.match.group('expected'))}: the compiler does not change a value it "
            "cannot restore exactly.")


def _seat_vacant(case: Case) -> str:
    return (f"The route for {case.match.group('prefix')} in {REFERENCE} is not on the device, so the apply cannot "
            "replace it.")


def _evidence_vacant(case: Case) -> str:
    return f"{plain(case.match.group('what'))} is not on the device, though {REFERENCE} has it."


def _route_occupied(case: Case) -> str:
    return (f"The device already has a different route for {case.match.group('prefix')} "
            f"({plain(case.match.group('occupant'))}), which {REFERENCE} does not have.")


def _seat_occupied(case: Case) -> str:
    return f"{plain(case.match.group('what'))} already exists on the device, unlike in {REFERENCE}."


def _filters_present(case: Case) -> str:
    return f"{case.match.group('where')} already has a classifier on the device, which {REFERENCE} does not have."


def _live_unknown(case: Case) -> str:
    return ("The current value of this setting could not be read on the device just before the apply, and the "
            "compiler does not change a value it cannot restore.")


def _live_neither(case: Case) -> str:
    return (f"The device holds a value that is neither the one in {REFERENCE} nor the one your graph states.")


def _group_content(case: Case) -> str:
    return (f"On {case.match.group('device')} the route for {case.match.group('prefix')} goes through next hops "
            f"{case.match.group('live')}, and the graph names only {case.match.group('named')}: a graph that "
            "leaves out some of a route's next hops reads like an edit that removes one, and the compiler does not "
            "choose.")


@dataclass(frozen=True)
class Rule:
    """One family of compiler reasons: how to recognise it, its kind, and the problem it states (the compiler's
    reason when `state` is None). `anchor` is a fragment the compiler's source writes literally."""

    name: str
    kind: str
    pattern: re.Pattern[str]
    anchor: str
    state: Callable[[Case], str] | None = None
    #: The reason does not name its node (a list of predicates), so two nodes refused in the same words are two
    #: problems.
    per_node: bool = False


def _rule(name: str, kind: str, pattern: str, anchor: str, state: Callable[[Case], str] | None = None, *,
          per_node: bool = False) -> Rule:
    return Rule(name, kind, re.compile(pattern), anchor, state, per_node)


#: First match wins, so the specific families come before the generic ones.
RULES: tuple[Rule, ...] = (
    _rule("withheld_ruleset", BLOCKED, r"application of ruleset '(?P<ruleset>[^']+)' on (?P<device>\S+) is withheld",
          "because that ruleset's firewall transaction failed"),
    _rule("withheld", BLOCKED, r"withheld because (?P<other>:\S+?) failed", "withheld because"),
    _rule("admin_conflict", GRAPH_ERROR,
          r"(?P<owners>:\S+(?:, :\S+)*) claim native admin seat (?P<seat>\S+) on (?P<device>\S+) with "
          r"conflicting values", "claim native admin seat", _admin_conflict),
    _rule("labels", GRAPH_ERROR, r"(?P<node>:\S+) states (?P<count>\d+) (?:literal )?labels", "labels; its native"),
    _rule("cardinality", GRAPH_ERROR,
          r"(?P<node>:\S+) states (?P<count>\d+) (?P<predicate>:\w+) (?:values|objects)",
          "values; exactly one is required"),
    _rule("count", GRAPH_ERROR, r"(?P<node>:\S+) states (?P<count>\d+) (?P<what>[^;:]+?)(?: values| objects)?;",
          "route protocols; one native"),
    _rule("states_no", GRAPH_ERROR, r"(?P<node>:\S+) states no (?P<predicate>:\w+); at least one value is required",
          "at least one value is required"),
    _rule("route_disposition", GRAPH_ERROR, r"(?P<node>:\S+) has neither a next-hop nor discard disposition",
          "has neither a next-hop nor discard disposition"),
    _rule("gateway_off_link", GRAPH_ERROR,
          r"gateway (?P<gateway>\S+) is not on the link of dev (?P<dev>\S+), which holds (?P<held>.+?): route",
          "is not on the link of dev", _gateway_off_link),
    _rule("address_without_prefix", GRAPH_ERROR, r"(?P<node>:\S+) states :interfaceAddress .* without a prefix length",
          "without a prefix length; an "),
    _rule("scoped_address", GRAPH_ERROR, r"carries scoped IPv6 (?:address|subnet)", "carries scoped IPv6 address"),
    _rule("subnet_not_address_network", GRAPH_ERROR,
          r"(?P<node>:\S+) states :interfaceInSubnet (?P<subnet>:\S+) \((?P<network>[^)]*)\), which is the network of "
          r"none of its :interfaceAddress values", "the network of none of its"),
    _rule("subnet_prefix", GRAPH_ERROR, r"(?:which is not a :Subnet|subnet's prefix is ambiguous|carries invalid "
                                        r":subnetPrefix)", "subnet's prefix is ambiguous"),
    _rule("duplicate_address", GRAPH_ERROR, r"address (?P<host>\S+) claims (?P<count>\d+) distinct native attachments",
          "native attachments ("),
    _rule("next_hop_not_address", GRAPH_ERROR, r"(?P<node>:\S+) names '(?P<value>[^']*)' as a next hop, which is not "
                                               r"an address", "as a next hop, which is not an address"),
    _rule("next_hop_own_address", GRAPH_ERROR,
          r"next hop (?P<hop>\S+) of route (?P<prefix>\S+) on (?P<device>\S+) is an address of \S+ itself, on "
          r"(?P<iface>.+?): a next hop", "itself, on ", _next_hop_own_address),
    _rule("next_hop_off_subnet", GRAPH_ERROR,
          r"next hop (?P<hop>\S+) of route (?P<prefix>\S+) on (?P<device>\S+) is on none of the subnets \S+ is "
          r"connected to \((?P<subnets>[^)]*)\)", "is on none ", _next_hop_off_subnet),
    _rule("route_target_no_prefix", GRAPH_ERROR,
          r"(?P<node>:\S+) destination '(?P<value>[^']*)' is not a supported IPv4 prefix", "is not a supported IPv4 "),
    _rule("tc_rate", GRAPH_ERROR, r"(?P<node>:\S+) carries '(?P<value>[^']*)' as (?P<what>.+?); expected a positive "
                                  r"tc rate", "expected a positive tc rate"),
    _rule("priority", GRAPH_ERROR, r"carries '(?P<value>[^']*)' as class priority", "as class priority"),
    _rule("guarantee_ceiling", GRAPH_ERROR, r"(?P<node>:\S+) guarantee (?P<rate>\S+) exceeds its class ceiling",
          "exceeds its class ceiling"),
    _rule("class_ceiling", GRAPH_ERROR, r"(?P<node>:\S+) class ceiling (?P<ceiling>\S+) exceeds its root ceiling",
          "exceeds its root ceiling"),
    _rule("circuit_ceiling", GRAPH_ERROR, r"(?P<node>:\S+) circuit rate \S+ exceeds its circuit ceiling",
          "exceeds its circuit ceiling"),
    _rule("no_owner", GRAPH_ERROR, r"no device owns (?:target application )?(?P<node>:\S+)", "no device owns"),
    _rule("ambiguous_owner", GRAPH_ERROR, r"(?P<node>:\S+) matches more than one inventory device",
          "matches more than one inventory device"),
    _rule("dangling_ruleset", GRAPH_ERROR,
          r"(?P<node>:\S+) on (?P<device>\S+) references (?P<ref>\S+), which resolves to no target firewall ruleset",
          "which resolves to no target firewall ruleset"),
    _rule("ruleset_default", GRAPH_ERROR, r"ruleset (?P<ruleset>\S+) default is undefined", "default is undefined"),
    _rule("pool_without_subnet", GRAPH_ERROR, r"DHCP pool (?P<node>:\S+) cannot be written: it states no "
                                              r":managesSubnet", "the subnet the pool serves"),
    _rule("pool_empty_subnet", GRAPH_ERROR, r"its :managesSubnet (?P<subnet>:\S+) carries no subnet value",
          "carries no subnet value"),
    _rule("pool_unreached", GRAPH_ERROR, r"it reaches no device", "it reaches no device"),
    _rule("reservation", GRAPH_ERROR, r"(?P<node>:\S+) is a reservation without a host, a MAC or an address",
          "is a reservation without"),
    _rule("reservation_name", GRAPH_ERROR,
          r"(?P<node>:\S+) is named '(?P<name>[^']*)', which is not a host name a DHCP reservation can carry",
          "which is not a host name a "),
    _rule("pool_without_subnet_id", GRAPH_ERROR, r"pool (?P<pool>\S+) subnet (?P<subnet>\S+) states no "
                                                 r":dhcp_subnet_id", "states no :dhcp_subnet_id"),
    _rule("classid", GRAPH_ERROR, r"(?P<node>:\S+) label '(?P<value>[^']*)' is not a hexadecimal tc classid",
          "is not a hexadecimal tc classid"),
    _rule("htb_platform", NOT_EXPRESSIBLE, r"HTB class reconciliation is supported only on Linux",
          "HTB class reconciliation is supported only on Linux"),
    _rule("vyos_shaping", NOT_EXPRESSIBLE, r"VyOS shaping syntax is unverified", "VyOS shaping syntax is unverified"),
    _rule("qos_root", NOT_EXPRESSIBLE, r"root qdisc/class lifecycle|qdisc creation or replacement is outside",
          "the root qdisc/class lifecycle is outside"),
    _rule("pool_without_reservation", GRAPH_ERROR, r"states no reservation and this compiler writes no range",
          "writes no range"),
    _rule("unsafe_name", GRAPH_ERROR, r"(?P<node>:\S+) is named unsafe interface '(?P<name>[^']*)'",
          "is named unsafe interface"),
    _rule("group_content", GRAPH_ERROR,
          r"existing route (?P<prefix>\S+) on (?P<device>\S+) goes through next hops (?P<live>\([^)]*\)) on the "
          r"device, and the graph names only (?P<named>\([^)]*\))", "goes through next hops ", _group_content),
    _rule("unsupported_modified", UNSUPPORTED_EDIT,
          r"predicate\(s\) (?P<predicates>.+?) changed in the graph but are not represented by this compiler",
          "changed in the graph but are not ", _unsupported_modified, per_node=True),
    _rule("unsupported_alongside", UNSUPPORTED_EDIT,
          r"predicate\(s\) (?P<predicates>.+?) changed alongside supported properties",
          "changed alongside supported ", _unsupported_alongside, per_node=True),
    _rule("unsupported_added", UNSUPPORTED_EDIT,
          r"fact\(s\) (?P<predicates>.+?) on this added individual are not represented",
          "on this added individual are not ", _unsupported_added, per_node=True),
    _rule("unsupported_removed", UNSUPPORTED_EDIT,
          r"fact\(s\) (?P<predicates>.+?) on this removed individual are not represented",
          "on this removed individual are not ", _unsupported_removed, per_node=True),
    _rule("vlan_lifecycle", NOT_EXPRESSIBLE, r"VLAN lifecycle|whose lifecycle change in this same edit is refused",
          "VLAN lifecycle", _vlan_lifecycle),
    _rule("port_mode", NOT_EXPRESSIBLE, r"is (?:a trunk|an access port) on \S+;", "is {'a trunk' if live else"),
    _rule("port_mode_platform", NOT_EXPRESSIBLE, r"does not write a port's mode", "does not write a port's mode"),
    _rule("port_mode_vlans", GRAPH_ERROR, r"becomes (?:a trunk|an access port) but still states", "but still states"),
    _rule("vyos_port_mode", GRAPH_ERROR, r"a VyOS port has no mode of its own", "but a VyOS port has no mode"),
    _rule("vyos_access_vlan", GRAPH_ERROR, r"carries its VLANs as vifs, tagged, and has no untagged VLAN",
          "and has no untagged VLAN"),
    _rule("vif_without_membership", GRAPH_ERROR, r"is a vif no membership of this edit creates",
          "is a vif no membership of this edit"),
    _rule("vif_created_down", NOT_EXPRESSIBLE, r"a vif comes up enabled", "a vif comes up enabled"),
    _rule("vif_vlan", GRAPH_ERROR, r"a vif's VLAN is its number", "a vif's VLAN is its number"),
    _rule("vif_port", GRAPH_ERROR, r"an interface is bound to the L2 interface of the port its name names",
          "an interface is bound to the L2"),
    _rule("interface_lifecycle", NOT_EXPRESSIBLE,
          r"removing an interface or introducing its native state is not expressible|the interface itself appears "
          r"or disappears", "removing an interface or introducing its native state", _interface_lifecycle),
    _rule("forwarding_platform", NOT_EXPRESSIBLE, r":ipForwarding of a (?P<kind>\S+) device is not a leaf",
          "device is not a leaf this compiler"),
    _rule("forwarding_disagree", GRAPH_ERROR, r"the target graph states the forwarding of instance",
          "are one native leaf and must agree"),
    _rule("local_route", UNSUPPORTED_EDIT, r"(?P<node>:\S+) on \S+ is a \S+ route and (?P<predicate>:\w+) changed on "
                                           r"it", "only static routes compile to device commands", _local_route),
    _rule("linux_next_hop", UNSUPPORTED_EDIT, r"compact Linux next-hop identity", "compact Linux next-hop identity"),
    _rule("discard_forward", UNSUPPORTED_EDIT, r"route changes between discard and forwarding",
          "between discard and forwarding"),
    _rule("discard_through_group", UNSUPPORTED_EDIT,
          r"route (?P<prefix>\S+) on (?P<device>\S+) forwards through next hops (?P<hops>\([^)]*\)) on the device, "
          r"and the compiler does not turn a route", "does not turn a route the device forwards"),
    _rule("qos_referenced", UNSUPPORTED_EDIT, r"cannot delete HTB class (?P<cls>\S+) on (?P<where>\S+): it is "
                                              r"referenced by", "it is referenced by"),
    _rule("preimage", DEVICE_CHANGED, r"native preimage for (?P<what>.+?) does not match the before graph: observed "
                                      r"(?P<observed>.+), expected (?P<expected>.+)$", "native preimage for",
          _preimage),
    _rule("seat_vacant", DEVICE_CHANGED, r"source graph claims route (?P<prefix>\S+), but complete live evidence "
                                         r"proves", "complete live evidence proves", _seat_vacant),
    _rule("evidence_vacant", DEVICE_CHANGED, r"native evidence says (?P<what>.+?) is vacant", "native evidence says",
          _evidence_vacant),
    _rule("route_occupied", DEVICE_CHANGED,
          r"graph adds route (?P<prefix>\S+), but complete live evidence proves that destination seat is already "
          r"occupied by a different route: (?P<occupant>.+)$", "already occupied by a different route",
          _route_occupied),
    _rule("seat_occupied", DEVICE_CHANGED, r"(?:native )?(?P<what>.+?) is occupied outside the source projection",
          "occupied outside the source projection", _seat_occupied),
    _rule("filters_present", DEVICE_CHANGED, r"Linux QoS interface (?P<where>\S+) already contains native filters",
          "already contains native filters", _filters_present),
    _rule("live_unknown", DEVICE_CHANGED, r"configured live .* is (?:unknown|unparseable)", "preimage evidence",
          _live_unknown),
    _rule("live_neither", DEVICE_CHANGED, r"matches neither graph source nor target",
          "matches neither graph source nor target", _live_neither),
)


def reason_text(why: str) -> str:
    """The reason without the exception class the compiler prefixes some reasons with."""
    return re.sub(r"^(?:ValueError|KeyError|TypeError|RuntimeError):\s*", "", short(why).strip())


def classify(why: str) -> tuple[Rule | None, re.Match[str] | None]:
    """The rule a compiler reason belongs to, with what it says, or (None, None)."""
    text = reason_text(why)
    for rule in RULES:
        match = rule.pattern.search(text)
        if match:
            return rule, match
    return None, None


def explain_unrepresentable(unrepresentable: Iterable[Any], changes: Iterable[Any]) -> list[dict[str, Any]]:
    """One problem per distinct compiler reason, the graph's own errors first. Entries sharing a reason are one
    problem: the layers of an interface refused together are one thing, not three."""
    by_iri = {short(change.subject.iri): change for change in changes}
    grouped: dict[tuple[str, str], list[str]] = {}
    for item in unrepresentable:
        why, node = str(item.why), short(item.iri)
        rule, _match = classify(why)
        nodes = grouped.setdefault((why, node if rule is None or rule.per_node else ""), [])
        if node not in nodes:
            nodes.append(node)
    problems: list[dict[str, Any]] = []
    for (why, _apart), nodes in grouped.items():
        rule, match = classify(why)
        compiler = plain(reason_text(why))
        problem: dict[str, Any] = {"nodes": nodes}
        if rule is None or match is None:
            problem.update(kind=UNCLASSIFIED, problem=compiler)
        else:
            stated = rule.state(Case(nodes, match, by_iri)) if rule.state else compiler
            problem.update(kind=rule.kind, rule=rule.name, problem=stated)
        edits = [edit for edit in (describe_edit(by_iri.get(node)) for node in nodes) if edit]
        if edits:
            problem["your_edits"] = edits
        problems.append(problem)
    problems.sort(key=lambda problem: KIND_ORDER.index(problem["kind"]))
    return problems


def explain_no_command(changes: Iterable[Any], *, admin_evidence: Any = None, mtu_evidence: Any = None,
                       interfaces: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Why each of the model's edits compiled to nothing, when the compiler is silent: the device already holds it
    (an interface's admin status or MTU, told apart from the live evidence the compiler used), the fact is no
    configuration, or no command corresponds to it."""
    problems: list[dict[str, Any]] = []
    for change in changes:
        edit = describe_edit(change)
        if edit is None:
            continue
        node = short(change.subject.iri)
        problem: dict[str, Any] = {"nodes": [node], "your_edits": [edit]}
        already = _already_on_device(change, (interfaces or {}).get(node), admin_evidence, mtu_evidence)
        if already:
            problem.update(kind=ALREADY_ON_DEVICE, problem=f"The device already has {already}.")
        elif _metadata_only(change):
            problem.update(kind=NOT_CONFIGURATION,
                           problem=f"The facts you changed on {node} only describe it; no device configuration "
                                   "carries them.")
        else:
            problem.update(kind=NO_COMMAND, problem="No device command corresponds to this edit: either the device "
                                                    "already holds it, or it is not one the compiler writes.")
        problems.append(problem)
    return _merged(problems)


def _merged(problems: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: dict[tuple[str, str], dict[str, Any]] = {}
    for problem in problems:
        key = (problem["kind"], problem["problem"])
        if key not in merged:
            merged[key] = {**problem, "nodes": list(problem["nodes"]),
                           "your_edits": list(problem.get("your_edits") or [])}
            continue
        merged[key]["nodes"].extend(problem["nodes"])
        merged[key]["your_edits"].extend(problem.get("your_edits") or [])
    return sorted(merged.values(), key=lambda problem: KIND_ORDER.index(problem["kind"]))


def interface_records(after_ctx: Any) -> dict[str, Any]:
    """The interfaces of the edited graph, by node, as the compiler projects them; empty when it cannot."""
    if after_ctx is None:
        return {}
    try:
        from .kg2network.interface_evidence import project_interfaces
        return {short(iri): record for iri, record in project_interfaces(after_ctx).records.items()}
    except Exception:  # noqa: BLE001 - an explanation never breaks the apply
        return {}


def _already_on_device(change: Any, record: Any, admin_evidence: Any, mtu_evidence: Any) -> str | None:
    if record is None or change.kind is not ChangeKind.MODIFIED:
        return None
    changed = set(change.changed_predicates)
    found: list[str] = []
    if ":interfaceAdminStatus" in changed and getattr(record, "admin_seat", None) is not None:
        states = getattr(admin_evidence, "states", None) or {}
        if record.admin_seat in states and states[record.admin_seat] == record.admin_value:
            found.append(f"{record.admin_seat.native_name} on {record.admin_seat.target} "
                         f"{'up' if record.admin_value else 'down'}")
    if ":interfaceMtu" in changed and getattr(record, "mtu_seat", None) is not None:
        values = getattr(mtu_evidence, "values", None) or {}
        if record.mtu_seat in values and values[record.mtu_seat] == record.mtu_value:
            found.append(f"MTU {record.mtu_value} on {record.mtu_seat.native_name} of {record.mtu_seat.target}")
    expected = changed & {":interfaceAdminStatus", ":interfaceMtu"}
    return " and ".join(found) if found and len(found) == len(expected) else None


def _metadata_only(change: Any) -> bool:
    if change.kind is not ChangeKind.MODIFIED:
        return False
    changed = change.changed_predicates
    return bool(changed) and all(role_of(change.subject.classes, key) == METADATA for key in changed)


def unsupported_predicates(changes: Iterable[Any]) -> list[str]:
    """Edited predicates no projector writes, on nodes the model modified: UNSUPPORTED only (a DERIVED one is
    certified per change by the compiler, which names it in a refusal of its own)."""
    names: set[str] = set()
    for change in changes:
        if change.kind is ChangeKind.MODIFIED:
            names.update(key for key in change.changed_predicates
                         if role_of(change.subject.classes, key) == UNSUPPORTED)
    return sorted(short(name) for name in names)


def refusal_text(head: str, problems: list[dict[str, Any]], *, limit: int = 6) -> str:
    """The error the model reads first: the headline, then one line per problem."""
    lines = [head]
    for index, problem in enumerate(problems[:limit], start=1):
        nodes = ", ".join(problem["nodes"][:4]) + (" ..." if len(problem["nodes"]) > 4 else "")
        lines.append(f"{index}. {nodes}: {problem['problem']}")
    if len(problems) > limit:
        lines.append(f"... and {len(problems) - limit} more under `problems`.")
    return "\n".join(lines)


def apply_call_record(outcome: str, dry_run: bool, result: dict[str, Any]) -> dict[str, Any]:
    """One apply call as the evaluation reads it (`graph_apply.history`): its outcome and, refused, the kinds."""
    kinds: dict[str, int] = {}
    for problem in result.get("problems") or []:
        kind = problem.get("kind") or UNCLASSIFIED
        kinds[kind] = kinds.get(kind, 0) + 1
    if outcome == "compiler_refused" and not kinds and result.get("unrepresentable"):
        kinds[UNCLASSIFIED] = len(result["unrepresentable"])
    plan = result.get("graph_plan") if isinstance(result.get("graph_plan"), dict) else result
    return {"outcome": outcome, "dry_run": dry_run, "kinds": kinds, "commands": plan.get("commands"),
            "devices": plan.get("devices"), "compared_with": plan.get("compared_with")}


__all__ = ["ALREADY_ON_DEVICE", "APPLY_OUTCOMES", "BLOCKED", "DEVICE_CHANGED", "GRAPH_ERROR", "KIND_ORDER",
           "NOT_CONFIGURATION", "NOT_EXPRESSIBLE", "NO_COMMAND", "RULES", "UNCLASSIFIED", "UNSUPPORTED_EDIT",
           "apply_call_record", "classify", "describe_edit", "explain_no_command", "explain_unrepresentable",
           "interface_records", "plain", "refusal_text", "short", "unsupported_predicates"]
