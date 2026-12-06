import json
import re
from pathlib import Path

_MAC_RE = re.compile(r'^[0-9a-fA-F]{2}(:[0-9a-fA-F]{2}){5}$')
_IP_RE = re.compile(r'^\d{1,3}(\.\d{1,3}){3}$')


def _parse_arp_text(output):
    """Parse the text output of `show arp` (VyOS).

    Format:
      Address      Interface    Link layer address    State
      172.20.20.1  eth0         42:5d:83:6f:33:b5     DELAY
    """
    rows = []
    for line in output.splitlines():
        line = line.strip()
        if not line or line.startswith('Address') or set(line) <= set('- '):
            continue
        tokens = line.split()
        if len(tokens) < 2 or not _IP_RE.match(tokens[0]):
            continue
        ip = tokens[0]
        interface = tokens[1]
        mac = next((t for t in tokens[2:] if _MAC_RE.match(t)), 'N/A')
        state = tokens[-1]
        rows.append((interface, ip, mac, state))
    return rows


def parse_fw_arp(json_data, source_path=None):
    """
    Returns the ARP table of a VyOS firewall, read from arp_data.json
    (which sits in the same directory as full_config.json / source_path).

    Columns: machine, host_ip, interface, ip_address, mac_address, type
      - type: 'permanent' if the entry is static (state PERMANENT), otherwise 'dynamique'
    """
    machine_name = json_data.get('machine', 'N/A')
    host_ip = json_data.get('host', 'N/A')

    if source_path is None:
        print(f"⚠️ {machine_name}: source path missing, cannot load arp_data.json.")
        return []

    arp_path = Path(source_path).parent / 'arp_data.json'
    if not arp_path.exists():
        print(f"⚠️ {machine_name} : fichier arp_data.json introuvable ({arp_path}).")
        return []

    try:
        with open(arp_path, 'r', encoding='utf-8') as f:
            arp_data = json.load(f)
    except Exception as e:
        print(f"⚠️ {machine_name}: error while reading arp_data.json: {e}")
        return []

    output = arp_data.get('data', {}).get('output', '')

    results = []
    for interface, ip, mac, state in _parse_arp_text(output):
        results.append({
            'machine':     machine_name,
            'host_ip':     host_ip,
            'interface':   interface,
            'ip_address':  ip,
            'mac_address': mac,
            'type':        'permanent' if state.upper() == 'PERMANENT' else 'dynamique',
        })

    return results



def parse(device):
    """Uniform entry point of the `arp` domain (see src/parser/README.md).

    VyOS answers `show arp` as text, collected next to the config: the parser is
    given the config path and reads the dump from the same directory.
    """
    return parse_fw_arp(device.content, source_path=device.config_path)


if __name__ == "__main__":
    import sys
    file_path = sys.argv[1] if len(sys.argv) > 1 else \
        'data/network_configs/firewall-interne/full_config.json'

    with open(file_path, 'r', encoding='utf-8') as f:
        data = json.load(f)

    entries = parse_fw_arp(data, source_path=file_path)
    print(f"{'Interface':<14} {'IP':<18} {'MAC':<20} {'Type'}")
    print("-" * 65)
    for e in entries:
        print(f"{e['interface']:<14} {e['ip_address']:<18} {e['mac_address']:<20} {e['type']}")
