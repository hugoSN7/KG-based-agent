"""Portable native-command reducer used by kg2network unit regressions.

This helper models only the configuration-seat semantics of commands emitted by
kg2network. Corpus discovery, full-render evaluation, and CLI reporting deliberately
remain in the local-only native_state_oracle module.
"""
from __future__ import annotations

import json
import shlex
from typing import Iterable, Mapping

Seat = tuple[str, ...]
NativeState = dict[Seat, str]

class UnsupportedNativeCommand(AssertionError):
    """The corpus grew a native command whose seat semantics are not modelled."""


def _put(state: NativeState, seat: Seat, value: str) -> None:
    state[seat] = value


def _present(state: NativeState, seat: Seat) -> None:
    state[seat] = "present"


def _delete(state: NativeState, prefix: Seat) -> None:
    for seat in [seat for seat in state if seat[:len(prefix)] == prefix]:
        del state[seat]


def _expect(condition: bool, target: str, line: str) -> None:
    if not condition:
        raise UnsupportedNativeCommand(f"cannot reduce {target}: {line}")


def _apply_srlinux(state: NativeState, target: str, words: list[str], line: str) -> bool:
    if len(words) < 3 or words[1] != "/":
        return False
    op, path = words[0], words[2:]
    if op not in {"set", "delete"}:
        return False

    if path[:1] == ["interface"]:
        _expect(len(path) >= 2, target, line)
        interface = path[1]
        rest = path[2:]
        subinterface: str | None = None
        if rest[:1] == ["subinterface"]:
            _expect(len(rest) >= 2, target, line)
            subinterface, rest = rest[1], rest[2:]
        base = (target, "interface", interface)
        if subinterface is not None:
            base += ("subinterface", subinterface)
        if not rest and op == "delete":
            _delete(state, base)
            return True
        if rest[:1] == ["admin-state"]:
            seat = base + ("admin-state",)
            if op == "set":
                _expect(len(rest) == 2, target, line)
                _put(state, seat, rest[1])
            else:
                _delete(state, seat)
            return True
        if rest[:2] == ["ipv4", "address"]:
            _expect(len(rest) >= 3, target, line)
            seat = base + ("ipv4", "address", rest[2])
            _present(state, seat) if op == "set" else _delete(state, seat)
            return True
        return False

    if path[:1] == ["network-instance"]:
        _expect(len(path) >= 4, target, line)
        network_instance = path[1]
        rest = path[2:]
        if rest[:2] == ["next-hop-groups", "group"]:
            _expect(len(rest) >= 3, target, line)
            group, tail = rest[2], rest[3:]
            base = (target, "srl-nhg", network_instance, group)
            if not tail:
                _expect(op == "delete", target, line)
                _delete(state, base)
                return True
            if tail[:1] == ["nexthop"]:
                _expect(len(tail) >= 2, target, line)
                member = base + ("nexthop", tail[1])
                field = tail[2:]
                if op == "delete" and not field:
                    _delete(state, member)
                elif op == "delete":
                    _delete(state, member + tuple(field))
                else:
                    _expect(len(field) >= 2, target, line)
                    if field[0] == "ip-address":
                        _put(state, member + ("ip-address",), field[1])
                        field = field[2:]
                    if field:
                        _expect(len(field) == 2, target, line)
                        _put(state, member + (field[0],), field[1])
                return True
            if tail == ["blackhole"]:
                seat = base + ("blackhole",)
                _present(state, seat) if op == "set" else _delete(state, seat)
                return True
            if op == "delete":
                _delete(state, base + tuple(tail))
            else:
                _expect(len(tail) >= 2, target, line)
                _put(state, base + tuple(tail[:-1]), tail[-1])
            return True
        if rest[:2] == ["static-routes", "route"]:
            _expect(len(rest) >= 3, target, line)
            prefix, tail = rest[2], rest[3:]
            base = (target, "srl-route", network_instance, prefix)
            if op == "delete" and not tail:
                _delete(state, base)
            elif op == "delete":
                _delete(state, base + tuple(tail))
            else:
                _expect(len(tail) >= 2, target, line)
                if tail[0] == "next-hop-group":
                    _put(state, base + ("next-hop-group",), tail[1])
                    tail = tail[2:]
                if tail:
                    _expect(len(tail) == 2, target, line)
                    _put(state, base + (tail[0],), tail[1])
            return True
        return False

    if path[:2] == ["acl", "acl-filter"]:
        _expect(len(path) >= 5 and path[3] == "type", target, line)
        ruleset, family, tail = path[2], path[4], path[5:]
        base = (target, "srl-acl", ruleset, family)
        if not tail:
            # The container alone: `set` creates an empty filter (the compiler's
            # ruleset creation and the rollback of a filter delete), `delete`
            # takes the filter and its entries.
            if op == "delete":
                _delete(state, base)
            else:
                _present(state, base)
            return True
        _expect(tail[:1] == ["entry"] and len(tail) >= 2, target, line)
        entry, field = tail[1], tail[2:]
        base += ("entry", entry)
        if not field:
            _expect(op == "delete", target, line)
            _delete(state, base)
            return True
        # ACL matchers are scalar leaves.  Known forms end in the value, with
        # destination-port carrying an extra literal ``value`` path component.
        if op == "delete":
            _delete(state, base + tuple(field))
        else:
            _expect(len(field) >= 2, target, line)
            _put(state, base + tuple(field[:-1]), field[-1])
        return True

    if path[:2] == ["acl", "interface"]:
        # The whole tuple identifies an SR Linux ACL attachment.  There is no scalar
        # value: several filters may coexist on an interface/direction.
        seat = (target, "srl-acl-binding", *path[2:])
        _present(state, seat) if op == "set" else _delete(state, seat)
        return True
    return False


