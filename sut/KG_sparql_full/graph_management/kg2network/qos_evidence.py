"""Conservative Linux ``tc`` evidence for HTB class reconciliation.

The graph deliberately projects only the policy leaves it understands.  Native
``tc`` output carries more: qdisc defaults, effective HTB burst parameters, child
qdiscs, and the assigned identities/order of u32 filters.  This module retains that
whole boundary and exposes candidate class seats only when all three interface
queries succeeded.  Missing keys always mean unknown; ``None`` alone proves vacancy.
"""
from __future__ import annotations

import re
import shlex
from collections.abc import Mapping
from typing import Any

from .context import GraphContext
from .qos_reconcile import (
    QoSClassNativeValue,
    QoSFilterNativeValue,
    QoSInterfaceNativeValue,
    QoSInterfaceSeat,
    QoSNativeEvidence,
    QoSQdiscNativeValue,
    RootValue,
    QoSValue,
    _normal_priority,
    _normal_rate,
    _project,
)

_UNKNOWN = object()
_HANDLE = re.compile(r"(?P<major>[0-9a-fA-F]+):(?P<minor>[0-9a-fA-F]*)\Z")
_FILTER_HANDLE = re.compile(
    r"[0-9a-fA-F]+(?::[0-9a-fA-F]*){1,2}\Z")
_SAFE_VALUE = re.compile(r"[-+.0-9A-Za-z_:/]+\Z")
_SIZE = re.compile(
    r"[0-9]+(?:\.[0-9]+)?(?:[KMGTkmgt]?(?:bit|b))?(?:/[0-9]+)?\Z")
_SIGNED_INTEGER = re.compile(r"-?[0-9]+\Z")

_MODELLED_CLASS_OPTIONS = frozenset({"rate", "ceil", "prio"})
_CARRIED_CLASS_OPTIONS = frozenset({
    "burst", "cburst", "quantum", "mtu", "mpu", "overhead", "linklayer",
})
_OUTPUT_ONLY_CLASS_OPTIONS = frozenset({"leaf", "level"})
_ALL_CLASS_OPTIONS = (
    _MODELLED_CLASS_OPTIONS
    | _CARRIED_CLASS_OPTIONS
    | _OUTPUT_ONLY_CLASS_OPTIONS
)


def _one(tokens: list[str], name: str) -> str | object:
    positions = [index for index, token in enumerate(tokens) if token == name]
    if not positions:
        return _UNKNOWN
    if len(positions) != 1 or positions[0] + 1 >= len(tokens):
        raise ValueError(f"ambiguous or incomplete {name} option")
    return tokens[positions[0] + 1]


def _handle(text: str, *, classid: bool = False) -> str:
    match = _HANDLE.fullmatch(text)
    if match is None or (classid and not match.group("minor")):
        raise ValueError(f"invalid tc handle {text!r}")
    major = int(match.group("major"), 16)
    minor_text = match.group("minor")
    if major > 0xffff:
        raise ValueError(f"tc handle {text!r} exceeds 16 bits")
    if not minor_text:
        return f"{major:x}:"
    minor = int(minor_text, 16)
    if minor > 0xffff:
        raise ValueError(f"tc handle {text!r} exceeds 16 bits")
    return f"{major:x}:{minor:x}"


def _default_classid(handle: str, text: str) -> str:
    major = handle.split(":", 1)[0]
    try:
        # tc prints ``0x20``; bare values in the handle grammar are hexadecimal too.
        minor = int(text[2:], 16) if text.lower().startswith("0x") \
            else int(text, 16)
    except ValueError as exc:
        raise ValueError(f"invalid HTB default class {text!r}") from exc
    if not 0 <= minor <= 0xffff:
        raise ValueError(f"HTB default class {text!r} exceeds 16 bits")
    return f"{major}:{minor:x}"


