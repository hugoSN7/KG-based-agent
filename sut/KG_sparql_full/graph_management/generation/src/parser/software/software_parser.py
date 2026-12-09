#!/usr/bin/env python3
"""Software of each device (OS, processes, services) → export_csv/software/.

Holds no platform knowledge: each device is parsed by the module of its
`device_type` in this directory. Reading a version string is exactly where
platforms differ most, so nothing is guessed here.

    src/parser/software/<device_type>/parser.py
        parse(device) -> {os_family, os_vendor, os_version, processes, services,
                          ip_forwarding, dns_addresses (optional)}

`ip_forwarding` is baseV2's :ipForwarding (point 4): whether the device routes
between its interfaces, a flag of the device rather than a ForwardingL3 process.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from devices import EXPORT_ROOT, export_csv, iter_parsers  # noqa: E402

DOMAIN = "software"
EXPORT_PATH = EXPORT_ROOT / "software" / "software_info.csv"
FIELDNAMES = ["machine", "ip_management", "os_family", "os_vendor",
              "os_version", "process", "services", "ip_forwarding", "dns_addresses"]


def process_all():
    print("🔍 Extracting the software information...")
    results = []

    for device, parser in iter_parsers(DOMAIN):
        try:
            info = parser.parse(device)
        except Exception as e:
            print(f"   ❌ Error {device.name}: {e}")
            continue

        processes = info.get("processes", [])
        services = info.get("services", [])
        results.append({
            "machine":       device.name,
            "ip_management": device.content.get("host") or device.host,
            # Family, vendor and version as three columns rather than one
            # free-text 'os': the KG needs them apart (:NetworkOS label,
            # :osVendor, :osVersion), and splitting a joined string back out
            # downstream would put OS knowledge into a generator.
            "os_family":     info.get("os_family", "N/A"),
            "os_vendor":     info.get("os_vendor", "N/A"),
            "os_version":    info.get("os_version", "N/A"),
            "process":       ", ".join(processes),
            "services":      ", ".join(services),
            # "true" / "false", or "N/A" when the platform's parser cannot tell.
            "ip_forwarding": ("N/A" if info.get("ip_forwarding") is None
                              else str(bool(info["ip_forwarding"])).lower()),
            # The addresses a DNS server listens on: the KG keys a DNSService on
            # its address. Only a parser that reads listening sockets fills it.
            "dns_addresses": ", ".join(info.get("dns_addresses", [])),
        })
        print(f"   ✅ {device.name} ({device.device_type}) : "
              f"{info.get('os_family')} {info.get('os_version')} "
              f"({info.get('os_vendor')}) | process={', '.join(processes)} "
              f"| services={', '.join(services) or 'N/A'}")

    return results


if __name__ == "__main__":
    export_csv(process_all(), EXPORT_PATH, FIELDNAMES, "entry/entries")
