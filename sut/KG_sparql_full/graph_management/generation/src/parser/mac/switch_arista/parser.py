"""MAC address of each L2 interface of an Arista EOS switch, from the ANI's JSON evidence.

Counterpart of mac/sr_linux/parser.py, feeding the same mac_export.csv. The
`interfaces` view gives every interface its `physicalAddress`, a port-channel
included (EOS hands a bundle the address of one of its members).

Columns emitted: machine, interface_l2, adresse_mac
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import arista_eos as eos  # noqa: E402

NOT_FOUND = "Introuvable"


def parse_eos_mac(device, l1_to_l2=None):
    """MAC address per L2 interface. `l1_to_l2`, rebuilt by the orchestrator from the
    interface CSVs, restricts the rows to the interfaces the topology uses."""
    known = eos.view(device, "interfaces").get("interfaces") or {}
    mac_by_name = {name: info.get("physicalAddress") for name, info in known.items()
                   if info.get("physicalAddress")}
    if l1_to_l2:
        rows, seen = [], set()
        for l1, l2 in l1_to_l2.items():
            if l2 in seen:
                continue
            seen.add(l2)
            mac = mac_by_name.get(l2) or mac_by_name.get(l1) or NOT_FOUND
            rows.append({"machine": device.name, "interface_l2": l2, "adresse_mac": mac})
        return rows
    return [{"machine": device.name, "interface_l2": name, "adresse_mac": mac}
            for name, mac in sorted(mac_by_name.items(), key=lambda item: eos.natural(item[0]))]


def parse(device, l1_to_l2=None):
    """Uniform entry point of the `mac` domain (see src/parser/README.md)."""
    return parse_eos_mac(device, l1_to_l2)
