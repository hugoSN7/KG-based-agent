"""Structured native evidence for interface addresses and VyOS zone members."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import ipaddress
import re
import shlex
from typing import Any

from .address_reconcile import (
    AddressNativeEvidence,
    AddressNativeValue,
    AddressSeat,
    _project as project_addresses,
)
from .backends.vyos import VYOS_INTERFACE_FAMILIES, vyos_interface_family
from .context import GraphContext
from .vlan_reconcile import (
    PortModeObservation,
    VlanMembershipNativeEvidence,
    VlanMembershipObservation,
    VlanSeat,
    _project as project_vlans,
    port_mode_seats,
)
from .interface_reconcile import (
    AdminNativeEvidence,
    AdminSeat,
    MembershipSeat,
    MtuNativeEvidence,
    MtuSeat,
    ZoneMembershipNativeEvidence,
    ZoneMembershipObservation,
    _memberships,
    _project as project_interfaces,
)

_MISSING = object()
_UNKNOWN = object()
_CIDR_SLOT = object()
_VYOS_KINDS = frozenset({"vyos", "vyosnetworks_vyos"})

_LINUX_LINK = re.compile(
    r"^\s*\d+:\s+([^:\s]+):\s+<([^>]*)>(?:\s+.*)?$")


def _local(key: Any) -> str:
    return str(key).split(":", 1)[-1]


def _field(node: Any, name: str) -> Any:
    if not isinstance(node, Mapping):
        return _UNKNOWN
    values = [value for key, value in node.items() if _local(key) == name]
    if not values:
        return _MISSING
    return values[0] if len(values) == 1 else _UNKNOWN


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


def _scalar(value: Any) -> str | object:
    if value in (_MISSING, _UNKNOWN) or value is None \
            or isinstance(value, (Mapping, list, tuple, set)):
        return _UNKNOWN
    text = str(value)
    return text if text and not any(mark in text for mark in ("\0", "\r", "\n")) \
        else _UNKNOWN


def _identity(node: Mapping[str, Any], names: tuple[str, ...]) -> Any:
    values: list[str] = []
    for name in names:
        value = _field(node, name)
        if value is _UNKNOWN:
            return _UNKNOWN
        if value is not _MISSING:
            parsed = _scalar(value)
            if parsed is _UNKNOWN:
                return _UNKNOWN
            values.append(str(parsed))
    if not values:
        return _MISSING
    return values[0] if len(set(values)) == 1 else _UNKNOWN


def _tagged(collection: Any, identities: tuple[str, ...]) -> Any:
    """Normalize map-keyed and list-keyed configuration collections."""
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


def _without(node: Mapping[str, Any], names: set[str]) -> dict[str, Any]:
    return {str(key): value for key, value in node.items()
            if _local(key) not in names}


def _flatten(node: Any, prefix: tuple[str, ...] = ()):
    leaves: list[tuple[tuple[str, ...], str | None]] = []
    if isinstance(node, Mapping):
        normalized: dict[str, Any] = {}
        for key, value in node.items():
            local = _local(key)
            if not local or local in normalized:
                return None
            normalized[local] = value
        if not normalized:
            return ((prefix, None),) if prefix else ()
        for key, value in sorted(normalized.items()):
            nested = _flatten(value, prefix + (key,))
            if nested is None:
                return None
            leaves.extend(nested)
    elif isinstance(node, list):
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
        if any(mark in text for mark in ("\0", "\r", "\n", ";")):
            return None
        leaves.append((prefix, text))
    else:
        return None
    return tuple(sorted(leaves, key=lambda leaf: (leaf[0], leaf[1] or "")))


def _cli(tokens: tuple[str, ...]) -> str:
    if any(not token or any(mark in token for mark in ("\0", "\r", "\n", ";"))
           for token in tokens):
        raise ValueError("unsafe token in native address evidence")
    return shlex.join(tokens)


def _parsed_cidr(value: str):
    try:
        parsed = ipaddress.ip_interface(value)
    except ValueError:
        return _UNKNOWN
    family = "ipv4" if parsed.version == 4 else "ipv6"
    return family, str(parsed), str(parsed.ip)


def _srl_admin_states(source: Any, candidates: set[AdminSeat]) -> Any:
    """Configured SR Linux admin leaves; never consult the state datastore."""
    root = _root(source, "interface")
    if root is _UNKNOWN:
        return _UNKNOWN
    interfaces = _tagged(_field(root, "interface"), ("name",))
    if interfaces is _UNKNOWN:
        return _UNKNOWN
    states: dict[AdminSeat, bool] = {}
    for seat in sorted(candidates, key=lambda value: value.sort_key):
        node = interfaces.get(seat.interface)
        if node is None:
            continue
        if seat.subinterface is not None:
            children = _tagged(
                _field(node, "subinterface"), ("index", "subinterface"))
            if children is _UNKNOWN:
                continue
            node = children.get(seat.subinterface)
            if node is None:
                continue
        raw = _field(node, "admin-state")
        if raw == "enable":
            states[seat] = True
        elif raw == "disable":
            states[seat] = False
        # Missing, duplicated, structured, or foreign values stay unknown.
    return states


def _vyos_interfaces(root: Any) -> Any:
    """Every configured VyOS interface by name, whichever tree it lives under."""
    merged: dict[str, Any] = {}
    for _prefix, family in VYOS_INTERFACE_FAMILIES:
        nodes = _tagged(_path(root, "interfaces", family), ("name", "tagnode"))
        if nodes is _UNKNOWN:
            return _UNKNOWN
        merged.update({name: node for name, node in nodes.items()
                       if vyos_interface_family(name) == family})
    return merged


_EOS_KIND = "arista_ceos"
_EOS_VLAN_RANGE = re.compile(r"^(\d+)-(\d+)$")


def _eos_blocks(source: Any) -> Any:
    """The running configuration of an EOS switch as EOS prints it in JSON: every
    block keyed by the line opening it, its `cmds` the lines beneath."""
    if not isinstance(source, Mapping):
        return _UNKNOWN
    cmds = source.get("cmds")
    if cmds is None and isinstance(source.get("data"), Mapping):
        cmds = source["data"].get("cmds")
    return cmds if isinstance(cmds, Mapping) else _UNKNOWN


def _eos_interfaces(source: Any) -> Any:
    """`{interface name: [its configuration lines]}`; a line EOS prints only when it
    is not the default (`shutdown`, `switchport mode trunk`), so its absence is the
    configured default."""
    blocks = _eos_blocks(source)
    if blocks is _UNKNOWN:
        return _UNKNOWN
    interfaces: dict[str, list[str]] = {}
    for key, block in blocks.items():
        if not str(key).startswith("interface "):
            continue
        lines = (block or {}).get("cmds") if isinstance(block, Mapping) else None
        if lines is not None and not isinstance(lines, Mapping):
            return _UNKNOWN
        interfaces[str(key).removeprefix("interface ")] = [str(line) for line in (lines or {})]
    return interfaces


def _eos_vlans(blocks: Mapping[str, Any]) -> set[int]:
    vlans = {1}
    for key in blocks:
        text = str(key)
        if not text.startswith("vlan "):
            continue
        for token in text.removeprefix("vlan ").split(","):
            token = token.strip()
            if token.isdigit():
                vlans.add(int(token))
            elif match := _EOS_VLAN_RANGE.match(token):
                vlans.update(range(int(match.group(1)), int(match.group(2)) + 1))
    return vlans


def _eos_admin_states(source: Any, candidates: set[AdminSeat]) -> Any:
    """Configured EOS state: the presence of `shutdown` in the interface's block."""
    interfaces = _eos_interfaces(source)
    if interfaces is _UNKNOWN:
        return _UNKNOWN
    states: dict[AdminSeat, bool] = {}
    for seat in sorted(candidates, key=lambda value: value.sort_key):
        lines = interfaces.get(seat.interface)
        if lines is None or seat.subinterface is not None:
            continue
        states[seat] = "shutdown" not in lines
    return states


