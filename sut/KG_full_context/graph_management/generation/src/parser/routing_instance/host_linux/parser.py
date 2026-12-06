"""Routing instance of a Linux node collected through `docker exec`.

Columns: machine, vrf, admin_status

`net.ipv4.ip_forward` is not collected, so this parser cannot state whether the
node forwards: it reports the one table the node has and "N/A" for its state,
which the KG stage reads as a null. The routing parser's `routing_enabled` True
for the same node is an inventory statement, not a collected one; this column
does not repeat it.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "interfaces"))
import admin_status as adm  # noqa: E402


def parse_linux_routing_instances(json_data):
    return [{
        "machine": json_data.get("machine", "Unknown"),
        "vrf": "default",
        "admin_status": adm.UNKNOWN,
    }]


def parse(device):
    """Uniform entry point of the `routing_instance` domain (see src/parser/README.md)."""
    return parse_linux_routing_instances(device.content)
