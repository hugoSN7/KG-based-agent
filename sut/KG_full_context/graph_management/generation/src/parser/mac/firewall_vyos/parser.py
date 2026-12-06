import json
import re
import sys
import os
from pathlib import Path

_MAC_RE = re.compile(r'^[0-9a-fA-F]{2}(:[0-9a-fA-F]{2}){5}$')


def _load_intf_maps(source_path):
    """
    Load interfaces_data.json (text output of VyOS `show interfaces`) and return:
      - intf_mac : {interface -> MAC}
      - intf_ip  : {interface -> IPv4 without mask}

    Text format:
      Interface    IP Address            MAC                VRF   ...
      bond0        -                     92:6a:73:b9:2f:e0  ...
      bond0.100    10.0.0.1/24           92:6a:73:b9:2f:e0  ...
    Continuation lines (IPv6) start with a space -> ignored.
    """
    intf_mac, intf_ip = {}, {}
    intf_path = Path(source_path).parent / "interfaces_data.json"
    if not intf_path.exists():
        return intf_mac, intf_ip

    try:
        with open(intf_path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        output = data.get("data", {}).get("output", "")
    except Exception as e:
        print(f"Warning: cannot read interfaces_data.json: {e}")
        return intf_mac, intf_ip

    for line in output.splitlines():
        if not line.strip() or line[0].isspace():          # continuation / vide
            continue
        if line.startswith(('Codes', 'Interface')) or set(line.strip()) <= set('-'):
            continue
        tokens = line.split()
        name = tokens[0]
        mac = next((t for t in tokens[1:] if _MAC_RE.match(t)), None)
        if mac:
            intf_mac[name] = mac
        ip_field = tokens[1] if len(tokens) > 1 else '-'
        if ip_field != '-' and ':' not in ip_field:        # IPv4 uniquement
            intf_ip[name] = ip_field.split('/')[0]

    return intf_mac, intf_ip


def parse_fw_data(json_data, l1_to_l2=None, source_path=None):
    """
    Returns [{machine, interface_l2, adresse_ip, adresse_mac}] for a VyOS firewall.

    l1_to_l2 : {l1_name -> l2_name} for this machine (from the interface CSV).
               Provides the list of L2s to document; the MAC is taken from the L2
               or, failing that, from the first member L1.
    """
    machine_name = json_data.get("machine", "Unknown")
    intf_mac_map, intf_ip_map = _load_intf_maps(source_path) if source_path else ({}, {})

    if l1_to_l2:
        l2_to_l1s = {}
        for l1, l2 in l1_to_l2.items():
            l2_to_l1s.setdefault(l2, []).append(l1)

        results = []
        for l2_name, l1_names in sorted(l2_to_l1s.items()):
            mac = intf_mac_map.get(l2_name)
            if not mac:
                for l1 in sorted(l1_names):
                    mac = intf_mac_map.get(l1)
                    if mac:
                        break
            mac = mac or "Introuvable"
            ip = intf_ip_map.get(l2_name, "N/A")
            results.append({
                "machine":      machine_name,
                "interface_l2": l2_name,
                "adresse_ip":   ip,
                "adresse_mac":  mac,
            })
        return results

    # Fallback: every interface seen in the operational output
    results = []
    for name, mac in sorted(intf_mac_map.items()):
        results.append({
            "machine":      machine_name,
            "interface_l2": name,
            "adresse_ip":   intf_ip_map.get(name, "N/A"),
            "adresse_mac":  mac,
        })
    return results



def parse(device, l1_to_l2=None):
    """Uniform entry point of the `mac` domain (see src/parser/README.md)."""
    return parse_fw_data(device.content, l1_to_l2=l1_to_l2,
                         source_path=device.config_path)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python fw_mac_parser.py <chemin_vers_full_config.json>")
        sys.exit(1)

    file_path = sys.argv[1]
    if not os.path.exists(file_path):
        print(f"Erreur: Fichier '{file_path}' introuvable.")
        sys.exit(1)

    with open(file_path, 'r', encoding='utf-8') as f:
        data = json.load(f)

    results = parse_fw_data(data, source_path=file_path)
    print(f"{'Interface L2':<25} {'IP':<20} {'MAC'}")
    print("-" * 70)
    for r in results:
        print(f"{r['interface_l2']:<25} {r['adresse_ip']:<20} {r['adresse_mac']}")