def _eos_mtus(source: Any, candidates: set[MtuSeat]) -> Any:
    """Configured EOS `mtu` -- the IP MTU -- of an interface; None at the default."""
    interfaces = _eos_interfaces(source)
    if interfaces is _UNKNOWN:
        return _UNKNOWN
    values: dict[MtuSeat, int | None] = {}
    for seat in sorted(candidates, key=lambda value: value.sort_key):
        lines = interfaces.get(seat.interface)
        if seat.layer != "ip" or lines is None or seat.subinterface is not None:
            continue
        configured = [line.removeprefix("mtu ") for line in lines if line.startswith("mtu ")]
        if not configured:
            values[seat] = None
        elif configured[0].isdigit():
            values[seat] = int(configured[0])
    return values


def _eos_vlan_memberships(source: Any, candidates: set[VlanSeat]) -> Any:
    """Configured EOS VLAN membership, read off the running configuration only.

    A port is a trunk under `switchport mode trunk` and an access port otherwise; a
    trunk carries its `allowed vlan` list, or every VLAN when it names none (the MLAG
    peer-link), an access port its `access vlan`, VLAN 1 when it names none. The VLAN
    exists when the switch declares it (`vlan N`).
    """
    blocks = _eos_blocks(source)
    interfaces = _eos_interfaces(source)
    if blocks is _UNKNOWN or interfaces is _UNKNOWN:
        return _UNKNOWN
    vlans = _eos_vlans(blocks)
    observed: dict[VlanSeat, VlanMembershipObservation] = {}
    for seat in sorted(candidates):
        lines = interfaces.get(seat.port)
        if lines is None or "no switchport" in lines:
            observed[seat] = VlanMembershipObservation(
                present=False, vlan_exists=seat.vlan in vlans,
                tagged=None if lines is None else False)
            continue
        tagged = "switchport mode trunk" in lines
        if tagged:
            allowed = _eos_trunk_allowed(lines)
            present = seat.vlan in (vlans if allowed is None else allowed)
        else:
            present = _eos_access_vlan(lines) == seat.vlan
        observed[seat] = VlanMembershipObservation(
            present=present, vlan_exists=seat.vlan in vlans, tagged=tagged)
    return observed


