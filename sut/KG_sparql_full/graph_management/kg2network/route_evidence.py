"""Complete running-state evidence for native static-route destination seats."""
from __future__ import annotations

from collections.abc import Mapping
import ipaddress
import re
import shlex
from typing import Any

from .context import GraphContext
from .interface_evidence import _linux_addresses
from .route_reconcile import (
    LinuxRouteNativeValue,
    NativeLeaves,
    RouteNativeEvidence,
    RouteSeat,
    RouteValue,
    SRLinuxNextHopGroupNativeValue,
    SRLinuxNextHopGroupSeat,
    SRLinuxNextHopNativeValue,
    SRLinuxRouteNativeValue,
    VyOSRouteNativeValue,
    _project,
)

_MISSING = object()
_UNKNOWN = object()
_DISCARD_TYPES = frozenset({"blackhole", "unreachable", "prohibit", "throw"})
_ROUTE_TYPES = _DISCARD_TYPES | frozenset({
    "unicast", "local", "broadcast", "multicast", "nat", "anycast",
})
_VIA_FAMILIES = frozenset({"inet", "inet6", "mpls", "bridge", "link"})
_ROUTE_TIME = re.compile(r"[0-9]+(?:ms|s)?\Z")
_ROUTE_NAME = re.compile(r"[A-Za-z0-9_.:@-]{1,64}\Z")
_INTERFACE = re.compile(r"[A-Za-z0-9_.:@-]{1,32}\Z")
_LINUX_ROUTE_TYPES = frozenset({
    "blackhole", "unreachable", "prohibit", "throw", "unicast", "local",
    "broadcast", "multicast", "nat",
})
_LINUX_ROUTE_NODE_OPTIONS = frozenset({
    "tos", "table", "proto", "scope", "metric", "ttl-propagate",
})
_LINUX_ROUTE_INFO_OPTIONS = frozenset({
    "mtu", "advmss", "as", "rtt", "rttvar", "reordering", "window", "cwnd",
    "initcwnd", "ssthresh", "realms", "src", "rto_min", "hoplimit",
    "initrwnd", "features", "quickack", "congctl", "pref", "expires",
    "fastopen_no_cookie",
})
_LINUX_ROUTE_NH_OPTIONS = frozenset({"dev", "weight", "realm"})
_LINUX_ROUTE_FLAGS = frozenset({"onlink", "pervasive"})
_LINUX_ROUTE_VIA_FAMILIES = frozenset({"inet"})
_VYOS_KINDS = frozenset({"vyos", "vyosnetworks_vyos"})


def _local(key: Any) -> str:
    return str(key).split(":", 1)[-1]


def _field(node: Any, name: str) -> Any:
    if not isinstance(node, Mapping):
        return _UNKNOWN
    matches = [value for key, value in node.items() if _local(key) == name]
    if not matches:
        return _MISSING
    return matches[0] if len(matches) == 1 else _UNKNOWN


def _root(source: Any, top: str) -> Any:
    if not isinstance(source, Mapping):
        return _UNKNOWN
    direct = _field(source, top)
    if direct is not _MISSING:
        return source if direct is not _UNKNOWN else _UNKNOWN
    data = _field(source, "data")
    if isinstance(data, Mapping):
        return data
    return source if data is _MISSING else _UNKNOWN


def _path(node: Any, *parts: str) -> Any:
    current = node
    for part in parts:
        current = _field(current, part)
        if current in (_MISSING, _UNKNOWN):
            return current
    return current


def _without(node: Mapping[str, Any], names: set[str]) -> dict[str, Any]:
    return {str(key): value for key, value in node.items()
            if _local(key) not in names}


def _scalar(value: Any, *, required: bool = False) -> str | None | object:
    if value is _MISSING:
        return _UNKNOWN if required else None
    if value is _UNKNOWN or value is None \
            or isinstance(value, (Mapping, list, tuple, set)):
        return _UNKNOWN
    text = str(value)
    return text if text and not any(mark in text for mark in ("\0", "\n", "\r")) \
        else _UNKNOWN


