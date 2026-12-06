"""Keep the lab's out-of-band management plane out of the graph.

Containerlab wires a management port on every node (`mgmt0` on SR Linux, `eth0` on the
Linux nodes) to its Docker bridge. That is the lab's plumbing, not the network being
modelled, and no fault ever sits there; yet it reached the graph whole: an interface on
three layers, its address and subnet, SR Linux's `mgmt` routing instance with its DHCP
default route, the hosts' connected route, the Docker gateway's ARP entry. An agent
reading the graph took it for part of the network: in E16 (kg_constraint,
`remove_ip.m2`) it moved web1's lost data address onto the L3 interface of eth0.

The parsers already say which port is the management one, per device and per vendor:
the `mode` column of the interface exports reads `MANAGEMENT`. This pass runs once
every domain is parsed and removes from the exports what belongs to those ports:

- the interface rows themselves;
- the ARP and MAC entries learned on them, and the LLDP adjacencies seen on them;
- the routes that leave through them, reach a management subnet, or go through a
  next hop in one, and a routing instance other than `default` all of whose routes
  were such routes (SR Linux's `mgmt`);
- a firewall zone's membership of one of them.

Only the local side is judged. LLDP reports a neighbour by its management address,
and that is how a cable is resolved to the device at its far end: an adjacency seen
on a data port stays whatever address names the neighbour. Every other row of a
device keeps its `management_ip` column for the same reason.

The firewalls' own `mgmt` zone, its rulesets and the `mgmt_vlan` are configuration of
the modelled network, carried by data ports, and stay. Where the zone holds the
management port itself (campus_medium, whose MGMT zone is containerlab's `eth0`), the
membership goes and the zone stays, with its rulesets: left in, it named an L3
interface the graph no longer has, which SHACL rejects.
"""
from __future__ import annotations

import csv
import ipaddress
from dataclasses import dataclass, field
from pathlib import Path

INTERFACE_EXPORTS = (("interfaces/fw_interfaces_export.csv", "fw_name"),
                     ("interfaces/sw_interfaces_export.csv", "switch_name"))
ZONE_EXPORT = "security/fw_zones.csv"
#: What the zone export writes for a zone with no interface of its own (VyOS's `local`).
NO_INTERFACE = "N/A"
MANAGEMENT = "MANAGEMENT"
#: The main routing table, as every routing parser spells it.
DEFAULT_INSTANCE = "default"


@dataclass
class DevicePlane:
    """One device's management ports and the subnets their addresses sit in."""
    interfaces: set[str] = field(default_factory=set)
    subnets: set[ipaddress.IPv4Network | ipaddress.IPv6Network] = field(default_factory=set)

    def owns_interface(self, name: str) -> bool:
        """`mgmt0` and the subinterface a route names it by, `mgmt0.0`."""
        name = name.strip()
        return any(name == port or name.startswith(port + ".") for port in self.interfaces)

    def holds(self, value: str) -> bool:
        """An address or prefix inside one of the management subnets."""
        value = value.strip()
        if not value or value.upper() == "N/A":
            return False
        try:
            network = ipaddress.ip_network(value, strict=False)
        except ValueError:
            return False
        return any(network.version == subnet.version and network.subnet_of(subnet)
                   for subnet in self.subnets)