def _eos_trunk_allowed(lines: list[str]) -> frozenset[int] | None:
    """The VLANs a port's `switchport trunk allowed vlan` line names, None without one
    (a trunk then carries every VLAN). EOS keeps the line on an access port, where it
    waits for the port to become a trunk again."""
    allowed = next((line.removeprefix("switchport trunk allowed vlan ")
                    for line in lines if line.startswith("switchport trunk allowed vlan ")), None)
    if allowed is None:
        return None
    members: set[int] = set()
    if allowed.strip().lower() == "none":
        return frozenset()
    for token in allowed.split(","):
        token = token.strip()
        if token.isdigit():
            members.add(int(token))
        elif match := _EOS_VLAN_RANGE.match(token):
            members.update(range(int(match.group(1)), int(match.group(2)) + 1))
    return frozenset(members)


def _eos_access_vlan(lines: list[str]) -> int | None:
    """A port's `switchport access vlan`, VLAN 1 when it names none."""
    access = next((line.removeprefix("switchport access vlan ")
                   for line in lines if line.startswith("switchport access vlan ")), "1")
    return int(access) if access.isdigit() else None


def _eos_port_modes(source: Any, ports: set[str]) -> Any:
    """The live mode of each switchport, with the access VLAN and the trunk allowed list
    it keeps whatever its mode: a mode change and the joins after it are judged on them.
    A port the configuration does not hold, or a routed one, has no mode to observe."""
    interfaces = _eos_interfaces(source)
    if interfaces is _UNKNOWN:
        return _UNKNOWN
    observed: dict[str, PortModeObservation] = {}
    for port in sorted(ports):
        lines = interfaces.get(port)
        if lines is None or "no switchport" in lines:
            observed[port] = PortModeObservation(tagged=None)
            continue
        observed[port] = PortModeObservation(
            tagged="switchport mode trunk" in lines,
            access_vlan=_eos_access_vlan(lines),
            trunk_allowed=_eos_trunk_allowed(lines))
    return observed


def _vyos_admin_states(source: Any, candidates: set[AdminSeat]) -> Any:
    """Configured VyOS state: presence of the valueless ``disable`` leaf."""
    root = _root(source, "interfaces")
    if root is _UNKNOWN:
        return _UNKNOWN
    interfaces = _vyos_interfaces(root)
    if interfaces is _UNKNOWN:
        return _UNKNOWN
    states: dict[AdminSeat, bool] = {}
    for seat in sorted(candidates, key=lambda value: value.sort_key):
        node = interfaces.get(seat.interface)
        if node is None:
            continue
        if seat.subinterface is not None:
            children = _tagged(
                _field(node, "vif"), ("vif", "id", "tagnode"))
            if children is _UNKNOWN:
                continue
            node = children.get(seat.subinterface)
            if node is None:
                continue
        disable = _field(node, "disable")
        if disable is _MISSING:
            states[seat] = True
        elif disable is None or disable == "" or (
                isinstance(disable, Mapping) and not disable):
            states[seat] = False
        # A valued/duplicated disable leaf is not native VyOS JSON evidence.
    return states


def _linux_admin_states(source: Any, candidates: set[AdminSeat]) -> Any:
    """Administrative Linux link flags from one successful ``ip -o link`` read.

    The ``UP`` flag records what ``ip link set ... up`` configures.  The later
    ``state UP/DOWN`` token is operational carrier state and is intentionally ignored.
    """
    if not isinstance(source, Mapping):
        return _UNKNOWN
    statuses = _field(source, "_command_ok")
    if not isinstance(statuses, Mapping) or _field(statuses, "link") is not True:
        return _UNKNOWN
    text = _field(source, "link")
    if not isinstance(text, str):
        return _UNKNOWN
    by_name: dict[str, bool] = {}
    for raw in text.splitlines():
        if not raw.strip():
            continue
        match = _LINUX_LINK.fullmatch(raw)
        if match is None:
            return _UNKNOWN
        name = match.group(1).split("@", 1)[0]
        flags = match.group(2).split(",")
        if not name or any(not flag for flag in flags) or name in by_name:
            return _UNKNOWN
        by_name[name] = "UP" in flags
    return {
        seat: by_name[seat.native_name]
        for seat in candidates if seat.native_name in by_name
    }


def admin_native_evidence(
        device_data: Mapping[str, Any] | None,
        ctx_before: GraphContext,
        ctx_after: GraphContext) -> AdminNativeEvidence:
    """Extract fresh configured admin preimages for graph-touched native seats."""
    old, new = project_interfaces(ctx_before), project_interfaces(ctx_after)
    seats = {
        record.admin_seat
        for projection in (old, new)
        for record in projection.records.values()
        if record.admin_seat is not None
    }
    by_target: dict[str, set[AdminSeat]] = {}
    for seat in seats:
        by_target.setdefault(seat.target, set()).add(seat)

    states: dict[AdminSeat, bool] = {}
    for target, candidates in sorted(by_target.items()):
        record = (device_data or {}).get(target)
        if not isinstance(record, Mapping) or record.get("ok") is False:
            continue
        kinds = {ctx_before.kind_of(target), ctx_after.kind_of(target)}
        if len(kinds) != 1:
            continue
        kind = next(iter(kinds))
        recorded_kind = record.get("kind")
        if recorded_kind is not None and not (
                recorded_kind == kind
                or recorded_kind in _VYOS_KINDS and kind in _VYOS_KINDS):
            continue
        running = record.get("running")
        if kind == "nokia_srlinux":
            observed = _srl_admin_states(running, candidates)
        elif kind in _VYOS_KINDS:
            observed = _vyos_admin_states(running, candidates)
        elif kind == _EOS_KIND:
            observed = _eos_admin_states(running, candidates)
        elif kind == "linux":
            observed = _linux_admin_states(running, candidates)
        else:
            continue
        if observed is not _UNKNOWN:
            states.update(observed)
    return AdminNativeEvidence(states=states)