def _identity(node: Mapping[str, Any], names: tuple[str, ...]) -> Any:
    values = []
    for name in names:
        value = _field(node, name)
        if value is _UNKNOWN:
            return _UNKNOWN
        if value is not _MISSING:
            scalar = _scalar(value, required=True)
            if scalar is _UNKNOWN:
                return _UNKNOWN
            values.append(scalar)
    if not values:
        return _MISSING
    return values[0] if len(set(values)) == 1 else _UNKNOWN


def _tagged(collection: Any, identities: tuple[str, ...]) -> Any:
    """Return tag -> complete mapping for map-keyed or list-keyed YANG/VyOS data."""
    if collection is _MISSING:
        return {}
    if collection is _UNKNOWN:
        return _UNKNOWN
    entries: list[tuple[str, Mapping[str, Any]]] = []
    if isinstance(collection, list):
        for entry in collection:
            if not isinstance(entry, Mapping):
                return _UNKNOWN
            identity = _identity(entry, identities)
            if identity in (_MISSING, _UNKNOWN):
                return _UNKNOWN
            entries.append((str(identity), entry))
    elif isinstance(collection, Mapping):
        own = _identity(collection, identities)
        if own is _UNKNOWN:
            return _UNKNOWN
        if own is not _MISSING:
            entries.append((str(own), collection))
        else:
            for key, value in collection.items():
                if not isinstance(value, Mapping):
                    return _UNKNOWN
                entries.append((_local(key), value))
    else:
        return _UNKNOWN
    result: dict[str, Mapping[str, Any]] = {}
    for identity, entry in entries:
        if identity in result:
            return _UNKNOWN
        result[identity] = entry
    return result


def _flatten(node: Any, prefix: tuple[str, ...] = ()) -> NativeLeaves | None:
    leaves: list[tuple[tuple[str, ...], str | None]] = []
    if isinstance(node, Mapping):
        normalized: dict[str, Any] = {}
        for raw_key, value in node.items():
            key = _local(raw_key)
            if not key or key in normalized or any(mark in key for mark in ("\0", "\n", "\r")):
                return None
            normalized[key] = value
        if not normalized:
            return ((prefix, None),) if prefix else ()
        for key, value in sorted(normalized.items()):
            nested = _flatten(value, prefix + (key,))
            if nested is None:
                return None
            leaves.extend(nested)
    elif isinstance(node, list):
        # Anonymous object arrays cannot be turned back into an exact CLI path.  The
        # keyed SR Linux next-hop list is handled explicitly before this helper.
        if any(isinstance(value, (Mapping, list, tuple, set)) for value in node):
            return None
        for value in node:
            nested = _flatten(value, prefix)
            if nested is None:
                return None
            leaves.extend(nested)
    elif node is None or node == "":
        if not prefix:
            return None
        leaves.append((prefix, None))
    elif isinstance(node, (str, int, float, bool)):
        if not prefix:
            return None
        text = str(node).lower() if isinstance(node, bool) else str(node)
        if any(mark in text for mark in ("\0", "\n", "\r")):
            return None
        leaves.append((prefix, text))
    else:
        return None
    return tuple(sorted(leaves, key=lambda leaf: (leaf[0], leaf[1] or "")))


def _prefix(value: Any) -> str | object:
    text = _scalar(value, required=True)
    if text is _UNKNOWN:
        return _UNKNOWN
    assert isinstance(text, str)
    if text == "default":
        return "0.0.0.0/0"
    try:
        parsed = ipaddress.ip_network(text if "/" in text else f"{text}/32",
                                     strict=False)
    except ValueError:
        return _UNKNOWN
    return str(parsed) if isinstance(parsed, ipaddress.IPv4Network) else _UNKNOWN


def _address(value: Any) -> str | object:
    text = _scalar(value, required=True)
    if text is _UNKNOWN:
        return _UNKNOWN
    try:
        parsed = ipaddress.ip_address(str(text))
    except ValueError:
        return _UNKNOWN
    return str(parsed) if isinstance(parsed, ipaddress.IPv4Address) else _UNKNOWN


def _via_address(tokens: tuple[str, ...], index: int) -> str | object:
    cursor = index + 1
    if cursor < len(tokens) and tokens[cursor] in _VIA_FAMILIES:
        cursor += 1
    return _address(tokens[cursor]) if cursor < len(tokens) else _UNKNOWN


