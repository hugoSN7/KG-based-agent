"""Parsing of the interfaces of a Linux node collected through `docker exec`.

Feeds fw_interfaces_export.csv, the same file as the VyOS firewalls: `role`
selects the export family, and this node is in the firewall one (see
device_types.py). Without these rows the QoS rules of the `cos` domain point at
an L2Interface that no triple types — `gen_activatedOnL2` then fails SHACL.

A Linux interface has no VLAN sub-structure here and no LAG, so the three layers
collapse onto the same name: the port is its own L2 and its own L3, whether or not
it holds an address. An unaddressed data port keeps its L3 interface: without it, an
address removed by a fault (E15 and E16 `remove_ip.m2`, web1 eth1) left the graph no
node to give the address back to. The management port is marked `MANAGEMENT` and
left out of the graph after parsing (`management_plane.py`).

An interface with several IPv4 addresses gets one row per address, the same interface
on each: the L3 stage makes one L3Address per (device, interface, ip), each attached to
that interface, and every interface table keys on the interface, so the repeated row
adds no second interface. Until 2026-11-19 only the first address was kept: a fault or
an agent that left a second address (campaign-test-3-20261119T101006Z, sftp-dmz eth1
with 192.168.122.1/24 and the 172.16.1.10/24 the agent added) showed the first alone,
while `ip address show` showed both.

Columns emitted (order = column order of the CSV):
  fw_name | interface_L1 | interface_L2 | interface_L3 | mode | vlans | ip |
  subnet | admin_status_L1 | admin_status_L2 | admin_status_L3 |
  mtu_L1 | mtu_L2 | mtu_L3 | management_ip
"""
import ipaddress
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import admin_status as adm  # noqa: E402
import mtu  # noqa: E402

DEVICE_COL = "fw_name"


def _links(text):
    """{interface: {'flags': str, 'state': str, 'mtu': str}} from `ip -o link show`."""
    links = {}
    for line in text.splitlines():
        m = re.match(r"\d+:\s+([^:@]+)[^:]*:\s+<([^>]*)>", line)
        if not m:
            continue
        state = re.search(r"\bstate (\S+)", line)
        link_mtu = re.search(r"\bmtu (\d+)", line)
        links[m.group(1).strip()] = {
            "flags": m.group(2),
            "state": state.group(1) if state else "",
            "mtu": link_mtu.group(1) if link_mtu else None,
        }
    return links


def _addresses(text):
    """{interface: [(ip, subnet), ...]} from `ip -o -4 addr show`: every address, in the
    order the kernel lists them (the primary of each subnet before its secondaries)."""
    addrs = {}
    for line in text.splitlines():
        m = re.match(r"\d+:\s+(\S+)\s+inet\s+(\S+)", line)
        if not m:
            continue
        try:
            iface = ipaddress.ip_interface(m.group(2))
        except ValueError:
            continue
        pair = (str(iface.ip), str(iface.network))
        if pair not in addrs.setdefault(m.group(1), []):
            addrs[m.group(1)].append(pair)
    return addrs


def _admin(link):
    """Administrative state of a Linux interface.

    `UP` in the flags is what `ip link set <dev> up` writes — the administrative
    intent. `state UP` next to it is the operational result, and the two differ
    on a cable that is down, which is exactly the distinction this column keeps.
    """
    if not link:
        return adm.UNKNOWN
    return adm.from_flag("enable" if "UP" in link["flags"].split(",") else "disable")


def _ip_mtu(link):
    """IP MTU of a Linux interface: the link MTU, which counts no link-layer header.

    There is no configuration datastore to read apart from the kernel here: the
    MTU `ip link` reports is the one `ip link set <dev> mtu` (or containerlab, or
    docker) wrote, so unlike on a NOS it is never a platform default left unsaid.
    """
    return mtu.from_value((link or {}).get("mtu"))


def parse_linux_interfaces(json_data, machine_name):
    data = json_data.get("data", {})
    mgmt_iface = json_data.get("mgmt_interface", "eth0")

    links = _links(data.get("link", ""))
    addrs = _addresses(data.get("addr", ""))

    # Only the interfaces the collection actually described: the loopback is
    # excluded there, and nothing else about this node is guesswork.
    collected = list(data.get("interfaces") or {})
    mgmt_ip = (addrs.get(mgmt_iface) or [("N/A", "N/A")])[0][0]

    rows = []
    for name in collected:
        pairs = addrs.get(name) or []
        admin = _admin(links.get(name))
        if name == mgmt_iface:
            mode = "MANAGEMENT"
        elif pairs:
            mode = "ROUTED"
        else:
            mode = "N/A"
        # One row per address; an unaddressed port keeps one row, with no address.
        for ip, subnet in pairs or [("N/A", "N/A")]:
            rows.append({
                DEVICE_COL: machine_name,
                "interface_L1": name,
                "interface_L2": name,
                # No sub-interface and no VLAN on this node: the port is its own L3
                # interface, with or without an address.
                "interface_L3": name,
                "mode": mode,
                "vlans": "N/A",
                "ip": ip,
                "subnet": subnet,
                "admin_status_L1": admin,
                "admin_status_L2": admin,
                "admin_status_L3": admin,
                # One MTU per Linux interface, and it is the IP one: it lands on the
                # L3 node.
                "mtu_L1": mtu.UNKNOWN,
                "mtu_L2": mtu.UNKNOWN,
                "mtu_L3": _ip_mtu(links.get(name)),
                "management_ip": mgmt_ip,
            })
    return rows


def parse(device):
    """Uniform entry point of the `interfaces` domain (see src/parser/README.md)."""
    return parse_linux_interfaces(device.content, device.name)
