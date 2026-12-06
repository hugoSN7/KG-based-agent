import json
import sys
import os


def parse_firewall_bundles(json_data, machine_name):
    """
    Extract the LAGs (802.3ad bonding) of a VyOS firewall.

    VyOS model: interfaces.bonding.bondX.member.interface = [ethA, ethB]

    Columns: machine_name, port_channel, interfaces_membres
    """
    results = []
    try:
        data_root = json_data.get("data", json_data)
        bonding = data_root.get("interfaces", {}).get("bonding", {}) or {}

        for bond_name, bcfg in bonding.items():
            members = ((bcfg or {}).get("member", {}) or {}).get("interface", [])
            if isinstance(members, str):
                members = [members]
            if members:
                results.append({
                    "machine_name": machine_name,
                    "port_channel": bond_name,
                    "interfaces_membres": ",".join(members),
                })
    except Exception as e:
        print(f"❌ Error while parsing: {e}")

    return results


# --- EXECUTION BLOCK ---



def parse(device):
    """Uniform entry point of the `port_channel` domain (see src/parser/README.md)."""
    return parse_firewall_bundles(device.full_config, device.name)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python fw_port_channel.py <path_to_full_config.json>")
        sys.exit(1)

    file_path = sys.argv[1]
    if not os.path.exists(file_path):
        print(f"Error: the file '{file_path}' could not be found.")
        sys.exit(1)

    with open(file_path, 'r', encoding='utf-8') as f:
        raw_data = json.load(f)

    m_name = raw_data.get("machine", "FW-Unknown")
    results = parse_firewall_bundles(raw_data, m_name)

    if results:
        print("machine_name;port_channel;interfaces_membres")
        for row in results:
            print(f"{row['machine_name']};{row['port_channel']};{row['interfaces_membres']}")
    else:
        print(f"ℹ️ No LACP bundle identified for {m_name}.")