def _bounded_integer(value: str, minimum: int, maximum: int) -> bool:
    return value.isdecimal() and minimum <= int(value) <= maximum


def _linux_route_value(option: str, value: str) -> bool:
    if option == "tos":
        try:
            number = int(value, 0)
        except ValueError:
            return False
        return 0 <= number <= 255
    if option == "table":
        return value in {"local", "main", "default", "all"} \
            or _bounded_integer(value, 1, 2 ** 32 - 1)
    if option == "proto":
        return value in {"kernel", "boot", "static"} \
            or _bounded_integer(value, 0, 255)
    if option == "scope":
        return value in {"host", "link", "global"} \
            or _bounded_integer(value, 0, 255)
    if option == "metric":
        return _bounded_integer(value, 0, 2 ** 32 - 1)
    if option == "ttl-propagate":
        return value in {"enabled", "disabled"}
    if option in {"src", "as"}:
        return _address(value) is not _UNKNOWN
    if option in {"mtu", "advmss", "reordering", "window", "cwnd",
                  "initcwnd", "ssthresh", "hoplimit", "initrwnd"}:
        return _bounded_integer(value, 0, 2 ** 32 - 1)
    if option in {"rtt", "rttvar", "rto_min", "expires"}:
        return bool(_ROUTE_TIME.fullmatch(value))
    if option == "features":
        return value == "ecn"
    if option in {"quickack", "fastopen_no_cookie"}:
        return value in {"0", "1"}
    if option == "pref":
        return value in {"low", "medium", "high"}
    if option in {"realms", "congctl", "realm"}:
        return bool(_ROUTE_NAME.fullmatch(value))
    return False


def _linux_replay_via(tokens: tuple[str, ...], index: int) -> int | None:
    if index >= len(tokens) or tokens[index] != "via":
        return None
    index += 1
    if index < len(tokens) and tokens[index] in _LINUX_ROUTE_VIA_FAMILIES:
        index += 1
    if index >= len(tokens) or _address(tokens[index]) is _UNKNOWN:
        return None
    return index + 1


def _linux_replay_head(tokens: tuple[str, ...], route_type: str | None, *,
                       multipath: bool) -> bool:
    seen: set[str] = set()
    via_seen = False
    index = 0
    while index < len(tokens):
        option = tokens[index]
        if option in seen:
            return False
        if option == "via":
            if multipath or route_type in _DISCARD_TYPES:
                return False
            next_index = _linux_replay_via(tokens, index)
            if next_index is None:
                return False
            index, via_seen = next_index, True
            seen.add(option)
            continue
        if option in _LINUX_ROUTE_FLAGS:
            if multipath or not via_seen:
                return False
            seen.add(option)
            index += 1
            continue
        if option in _LINUX_ROUTE_NH_OPTIONS:
            if multipath or not via_seen or index + 1 >= len(tokens):
                return False
            value = tokens[index + 1]
            if option == "dev":
                valid = bool(_INTERFACE.fullmatch(value))
            elif option == "weight":
                valid = _bounded_integer(value, 1, 256)
            else:
                valid = _linux_route_value(option, value)
            if not valid:
                return False
            seen.add(option)
            index += 2
            continue
        if option in _LINUX_ROUTE_NODE_OPTIONS | _LINUX_ROUTE_INFO_OPTIONS:
            if index + 1 >= len(tokens):
                return False
            if option == "as" and tokens[index + 1] == "to":
                if index + 2 >= len(tokens):
                    return False
                value, width = tokens[index + 2], 3
            else:
                value, width = tokens[index + 1], 2
            if not _linux_route_value(option, value):
                return False
            seen.add(option)
            index += width
            continue
        return False
    return multipath or route_type in _DISCARD_TYPES or via_seen


def _linux_replay_legs(tokens: tuple[str, ...]) -> bool:
    index = 0
    while index < len(tokens):
        if tokens[index] != "nexthop":
            return False
        next_index = _linux_replay_via(tokens, index + 1)
        if next_index is None:
            return False
        index = next_index
        seen: set[str] = set()
        while index < len(tokens) and tokens[index] != "nexthop":
            option = tokens[index]
            if option in seen:
                return False
            if option in _LINUX_ROUTE_FLAGS:
                seen.add(option)
                index += 1
                continue
            if option not in _LINUX_ROUTE_NH_OPTIONS or index + 1 >= len(tokens):
                return False
            value = tokens[index + 1]
            if option == "dev":
                valid = bool(_INTERFACE.fullmatch(value))
            elif option == "weight":
                valid = _bounded_integer(value, 1, 256)
            else:
                valid = _linux_route_value(option, value)
            if not valid:
                return False
            seen.add(option)
            index += 2
    return True