def _qdiscs(text: str) -> tuple[QoSQdiscNativeValue, ...]:
    rows: list[QoSQdiscNativeValue] = []
    for ordinal, raw in enumerate(text.splitlines()):
        line = raw.strip()
        if not line:
            continue
        tokens = shlex.split(line)
        if len(tokens) < 4 or tokens[0] != "qdisc":
            raise ValueError("malformed tc qdisc row")
        kind = tokens[1]
        handle = _handle(tokens[2])
        root_count = tokens.count("root")
        parent_value = _one(tokens[3:], "parent")
        if root_count == 1 and parent_value is _UNKNOWN:
            parent = None
        elif root_count == 0 and parent_value is not _UNKNOWN:
            parent = _handle(str(parent_value), classid=True)
        else:
            raise ValueError("qdisc row must name exactly one root or parent")
        default_value = _one(tokens[3:], "default")
        default = None
        if default_value is not _UNKNOWN:
            if parent is not None:
                raise ValueError("a child qdisc cannot own an HTB root default")
            default = _default_classid(handle, str(default_value))
        rows.append(QoSQdiscNativeValue(
            kind=kind,
            handle=handle,
            parent=parent,
            default_classid=default,
            effective_options=tuple(tokens[3:]),
            raw=line,
            ordinal=ordinal,
        ))
    if sum(row.parent is None for row in rows) > 1:
        raise ValueError("one interface reports more than one root qdisc")
    return tuple(rows)


def _class_options(tokens: list[str]) -> tuple[
        dict[str, str], tuple[str, ...], bool]:
    values: dict[str, str] = {}
    carried: list[str] = []
    exact = True
    index = 0
    while index < len(tokens):
        key = tokens[index]
        if key not in _ALL_CLASS_OPTIONS or index + 1 >= len(tokens) \
                or key in values:
            exact = False
            break
        value = tokens[index + 1]
        values[key] = value
        if key in _CARRIED_CLASS_OPTIONS:
            if _SAFE_VALUE.fullmatch(value) is None:
                exact = False
                break
            if key in {"burst", "cburst", "quantum", "mtu", "mpu"} \
                    and _SIZE.fullmatch(value) is None:
                exact = False
                break
            if key == "overhead" and _SIGNED_INTEGER.fullmatch(value) is None:
                exact = False
                break
            if key == "linklayer" and value.lower() not in {
                    "ethernet", "atm", "adsl"}:
                exact = False
                break
            carried.extend((key, value))
        index += 2
    return values, tuple(carried), exact and index == len(tokens)


def _classes(text: str) -> tuple[QoSClassNativeValue, ...]:
    rows: list[QoSClassNativeValue] = []
    seen: set[str] = set()
    for ordinal, raw in enumerate(text.splitlines()):
        line = raw.strip()
        if not line:
            continue
        tokens = shlex.split(line)
        if len(tokens) < 4 or tokens[0] != "class":
            raise ValueError("malformed tc class row")
        kind = tokens[1]
        classid = _handle(tokens[2], classid=True)
        if classid in seen:
            raise ValueError(f"duplicate tc class row for {classid}")
        seen.add(classid)
        if tokens[3] == "root":
            parent = None
            option_tokens = tokens[4:]
        elif tokens[3] == "parent" and len(tokens) >= 6:
            parent = _handle(tokens[4], classid=True)
            option_tokens = tokens[5:]
        else:
            raise ValueError("class row must name exactly one root or parent")

        values, carried, exact = _class_options(option_tokens)
        value = None
        root_value = None
        if kind == "htb" and exact:
            rate = values.get("rate")
            ceil = values.get("ceil")
            priority = values.get("prio")
            if rate is None or ceil is None:
                exact = False
            else:
                try:
                    normal_rate = _normal_rate(
                        rate, f"native class {classid}", "rate")[0]
                    normal_ceil = _normal_rate(
                        ceil, f"native class {classid}", "ceil")[0]
                    normal_priority = (_normal_priority(
                        priority, f"native class {classid}")
                        if priority is not None else None)
                except ValueError:
                    exact = False
                else:
                    if parent is None:
                        # Root priority is outside the graph. Dropping an observed
                        # value during replace would not be an exact transition.
                        # iproute2 prints ``prio`` on an HTB class exactly while
                        # that class has no children, so a root whose leaves are
                        # gone always prints ``prio 0`` -- and 0 is what a root
                        # install writes anyway, so it is replayed exactly and the
                        # token disappears again with the first leaf.  Any other
                        # priority is operator state a root replace would zero.
                        if normal_priority not in (None, "0"):
                            exact = False
                        else:
                            root_value = RootValue(normal_rate, normal_ceil)
                    else:
                        value = QoSValue(
                            parent, normal_rate, normal_ceil, normal_priority)
        rows.append(QoSClassNativeValue(
            classid=classid,
            kind=kind,
            parent=parent,
            value=value,
            root_value=root_value,
            effective_options=tuple(option_tokens),
            carried_options=carried if exact else (),
            exact=bool(exact and (value is not None or root_value is not None)),
            raw=line,
            ordinal=ordinal,
        ))
    return tuple(rows)