_LINUX_MTU = re.compile(r"\bmtu (\d+)\b")


def _mtu_leaf(raw: Any) -> int | None | object:
    """A configured MTU leaf: None when the leaf is absent (the platform default),
    the integer when it holds one, unknown for anything else."""
    if raw is _MISSING:
        return None
    text = _scalar(raw)
    if text is _UNKNOWN:
        return _UNKNOWN
    try:
        value = int(str(text).strip())
    except ValueError:
        return _UNKNOWN
    return value if value > 0 else _UNKNOWN


def _srl_mtus(source: Any, candidates: set[MtuSeat]) -> Any:
    """Configured SR Linux MTU leaves: the port `mtu`, a subinterface's `ip-mtu`.

    Running configuration only, as in the generator: the state datastore reports the
    platform default on every port, and a default is the absence of the leaf here.
    """
    root = _root(source, "interface")
    if root is _UNKNOWN:
        return _UNKNOWN
    interfaces = _tagged(_field(root, "interface"), ("name",))
    if interfaces is _UNKNOWN:
        return _UNKNOWN
    values: dict[MtuSeat, int | None] = {}
    for seat in sorted(candidates, key=lambda value: value.sort_key):
        node = interfaces.get(seat.interface)
        if node is None:
            continue
        if seat.layer == "port":
            raw = _field(node, "mtu")
        elif seat.layer == "ip":
            children = _tagged(
                _field(node, "subinterface"), ("index", "subinterface"))
            if children is _UNKNOWN:
                continue
            child = children.get(seat.subinterface if seat.subinterface is not None
                                 else "0")
            if child is None:
                continue
            raw = _field(child, "ip-mtu")
        else:
            continue
        value = _mtu_leaf(raw)
        if value is not _UNKNOWN:
            values[seat] = value
    return values


def _vyos_mtus(source: Any, candidates: set[MtuSeat]) -> Any:
    """Configured VyOS `mtu` of an ethernet interface or one of its vifs."""
    root = _root(source, "interfaces")
    if root is _UNKNOWN:
        return _UNKNOWN
    interfaces = _vyos_interfaces(root)
    if interfaces is _UNKNOWN:
        return _UNKNOWN
    values: dict[MtuSeat, int | None] = {}
    for seat in sorted(candidates, key=lambda value: value.sort_key):
        if seat.layer != "ip":
            continue
        node = interfaces.get(seat.interface)
        if node is None:
            continue
        if seat.subinterface is not None:
            children = _tagged(
                _field(node, "vif"), ("vif", "id", "tagnode"))
            if children is _UNKNOWN:
                continue
            node = children.get(seat.subinterface)
            if node is None:
                continue
        value = _mtu_leaf(_field(node, "mtu"))
        if value is not _UNKNOWN:
            values[seat] = value
    return values


def _linux_mtus(source: Any, candidates: set[MtuSeat]) -> Any:
    """Link MTUs from the same ``ip -o link`` read the admin evidence uses.

    Linux keeps no configured leaf apart from the kernel's value, so every link reads
    as an integer and never as the default.
    """
    if not isinstance(source, Mapping):
        return _UNKNOWN
    statuses = _field(source, "_command_ok")
    if not isinstance(statuses, Mapping) or _field(statuses, "link") is not True:
        return _UNKNOWN
    text = _field(source, "link")
    if not isinstance(text, str):
        return _UNKNOWN
    by_name: dict[str, int] = {}
    for raw in text.splitlines():
        if not raw.strip():
            continue
        match = _LINUX_LINK.fullmatch(raw)
        if match is None:
            return _UNKNOWN
        name = match.group(1).split("@", 1)[0]
        if not name or name in by_name:
            return _UNKNOWN
        mtu = _LINUX_MTU.search(raw)
        if mtu is not None:
            by_name[name] = int(mtu.group(1))
    return {
        seat: by_name[seat.native_name]
        for seat in candidates
        if seat.layer == "ip" and seat.native_name in by_name
    }