def _linux_row_replayable(tokens: tuple[str, ...]) -> bool:
    """Conservatively recognize rows accepted again by ``ip route replace``.

    ``ip route show`` also emits operational flags such as ``linkdown``, ``cache`` and
    ``error``.  Unknown tokens stay useful as occupancy evidence but must never be
    interpolated into rollback commands.
    """
    if not tokens:
        return False
    index = 0
    route_type = None
    if tokens[0] in _ROUTE_TYPES:
        route_type = tokens[0]
        if route_type not in _LINUX_ROUTE_TYPES:
            return False
        index += 1
    if index >= len(tokens) or _prefix(tokens[index]) is _UNKNOWN:
        return False
    tail = tokens[index + 1:]
    if not tail:
        return route_type in _DISCARD_TYPES
    if "nexthop" in tail:
        first = tail.index("nexthop")
        return _linux_replay_head(tail[:first], route_type, multipath=True) \
            and _linux_replay_legs(tail[first:])
    return _linux_replay_head(tail, route_type, multipath=False)


def _linux_held_addresses(root: Any) -> dict[str, tuple[str, ...]] | None:
    """Each interface's IPv4 addresses (CIDR) in the capture the routes came from.

    None when ``ip -o -4 addr show`` did not succeed or a row is unreadable: what an
    interface holds is then unknown, which is not the same as holding nothing.
    """
    observed = _linux_addresses(root, command_key="addr", family="ipv4")
    if not isinstance(observed, list):
        return None
    held: dict[str, list[str]] = {}
    for item in observed:
        name = (f"{item.interface}.{item.subinterface}" if item.subinterface
                else item.interface)
        held.setdefault(name, []).append(item.value.cidr)
    return {name: tuple(sorted(cidrs)) for name, cidrs in held.items()}


def _linux_dev_addresses(tokens: tuple[str, ...],
                         held: dict[str, tuple[str, ...]] | None) -> tuple[str, ...] | None:
    devices = [index for index, token in enumerate(tokens) if token == "dev"]
    if held is None or len(devices) != 1 or devices[0] + 1 >= len(tokens):
        return None
    return held.get(tokens[devices[0] + 1], ())


def _linux_snapshot(source: Any) -> Any:
    root = _root(source, "route")
    if root is _UNKNOWN:
        return _UNKNOWN
    command_ok_node = _field(root, "_command_ok")
    command_ok = (_field(command_ok_node, "route")
                  if command_ok_node not in (_MISSING, _UNKNOWN) else _MISSING)
    if (command_ok is not _MISSING and not isinstance(command_ok, bool)) \
            or command_ok is False:
        return _UNKNOWN
    text = _field(root, "route")
    if text is _UNKNOWN or text is _MISSING or not isinstance(text, str):
        return _UNKNOWN
    if not text.strip():
        # ANI preserves per-command success separately because failed and genuinely
        # empty shell output have the same text.  Older captures without that bit stay
        # unknown rather than turning graph absence into a false vacancy claim.
        return {} if command_ok is True else _UNKNOWN
    held = _linux_held_addresses(root)
    routes: dict[str, LinuxRouteNativeValue] = {}
    for raw in text.splitlines():
        line = raw.replace("\\", " ").strip()
        if not line:
            continue
        try:
            tokens = tuple(shlex.split(line, posix=True))
        except ValueError:
            return _UNKNOWN
        if not tokens or any(not token or any(mark in token for mark in ("\0", "\n", "\r"))
                             for token in tokens):
            return _UNKNOWN
        offset = 1 if tokens[0] in _ROUTE_TYPES else 0
        if len(tokens) <= offset:
            return _UNKNOWN
        prefix = _prefix(tokens[offset])
        if prefix is _UNKNOWN or prefix in routes:
            return _UNKNOWN
        hops: list[str] = []
        for index, token in enumerate(tokens):
            if token != "via":
                continue
            hop = _via_address(tokens, index)
            if hop is _UNKNOWN:
                return _UNKNOWN
            hops.append(str(hop))
        if len(hops) != len(set(hops)):
            return _UNKNOWN
        discard = tokens[0] in _DISCARD_TYPES
        if discard and hops:
            return _UNKNOWN
        protocol_indexes = [index for index, token in enumerate(tokens)
                            if token == "proto"]
        if any(index + 1 >= len(tokens) for index in protocol_indexes) \
                or len(protocol_indexes) > 1:
            return _UNKNOWN
        protocol = (tokens[protocol_indexes[0] + 1]
                    if protocol_indexes else "boot")
        routes[str(prefix)] = LinuxRouteNativeValue(
            RouteValue(discard, tuple(sorted(hops))), tokens,
            replayable=_linux_row_replayable(tokens),
            static_compatible=protocol in {"boot", "static"},
            dev_addresses=_linux_dev_addresses(tokens, held))
    return routes


