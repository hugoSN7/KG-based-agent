"""Chassis of a Linux node collected through `docker exec`.

Returns {machine, chassis}, like the switch and firewall parsers of this domain.

There is no chassis: a containerlab `linux` node is a container sharing the
host's kernel, with no hardware of its own to name. The row is emitted all the
same, because the L1 layer links every interface to its chassis with
`:belongsTo` — a device with no chassis row leaves those links pointing at an
individual nothing types, which SHACL reports as a violation per interface.

What is reported is therefore what the node actually is, taken from the kernel
it runs on rather than invented: "Container (Linux <release>)".
"""
import re


def parse_linux_chassis(json_data):
    machine_name = json_data.get("machine", "Unknown")
    kernel = (json_data.get("data", {}).get("kernel") or "").strip()
    m = re.search(r"(\d[\w.\-]*)", kernel)
    chassis = f"Container (Linux {m.group(1)})" if m else "Container"
    return {"machine": machine_name, "chassis": chassis}


def parse(device):
    """Uniform entry point of the `PhysicalChassis` domain (see src/parser/README.md)."""
    content = device.content
    return parse_linux_chassis(content) if content else None
