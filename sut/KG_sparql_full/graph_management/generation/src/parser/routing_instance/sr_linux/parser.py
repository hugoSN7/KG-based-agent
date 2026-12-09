"""Routing instances of a Nokia SR Linux switch (JSON-RPC, native YANG).

Columns: machine, vrf, admin_status, vrf_type, interfaces

`vrf_type` is the network-instance `type` as the switch states it, its YANG module
prefix dropped: `mac-vrf` (a bridged VLAN: `set / network-instance vlan30 type
mac-vrf`), `ip-vrf` or `default`; "N/A" when the leaf is absent. `interfaces` are
the subinterfaces the instance names (`network-instance vlan30 interface
ethernet-1/30.0`), ','-joined in the order reported, as the other exports join a
list. Until 2026-11-22 the graph kept neither: a mac-vrf read as a routing table,
and nothing said which subinterface sat in which, where the device's configuration
states both (complete_simple_kg, vlan.vlan_isolation_provisioning: the graph subject
never created the mac-vrf a new VLAN needs; the baseline read it in the
configuration and did).

`admin-state` is what `set / network-instance <name> admin-state disable` writes,
and the switch reports it on the instance itself, beside the route table the
routing parser reads. It is read as reported and translated once, by
`parser/interfaces/admin_status.py`, so an instance and an interface state one
fact in one vocabulary. Every instance is reported, the management one included:
which of them the graph names a table for is generate_rml_L3's decision.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "interfaces"))
import admin_status as adm  # noqa: E402


def _strip(key):
    return key.split(":", 1)[-1]


def _unwrap(node):
    if not isinstance(node, dict):
        return {}
    return {_strip(k): v for k, v in node.items()}


def _as_list(value):
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _identity(value):
    """An identityref as its name: `srl_nokia-network-instance:mac-vrf` is `mac-vrf`."""
    return str(value).split(":", 1)[-1] if value not in (None, "") else "N/A"


def _interfaces(ni):
    """The subinterface names an instance holds, in the order reported."""
    names = (_unwrap(item).get("name") for item in _as_list(ni.get("interface")))
    return ",".join(str(name) for name in names if name)


def parse_srl_routing_instances(json_data):
    """One row per network-instance of operational_data.json, routes or not."""
    machine_name = json_data.get("machine", "Unknown")
    instances = _as_list(
        _unwrap(json_data.get("data", {}).get("network_instance")).get("network-instance")
    )

    entries = []
    for inst in instances:
        ni = _unwrap(inst)
        name = ni.get("name")
        if not name:
            continue
        entries.append({
            "machine": machine_name,
            "vrf": str(name),
            "admin_status": adm.from_flag(ni.get("admin-state")),
            "vrf_type": _identity(ni.get("type")),
            "interfaces": _interfaces(ni),
        })
    return entries


def parse(device):
    """Uniform entry point of the `routing_instance` domain (see src/parser/README.md)."""
    return parse_srl_routing_instances(device.content)