def _vyos_snapshot(source: Any) -> Any:
    root = _root(source, "protocols")
    if root is _UNKNOWN:
        return _UNKNOWN
    collection = _path(root, "protocols", "static", "route")
    entries = _tagged(collection, ("prefix", "route", "tagnode"))
    if entries is _UNKNOWN:
        return _UNKNOWN
    routes: dict[str, VyOSRouteNativeValue] = {}
    for raw_prefix, node in entries.items():
        prefix = _prefix(raw_prefix)
        if prefix is _UNKNOWN or prefix in routes:
            return _UNKNOWN
        leaves = _flatten(_without(node, {"prefix", "route", "tagnode"}))
        if leaves is None:
            return _UNKNOWN
        hops = {path[1] for path, _value in leaves
                if len(path) >= 2 and path[0] == "next-hop"}
        if any(_address(hop) is _UNKNOWN for hop in hops):
            return _UNKNOWN
        discard = any(path and path[0] in {"blackhole", "reject"}
                      for path, _value in leaves)
        if discard and hops:
            return _UNKNOWN
        routes[str(prefix)] = VyOSRouteNativeValue(
            RouteValue(discard, tuple(sorted(hops))), leaves)
    return routes


def _srl_group(name: str, node: Mapping[str, Any]) -> Any:
    raw = _without(node, {"name"})
    blackhole_field = _field(raw, "blackhole")
    if blackhole_field is _UNKNOWN:
        return _UNKNOWN
    # `blackhole` is a presence container: writing the field IS the fact, and
    # collectors spell it as `{}`, as null, with its own children, or as a bare
    # boolean.  apply_graph reads the same leaf by presence alone, so accepting only
    # some spellings here made the two readers disagree about one device -- and this
    # reader's disagreement is total: _srl_snapshot turns any unparsed group into
    # unknown evidence for every route and group on the device, refusing repairs to
    # seats that parsed over a group none of them names.  Presence is the fact here
    # too.
    blackhole = blackhole_field is not _MISSING
    collection = _field(raw, "nexthop")
    entries = _tagged(collection, ("index", "next-hop"))
    if entries is _UNKNOWN:
        return _UNKNOWN

    members: list[SRLinuxNextHopNativeValue] = []
    group_leaves: list[tuple[tuple[str, ...], str | None]] = []
    parent_raw = _without(raw, {"nexthop", "blackhole"})
    parent_leaves = _flatten(parent_raw)
    if parent_leaves is None:
        return _UNKNOWN
    group_leaves.extend(parent_leaves)
    if blackhole:
        # A presence container carries no value to restore, so every childless
        # rendering replays as the one command the platform spells for it; a
        # rendering with real children keeps them, exactly as read.
        nested: NativeLeaves | None = ((("blackhole",), None),)
        if isinstance(blackhole_field, Mapping) and blackhole_field:
            nested = _flatten(blackhole_field, ("blackhole",))
        if nested is None:
            return _UNKNOWN
        group_leaves.extend(nested)
    seen_addresses: set[str] = set()
    for index, member in entries.items():
        address = _address(_field(member, "ip-address"))
        if address is _UNKNOWN or str(address) in seen_addresses:
            return _UNKNOWN
        seen_addresses.add(str(address))
        leaves = _flatten(_without(member, {"index", "next-hop"}))
        if leaves is None:
            return _UNKNOWN
        members.append(SRLinuxNextHopNativeValue(index, str(address), leaves))
        group_leaves.extend(
            (("nexthop", index) + path, value) for path, value in leaves)
    if blackhole and members:
        return _UNKNOWN
    members.sort(key=lambda member: member.index)
    return SRLinuxNextHopGroupNativeValue(
        name=name,
        blackhole=blackhole,
        next_hops=tuple(members),
        leaves=tuple(sorted(group_leaves,
                            key=lambda leaf: (leaf[0], leaf[1] or ""))),
    )


