"""Conservative running-state evidence for ruleset application native seats."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from .application_reconcile import (
    ApplicationNativeEvidence,
    SRLinuxHookSeat,
    SRLinuxHookValue,
    VyOSBaseChainSeat,
    VyOSBaseChainValue,
    VyOSHookSeat,
    VyOSHookValue,
    VyOSZonePairSeat,
    VyOSZonePairValue,
    project_applications,
)
from .context import GraphContext

_UNKNOWN = object()


def _field(node: Any, name: str, default: Any = _UNKNOWN) -> Any:
    if not isinstance(node, Mapping):
        return default
    matches = [value for key, value in node.items()
               if str(key).split(":", 1)[-1] == name]
    return matches[0] if len(matches) == 1 else default


def _as_list(value: Any) -> list[Any] | None:
    if value is _UNKNOWN:
        return None
    return value if isinstance(value, list) else [value]


def _config_root(source: Any, top: str) -> Mapping[str, Any] | None:
    """Unwrap the collector's optional ``data`` envelope.

    ``running`` is a complete configuration document.  Its omission of ``top`` is
    therefore useful vacancy evidence, so an otherwise valid mapping remains the root
    even when the requested subtree is absent.
    """
    if not isinstance(source, Mapping):
        return None
    if _field(source, top) is not _UNKNOWN:
        return source
    data = _field(source, "data")
    if isinstance(data, Mapping):
        return data
    return source


def _path(node: Any, *parts: str) -> Any:
    current = node
    for part in parts:
        current = _field(current, part)
        if current is _UNKNOWN:
            return _UNKNOWN
    return current


def _scalar(value: Any) -> str | object:
    if value is _UNKNOWN or isinstance(value, (Mapping, list, tuple, set)):
        return _UNKNOWN
    return str(value)


def _flatten(node: Any, prefix: str = "") -> tuple[tuple[str, str], ...] | None:
    out: list[tuple[str, str]] = []
    if isinstance(node, Mapping):
        for key, value in sorted(node.items(), key=lambda item: str(item[0])):
            name = str(key).split(":", 1)[-1]
            nested = _flatten(value, f"{prefix}/{name}" if prefix else name)
            if nested is None:
                return None
            out.extend(nested)
    elif isinstance(node, list):
        for index, value in enumerate(node):
            nested = _flatten(value, f"{prefix}/{index}")
            if nested is None:
                return None
            out.extend(nested)
    elif node is None:
        out.append((prefix, ""))
    elif isinstance(node, (str, int, float, bool)):
        out.append((prefix, str(node)))
    else:
        return None
    return tuple(out)


def _without_keys(node: Mapping[str, Any], names: set[str]) -> dict[str, Any]:
    return {key: value for key, value in node.items()
            if str(key).split(":", 1)[-1] not in names}


def _vyos_rule(source: Any, seat: VyOSHookSeat):
    root = _config_root(source, "firewall")
    if root is None:
        return _UNKNOWN
    rules = _path(root, "firewall", "ipv4", seat.chain, seat.table, "rule")
    if rules is _UNKNOWN:
        return None
    candidates: list[Any] = []
    if isinstance(rules, Mapping):
        for key, value in rules.items():
            if str(key) == str(seat.order):
                candidates.append(value)
    elif isinstance(rules, list):
        for value in rules:
            number = (_field(value, "rule") if _field(value, "rule") is not _UNKNOWN
                      else _field(value, "number"))
            if number is not _UNKNOWN and str(number) == str(seat.order):
                candidates.append(value)
    else:
        return _UNKNOWN
    if not candidates:
        return None
    if len(candidates) != 1 or not isinstance(candidates[0], Mapping):
        return _UNKNOWN
    rule = candidates[0]
    action = _scalar(_field(rule, "action"))
    target = _scalar(_field(rule, "jump-target"))
    if action is _UNKNOWN or target is _UNKNOWN:
        return _UNKNOWN
    extras = _flatten(_without_keys(rule, {"action", "jump-target"}))
    if extras is None:
        return _UNKNOWN
    return VyOSHookValue(str(target), str(action), extras)


def _vyos_base_chain(source: Any, seat: VyOSBaseChainSeat):
    root = _config_root(source, "firewall")
    if root is None:
        return _UNKNOWN
    table = _path(root, "firewall", "ipv4", seat.chain, seat.table)
    if table is _UNKNOWN:
        return None
    if not isinstance(table, Mapping):
        return _UNKNOWN
    action = _field(table, "default-action")
    if action is _UNKNOWN:
        return None
    action = _scalar(action)
    return (_UNKNOWN if action is _UNKNOWN
            else VyOSBaseChainValue(str(action)))


def _vyos_zone_pair(source: Any, seat: VyOSZonePairSeat):
    root = _config_root(source, "firewall")
    if root is None:
        return _UNKNOWN
    if seat.intra:
        node = _path(root, "firewall", "zone", seat.to_zone,
                     "intra-zone-filtering")
    else:
        node = _path(root, "firewall", "zone", seat.to_zone,
                     "from", seat.from_zone)
    if node is _UNKNOWN:
        return None
    if not isinstance(node, Mapping):
        return _UNKNOWN
    firewall = _field(node, "firewall")
    name = _field(firewall, "name")
    name = _scalar(name)
    if name is _UNKNOWN:
        # The parent subtree exists but its modelled leaf does not.  Calling it vacant
        # would license a rollback which deletes opaque siblings with the parent.
        return _UNKNOWN
    remainder = dict(node)
    firewall_key = next((key for key in remainder
                         if str(key).split(":", 1)[-1] == "firewall"), None)
    if firewall_key is not None and isinstance(remainder[firewall_key], Mapping):
        child = _without_keys(remainder[firewall_key], {"name"})
        if child:
            remainder[firewall_key] = child
        else:
            del remainder[firewall_key]
    extras = _flatten(remainder)
    if extras is None:
        return _UNKNOWN
    return VyOSZonePairValue(str(name), extras)


def _srl_binding(source: Any, seat: SRLinuxHookSeat):
    root = _config_root(source, "acl")
    if root is None:
        return _UNKNOWN
    interfaces = _as_list(_path(root, "acl", "interface"))
    if interfaces is None:
        return None
    malformed = False
    found = 0
    found_extras: tuple[tuple[str, str], ...] = ()
    for entry in interfaces:
        if not isinstance(entry, Mapping):
            malformed = True
            continue
        interface_id = _scalar(_field(entry, "interface-id"))
        if interface_id is _UNKNOWN:
            malformed = True
            continue
        if interface_id != seat.interface:
            continue
        direction = _field(entry, seat.direction)
        if direction is _UNKNOWN:
            continue
        filters = _as_list(_field(direction, "acl-filter"))
        if filters is None:
            malformed = True
            continue
        for acl_filter in filters:
            if not isinstance(acl_filter, Mapping):
                malformed = True
                continue
            name = _scalar(_field(acl_filter, "name"))
            family = _scalar(_field(acl_filter, "type"))
            if name is _UNKNOWN or family is _UNKNOWN:
                malformed = True
                continue
            if name == seat.filter_name and family == seat.family:
                extras = _flatten(_without_keys(acl_filter, {"name", "type"}))
                if extras is None:
                    malformed = True
                    continue
                found += 1
                found_extras = extras
    if malformed or found > 1:
        return _UNKNOWN
    return SRLinuxHookValue(extra_leaves=found_extras) if found == 1 else None


def _srl_acl_interface(source: Any, seat: SRLinuxHookSeat):
    """Whether the ``acl interface`` list entry a binding needs already exists.

    Read from the running configuration alone. A complete configuration document
    that carries no ``acl interface`` list -- the ordinary shape of a switch that
    binds no ACL anywhere -- proves the entry absent; a state view's silence proves
    nothing, so it is not consulted here.
    """
    root = _config_root(source, "acl")
    if root is None:
        return _UNKNOWN
    interfaces = _as_list(_path(root, "acl", "interface"))
    if interfaces is None:
        return False
    for entry in interfaces:
        if not isinstance(entry, Mapping):
            return _UNKNOWN
        interface_id = _scalar(_field(entry, "interface-id"))
        if interface_id is _UNKNOWN:
            return _UNKNOWN
        if interface_id == seat.interface:
            return True
    return False


def _corroborated(running: Any, state: Any, parser, seat):
    observed = parser(running, seat)
    if observed is _UNKNOWN:
        return _UNKNOWN
    # State views are partial.  A concrete contradictory occupant is useful; absence
    # is not proof against the complete running configuration.
    if state is not None:
        secondary = parser(state, seat)
        if secondary is not _UNKNOWN and secondary is not None \
                and secondary != observed:
            return _UNKNOWN
    return observed


def application_native_evidence(
        device_data: Mapping[str, Any] | None,
        ctx_before: GraphContext,
        ctx_after: GraphContext,
        ) -> ApplicationNativeEvidence:
    """Extract only complete, non-contradictory evidence for candidate seats."""
    old = project_applications(ctx_before)
    new = project_applications(ctx_after)
    seats = {record.seat for record in old.records.values()}
    seats.update(record.seat for record in new.records.values())

    hooks: dict[VyOSHookSeat, VyOSHookValue | None] = {}
    base_chains: dict[VyOSBaseChainSeat, VyOSBaseChainValue | None] = {}
    zone_pairs: dict[VyOSZonePairSeat, VyOSZonePairValue | None] = {}
    srl_hooks: dict[SRLinuxHookSeat, SRLinuxHookValue | None] = {}
    srl_acl_interfaces: dict[tuple[str, str], bool] = {}
    for seat in sorted(seats, key=repr):
        record = (device_data or {}).get(seat.target)
        if not isinstance(record, Mapping):
            continue
        running = record.get("running")
        if not isinstance(running, (Mapping, list)):
            continue
        state = record.get("state")
        if isinstance(seat, VyOSHookSeat):
            observed = _corroborated(running, state, _vyos_rule, seat)
            if observed is not _UNKNOWN:
                hooks[seat] = observed
        elif isinstance(seat, VyOSBaseChainSeat):
            observed = _corroborated(running, state, _vyos_base_chain, seat)
            if observed is not _UNKNOWN:
                base_chains[seat] = observed
        elif isinstance(seat, VyOSZonePairSeat):
            observed = _corroborated(running, state, _vyos_zone_pair, seat)
            if observed is not _UNKNOWN:
                zone_pairs[seat] = observed
        elif isinstance(seat, SRLinuxHookSeat):
            observed = _corroborated(running, state, _srl_binding, seat)
            if observed is not _UNKNOWN:
                srl_hooks[seat] = observed
            entry = _srl_acl_interface(running, seat)
            if entry is not _UNKNOWN:
                srl_acl_interfaces[(seat.target, seat.interface)] = bool(entry)

    return ApplicationNativeEvidence(
        vyos_hooks=hooks,
        vyos_base_chains=base_chains,
        vyos_zone_pairs=zone_pairs,
        srlinux_hooks=srl_hooks,
        srlinux_acl_interfaces=srl_acl_interfaces,
    )


def vyos_native_zones(device_data: Mapping[str, Any] | None) -> dict[str, frozenset[str]]:
    """Per device, the zones its complete running configuration holds with a member:
    `local-zone`, or at least one interface. A device whose configuration cannot be
    read contributes nothing, so its member-less zones stay refused."""
    found: dict[str, frozenset[str]] = {}
    for target, record in (device_data or {}).items():
        if not isinstance(record, Mapping):
            continue
        root = _config_root(record.get("running"), "firewall")
        zones = _path(root, "firewall", "zone")
        if not isinstance(zones, Mapping):
            continue
        names = frozenset(
            str(name).split(":", 1)[-1] for name, spec in zones.items()
            if _field(spec, "local-zone") is not _UNKNOWN
            or [member for member in (_as_list(_field(spec, "interface")) or []) if member])
        if names:
            found[str(target)] = names
    return found


__all__ = ["application_native_evidence", "vyos_native_zones"]
