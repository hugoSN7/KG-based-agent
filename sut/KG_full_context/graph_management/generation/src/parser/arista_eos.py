"""What the ANI's evidence of an Arista EOS switch holds, read once for every domain.

The ANI reads an EOS node in JSON (`get_running_config`, format json), and build.py
lays it out in two files:

    operational_data.json   the `show ... | json` views, keyed by name: `interfaces`,
                            `switchport`, `vlan`, `port_channel`, `mlag`, `lldp`,
                            `mac_table`, `version`...
    full_config.json        the running configuration as EOS prints it in JSON:
                            every block keyed by the line that opens it
                            (`interface Ethernet3`, `vlan 100`, `mlag configuration`),
                            its `cmds` the lines beneath, each keyed by its text.

What an operator wrote -- a port's bundle, its shutdown, its MTU, an SVI's address,
the MLAG domain -- is read off the configuration, which is the source the other
platforms' parsers read those facts from too. What the switch negotiated or learnt
-- LLDP neighbours, the MAC table, the switchport mode a default leaves unwritten --
off the views.

This module names those facts once for every `switch_arista` parser, the way
`interfaces/admin_status.py` names the admin-state vocabulary once for every
platform. It holds no CSV column: each domain's parser decides its rows.
"""
from __future__ import annotations

import ipaddress
import re

_CHANNEL_GROUP = re.compile(r"^channel-group (\d+) mode \S+$")
_VLAN_RANGE = re.compile(r"^(\d+)\s*-\s*(\d+)$")


def views(device) -> dict:
    """The `show ... | json` views of the switch, by name, `{}` if none was collected."""
    return (device.operational or {}).get("data") or {}


def view(device, name: str) -> dict:
    return views(device).get(name) or {}


def _cmds(block) -> dict:
    if not isinstance(block, dict):
        return {}
    return block.get("cmds") or {}


def running(device) -> dict:
    """The top-level blocks and lines of the running configuration, by their text."""
    return _cmds((device.full_config or {}).get("data"))


def lines(block) -> list[str]:
    """The lines under one configuration block, in the order EOS prints them."""
    return list(_cmds(block))


def interfaces(device) -> dict[str, list[str]]:
    """Every configured interface's lines, by interface name, in configuration order."""
    return {key.removeprefix("interface "): lines(block)
            for key, block in running(device).items() if key.startswith("interface ")}


def admin_state(config_lines: list[str]) -> str:
    """`down` when the interface is shut, `up` otherwise: EOS prints `shutdown` only
    when it is set, so its absence is the configured fact `no shutdown`."""
    return "down" if "shutdown" in config_lines else "up"


def value_of(config_lines: list[str], keyword: str) -> str | None:
    """The argument of the first `<keyword> <value>` line, None when there is none."""
    prefix = f"{keyword} "
    for line in config_lines:
        if line.startswith(prefix):
            return line[len(prefix):]
    return None


_IP_ADDRESS = re.compile(r"^ip address (\S+)( secondary)?$")


def addresses(config_lines: list[str]) -> list[tuple[str, str]]:
    """Every IPv4 address of the interface, `[(ip, subnet), ...]`: the primary first,
    then each `ip address <cidr> secondary` in the order EOS prints them.

    The interface parser gives each its own row, so the graph holds every address the
    interface answers on, as `show running-config` does. Until 2026-11-19 only the first
    `ip address` line was read, and a secondary address was in no graph. A line whose
    argument is no address (`ip address virtual ...`, `ip address dhcp`) is not one.
    """
    primary: list[tuple[str, str]] = []
    secondary: list[tuple[str, str]] = []
    for line in config_lines:
        match = _IP_ADDRESS.match(line.strip())
        if not match:
            continue
        try:
            parsed = ipaddress.ip_interface(match.group(1))
        except ValueError:
            continue
        if parsed.version != 4:
            continue
        (secondary if match.group(2) else primary).append((str(parsed.ip), str(parsed.network)))
    found: list[tuple[str, str]] = []
    for pair in primary[:1] + secondary:
        if pair not in found:
            found.append(pair)
    return found


def address(config_lines: list[str]) -> tuple[str, str] | None:
    """`(ip, subnet)` of the interface's primary IPv4 address, None when it has none."""
    found = addresses(config_lines)
    return found[0] if found else None


def bundles(config: dict[str, list[str]]) -> dict[str, list[str]]:
    """`{Port-ChannelN: [member ports]}`, read off each port's `channel-group N`."""
    members: dict[str, list[str]] = {}
    for name, config_lines in config.items():
        for line in config_lines:
            match = _CHANNEL_GROUP.match(line)
            if match:
                members.setdefault(f"Port-Channel{match.group(1)}", []).append(name)
    return {bundle: sorted(ports, key=natural) for bundle, ports in members.items()}


def configured_vlans(device) -> set[int]:
    """The VLANs the switch declares: its `vlan N` blocks and its SVIs.

    The default VLAN 1 is in neither unless an operator put it there, and stays out
    of a trunk's expansion with it -- it carries nothing in these labs.
    """
    vlans: set[int] = set()
    for key in running(device):
        if key.startswith("vlan "):
            vlans.update(expand_vlans(key.removeprefix("vlan "), set()))
        elif key.startswith("interface Vlan") and key.removeprefix("interface Vlan").isdigit():
            vlans.add(int(key.removeprefix("interface Vlan")))
    return vlans


def expand_vlans(spec: str, known: set[int]) -> list[int]:
    """The VLANs a list like `100,110-120` names, `ALL` projected onto `known`.

    `ALL` is what EOS reports for a trunk with no `allowed vlan` -- the MLAG
    peer-link, which must carry every VLAN. It is a set of allowed VLANs, not a
    VLAN, so it is projected onto the ones the switch actually holds rather than
    kept as a name no VLAN has.
    """
    spec = (spec or "").strip()
    if spec.upper() == "ALL":
        return sorted(known)
    if not spec or spec.upper() == "NONE":
        return []
    out: list[int] = []
    for token in spec.split(","):
        token = token.strip()
        if token.isdigit():
            out.append(int(token))
        elif match := _VLAN_RANGE.match(token):
            low, high = int(match.group(1)), int(match.group(2))
            out += [vlan for vlan in range(low, high + 1) if not known or vlan in known]
    return sorted(set(out))


def management_address(device) -> str:
    """The Management0 address, the key the LLDP of the other switches names it by."""
    found = address(interfaces(device).get("Management0", []))
    return found[0] if found else device.host


def natural(name: str):
    """`Ethernet2` before `Ethernet10`: the order EOS lists its ports in."""
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", name)]
