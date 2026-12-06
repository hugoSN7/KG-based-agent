"""Listen addresses of a VyOS DHCP server (full_config.json).

  service.dhcp-server.listen-address = <IP> | [<IP>, ...]

A server with no listen-address reports no row: the option is absent, and an
absent option is not an address.
"""


def ensure_list(item):
    if item is None:
        return []
    return item if isinstance(item, list) else [item]


def parse_fw_dhcp_service(json_data):
    machine_name = json_data.get("machine", "N/A")
    data_root = json_data.get("data", json_data)
    dhcp = data_root.get("service", {}).get("dhcp-server")
    if not dhcp:
        return []
    return [{"machine": machine_name, "listen_address": str(address)}
            for address in ensure_list(dhcp.get("listen-address")) if address]


def parse(device):
    """Uniform entry point of the `dhcp` domain, module `service`."""
    return parse_fw_dhcp_service(device.full_config)