def mtu_native_evidence(
        device_data: Mapping[str, Any] | None,
        ctx_before: GraphContext,
        ctx_after: GraphContext) -> MtuNativeEvidence:
    """Extract fresh configured MTU preimages for graph-touched native seats."""
    old, new = project_interfaces(ctx_before), project_interfaces(ctx_after)
    seats = {
        record.mtu_seat
        for projection in (old, new)
        for record in projection.records.values()
        if record.mtu_seat is not None
    }
    by_target: dict[str, set[MtuSeat]] = {}
    for seat in seats:
        by_target.setdefault(seat.target, set()).add(seat)

    values: dict[MtuSeat, int | None] = {}
    for target, candidates in sorted(by_target.items()):
        record = (device_data or {}).get(target)
        if not isinstance(record, Mapping) or record.get("ok") is False:
            continue
        kinds = {ctx_before.kind_of(target), ctx_after.kind_of(target)}
        if len(kinds) != 1:
            continue
        kind = next(iter(kinds))
        recorded_kind = record.get("kind")
        if recorded_kind is not None and not (
                recorded_kind == kind
                or recorded_kind in _VYOS_KINDS and kind in _VYOS_KINDS):
            continue
        running = record.get("running")
        if kind == "nokia_srlinux":
            observed = _srl_mtus(running, candidates)
        elif kind in _VYOS_KINDS:
            observed = _vyos_mtus(running, candidates)
        elif kind == _EOS_KIND:
            observed = _eos_mtus(running, candidates)
        elif kind == "linux":
            observed = _linux_mtus(running, candidates)
        else:
            continue
        if observed is not _UNKNOWN:
            values.update(observed)
    return MtuNativeEvidence(values=values)


@dataclass(frozen=True)
class _ObservedAddress:
    family: str
    interface: str
    subinterface: str
    host: str
    value: AddressNativeValue
    templates: tuple[tuple[object, ...], ...]


def _render_templates(
        templates: tuple[tuple[object, ...], ...], cidr: str) -> tuple[str, ...]:
    return tuple(_cli(tuple(
        cidr if token is _CIDR_SLOT else str(token) for token in template
    )) for template in templates)


def _address_scalars(collection: Any) -> tuple[str, ...] | object:
    if collection is _MISSING:
        return ()
    if isinstance(collection, (str, int)):
        values = [collection]
    elif isinstance(collection, list):
        values = collection
    elif isinstance(collection, Mapping):
        values = []
        for key, marker in collection.items():
            if marker not in (None, "") and not (
                    isinstance(marker, Mapping) and not marker):
                return _UNKNOWN
            values.append(_local(key))
    else:
        return _UNKNOWN
    rendered: list[str] = []
    for value in values:
        scalar = _scalar(value)
        if scalar is _UNKNOWN or str(scalar) in rendered:
            return _UNKNOWN
        rendered.append(str(scalar))
    return tuple(rendered)


def _vyos_addresses(source: Any,
                    attachments: set[tuple[str, str]]) -> Any:
    root = _root(source, "interfaces")
    if root is _UNKNOWN:
        return _UNKNOWN
    interfaces = _vyos_interfaces(root)
    if interfaces is _UNKNOWN:
        return _UNKNOWN
    observed: list[_ObservedAddress] = []
    for interface, subinterface in sorted(attachments):
        node = interfaces.get(interface)
        if node is None:
            continue
        if subinterface:
            vifs = _tagged(_field(node, "vif"), ("vif", "id", "tagnode"))
            if vifs is _UNKNOWN:
                return _UNKNOWN
            node = vifs.get(subinterface)
            if node is None:
                continue
        values = _address_scalars(_field(node, "address"))
        if values is _UNKNOWN:
            return _UNKNOWN
        for raw in values:
            parsed = _parsed_cidr(raw)
            if parsed is _UNKNOWN:
                return _UNKNOWN
            family, cidr, host = parsed
            path = ("set", "interfaces", vyos_interface_family(interface), interface)
            if subinterface:
                path += ("vif", subinterface)
            template = path + ("address", _CIDR_SLOT)
            path += ("address", cidr)
            observed.append(_ObservedAddress(
                family, interface, subinterface, host,
                AddressNativeValue(cidr, (_cli(path),)), (template,)))
    return observed


def _srl_addresses(source: Any,
                   attachments: set[tuple[str, str]]) -> Any:
    root = _root(source, "interface")
    if root is _UNKNOWN:
        return _UNKNOWN
    interfaces = _tagged(_field(root, "interface"), ("name",))
    if interfaces is _UNKNOWN:
        return _UNKNOWN
    observed: list[_ObservedAddress] = []
    for interface, subinterface in sorted(attachments):
        node = interfaces.get(interface)
        if node is None:
            continue
        subinterfaces = _tagged(
            _field(node, "subinterface"), ("index", "subinterface"))
        if subinterfaces is _UNKNOWN:
            return _UNKNOWN
        child = subinterfaces.get(subinterface)
        if child is None:
            continue
        ipv4 = _field(child, "ipv4")
        if ipv4 is _MISSING:
            continue
        if not isinstance(ipv4, Mapping):
            return _UNKNOWN
        addresses = _tagged(_field(ipv4, "address"), ("ip-prefix", "prefix"))
        if addresses is _UNKNOWN:
            return _UNKNOWN
        for raw, address in addresses.items():
            parsed = _parsed_cidr(raw)
            if parsed is _UNKNOWN or parsed[0] != "ipv4":
                return _UNKNOWN
            family, cidr, host = parsed
            leaves = _flatten(_without(address, {"ip-prefix", "prefix"}))
            if leaves is None:
                return _UNKNOWN
            base_template = (
                "set", "/", "interface", interface, "subinterface",
                subinterface, "ipv4", "address", _CIDR_SLOT)
            base = tuple(cidr if token is _CIDR_SLOT else str(token)
                         for token in base_template)
            restore = [_cli(base)]
            templates = [base_template]
            for path, value in leaves:
                tokens = base + path + (() if value is None else (value,))
                restore.append(_cli(tokens))
                templates.append(
                    base_template + path + (() if value is None else (value,)))
            observed.append(_ObservedAddress(
                family, interface, subinterface, host,
                AddressNativeValue(cidr, tuple(restore)), tuple(templates)))
    return observed