def _vyos_rule(state: NativeState, target: str, op: str, base: Seat,
               field: list[str], line: str) -> None:
    if not field:
        _expect(op == "delete", target, line)
        _delete(state, base)
        return
    if field[0] == "state":
        if len(field) == 1:
            _expect(op == "delete", target, line)
            _delete(state, base + ("state",))
        else:
            seat = base + ("state", field[1])
            _present(state, seat) if op == "set" else _delete(state, seat)
        return
    if op == "delete":
        _delete(state, base + tuple(field))
        return
    _expect(len(field) >= 2, target, line)
    _put(state, base + tuple(field[:-1]), field[-1])


def _apply_vyos(state: NativeState, target: str, words: list[str], line: str) -> bool:
    if not words or words[0] not in {"set", "delete"}:
        return False
    op, path = words[0], words[1:]

    if path[:2] == ["interfaces", "ethernet"]:
        _expect(len(path) >= 3, target, line)
        interface, rest = path[2], path[3:]
        base = (target, "vyos-interface", interface)
        if rest[:1] == ["vif"]:
            _expect(len(rest) >= 2, target, line)
            base += ("vif", rest[1])
            rest = rest[2:]
        if not rest:
            _expect(op == "delete", target, line)
            _delete(state, base)
            return True
        if rest[:1] == ["address"]:
            _expect(len(rest) == 2, target, line)
            seat = base + ("address", rest[1])
            _present(state, seat) if op == "set" else _delete(state, seat)
            return True
        if rest == ["disable"]:
            seat = base + ("disable",)
            _present(state, seat) if op == "set" else _delete(state, seat)
            return True
        return False

    if path[:3] == ["protocols", "static", "route"]:
        _expect(len(path) >= 4, target, line)
        prefix, rest = path[3], path[4:]
        base = (target, "vyos-route", prefix)
        if not rest:
            _expect(op == "delete", target, line)
            _delete(state, base)
            return True
        if rest[:1] == ["next-hop"]:
            _expect(len(rest) == 2, target, line)
            seat = base + ("next-hop", rest[1])
            _present(state, seat) if op == "set" else _delete(state, seat)
            return True
        if rest == ["blackhole"]:
            seat = base + ("blackhole",)
            _present(state, seat) if op == "set" else _delete(state, seat)
            return True
        return False

    if path[:3] == ["firewall", "ipv4", "name"]:
        _expect(len(path) >= 4, target, line)
        ruleset, rest = path[3], path[4:]
        base = (target, "vyos-firewall", "name", ruleset)
        if not rest:
            _expect(op == "delete", target, line)
            _delete(state, base)
            return True
        if rest[:1] == ["default-action"]:
            seat = base + ("default-action",)
            if op == "set":
                _expect(len(rest) == 2, target, line)
                _put(state, seat, rest[1])
            else:
                _delete(state, seat)
            return True
        if rest[:1] == ["rule"]:
            _expect(len(rest) >= 2, target, line)
            _vyos_rule(state, target, op, base + ("rule", rest[1]), rest[2:], line)
            return True
        return False

    if path[:2] == ["firewall", "ipv4"]:
        # VyOS base-chain hooks: ipv4 <chain> <table> rule <rank> <field> <value>.
        _expect(len(path) >= 6 and path[4] == "rule", target, line)
        chain, table, rank = path[2], path[3], path[5]
        _vyos_rule(state, target, op,
                   (target, "vyos-hook", chain, table, "rule", rank), path[6:], line)
        return True

    if path[:2] == ["firewall", "zone"]:
        _expect(len(path) >= 3, target, line)
        zone, rest = path[2], path[3:]
        base = (target, "vyos-zone", zone)
        if not rest:
            _expect(op == "delete", target, line)
            _delete(state, base)
            return True
        if rest[:1] == ["interface"]:
            _expect(len(rest) == 2, target, line)
            seat = base + ("interface", rest[1])
            _present(state, seat) if op == "set" else _delete(state, seat)
            return True
        if rest[:1] == ["default-action"]:
            seat = base + ("default-action",)
            if op == "set":
                _expect(len(rest) == 2, target, line)
                _put(state, seat, rest[1])
            else:
                _delete(state, seat)
            return True
        if rest[:1] == ["from"]:
            _expect(len(rest) >= 2, target, line)
            seat = base + ("from", rest[1])
            if op == "set":
                _expect(rest[2:4] == ["firewall", "name"] and len(rest) == 5,
                        target, line)
                _put(state, seat, rest[4])
            else:
                _delete(state, seat)
            return True
        if rest[:1] == ["intra-zone-filtering"]:
            seat = base + ("intra-zone-filtering",)
            if op == "set":
                _expect(rest[1:3] == ["firewall", "name"] and len(rest) == 4,
                        target, line)
                _put(state, seat, rest[3])
            else:
                _delete(state, seat)
            return True
        return False
    return False