def _srl_snapshot(source: Any) -> Any:
    root = _root(source, "network-instance")
    if root is _UNKNOWN:
        return _UNKNOWN
    instances = _tagged(_field(root, "network-instance"), ("name",))
    if instances is _UNKNOWN or "default" not in instances:
        return _UNKNOWN
    instance = instances["default"]

    group_collection = _path(instance, "next-hop-groups", "group")
    group_nodes = _tagged(group_collection, ("name",))
    if group_nodes is _UNKNOWN:
        return _UNKNOWN
    groups: dict[str, SRLinuxNextHopGroupNativeValue] = {}
    for name, node in group_nodes.items():
        parsed = _srl_group(name, node)
        if parsed is _UNKNOWN:
            return _UNKNOWN
        groups[name] = parsed

    route_collection = _path(instance, "static-routes", "route")
    route_nodes = _tagged(route_collection, ("prefix",))
    if route_nodes is _UNKNOWN:
        return _UNKNOWN
    routes: dict[str, SRLinuxRouteNativeValue] = {}
    for raw_prefix, node in route_nodes.items():
        prefix = _prefix(raw_prefix)
        if prefix is _UNKNOWN or prefix in routes:
            return _UNKNOWN
        leaves = _flatten(_without(node, {"prefix"}))
        group_name = _scalar(_field(node, "next-hop-group"), required=True)
        if leaves is None or group_name is _UNKNOWN or str(group_name) not in groups:
            return _UNKNOWN
        group = groups[str(group_name)]
        routes[str(prefix)] = SRLinuxRouteNativeValue(
            RouteValue(group.blackhole, group.addresses), leaves, group)
    return routes, groups


def route_native_evidence(
        device_data: Mapping[str, Any] | None,
        ctx_before: GraphContext,
        ctx_after: GraphContext,
        ) -> RouteNativeEvidence:
    """Extract explicit vacancy or complete occupants for graph-touched route seats."""
    old, new = _project(ctx_before), _project(ctx_after)
    seats = {record.seat for record in old.routes.values()}
    seats.update(record.seat for record in new.routes.values())
    by_target: dict[str, set[RouteSeat]] = {}
    for seat in seats:
        by_target.setdefault(seat.target, set()).add(seat)

    routes: dict[RouteSeat, Any] = {}
    srl_groups: dict[SRLinuxNextHopGroupSeat, SRLinuxNextHopGroupNativeValue] = {}
    complete_srl_targets: set[str] = set()
    for target, target_seats in sorted(by_target.items()):
        record = (device_data or {}).get(target)
        if not isinstance(record, Mapping):
            continue
        running = record.get("running")
        kind = ctx_after.kind_of(target) or ctx_before.kind_of(target)
        if kind == "linux":
            snapshot = _linux_snapshot(running)
        elif kind in _VYOS_KINDS:
            snapshot = _vyos_snapshot(running)
        elif kind == "nokia_srlinux":
            parsed = _srl_snapshot(running)
            if parsed is _UNKNOWN:
                continue
            snapshot, groups = parsed
            complete_srl_targets.add(target)
            for name, group in groups.items():
                srl_groups[SRLinuxNextHopGroupSeat(target, name)] = group
        else:
            continue
        if snapshot is _UNKNOWN:
            continue
        for seat in target_seats:
            routes[seat] = snapshot.get(seat.prefix)

    return RouteNativeEvidence(
        routes=routes,
        srl_groups=srl_groups,
        complete_srl_group_targets=frozenset(complete_srl_targets),
    )


__all__ = ["route_native_evidence"]