_LINUX_FLAGS = frozenset({
    "secondary", "temporary", "nodad", "optimistic", "home",
    "mngtmpaddr", "noprefixroute", "autojoin",
})
_LINUX_UNRESTORABLE_FLAGS = frozenset({
    "dynamic", "permanent", "tentative", "deprecated", "dadfailed",
})
_LINUX_FIELDS = {
    "peer": "peer", "brd": "broadcast", "broadcast": "broadcast",
    "anycast": "anycast", "scope": "scope", "metric": "metric",
    "valid_lft": "valid_lft", "preferred_lft": "preferred_lft",
}


def _linux_addresses(source: Any, *, command_key: str, family: str) -> Any:
    if not isinstance(source, Mapping):
        return _UNKNOWN
    statuses = _field(source, "_command_ok")
    if (not isinstance(statuses, Mapping)
            or _field(statuses, command_key) is not True):
        return _UNKNOWN
    text = _field(source, command_key)
    if not isinstance(text, str):
        return _UNKNOWN
    address_token = "inet" if family == "ipv4" else "inet6"
    observed: list[_ObservedAddress] = []
    for raw in text.splitlines():
        line = raw.replace("\\", " ").strip()
        if not line:
            continue
        try:
            tokens = shlex.split(line)
        except ValueError:
            return _UNKNOWN
        if len(tokens) < 4 or not tokens[0].endswith(":") \
                or not tokens[0][:-1].isdigit() or tokens[2] != address_token:
            return _UNKNOWN
        native_interface = tokens[1].split("@", 1)[0]
        parsed = _parsed_cidr(tokens[3])
        if parsed is _UNKNOWN or parsed[0] != family:
            return _UNKNOWN
        family, cidr, host = parsed
        fields: dict[str, str] = {}
        flags: list[str] = []
        label: str | None = None
        replayable = True
        index = 4
        while index < len(tokens):
            token = tokens[index]
            if token in _LINUX_FIELDS:
                if index + 1 >= len(tokens):
                    return _UNKNOWN
                name = _LINUX_FIELDS[token]
                if name in fields:
                    return _UNKNOWN
                fields[name] = tokens[index + 1]
                index += 2
            elif token in _LINUX_FLAGS:
                if token in flags:
                    return _UNKNOWN
                flags.append(token)
                index += 1
            elif token in _LINUX_UNRESTORABLE_FLAGS:
                # These are kernel-assigned/effective-state markers rather than a
                # reliably replayable `ip address replace` preimage. Keep the row's
                # identity so it still proves occupancy, but do not authorize its
                # destruction.
                replayable = False
                index += 1
            elif label is None:
                label = token
                index += 1
            else:
                # The row identity is complete even when a newer iproute2 adds an
                # option this compiler cannot replay. Isolate that limitation to this
                # occupant instead of making unrelated address vacancy unknowable.
                replayable = False
                index += 1
        if "metric" in fields and not fields["metric"].isdigit():
            return _UNKNOWN
        for lifetime in ("valid_lft", "preferred_lft"):
            if lifetime in fields and not (
                    fields[lifetime] == "forever" or fields[lifetime].isdigit()):
                return _UNKNOWN
        interface, separator, subinterface = native_interface.rpartition(".")
        if not separator:
            interface, subinterface = native_interface, ""
        restore: list[object] = ["ip", "address", "replace", _CIDR_SLOT]
        for name in ("peer", "broadcast", "anycast"):
            if name in fields:
                restore.extend((name, fields[name]))
        restore.extend(("dev", native_interface))
        if label is not None:
            restore.extend(("label", label))
        for name in ("scope", "metric", "valid_lft", "preferred_lft"):
            if name in fields:
                restore.extend((name, fields[name]))
        restore.extend(flags)
        try:
            template = tuple(restore)
            command = _render_templates((template,), cidr)[0]
        except ValueError:
            return _UNKNOWN
        observed.append(_ObservedAddress(
            family, interface, subinterface, host,
            AddressNativeValue(cidr, (command,) if replayable else (), replayable),
            (template,) if replayable else ()))
    return observed


def _address_identity(seat: AddressSeat) -> tuple[str, str, str, str]:
    return (seat.family, seat.interface, seat.subinterface,
            str(ipaddress.ip_interface(seat.cidr).ip))


