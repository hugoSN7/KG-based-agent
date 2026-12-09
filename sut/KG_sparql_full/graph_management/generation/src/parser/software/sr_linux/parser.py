#!/usr/bin/env python3
"""Software running on a Nokia SR Linux switch (JSON-RPC, native YANG)."""
import re


def _strip(key):
    """Remove the YANG module prefix: 'srl_nokia-system:information' -> 'information'."""
    return key.split(":", 1)[-1]


def _unwrap(node):
    if not isinstance(node, dict):
        return {}
    return {_strip(k): v for k, v in node.items()}


def _services(config_data):
    """Network services the running configuration declares, as SERVICE_CLASS_MAP names.

    Only DHCP for now: SR Linux serves it from /system/dhcp-server, which is what
    hands the endpoints their address, gateway and resolver. The `dhcp-relay` the
    leaves carry is deliberately not reported — a relay forwards a service, it
    does not run one, and the ontology has no class for it.
    """
    system = _unwrap(_unwrap(_unwrap(config_data).get("data")).get("system"))
    dhcp = _unwrap(system.get("dhcp-server"))
    if dhcp.get("admin-state") == "enable":
        return ["DHCP"]
    return []


def parse_srl_software(json_data, config_data=None):
    """OS family, vendor, version, processes and services of an SR Linux switch.

    All three values come from the device itself: `system.version` gives the
    version, and `system.description` — "SRLinux-v26.3.2-… 7220 IXR-D2L Copyright
    (c) 2000-2026 Nokia. Kernel …" — names the vendor in its copyright notice.

    `config_data` is the running configuration (full_config.json), where the
    services live: the state paths this parser reads carry the platform, not what
    the node serves. It is optional so the parser stays callable on operational
    data alone — a node collected without it simply reports no service.
    """
    system = _unwrap(json_data.get("data", {}).get("system"))

    version = (system.get("version") or "").strip()
    os_family = "SRLinux"
    os_version = version or "N/A"

    description = (system.get("description") or "").strip()
    # The token stops before the full stop ending the sentence: "Nokia." would name
    # a vendor that does not exist, and the punctuation would end up in the graph IRI.
    m = re.search(r"Copyright \(c\)[^A-Za-z]*([A-Za-z][A-Za-z0-9-]*)", description)
    os_vendor = m.group(1) if m else "N/A"

    # SR Linux both switches and routes; only the names known to PROCESS_CLASSES
    # (generate_rml_software) produce triples.
    processes = ["ForwardingL2"]
    services = _services(config_data)

    return {
        "os_family":  os_family,
        "os_vendor":  os_vendor,
        "os_version": os_version,
        "processes":  processes,
        "services":   services,
        # SR Linux routes in its network-instances: baseV2's :ipForwarding.
        "ip_forwarding": True,
    }


def parse(device):
    """Uniform entry point of the `software` domain (see src/parser/README.md).

    Two files rather than one: the platform is read off the state
    (operational_data.json), the services off the running configuration
    (full_config.json).
    """
    return parse_srl_software(device.content, device.full_config)