def _filter_field(tokens: list[str], *names: str) -> str | None:
    positions = [index for index, token in enumerate(tokens)
                 if token in names]
    if not positions:
        return None
    if len(positions) != 1 or positions[0] + 1 >= len(tokens):
        raise ValueError(f"ambiguous or incomplete filter {'/'.join(names)}")
    return tokens[positions[0] + 1]


_U32_MATCH = re.compile(r"match ([0-9a-f]{8})/([0-9a-f]{8}) at (\d+)")

#: iproute2 prints ``*flowid 1:10`` when the u32 element is TC_U32_TERMINAL and
#: plain ``flowid 1:10`` when it is not.  The star is a marker on the printed value,
#: not a keyword of its own, so a parser that matches only the bare token reads no
#: class from any filter a plain ``tc filter add ... flowid`` installed.
_FLOWID_KEYS = ("flowid", "*flowid")


def _u32_source_prefix(lines: list[str]) -> str | None:
    """The source prefix a u32 filter matches, proven from its whole selector.

    The band delete takes the filter entire and the rollback re-adds a
    source-only one, so only a filter whose selector IS one source match reads
    back as a prefix.  A second match, an action, or a policer prints further
    lines under the same header; reading just the first ``at 12`` line let those
    filters pass as the classifier the graph names, and the rollback would have
    dropped whatever else they carried.

    A mask with a hole is likewise not a prefix: counting its set bits turned
    ``ffffff01`` into ``/25``, which compares equal to a real /25.
    """
    selector = [line for line in lines[1:] if line.strip()]
    if len(selector) != 1:
        return None
    match = _U32_MATCH.fullmatch(selector[0].strip())
    if match is None or int(match.group(3)) != 12:
        return None
    value, mask = int(match.group(1), 16), int(match.group(2), 16)
    holes = ~mask & 0xFFFFFFFF
    if holes & (holes + 1):
        return None
    dotted = ".".join(str((value >> shift) & 0xFF) for shift in (24, 16, 8, 0))
    return f"{dotted}/{32 - holes.bit_length()}"


def _filter_block(lines: list[str], ordinal: int) -> QoSFilterNativeValue:
    tokens = shlex.split(lines[0].strip())
    if not tokens or tokens[0] != "filter":
        raise ValueError("malformed tc filter row")
    parent_text = _filter_field(tokens, "parent")
    if parent_text is None:
        raise ValueError("tc filter row has no parent identity")
    parent = _handle(parent_text)
    protocol = _filter_field(tokens, "protocol")
    preference = _filter_field(tokens, "pref", "prio")
    if preference is not None and not preference.isdecimal():
        raise ValueError("tc filter preference is not numeric")
    handle = _filter_field(tokens, "fh")
    if handle is not None:
        if _FILTER_HANDLE.fullmatch(handle) is None:
            raise ValueError("invalid tc filter handle")
        handle = handle.lower()
    order = _filter_field(tokens, "order")
    if order is not None and not order.isdecimal():
        raise ValueError("tc filter order is not numeric")
    flowid_text = _filter_field(tokens, *_FLOWID_KEYS)
    flowid = (_handle(flowid_text, classid=True)
              if flowid_text is not None else None)
    return QoSFilterNativeValue(
        parent=parent,
        protocol=protocol,
        preference=preference,
        chain=_filter_field(tokens, "chain"),
        handle=handle,
        order=order,
        flowid=flowid,
        lines=tuple(lines),
        ordinal=ordinal,
        source_prefix=_u32_source_prefix(lines),
    )


def _band_key(row: QoSFilterNativeValue) -> tuple[str | None, ...]:
    """The (parent, protocol, pref, chain) slot one ``tcf_proto`` occupies."""
    return (row.parent, row.protocol, row.preference, row.chain)