def address_native_evidence(
        device_data: Mapping[str, Any] | None,
        ctx_before: GraphContext,
        ctx_after: GraphContext) -> AddressNativeEvidence:
    """Extract explicit vacancy or complete occupants for touched address seats."""
    old, new = project_addresses(ctx_before), project_addresses(ctx_after)
    seats = {seat for record in old.records.values() for seat in record.seats}
    seats.update(seat for record in new.records.values() for seat in record.seats)
    by_target: dict[str, set[AddressSeat]] = {}
    for seat in seats:
        by_target.setdefault(seat.target, set()).add(seat)

    members: dict[AddressSeat, AddressNativeValue | None] = {}
    for target, candidates in sorted(by_target.items()):
        record = (device_data or {}).get(target)
        if not isinstance(record, Mapping) or record.get("ok") is False:
            continue
        kinds = {ctx_before.kind_of(target), ctx_after.kind_of(target)}
        if len(kinds) != 1:
            continue
        kind = next(iter(kinds))
        recorded_kind = record.get("kind")
        if recorded_kind is not None and not (
                recorded_kind == kind
                or recorded_kind in _VYOS_KINDS and kind in _VYOS_KINDS):
            continue
        running = record.get("running")
        attachments = {(seat.interface, seat.subinterface) for seat in candidates}
        if kind in _VYOS_KINDS:
            snapshot = _vyos_addresses(running, attachments)
        elif kind == "nokia_srlinux":
            snapshot = _srl_addresses(running, attachments)
        elif kind == "linux":
            linux_snapshots = {
                "ipv4": _linux_addresses(
                    running, command_key="addr", family="ipv4"),
                "ipv6": _linux_addresses(
                    running, command_key="addr6", family="ipv6"),
            }
            complete_families = {
                family for family, values in linux_snapshots.items()
                if values is not _UNKNOWN
            }
            snapshot = [
                observed
                for family in sorted(complete_families)
                for observed in linux_snapshots[family]
            ]
        else:
            continue
        if snapshot is _UNKNOWN:
            continue
        indexed: dict[tuple[str, str, str, str], list[_ObservedAddress]] = {}
        for observed in snapshot:
            key = (observed.family, observed.interface, observed.subinterface,
                   observed.host)
            indexed.setdefault(key, []).append(observed)
        for seat in candidates:
            # Linux collection completeness is family-scoped. Failure of `addr6`, for
            # example, must not erase authoritative IPv4 vacancy or manufacture IPv6
            # vacancy from an unobserved table.
            if kind == "linux" and seat.family not in complete_families:
                continue
            matches = indexed.get(_address_identity(seat), [])
            if not matches:
                members[seat] = None
            elif len(matches) == 1:
                observed = matches[0]
                value = observed.value
                members[seat] = AddressNativeValue(
                    cidr=value.cidr,
                    restore=value.restore,
                    exact=value.exact,
                    retarget=(_render_templates(observed.templates, seat.cidr)
                              if value.exact and observed.templates else None),
                )
            # More than one live row for the same host identity is ambiguous.
    return AddressNativeEvidence(members=members)


def _member_scalars(collection: Any) -> tuple[str, ...] | object:
    values = _address_scalars(collection)
    if values is _UNKNOWN:
        return _UNKNOWN
    if any(not value or any(mark in value for mark in ("\0", "\r", "\n", ";", " "))
           for value in values):
        return _UNKNOWN
    return values


def _vyos_zone_snapshot(source: Any) -> Any:
    root = _root(source, "firewall")
    if root is _UNKNOWN:
        return _UNKNOWN
    zones = _tagged(_path(root, "firewall", "zone"), ("name", "tagnode"))
    if zones is _UNKNOWN:
        return _UNKNOWN
    by_member: dict[str, set[str]] = {}
    for zone, node in zones.items():
        members = _member_scalars(_field(node, "interface"))
        if members is _UNKNOWN:
            return _UNKNOWN
        for member in members:
            by_member.setdefault(member, set()).add(zone)
    return {member: frozenset(values) for member, values in by_member.items()}


def zone_membership_native_evidence(
        device_data: Mapping[str, Any] | None,
        ctx_before: GraphContext,
        ctx_after: GraphContext) -> ZoneMembershipNativeEvidence:
    """Extract functional live zone occupancy for graph-touched members."""
    old, new = project_interfaces(ctx_before), project_interfaces(ctx_after)
    old_members = _memberships(old.records)
    new_members = _memberships(new.records)
    seats = set(old_members) | set(new_members)
    by_target: dict[str, set[MembershipSeat]] = {}
    for seat in seats:
        by_target.setdefault(seat.target, set()).add(seat)

    memberships: dict[MembershipSeat, ZoneMembershipObservation] = {}
    for target, candidates in sorted(by_target.items()):
        kinds = {ctx_before.kind_of(target), ctx_after.kind_of(target)}
        if len(kinds) != 1 or next(iter(kinds)) not in _VYOS_KINDS:
            continue
        record = (device_data or {}).get(target)
        if not isinstance(record, Mapping) or record.get("ok") is False \
                or (record.get("kind") is not None
                    and record.get("kind") not in _VYOS_KINDS):
            continue
        snapshot = _vyos_zone_snapshot(record.get("running"))
        if snapshot is _UNKNOWN:
            continue
        for seat in candidates:
            zones = snapshot.get(seat.member, frozenset())
            memberships[seat] = ZoneMembershipObservation(
                present=seat.zone in zones, zones=zones)
    return ZoneMembershipNativeEvidence(memberships=memberships)


