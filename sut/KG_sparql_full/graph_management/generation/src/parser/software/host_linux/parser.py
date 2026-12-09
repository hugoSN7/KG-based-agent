#!/usr/bin/env python3
"""Software running on a Linux node collected through `docker exec`.

Feeds the same software_info.csv as the switch and firewall parsers. Without a
row here the node never enters os_devices.csv, and generate_rml_QoS then filters
out every one of its QoS rules — an empty QoS layer with no error reported.
"""
import ipaddress
import re

# Well-known port → service name understood by generate_rml_software
# (SERVICE_CLASS_MAP). Only services the ontology has a class for.
SERVICE_PORTS = {53: "DNS"}


def _os_release(text):
    """{key: value} of /etc/os-release, quotes stripped."""
    values = {}
    for line in text.splitlines():
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip().strip('"')
    return values


def forwards(json_data):
    """Whether the node routes.

    The inventory's `forwarding`, copied into the collection envelope, comes
    first: containerlab sets net.ipv4.ip_forward on every Linux node, so the
    kernel says 1 on web1 as well as on the WAN edge. The sysctl is only read
    when the inventory is silent, and a collection older than both keeps the
    previous answer — it only ever covered the WAN edge, which forwards.
    """
    declared = json_data.get("forwarding")
    if declared is not None:
        return bool(declared)
    value = (json_data.get("data", {}).get("ip_forward") or "").strip()
    return value != "0" if value else True


def _data_plane_addresses(json_data):
    """IPv4 addresses of the node, the management interface and loopback aside.

    Read from `ip -o -4 addr show`, whose lines look like
    "5769: eth1    inet 10.10.40.10/24 scope global eth1".
    """
    mgmt = json_data.get("mgmt_interface", "eth0")
    addresses = []
    for line in (json_data.get("data", {}).get("addr") or "").splitlines():
        m = re.match(r"\s*\d+:\s+(\S+)\s+inet\s+([\d.]+)/\d+", line)
        if not m or m.group(1) in (mgmt, "lo"):
            continue
        addresses.append(m.group(2))
    return addresses


def listening_services(json_data):
    """{service: [data-plane addresses it listens on]} from `ss -Hlntu`.

    A socket bound to the wildcard listens on every address of the node. A
    loopback bind (bind's 127.0.0.1, Docker's embedded resolver on 127.0.0.11)
    or one on the management address serves nothing in the lab topology, so it
    makes no service: a server only counts where the data plane can reach it.
    """
    data_plane = _data_plane_addresses(json_data)
    services: dict[str, list[str]] = {}
    for line in (json_data.get("data", {}).get("sockets") or "").splitlines():
        fields = line.split()
        # netid state recv-q send-q local peer
        if len(fields) < 5:
            continue
        local = fields[4]
        host, _, port = local.rpartition(":")
        service = SERVICE_PORTS.get(int(port)) if port.isdigit() else None
        if not service:
            continue
        host = host.strip("[]").split("%")[0]
        if host in ("*", "0.0.0.0"):
            bound = data_plane
        else:
            try:
                if ipaddress.ip_address(host).version != 4:
                    continue
            except ValueError:
                continue
            bound = [host] if host in data_plane else []
        listed = services.setdefault(service, [])
        listed.extend(a for a in bound if a not in listed)
    return {s: a for s, a in services.items() if a}


def parse_linux_software(json_data):
    """OS family, vendor, version, processes and services of a Linux node.

    The distribution names the family and the vendor; the kernel gives the
    version, because that is what forwards and shapes. A node with no
    /etc/os-release still reports its kernel: `uname` is in every image.
    """
    data = json_data.get("data", {})
    release = _os_release(data.get("os_release", ""))

    os_family = release.get("NAME") or "Linux"
    os_vendor = release.get("ID") or "N/A"

    kernel = (data.get("kernel") or "").strip()
    m = re.search(r"(\d[\w.\-]*)", kernel)
    os_version = m.group(1) if m else (release.get("VERSION_ID") or "N/A")

    # A Linux node switches nothing; it forwards between its interfaces when it
    # is a router. The WAN edge is, an endpoint such as web1 or app1 is not, and
    # stating ForwardingL3 for it would make a server a router. Only the names known
    # to PROCESS_CLASSES (generate_rml_software) produce triples, and
    # `TrafficShaping` is not one of them — the QoS is described by the `cos`
    # domain, as a rule set rather than as a process.
    processes = []
    # A service is what the node listens for on the data plane (dns-int and
    # dns-dmz run bind); the addresses let the KG key the DNSService on the
    # address, the same individual the DHCP pools announce as resolver.
    listening = listening_services(json_data)
    services = sorted(listening)

    return {
        "os_family":  os_family,
        "os_vendor":  os_vendor,
        "os_version": os_version,
        "processes":  processes,
        "services":   services,
        "dns_addresses": listening.get("DNS", []),
        # baseV2's :ipForwarding: the role decides, not the kernel's ip_forward
        # (containerlab turns it on everywhere) -- see forwards().
        "ip_forwarding": forwards(json_data),
    }


def parse(device):
    """Uniform entry point of the `software` domain (see src/parser/README.md)."""
    return parse_linux_software(device.content)