def _after(words: list[str], token: str, target: str, line: str) -> str:
    _expect(token in words and words.index(token) + 1 < len(words), target, line)
    return words[words.index(token) + 1]


def _apply_linux(state: NativeState, target: str, words: list[str], line: str) -> bool:
    if words[:3] == ["ip", "link", "set"]:
        rest = words[3:]
        if rest[:1] == ["dev"]:
            rest = rest[1:]
        _expect(len(rest) == 2 and rest[1] in {"up", "down"}, target, line)
        _put(state, (target, "linux-link", rest[0], "admin-state"), rest[1])
        return True

    if words[:2] == ["ip", "address"] and len(words) >= 6:
        op, address = words[2], words[3]
        if op not in {"replace", "add", "del"}:
            return False
        interface = _after(words, "dev", target, line)
        seat = (target, "linux-address", interface, address)
        _present(state, seat) if op in {"replace", "add"} else _delete(state, seat)
        return True

    if words[:3] == ["ip", "route", "replace"]:
        rest = words[3:]
        _expect(rest, target, line)
        if rest[0] == "blackhole":
            _expect(len(rest) == 2, target, line)
            destination, value = rest[1], "blackhole"
        else:
            destination, value = rest[0], " ".join(rest[1:])
        _put(state, (target, "linux-route", destination), value)
        return True
    if words[:3] == ["ip", "route", "del"]:
        _expect(len(words) >= 4, target, line)
        # On the shipped iproute2 target, adding ``via`` narrows matching but still
        # removes the destination's whole multipath route; the emitter treats the seat
        # as destination-wide for that reason.
        _delete(state, (target, "linux-route", words[3]))
        return True

    if words[:3] == ["tc", "class", "replace"]:
        interface = _after(words, "dev", target, line)
        classid = _after(words, "classid", target, line)
        _put(state, (target, "linux-tc-class", interface, classid), " ".join(words[3:]))
        return True
    if words[:3] == ["tc", "class", "del"]:
        interface = _after(words, "dev", target, line)
        classid = _after(words, "classid", target, line)
        _delete(state, (target, "linux-tc-class", interface, classid))
        return True
    if words[:3] == ["tc", "filter", "add"]:
        interface = _after(words, "dev", target, line)
        parent = _after(words, "parent", target, line)
        protocol = _after(words, "protocol", target, line)
        priority = _after(words, "prio", target, line)
        _expect("u32" in words, target, line)
        signature = " ".join(words[words.index("u32") + 1:])
        _present(state, (target, "linux-tc-filter", interface, parent,
                         protocol, priority, signature))
        return True
    if words[:3] == ["tc", "filter", "del"]:
        interface = _after(words, "dev", target, line)
        parent = _after(words, "parent", target, line)
        protocol = _after(words, "protocol", target, line)
        priority = _after(words, "prio", target, line)
        _delete(state, (target, "linux-tc-filter", interface, parent,
                        protocol, priority))
        return True
    return False


def apply_line(state: NativeState, target: str, line: str) -> None:
    """Apply one emitted command, failing closed when its semantics are unknown."""
    words = shlex.split(line)
    if (_apply_srlinux(state, target, words, line)
            or _apply_vyos(state, target, words, line)
            or _apply_linux(state, target, words, line)):
        return
    raise UnsupportedNativeCommand(f"cannot reduce {target}: {line}")


def apply_changes(initial: Mapping[Seat, str], changes: Iterable[dict], *,
                  rollback: bool = False) -> NativeState:
    """Apply ANI changes in the executor's real forward or rollback traversal."""
    state = dict(initial)
    ordered = list(changes)
    stream = reversed(ordered) if rollback else ordered
    field = "rollback_commands" if rollback else "commands"
    for change in stream:
        for line in change[field]:
            apply_line(state, change["target"], line)
    return state


def state_bytes(state: Mapping[Seat, str]) -> bytes:
    """Canonical bytes make mirror and repeated-run comparisons deterministic."""
    rows = [[list(seat), value] for seat, value in sorted(state.items())]
    return json.dumps(rows, ensure_ascii=True, separators=(",", ":")).encode("ascii")
