#!/usr/bin/env python3
"""Software running on a VyOS firewall: OS, processes, services."""
import re


def parse_fw_software(full_config, version_text=""):
    """
    Extract the OS, processes and services of a VyOS firewall.
    - OS      : from `show version` (version_data.json), 'Version:' line, which
                names the family then the release ("VyOS 1.5-stream-2025-Q1").
                VyOS states no separate OS vendor — 'Built by' names the build
                entity and 'Hardware vendor' the hypervisor, neither of which
                vends the OS — so the family stands for it: a community NOS is its
                own vendor. Nothing is hardcoded either way.
    - Process : TrafficFiltering (firewall present)
               ForwardingL3 when routing is configured AND not administratively
               disabled ('system ip disable-forwarding')
    - Services: DHCP when service.dhcp-server is present; NAT when nat is present
    """
    os_family  = "N/A"
    os_vendor  = "N/A"
    os_version = "N/A"
    processes  = ["TrafficFiltering"]
    services   = []

    m = re.search(r"^Version:\s*(.+)$", version_text, re.MULTILINE)
    if m:
        reported = m.group(1).strip().split(None, 1)
        os_family = reported[0]
        os_vendor = os_family
        if len(reported) > 1:
            os_version = reported[1].strip()

    data = (full_config or {}).get("data", {})
    # 'system ip disable-forwarding' turns the box into a host: it keeps its
    # addresses, its routes and its firewall, and forwards nothing. The routing
    # configuration stays in the tree, so reading `protocols` alone reports a
    # process the device is no longer running — which is exactly what made the
    # fault that sets this flag invisible in the graph.
    forwarding_disabled = "disable-forwarding" in (data.get("system", {}).get("ip") or {})
    if ("protocols" in data or "static" in data.get("protocols", {})) and not forwarding_disabled:
        processes.append("ForwardingL3")
    if data.get("service", {}).get("dhcp-server"):
        services.append("DHCP")
    if data.get("nat"):
        services.append("NAT")

    return {
        "os_family":  os_family,
        "os_vendor":  os_vendor,
        "os_version": os_version,
        "processes":  processes,
        "services":   services,
    }


def parse(device):
    """Uniform entry point of the `software` domain (see src/parser/README.md).

    The release is only stated by `show version`, which the collection stores
    apart from the configuration tree.
    """
    version_text = device.load("version_data.json").get("data", {}).get("output", "")
    return parse_fw_software(device.content, version_text)
