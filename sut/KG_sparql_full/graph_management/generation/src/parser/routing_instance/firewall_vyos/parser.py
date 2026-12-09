"""Routing instance of a VyOS firewall (full_config.json).

Columns: machine, vrf, admin_status

VyOS has one table here, "default", and states forwarding only by its exception:
`set system ip disable-forwarding` is the single way to shut IPv4 forwarding and
there is no `enable` node. Absence is therefore an answer, exactly as it is for
an interface `disable` (parser/interfaces/firewall_vyos), and this parser never
reports "N/A" for a device whose configuration was collected.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "interfaces"))
import admin_status as adm  # noqa: E402


def _forwarding_state(config_root):
    system = (config_root or {}).get("system") or {}
    ip = system.get("ip") or {}
    return adm.DOWN if "disable-forwarding" in ip else adm.UP


def parse_fw_routing_instances(json_data):
    machine_name = json_data.get("machine", "N/A")
    data_root = json_data.get("data", json_data)
    return [{
        "machine": machine_name,
        "vrf": "default",
        "admin_status": _forwarding_state(data_root),
    }]


def parse(device):
    """Uniform entry point of the `routing_instance` domain (see src/parser/README.md)."""
    return parse_fw_routing_instances(device.full_config)
