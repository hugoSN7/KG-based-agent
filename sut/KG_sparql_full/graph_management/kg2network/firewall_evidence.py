"""Conservative running-state evidence for firewall rulesets and rules: the named
rulesets, and the rules written straight into a VyOS base chain."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .backends.srlinux import srl_filter_identity
from .backends.vyos import base_chain_of
from .context import GraphContext
from .firewall_reconcile import (
    FirewallNativeEvidence,
    FirewallRuleNativeValue,
    FirewallRulesetNativeValue,
    NativeLeaves,
    RuleSeat,
    RuleValue,
    RulesetSeat,
    VYOS_KINDS,
    _SRL_ACTION_CHOICES,
    _project,
)

_MISSING = object()
_UNKNOWN = object()


def _field(node: Any, name: str) -> Any:
    if not isinstance(node, Mapping):
        return _UNKNOWN
    matches = [value for key, value in node.items()
               if str(key).split(":", 1)[-1] == name]
    if not matches:
        return _MISSING
    return matches[0] if len(matches) == 1 else _UNKNOWN


def _config_root(source: Any) -> Mapping[str, Any] | object:
    if not isinstance(source, Mapping):
        return _UNKNOWN
    firewall = _field(source, "firewall")
    if firewall is not _MISSING:
        return source if firewall is not _UNKNOWN else _UNKNOWN
    data = _field(source, "data")
    if isinstance(data, Mapping):
        return data
    if data is _UNKNOWN:
        return _UNKNOWN
    # A complete configuration may contain no firewall subtree at all.  The root is
    # still useful authoritative vacancy evidence.
    return source


def _path(node: Any, *parts: str) -> Any:
    current = node
    for part in parts:
        current = _field(current, part)
        if current in (_MISSING, _UNKNOWN):
            return current
    return current


def _identity(entry: Mapping[str, Any], names: tuple[str, ...]) -> Any:
    claims = []
    for name in names:
        value = _field(entry, name)
        if value is _UNKNOWN:
            return _UNKNOWN
        if value is not _MISSING:
            claims.append(value)
    if not claims:
        return _MISSING
    if len({str(value) for value in claims}) != 1:
        return _UNKNOWN
    return claims[0]


def _keyed(collection: Any, key: str,
           identities: tuple[str, ...]) -> Any:
    """Find one tagged entry while distinguishing absence from ambiguity."""
    if collection is _MISSING:
        return _MISSING
    if collection is _UNKNOWN:
        return _UNKNOWN
    if isinstance(collection, Mapping):
        direct = [value for candidate, value in collection.items()
                  if str(candidate).split(":", 1)[-1] == key]
        if len(direct) > 1:
            return _UNKNOWN
        if direct:
            return direct[0] if isinstance(direct[0], Mapping) else _UNKNOWN
        own_identity = _identity(collection, identities)
        if own_identity is _UNKNOWN:
            return _UNKNOWN
        if own_identity is not _MISSING:
            return collection if str(own_identity) == key else _MISSING
        # VyOS ``show configuration json`` uses map keys as tag values.  If the exact
        # key is absent from that map, the seat is vacant even when another entry's
        # subtree is irrelevant or malformed.
        return _MISSING
    if isinstance(collection, list):
        found: list[Mapping[str, Any]] = []
        for entry in collection:
            if not isinstance(entry, Mapping):
                return _UNKNOWN
            identity = _identity(entry, identities)
            if identity in (_MISSING, _UNKNOWN):
                return _UNKNOWN
            if str(identity) == key:
                found.append(entry)
        if len(found) > 1:
            return _UNKNOWN
        return found[0] if found else _MISSING
    return _UNKNOWN


def _without_keys(node: Mapping[str, Any], names: set[str]) -> dict[str, Any]:
    return {str(key): value for key, value in node.items()
            if str(key).split(":", 1)[-1] not in names}


def _flatten(node: Any, prefix: tuple[str, ...] = ()) -> NativeLeaves | None:
    leaves: list[tuple[tuple[str, ...], str | None]] = []
    if isinstance(node, Mapping):
        normalized: dict[str, Any] = {}
        for raw_key, value in node.items():
            key = str(raw_key).split(":", 1)[-1]
            if not key or key in normalized:
                return None
            normalized[key] = value
        if not normalized:
            if not prefix:
                return ()
            return ((prefix, None),)
        for key, value in sorted(normalized.items()):
            nested = _flatten(value, prefix + (key,))
            if nested is None:
                return None
            leaves.extend(nested)
    elif isinstance(node, list):
        # Repeated scalar leaves are directly representable as repeated VyOS ``set``
        # commands.  A list of anonymous objects has no sound CLI path reconstruction.
        if any(isinstance(value, (Mapping, list)) for value in node):
            return None
        for value in node:
            nested = _flatten(value, prefix)
            if nested is None:
                return None
            leaves.extend(nested)
    elif node is None:
        if not prefix:
            return None
        leaves.append((prefix, None))
    elif isinstance(node, (str, int, float, bool)):
        if not prefix:
            return None
        leaves.append((prefix, str(node).lower() if isinstance(node, bool)
                       else str(node)))
    else:
        return None
    return tuple(sorted(leaves, key=lambda leaf: (leaf[0], leaf[1] or "")))


def _scalar(value: Any, *, required: bool = False) -> str | None | object:
    if value is _MISSING:
        return _UNKNOWN if required else None
    if value is _UNKNOWN or isinstance(value, (Mapping, list, tuple, set)) \
            or value is None:
        return _UNKNOWN
    return str(value)


def _nested_scalar(node: Mapping[str, Any], *parts: str,
                   required: bool = False) -> str | None | object:
    value = _path(node, *parts)
    return _scalar(value, required=required)


def _state_values(node: Mapping[str, Any]) -> tuple[str, ...] | object:
    state = _field(node, "state")
    if state is _MISSING:
        return ()
    if state is _UNKNOWN:
        return _UNKNOWN
    values: list[str] = []
    if isinstance(state, Mapping):
        normalized: set[str] = set()
        for raw_key, marker in state.items():
            key = str(raw_key).split(":", 1)[-1]
            if not key or key in normalized:
                return _UNKNOWN
            if marker not in (None, "", True) and not (
                    isinstance(marker, Mapping) and not marker):
                return _UNKNOWN
            normalized.add(key)
        values.extend(normalized)
    elif isinstance(state, list):
        if any(isinstance(value, (Mapping, list, tuple, set)) or value is None
               for value in state):
            return _UNKNOWN
        values.extend(str(value) for value in state)
    elif isinstance(state, (str, int, float)):
        values.append(str(state))
    else:
        return _UNKNOWN
    return tuple(sorted(set(values)))


def _ruleset_node(source: Any, seat: RulesetSeat) -> Any:
    root = _config_root(source)
    if root is _UNKNOWN:
        return _UNKNOWN
    chain = base_chain_of(seat.name)
    if chain is not None:
        # The container of a rule written straight into a base chain: `firewall ipv4
        # forward filter`, whose `rule` children sit where a named ruleset's do.
        return _path(root, "firewall", "ipv4", *chain)
    names = _path(root, "firewall", "ipv4", "name")
    return _keyed(names, seat.name, ("name", "tagnode"))


def _rule_node(ruleset: Any, seat: RuleSeat) -> Any:
    if ruleset in (_MISSING, _UNKNOWN):
        return ruleset
    if not isinstance(ruleset, Mapping):
        return _UNKNOWN
    rules = _field(ruleset, "rule")
    return _keyed(rules, str(seat.order), ("rule", "number", "tagnode"))


def _rule_orders(ruleset: Mapping[str, Any]) -> frozenset[int] | object:
    rules = _field(ruleset, "rule")
    if rules is _MISSING:
        return frozenset()
    if rules is _UNKNOWN:
        return _UNKNOWN
    values: list[Any]
    if isinstance(rules, Mapping):
        # A single list-style entry may also arrive without the surrounding list.
        identity = _identity(rules, ("rule", "number", "tagnode"))
        if identity is _UNKNOWN:
            return _UNKNOWN
        if identity is not _MISSING:
            values = [identity]
        else:
            values = [str(key).split(":", 1)[-1] for key in rules]
    elif isinstance(rules, list):
        values = []
        for entry in rules:
            if not isinstance(entry, Mapping):
                return _UNKNOWN
            identity = _identity(entry, ("rule", "number", "tagnode"))
            if identity in (_MISSING, _UNKNOWN):
                return _UNKNOWN
            values.append(identity)
    else:
        return _UNKNOWN
    try:
        orders = [int(value) for value in values]
    except (TypeError, ValueError):
        return _UNKNOWN
    return frozenset(orders) if len(set(orders)) == len(orders) else _UNKNOWN


def _vyos_side(rule: Mapping[str, Any], side: str):
    """A rule side's one matcher: its address, or ``group <family> <name>``.

    The device holds at most one of the three leaves; two at once is a rule this
    projection cannot state, so it is unknown rather than one of them.
    """
    stated = []
    address = _nested_scalar(rule, side, "address")
    if address is _UNKNOWN:
        return _UNKNOWN
    if isinstance(address, str):
        stated.append(address)
    for family in ("address-group", "network-group"):
        name = _nested_scalar(rule, side, "group", family)
        if name is _UNKNOWN:
            return _UNKNOWN
        if isinstance(name, str):
            stated.append(f"group {family} {name}")
    if len(stated) > 1:
        return _UNKNOWN
    return stated[0] if stated else None


def _parse_rule(source: Any, seat: RuleSeat):
    ruleset = _ruleset_node(source, RulesetSeat(seat.target, seat.ruleset))
    rule = _rule_node(ruleset, seat)
    if rule is _MISSING:
        return None
    if rule is _UNKNOWN or not isinstance(rule, Mapping):
        return _UNKNOWN
    raw = _without_keys(rule, {"rule", "number", "tagnode"})
    leaves = _flatten(raw)
    if leaves is None:
        return _UNKNOWN
    action = _nested_scalar(rule, "action", required=True)
    protocol = _nested_scalar(rule, "protocol")
    destination_port = _nested_scalar(rule, "destination", "port")
    source_address = _vyos_side(rule, "source")
    destination_address = _vyos_side(rule, "destination")
    state = _state_values(rule)
    fields = (action, protocol, destination_port, source_address,
              destination_address, state)
    if any(value is _UNKNOWN for value in fields):
        return _UNKNOWN
    assert isinstance(action, str) and isinstance(state, tuple)
    return FirewallRuleNativeValue(
        value=RuleValue(
            action=action,
            protocol=protocol if isinstance(protocol, str) else None,
            destination_port=(destination_port
                              if isinstance(destination_port, str) else None),
            source=source_address if isinstance(source_address, str) else None,
            destination=(destination_address
                         if isinstance(destination_address, str) else None),
            state=state,
        ),
        leaves=leaves,
    )


def _parse_ruleset(source: Any, seat: RulesetSeat):
    ruleset = _ruleset_node(source, seat)
    if ruleset is _MISSING:
        return None
    if ruleset is _UNKNOWN or not isinstance(ruleset, Mapping):
        return _UNKNOWN
    raw = _without_keys(ruleset, {"name", "tagnode", "rule"})
    leaves = _flatten(raw)
    orders = _rule_orders(ruleset)
    default = _nested_scalar(ruleset, "default-action")
    if leaves is None or orders is _UNKNOWN or default is _UNKNOWN:
        return _UNKNOWN
    assert isinstance(orders, frozenset)
    return FirewallRulesetNativeValue(
        default_action=default if isinstance(default, str) else None,
        leaves=leaves,
        rule_orders=orders,
    )


# --- SR Linux ACLs ---------------------------------------------------------------
# An SR Linux ACL is `acl acl-filter <name> type ipv4 { entry <sequence-id> { match
# { ipv4 { source-ip { prefix } destination-ip { prefix } protocol } transport {
# destination-port { value } } } action { accept | drop } } }`.  The same seat
# vocabulary as a VyOS ruleset applies: the filter is the ruleset, the entry is
# the rule.  The filter has no default-action leaf; an unmatched packet is
# accepted, which is the "accept" the security parser states for it.

SRL_KINDS = frozenset({"nokia_srlinux"})


def _srl_root(source: Any) -> Mapping[str, Any] | object:
    if not isinstance(source, Mapping):
        return _UNKNOWN
    acl = _field(source, "acl")
    if acl is not _MISSING:
        return source if acl is not _UNKNOWN else _UNKNOWN
    data = _field(source, "data")
    if isinstance(data, Mapping):
        return data
    if data is _UNKNOWN:
        return _UNKNOWN
    return source


def _srl_ruleset_node(source: Any, seat: RulesetSeat) -> Any:
    root = _srl_root(source)
    if root is _UNKNOWN:
        return _UNKNOWN
    try:
        name, family = srl_filter_identity(seat.name)
    except ValueError:
        # The graph name identifies no native filter, so nothing can be read for
        # the seat; the reconciler refuses it by name before it consults evidence
        # (_require_ruleset_identity and the projection preflight).
        return _UNKNOWN
    filters = _path(root, "acl", "acl-filter")
    if filters is _MISSING:
        return _MISSING
    if filters is _UNKNOWN:
        return _UNKNOWN
    if isinstance(filters, Mapping):
        filters = [filters]
    if not isinstance(filters, list):
        return _UNKNOWN
    # ``acl-filter`` is a list keyed by (name, type): the same name may carry an
    # ipv4 and an ipv6 filter, and only the one of the seat's family occupies it.
    matches: list[Mapping[str, Any]] = []
    for node in filters:
        if not isinstance(node, Mapping):
            return _UNKNOWN
        node_name = _scalar(_field(node, "name"), required=True)
        node_family = _scalar(_field(node, "type"), required=True)
        if node_name is _UNKNOWN or node_family is _UNKNOWN:
            # Both leaves are the list key on the device; a node without either
            # is not evidence of any filter.
            return _UNKNOWN
        if node_name == name and node_family == family:
            matches.append(node)
    if len(matches) > 1:
        return _UNKNOWN
    return matches[0] if matches else _MISSING


def _srl_rule_node(ruleset: Any, seat: RuleSeat) -> Any:
    if ruleset in (_MISSING, _UNKNOWN):
        return ruleset
    if not isinstance(ruleset, Mapping):
        return _UNKNOWN
    return _keyed(_field(ruleset, "entry"), str(seat.order), ("sequence-id",))


def _srl_rule_orders(ruleset: Mapping[str, Any]) -> frozenset[int] | object:
    entries = _field(ruleset, "entry")
    if entries is _MISSING:
        return frozenset()
    if entries is _UNKNOWN:
        return _UNKNOWN
    if isinstance(entries, Mapping):
        entries = [entries]
    if not isinstance(entries, list):
        return _UNKNOWN
    orders: list[int] = []
    for entry in entries:
        if not isinstance(entry, Mapping):
            return _UNKNOWN
        identity = _identity(entry, ("sequence-id",))
        if identity in (_MISSING, _UNKNOWN):
            return _UNKNOWN
        try:
            orders.append(int(str(identity)))
        except ValueError:
            return _UNKNOWN
    return frozenset(orders) if len(set(orders)) == len(orders) else _UNKNOWN


def _srl_action(entry: Mapping[str, Any]) -> str | object:
    """The action choice an entry carries: `action { accept }` or `{ drop }`.

    The choice case is read, not the whole container.  On this platform ``log`` is
    a sibling of the case, not a key below it -- every shipped config spells its
    terminal entry ``action { log true; drop { } }`` -- and demanding a lone key
    turned that ordinary entry into unknown evidence, which refused the seat as
    unreadable when the reader had in fact read it.  Siblings stay opaque: they
    ride along on the entry's own leaves, which is what keeps a rollback exact.
    Two cases at once, or none, is still unknown: nothing proves what the entry does.
    """
    action = _field(entry, "action")
    if action in (_MISSING, _UNKNOWN) or not isinstance(action, Mapping):
        return _UNKNOWN
    names = [str(key).split(":", 1)[-1] for key in action]
    chosen = [name for name in names if name in _SRL_ACTION_CHOICES]
    if len(chosen) != 1:
        return _UNKNOWN
    return chosen[0]


def _parse_srl_rule(source: Any, seat: RuleSeat):
    ruleset = _srl_ruleset_node(source, RulesetSeat(seat.target, seat.ruleset))
    rule = _srl_rule_node(ruleset, seat)
    if rule is _MISSING:
        return None
    if rule is _UNKNOWN or not isinstance(rule, Mapping):
        return _UNKNOWN
    leaves = _flatten(_without_keys(rule, {"sequence-id"}))
    if leaves is None:
        return _UNKNOWN
    action = _srl_action(rule)
    protocol = _nested_scalar(rule, "match", "ipv4", "protocol")
    destination_port = _nested_scalar(rule, "match", "transport", "destination-port", "value")
    source_address = _nested_scalar(rule, "match", "ipv4", "source-ip", "prefix")
    destination_address = _nested_scalar(rule, "match", "ipv4", "destination-ip", "prefix")
    fields = (action, protocol, destination_port, source_address, destination_address)
    if any(value is _UNKNOWN for value in fields):
        return _UNKNOWN
    assert isinstance(action, str)
    return FirewallRuleNativeValue(
        value=RuleValue(
            action=action,
            protocol=protocol if isinstance(protocol, str) else None,
            destination_port=(destination_port
                              if isinstance(destination_port, str) else None),
            source=source_address if isinstance(source_address, str) else None,
            destination=(destination_address
                         if isinstance(destination_address, str) else None),
            # SR Linux ACLs are stateless; there is no state to read.
            state=(),
        ),
        leaves=leaves,
        platform="srlinux",
    )


def _parse_srl_ruleset(source: Any, seat: RulesetSeat):
    node = _srl_ruleset_node(source, seat)
    if node is _MISSING:
        return None
    if node is _UNKNOWN or not isinstance(node, Mapping):
        return _UNKNOWN
    leaves = _flatten(_without_keys(node, {"name", "type", "entry"}))
    orders = _srl_rule_orders(node)
    if leaves is None or orders is _UNKNOWN:
        return _UNKNOWN
    assert isinstance(orders, frozenset)
    # Implicit: a packet no entry matches is accepted, and that is what the graph
    # states on the ruleset.  There is no leaf to read or to restore.
    return FirewallRulesetNativeValue(
        default_action="accept", leaves=leaves, rule_orders=orders)


def _srl_evidence(record: Mapping[str, Any], parser, seat):
    """The running configuration alone: SR Linux state carries counters the
    running tree does not, so a state view is not a second reading of the seat."""
    return parser(record["running"], seat)


def _corroborated(running: Any, state: Any, parser, seat):
    observed = parser(running, seat)
    if observed is _UNKNOWN:
        return _UNKNOWN
    # The running tree is complete.  State is partial: its silence cannot erase a
    # concrete running occupant, while a concrete contradiction makes the seat unknown.
    if state is not None:
        secondary = parser(state, seat)
        if secondary is not _UNKNOWN and secondary is not None \
                and secondary != observed:
            return _UNKNOWN
    return observed


def firewall_native_evidence(
        device_data: Mapping[str, Any] | None,
        ctx_before: GraphContext,
        ctx_after: GraphContext,
        ) -> FirewallNativeEvidence:
    """Extract complete, non-contradictory evidence for graph-touched seats."""
    old, new = _project(ctx_before), _project(ctx_after)
    rule_seats = {record.seat for record in old.rules.values()}
    rule_seats.update(record.seat for record in new.rules.values())
    ruleset_seats = {record.seat for record in old.rulesets.values()}
    ruleset_seats.update(record.seat for record in new.rulesets.values())

    rules: dict[RuleSeat, FirewallRuleNativeValue | None] = {}
    rulesets: dict[RulesetSeat, FirewallRulesetNativeValue | None] = {}

    def platform(target: str) -> str | None:
        kinds = {ctx_before.kind_of(target), ctx_after.kind_of(target)}
        if kinds & VYOS_KINDS and not kinds - VYOS_KINDS:
            return "vyos"
        if kinds & SRL_KINDS and not kinds - SRL_KINDS:
            return "srlinux"
        return None

    def record_of(target: str, family: frozenset[str]) -> Mapping[str, Any] | None:
        record = (device_data or {}).get(target)
        if not isinstance(record, Mapping) or record.get("ok") is False \
                or (record.get("kind") is not None
                    and record.get("kind") not in family) \
                or not isinstance(record.get("running"), Mapping):
            return None
        return record

    def observe(seat, vyos_parser, srl_parser):
        which = platform(seat.target)
        if which == "vyos":
            record = record_of(seat.target, VYOS_KINDS)
            if record is None:
                return _UNKNOWN
            return _corroborated(record["running"], record.get("state"), vyos_parser, seat)
        if which == "srlinux":
            record = record_of(seat.target, SRL_KINDS)
            if record is None:
                return _UNKNOWN
            return _srl_evidence(record, srl_parser, seat)
        return _UNKNOWN

    for seat in sorted(ruleset_seats):
        observed = observe(seat, _parse_ruleset, _parse_srl_ruleset)
        if observed is not _UNKNOWN:
            rulesets[seat] = observed
    for seat in sorted(rule_seats):
        observed = observe(seat, _parse_rule, _parse_srl_rule)
        if observed is not _UNKNOWN:
            rules[seat] = observed
    return FirewallNativeEvidence(rules=rules, rulesets=rulesets)


__all__ = ["SRL_KINDS", "firewall_native_evidence"]