def _read(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open(newline="", encoding="utf-8") as handle:
        reader = csv.DictReader(handle, delimiter=";")
        return list(reader.fieldnames or []), list(reader)


def _write(path: Path, fieldnames: list[str], rows: list[dict[str, str]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, delimiter=";")
        writer.writeheader()
        writer.writerows(rows)


def management_plane(export_root: Path) -> dict[str, DevicePlane]:
    """{device: its management ports and subnets}, read off the interface exports."""
    planes: dict[str, DevicePlane] = {}
    for relative, device_column in INTERFACE_EXPORTS:
        path = export_root / relative
        if not path.exists():
            continue
        for row in _read(path)[1]:
            if (row.get("mode") or "").strip().upper() != MANAGEMENT:
                continue
            plane = planes.setdefault(row[device_column].strip(), DevicePlane())
            for column in ("interface_L1", "interface_L2", "interface_L3"):
                for name in (row.get(column) or "").split(","):
                    if name.strip() and name.strip().upper() != "N/A":
                        plane.interfaces.add(name.strip())
            for subnet in (row.get("subnet") or "").split(","):
                try:
                    plane.subnets.add(ipaddress.ip_network(subnet.strip(), strict=False))
                except ValueError:
                    continue
    return planes


def _filter(path: Path, drop) -> int:
    """Rewrite `path` without the rows `drop` selects; how many went."""
    if not path.exists():
        return 0
    fieldnames, rows = _read(path)
    kept = [row for row in rows if not drop(row)]
    if len(kept) != len(rows):
        _write(path, fieldnames, kept)
    return len(rows) - len(kept)


def _drop_zone_memberships(path: Path, planes: dict[str, DevicePlane]) -> int:
    """Rewrite the zone export without its management ports; memberships removed.

    A zone keeps every other interface. One whose only interface was the management
    port is kept as a zone with none, the way the export writes `local`, because its
    rulesets still name it.
    """
    if not path.exists():
        return 0
    fieldnames, rows = _read(path)
    none = DevicePlane()

    def management(row: dict[str, str]) -> bool:
        owner = planes.get((row.get("firewall_name") or "").strip(), none)
        return owner.owns_interface(row.get("interface_name") or "")

    def zone(row: dict[str, str]) -> tuple[str, str]:
        return (row.get("firewall_name") or "").strip(), (row.get("zone_name") or "").strip()

    kept_zones = {zone(row) for row in rows if not management(row)}
    kept: list[dict[str, str]] = []
    for row in rows:
        if not management(row):
            kept.append(row)
        elif zone(row) not in kept_zones:
            kept.append({**row, "interface_name": NO_INTERFACE})
            kept_zones.add(zone(row))
    if kept != rows:
        _write(path, fieldnames, kept)
    return sum(1 for row in rows if management(row))


def drop_management_plane(export_root: Path) -> dict[str, int]:
    """Remove the management plane from the exports; rows removed, per export."""
    planes = management_plane(export_root)
    if not planes:
        return {}
    none = DevicePlane()

    def plane(row: dict[str, str], column: str = "machine") -> DevicePlane:
        return planes.get((row.get(column) or "").strip(), none)

    removed: dict[str, int] = {}
    for relative, device_column in INTERFACE_EXPORTS:
        removed[relative] = _filter(
            export_root / relative,
            lambda row: (row.get("mode") or "").strip().upper() == MANAGEMENT)
    removed["arp/arp_table.csv"] = _filter(
        export_root / "arp/arp_table.csv",
        lambda row: (plane(row).owns_interface(row.get("interface") or "")
                     or plane(row).holds(row.get("ip_address") or "")))
    removed["mac_addresses/mac_export.csv"] = _filter(
        export_root / "mac_addresses/mac_export.csv",
        lambda row: plane(row).owns_interface(row.get("interface_l2") or ""))
    removed["mac_table/mac_address_table.csv"] = _filter(
        export_root / "mac_table/mac_address_table.csv",
        lambda row: plane(row).owns_interface(row.get("interface") or ""))
    removed["lldp/lldp_neighbors.csv"] = _filter(
        export_root / "lldp/lldp_neighbors.csv",
        lambda row: plane(row).owns_interface(row.get("interface_locale") or ""))
    removed[ZONE_EXPORT] = _drop_zone_memberships(export_root / ZONE_EXPORT, planes)

    # Routes, then the instances that held nothing else. An instance with no route at
    # all (an SR Linux mac-vrf) is not a management one and stays, and neither is
    # `default`, the main table on every platform: a host whose data address a fault
    # removed is left with its management route alone (`remove_ip.m2`), and its table
    # is where the agent puts the default route back.
    routes = export_root / "routing_table/routing_table.csv"
    instances: dict[tuple[str, str], list[bool]] = {}

    def management_route(row: dict[str, str]) -> bool:
        owner = plane(row)
        verdict = (owner.owns_interface(row.get("exit_interface") or "")
                   or owner.holds(row.get("prefix") or "")
                   or owner.holds(row.get("next_hop") or ""))
        key = ((row.get("machine") or "").strip(), (row.get("vrf") or "").strip())
        instances.setdefault(key, []).append(verdict)
        return verdict

    removed["routing_table/routing_table.csv"] = _filter(routes, management_route)
    emptied = {key for key, verdicts in instances.items()
               if key[1] != DEFAULT_INSTANCE and verdicts and all(verdicts)}
    removed["routing_table/routing_instance.csv"] = _filter(
        export_root / "routing_table/routing_instance.csv",
        lambda row: ((row.get("machine") or "").strip(),
                     (row.get("vrf") or "").strip()) in emptied)
    return {name: count for name, count in removed.items() if count}
