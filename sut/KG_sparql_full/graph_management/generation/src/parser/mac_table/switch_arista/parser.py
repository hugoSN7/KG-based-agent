"""MAC address-table of an Arista EOS switch, from the ANI's JSON evidence.

Counterpart of mac_table/sr_linux/parser.py, feeding the same mac_address_table.csv.
One global table, every entry carrying its VLAN; an entry learnt on a bundle names
the port-channel, not the member the frame arrived on. Learnt at runtime, so
`fact_kind.py` marks the resulting :MACTableEntry individuals observed.

Columns emitted: machine, host_ip, mac_address, vlan, interface, entry_type
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import arista_eos as eos  # noqa: E402


def parse_eos_mac_table(device):
    table = eos.view(device, "mac_table")
    host_ip = eos.management_address(device)
    entries = []
    for kind in ("unicastTable", "multicastTable"):
        for entry in (table.get(kind) or {}).get("tableEntries") or []:
            # A unicast entry names one interface, a multicast one several.
            interfaces = [entry["interface"]] if entry.get("interface") else list(entry.get("interfaces") or [])
            for interface in interfaces:
                entries.append({"machine": device.name, "host_ip": host_ip,
                                "mac_address": str(entry.get("macAddress", "")).lower(),
                                "vlan": str(entry.get("vlanId", "N/A")),
                                "interface": interface,
                                "entry_type": str(entry.get("entryType", "N/A"))})
    return entries


def parse(device):
    """Uniform entry point of the `mac_table` domain (see src/parser/README.md)."""
    return parse_eos_mac_table(device)
