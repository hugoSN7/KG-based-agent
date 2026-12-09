import json
import sys


def ensure_list(item):
    if item is None:
        return []
    return item if isinstance(item, list) else [item]


def parse_fw_zones(json_data):
    """
    Returns a list of dicts describing the security zones of a VyOS firewall
    (full_config.json).

    VyOS model: firewall.zone.<zone> = { default-action, interface, from }
      - interface : one or more interfaces belonging to the zone
      - default-action : default action of the zone (drop/accept/reject)

    Columns kept for compatibility with the original pipeline:
      firewall_name | host_ip | zone_name | interface_name | system_services
      | default_action
      - system_services : no VyOS equivalent -> 'N/A'
      - default_action  : the zone's own 'default-action' — what happens to traffic
                          arriving at this zone that no zone pair covers. Feeds
                          :zoneDefaultAction. It was called `screen` until the
                          predicate existed, after a Juniper option that is not the
                          same thing; the column always carried this.
    """
    machine_name = json_data.get('machine', 'N/A')
    host_ip = json_data.get('host', 'N/A')

    data_root = json_data.get('data', json_data)
    zones = data_root.get('firewall', {}).get('zone', {})

    if not zones:
        print(f"⚠️ {machine_name}: no security zone found.")
        return []

    results = []
    for zone_name, zone in zones.items():
        zone = zone or {}
        default_action = zone.get('default-action', 'N/A')
        interfaces = ensure_list(zone.get('interface'))

        if not interfaces:
            results.append({
                'firewall_name':   machine_name,
                'host_ip':         host_ip,
                'zone_name':       zone_name,
                'interface_name':  'N/A',
                'system_services': 'N/A',
                'default_action':  default_action,
            })
        else:
            for iface in interfaces:
                results.append({
                    'firewall_name':   machine_name,
                    'host_ip':         host_ip,
                    'zone_name':       zone_name,
                    'interface_name':  iface,
                    'system_services': 'N/A',
                    'default_action':  default_action,
                })

    return results



def parse(device):
    """Uniform entry point of `security/zones` (see src/parser/README.md)."""
    return parse_fw_zones(device.full_config)


if __name__ == "__main__":
    file_path = sys.argv[1] if len(sys.argv) > 1 else \
        'data/network_configs/firewall-interne/full_config.json'

    with open(file_path, 'r', encoding='utf-8') as f:
        data = json.load(f)

    zones = parse_fw_zones(data)
    print(f"{'Zone':<20} {'Interface':<20} {'Services':<15} {'Default-action'}")
    print("-" * 70)
    for z in zones:
        print(f"{z['zone_name']:<20} {z['interface_name']:<20} {z['system_services']:<15} {z['default_action']}")
