"""Interfaces of an Arista EOS switch, from the ANI's JSON evidence.

Counterpart of interfaces/sr_linux/parser.py for Arista, feeding the same CSV
(sw_interfaces_export.csv, `switch_name` column). The rows follow containerlab2kg's
Arista model, which the graph's L2 mappings were written against:

  - interface_L1: the physical port(s) -- the members, ','-separated, for a
    port-channel, whose member ports are never a row of their own
  - interface_L2: the interface carrying a MAC address: the port-channel, or the
    standalone port
  - interface_L3: `Vlan<id>` for each VLAN the L2 interface carries when the switch
    configures that SVI, "N/A" when it does not -- a trunk is still one row per VLAN,
    which is how the L2 stage reads the port's VLANs; the management port is its own
    L3. baseV2 (2.0.0, point 8): an SVI the switch does not configure is no interface
    of it, and naming the VLAN's interface anyway put 5 invented SVIs in the graph.

The configured facts come from the running configuration (arista_eos.py): a port's
bundle (`channel-group`), its shutdown, its `mtu`, an SVI's address. The switchport
mode and VLANs come from the `switchport` view, because EOS prints neither when they
are at their default (`switchport mode access`, `switchport access vlan 1`), and the
default is still what the port does. A port the view does not list is routed (`no
switchport`): its address, if any, is on the port itself.

No L1 or L2 MTU: EOS's `mtu` is the IP MTU, an L3 value, stated on the row of the
interface that carries the address.

An interface with several IPv4 addresses (a primary and its `secondary` ones) gets one
row per address, the same interface on each (`arista_eos.addresses`): the L3 stage makes
one :interfaceAddress of it per (device, interface, ip), and every interface table
keys on the interface. Until 2026-11-19 a secondary address was in no graph.

Columns emitted (order = column order of the CSV):
  switch_name | interface_L1 | interface_L2 | interface_L3 | mode | vlans | ip |
  subnet | admin_status_L1 | admin_status_L2 | admin_status_L3 |
  mtu_L1 | mtu_L2 | mtu_L3 | management_ip
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import admin_status as adm  # noqa: E402
import arista_eos as eos  # noqa: E402
import mtu  # noqa: E402

DEVICE_COL = "switch_name"
MGMT_IFACE = "Management0"
ORDER = [DEVICE_COL, "interface_L1", "interface_L2", "interface_L3",
         "mode", "vlans", "ip", "subnet",
         "admin_status_L1", "admin_status_L2", "admin_status_L3",
         "mtu_L1", "mtu_L2", "mtu_L3", "management_ip"]


def _mtu(config_lines):
    return mtu.from_value(eos.value_of(config_lines, "mtu"))


def _per_address(config_lines):
    """The (ip, subnet) of each row an interface gets: one per IPv4 address, or one with
    no address when it has none."""
    return eos.addresses(config_lines) or [("N/A", "N/A")]


def parse_eos_interfaces(device):
    config = eos.interfaces(device)
    switchports = eos.view(device, "switchport").get("switchports") or {}
    bundles = eos.bundles(config)
    member_of = {port: bundle for bundle, ports in bundles.items() for port in ports}
    known = eos.configured_vlans(device)
    mgmt_ip = eos.management_address(device)

    svis = {int(name.removeprefix("Vlan")): lines for name, lines in config.items()
            if name.startswith("Vlan") and name.removeprefix("Vlan").isdigit()}

    def admin(name):
        return adm.from_flag(eos.admin_state(config[name])) if name in config else adm.UNKNOWN

    rows = []

    def row(l1, l2, l3, mode, vlans, ip, subnet, admin_l1, admin_l2, admin_l3, mtu_l3):
        rows.append({DEVICE_COL: device.name, "interface_L1": l1, "interface_L2": l2,
                     "interface_L3": l3, "mode": mode, "vlans": vlans, "ip": ip,
                     "subnet": subnet, "admin_status_L1": admin_l1,
                     "admin_status_L2": admin_l2, "admin_status_L3": admin_l3,
                     "mtu_L1": mtu.UNKNOWN, "mtu_L2": mtu.UNKNOWN, "mtu_L3": mtu_l3,
                     "management_ip": mgmt_ip})

    for name in sorted(config, key=eos.natural):
        lines = config[name]
        if name == MGMT_IFACE:
            # One port, one L2, one L3: nothing here can be shut on its own.
            state = admin(name)
            for ip, subnet in _per_address(lines):
                row(name, name, name, "MANAGEMENT", "N/A", ip, subnet, state, state, state, _mtu(lines))
            continue
        if name in member_of or name.startswith("Vlan"):
            continue  # a member is its bundle's L1; an SVI is the L3 of a VLAN row
        if not name.startswith(("Ethernet", "Port-Channel")):
            continue

        members = bundles.get(name, [])
        l1 = ",".join(members) if members else name
        admin_l2 = admin(name)
        # A bundle shuts on two levels, the bundle (L2) and each member port (L1):
        # draining one member is where they differ, so one state per port.
        admin_l1 = adm.join([admin(port) for port in members]) if members else admin_l2

        info = (switchports.get(name) or {}).get("switchportInfo")
        if info is None:
            # Not a switchport: a routed port, its own L3.
            for ip, subnet in _per_address(lines):
                row(l1, name, name, "ROUTED" if ip != "N/A" else "N/A", "N/A", ip, subnet,
                    admin_l1, admin_l2, admin_l2, _mtu(lines))
            continue

        mode = str(info.get("mode", "")).lower()
        if mode == "access":
            vlans = [int(info.get("accessVlanId", 1))]
        elif mode == "trunk":
            vlans = eos.expand_vlans(str(info.get("trunkAllowedVlans", "")), known)
        else:
            vlans = []
        if not vlans:
            row(l1, name, "N/A", mode.upper() or "N/A", "N/A", "N/A", "N/A",
                admin_l1, admin_l2, adm.UNKNOWN, mtu.UNKNOWN)
            continue
        for vlan in vlans:
            svi = svis.get(vlan)
            for ip, subnet in _per_address(svi or []):
                row(l1, name, f"Vlan{vlan}" if svi is not None else "N/A",
                    mode.upper(), str(vlan), ip, subnet,
                    admin_l1, admin_l2,
                    adm.from_flag(eos.admin_state(svi)) if svi is not None else adm.UNKNOWN,
                    _mtu(svi) if svi is not None else mtu.UNKNOWN)

    return [{key: r[key] for key in ORDER} for r in rows]


def parse(device):
    """Uniform entry point of the `interfaces` domain (see src/parser/README.md)."""
    return parse_eos_interfaces(device)