def _occupants(rows: tuple[QoSFilterNativeValue, ...]
               ) -> tuple[QoSFilterNativeValue, ...]:
    """Drop the container rows ``tc`` prints ahead of a u32 band's elements.

    ``tc filter show dev <if>`` prints THREE ``filter`` lines for one installed u32
    filter: the header of the (parent, protocol, pref, chain) slot, the hash table
    the elements hang from (``fh 800: ht divisor 1``), and the element itself
    (``fh 800::800 ... *flowid 1:10``).  Only the element is an occupant; counting
    the two headers made a band holding exactly one classifier read as three, so no
    band could ever be proven to hold exactly the filter the graph removes.

    A header is dropped only when the rows it heads are present.  A hash table an
    operator created with ``divisor`` and left empty keeps its row: it occupies the
    band, and a band that read as vacant would be written into and then rolled back
    over.
    """
    elements = {_band_key(row) for row in rows
                if row.handle is not None and "::" in row.handle}
    tables = {(_band_key(row), row.handle.split("::", 1)[0] + ":")
              for row in rows
              if row.handle is not None and "::" in row.handle}
    kept: list[QoSFilterNativeValue] = []
    for row in rows:
        if (row.handle is None and row.flowid is None
                and _band_key(row) in elements):
            continue  # the slot header, printed before its own filters
        if (row.handle is not None and "::" not in row.handle
                and "divisor" in row.lines[0].split()
                and (_band_key(row), row.handle) in tables):
            continue  # the hash table the kept elements hang from
        kept.append(row)
    return tuple(kept)


def _filters(text: str) -> tuple[QoSFilterNativeValue, ...]:
    blocks: list[list[str]] = []
    current: list[str] | None = None
    for raw in text.splitlines():
        if not raw.strip():
            continue
        if raw.lstrip().startswith("filter "):
            if current is not None:
                blocks.append(current)
            current = [raw.rstrip()]
        elif raw[:1].isspace() and current is not None:
            current.append(raw.rstrip())
        else:
            raise ValueError("malformed tc filter output")
    if current is not None:
        blocks.append(current)
    # Observation order is native within-band order.  Never sort these records.
    return _occupants(tuple(_filter_block(lines, ordinal)
                            for ordinal, lines in enumerate(blocks)))


def _interface_snapshot(source: Any) -> QoSInterfaceNativeValue | object:
    if not isinstance(source, Mapping):
        return _UNKNOWN
    status = source.get("_command_ok")
    if not isinstance(status, Mapping) or any(
            status.get(name) is not True
            for name in ("qdisc", "class", "filter")):
        return _UNKNOWN
    values = [source.get(name) for name in ("qdisc", "class", "filter")]
    if any(not isinstance(value, str) for value in values):
        return _UNKNOWN
    try:
        return QoSInterfaceNativeValue(
            qdiscs=_qdiscs(values[0]),
            classes=_classes(values[1]),
            filters=_filters(values[2]),
        )
    except (TypeError, ValueError):
        return _UNKNOWN


def qos_native_evidence(
        device_data: Mapping[str, Any] | None,
        ctx_before: GraphContext,
        ctx_after: GraphContext,
        ) -> QoSNativeEvidence:
    """Extract complete candidate seats from structured Linux collector output."""
    old, new = _project(ctx_before), _project(ctx_after)
    seats = {record.seat for record in old.records.values()}
    seats.update(record.seat for record in new.records.values())
    root_seats = {record.root_seat for record in old.records.values()}
    root_seats.update(record.root_seat for record in new.records.values())
    by_interface: dict[QoSInterfaceSeat, set] = {}
    for seat in seats:
        key = QoSInterfaceSeat(seat.target, seat.interface)
        by_interface.setdefault(key, set()).add(seat)
    roots_by_interface: dict[QoSInterfaceSeat, set] = {}
    for seat in root_seats:
        key = QoSInterfaceSeat(seat.target, seat.interface)
        roots_by_interface.setdefault(key, set()).add(seat)
        by_interface.setdefault(key, set())

    classes: dict = {}
    roots: dict = {}
    interfaces: dict = {}
    for interface_seat, candidate_seats in sorted(by_interface.items()):
        kind = (ctx_after.kind_of(interface_seat.target)
                or ctx_before.kind_of(interface_seat.target))
        if kind != "linux":
            continue
        record = (device_data or {}).get(interface_seat.target)
        if not isinstance(record, Mapping):
            continue
        running = record.get("running")
        if not isinstance(running, Mapping):
            continue
        raw_interfaces = running.get("interfaces")
        if not isinstance(raw_interfaces, Mapping):
            continue
        snapshot = _interface_snapshot(
            raw_interfaces.get(interface_seat.interface))
        if snapshot is _UNKNOWN:
            continue
        interfaces[interface_seat] = snapshot
        occupants = {row.classid: row for row in snapshot.classes}
        for seat in candidate_seats:
            classes[seat] = occupants.get(seat.classid)
        for seat in roots_by_interface.get(interface_seat, ()):
            roots[seat] = occupants.get(seat.classid)

    return QoSNativeEvidence(
        classes=classes, roots=roots, interfaces=interfaces)


__all__ = ["qos_native_evidence"]