__all__ = [
    "address_native_evidence",
    "admin_native_evidence",
    "zone_membership_native_evidence",
]


def _srl_vlan_memberships(source: Any, candidates: set[VlanSeat]) -> Any:
    """Configured SR Linux VLAN membership: the mac-vrf's interface list and the
    port's tagging mode, from the running datastore only."""
    root_if = _root(source, "interface")
    root_ni = _root(source, "network-instance")
    if root_if is _UNKNOWN or root_ni is _UNKNOWN:
        return _UNKNOWN
    interfaces = _tagged(_field(root_if, "interface"), ("name",))
    instances = _tagged(_field(root_ni, "network-instance"), ("name",))
    if interfaces is _UNKNOWN or instances is _UNKNOWN:
        return _UNKNOWN
    observed: dict[VlanSeat, VlanMembershipObservation] = {}
    for seat in sorted(candidates):
        port = interfaces.get(seat.port)
        tagged: bool | None = None
        if port is not None:
            raw = _field(port, "vlan-tagging")
            if raw is True or raw == "true":
                tagged = True
            elif raw is False or raw == "false" or raw is _MISSING:
                tagged = False
        instance = instances.get(f"vlan{seat.vlan}")
        present = False
        if instance is not None:
            members = _field(instance, "interface")
            names: set[str] = set()
            if isinstance(members, list):
                for member in members:
                    if isinstance(member, Mapping) and isinstance(member.get("name"), str):
                        names.add(member["name"])
            elif isinstance(members, Mapping):
                names = {str(key) for key in members}
            present = any(name.split(".", 1)[0] == seat.port for name in names)
        observed[seat] = VlanMembershipObservation(
            present=present, vlan_exists=instance is not None, tagged=tagged)
    return observed


def _vyos_vlan_memberships(source: Any, candidates: set[VlanSeat]) -> Any:
    """Configured VyOS VLAN membership: a vif node under the parent port; a vif that
    carries anything beyond its identity is reported occupied."""
    root = _root(source, "interfaces")
    if root is _UNKNOWN:
        return _UNKNOWN
    interfaces = _vyos_interfaces(root)
    if interfaces is _UNKNOWN:
        return _UNKNOWN
    observed: dict[VlanSeat, VlanMembershipObservation] = {}
    for seat in sorted(candidates):
        port = interfaces.get(seat.port)
        if port is None:
            observed[seat] = VlanMembershipObservation(
                present=False, vlan_exists=True, tagged=True)
            continue
        vifs = _tagged(_field(port, "vif"), ("vif", "id", "tagnode"))
        if vifs is _UNKNOWN:
            continue
        node = vifs.get(str(seat.vlan))
        occupied = bool(node) and any(
            key not in ("vif", "id", "tagnode") for key in node) if isinstance(node, Mapping) else False
        observed[seat] = VlanMembershipObservation(
            present=node is not None, vlan_exists=True, tagged=True, occupied=occupied)
    return observed


def vlan_membership_native_evidence(
        device_data: Mapping[str, Any] | None,
        ctx_before: GraphContext,
        ctx_after: GraphContext) -> VlanMembershipNativeEvidence:
    """Extract live VLAN membership for every graph-touched (device, port, vlan) seat,
    and the live mode of every port whose :interfaceMode the edit moves."""
    seats = set(project_vlans(ctx_before).seats) | set(project_vlans(ctx_after).seats)
    by_target: dict[str, set[VlanSeat]] = {}
    for seat in seats:
        by_target.setdefault(seat.target, set()).add(seat)
    mode_ports: dict[str, set[str]] = {}
    for target, port in port_mode_seats(ctx_before, ctx_after):
        mode_ports.setdefault(target, set()).add(port)
    memberships: dict[VlanSeat, VlanMembershipObservation] = {}
    ports: dict[tuple[str, str], PortModeObservation] = {}
    for target in sorted(set(by_target) | set(mode_ports)):
        candidates = by_target.get(target, set())
        kinds = {ctx_before.kind_of(target), ctx_after.kind_of(target)}
        if len(kinds) != 1:
            continue
        kind = next(iter(kinds))
        record = (device_data or {}).get(target)
        if not isinstance(record, Mapping) or record.get("ok") is False:
            continue
        declared = record.get("kind")
        if declared is not None and declared != kind and not (
                kind in _VYOS_KINDS and declared in _VYOS_KINDS):
            continue
        if kind == "nokia_srlinux":
            observed = _srl_vlan_memberships(record.get("running"), candidates)
        elif kind in _VYOS_KINDS:
            observed = _vyos_vlan_memberships(record.get("running"), candidates)
        elif kind == _EOS_KIND:
            observed = _eos_vlan_memberships(record.get("running"), candidates)
            # Only EOS writes a port's mode; elsewhere the reconciler refuses the
            # change before it would read one.
            modes = _eos_port_modes(record.get("running"), mode_ports.get(target, set()))
            if modes is not _UNKNOWN:
                ports.update({(target, port): mode for port, mode in modes.items()})
        else:
            continue
        if observed is _UNKNOWN:
            continue
        memberships.update(observed)
    return VlanMembershipNativeEvidence(memberships=memberships, ports=ports)
