#!/usr/bin/env python3
"""
Preprocess the raw CSVs and generate the RML mapping file (mappings_L1.ttl).

Pipeline:
  1. Management filtering, LAG expansion (interfaces with their admin states and
     MTUs together), IP→device resolution, deduplication of the symmetric LLDP links.
  2. Cables: the declared topology's links when the inventory carries them
     (baseV2: :isWiredTo is what the inventory states), LLDP and the MAC/ARP
     derivation otherwise; the nodes only the inventory knows (user endpoints)
     become devices of their own, marked :factKind "inventory".
  3. Writing of the clean CSVs to export_csv/interfaces/, export_csv/lldp/
     and export_csv/PhysicalChassis/.
  4. Writing of the RML mapping → src/Knowledge_graph_generation/rml/mappings_L1.ttl.
"""

import csv
import re
import sys
from pathlib import Path

from csv_inputs import inventory, read_export

# ── Paths ─────────────────────────────────────────────────────────────────────

ROOT     = Path(__file__).resolve().parents[2]
FW_CSV   = ROOT / "export_csv/interfaces/fw_interfaces_export.csv"
SW_CSV   = ROOT / "export_csv/interfaces/sw_interfaces_export.csv"
LLDP_CSV = ROOT / "export_csv/lldp/lldp_neighbors.csv"

MAC_EXPORT_CSV    = ROOT / "export_csv/mac_addresses/mac_export.csv"
MAC_TABLE_CSV     = ROOT / "export_csv/mac_table/mac_address_table.csv"
ARP_TABLE_CSV     = ROOT / "export_csv/arp/arp_table.csv"

CHASSIS_CSV        = ROOT / "export_csv/PhysicalChassis/physical_chassis.csv"
OS_DEVICES_CSV     = ROOT / "export_csv/os/os_devices.csv"
L1_TO_L2_CLEAN_CSV = ROOT / "export_csv/interfaces/l1_to_l2_clean.csv"

FW_CLEAN_CSV      = ROOT / "export_csv/interfaces/fw_clean.csv"
SW_CLEAN_CSV      = ROOT / "export_csv/interfaces/sw_clean.csv"
LLDP_CLEAN_CSV    = ROOT / "export_csv/lldp/lldp_clean.csv"
CHASSIS_CLEAN_CSV = ROOT / "export_csv/PhysicalChassis/chassis_clean.csv"
ENDPOINTS_CLEAN_CSV = ROOT / "export_csv/PhysicalChassis/endpoints_clean.csv"
ENDPOINT_PORTS_CLEAN_CSV = ROOT / "export_csv/PhysicalChassis/endpoint_ports_clean.csv"
RML_FILE          = Path(__file__).parent / "rml/mappings_L1.ttl"

BASE_IRI          = "http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#"


# ── Helpers ───────────────────────────────────────────────────────────────────

def sanitize(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_\-]", "_", name)


def read_management_ifaces() -> set[tuple[str, str]]:
    """
    (device, interface) of every port carrying the lab's out-of-band plane, read
    off the 'mode' column of the interface exports.

    Naming them here instead ("Management0", "eth0", "fxp0"…) would be a table of
    per-vendor conventions kept in sync by hand, and it would be wrong twice over:
    blind to a vendor the lab has yet to meet, and blind to the device — 'eth0' is
    the management port of a VyOS firewall, not necessarily of the next NOS. The
    parsers already answer this per device, which is the only place that can.
    """
    mgmt: set[tuple[str, str]] = set()
    for path, device_col in [(FW_CSV, "fw_name"), (SW_CSV, "switch_name")]:
        for row in read_export(path):
            if row["mode"].strip().upper() != "MANAGEMENT":
                continue
            device = row[device_col].strip()
            # A LAG lists its members in interface_L1; the L2/L3 names are the
            # same port seen from the layers above. All of them designate the
            # port, and any of them may be the one an adjacency reports.
            for column in ("interface_L1", "interface_L2", "interface_L3"):
                for iface in row[column].split(","):
                    iface = iface.strip()
                    if iface and iface != "N/A":
                        mgmt.add((device, iface))
    return mgmt


# ── CSV preprocessing ─────────────────────────────────────────────────────────

def values_per_port(row: dict, column: str) -> list[str]:
    """The values of a per-port `column` for `interface_L1`, one per port, in order.

    The parsers emit `admin_status_L1` and `mtu_L1` as lists aligned with
    `interface_L1` precisely so a LAG whose members disagree — draining one port
    of a bundle, one member left at another MTU — survives the expansion below
    (cf. src/parser/interfaces/admin_status.py and mtu.py).

    A length mismatch means the two columns no longer describe the same thing, so
    every port of that row falls back to "N/A": morph-kgc drops it (na_values) and
    the interfaces keep no value, which is the honest outcome. Asserting the first
    value onto all of them would state a shutdown, or an MTU, that nothing
    observed. A single "N/A" for a bundle lands here too, and means just that.
    """
    ports = [p.strip() for p in row["interface_L1"].split(",")]
    values = [v.strip() for v in row.get(column, "").split(",")]
    if len(values) != len(ports):
        return ["N/A"] * len(ports)
    return [v or "N/A" for v in values]


def preprocess_interfaces(src: Path, device_col: str, dest: Path) -> set[tuple]:
    """
    Read an interface CSV, expand the LAGs (interface_L1 may be "eth2,eth3" or
    "Ethernet1,Ethernet2"), deduplicate, add the sanitized columns and write
    dest.
    Returns the set {(device, interface)}.

    Management ports are kept: they are part of the device configuration (the
    firewalls' 'mgmt' zone relies on them). Only the LLDP adjacencies learned on
    those ports stay excluded — see build_lldp_clean.

    The admin state and the port MTU travel with the port through the expansion,
    so a bundle whose members are not all alike does not collapse to a single
    value — see values_per_port.
    """
    seen, rows = set(), []
    for row in read_export(src):
        device = row[device_col].strip()
        ports = (p.strip() for p in row["interface_L1"].split(","))
        states = values_per_port(row, "admin_status_L1")
        mtus = values_per_port(row, "mtu_L1")
        for iface, admin, mtu in zip(ports, states, mtus):
            # First row wins, as it already did for the interface itself: a port
            # reached through two rows (one per VLAN of its trunk) carries the same
            # L1 state in each of them.
            if not iface or (device, iface) in seen:
                continue
            seen.add((device, iface))
            rows.append({
                "device":        device,
                "interface":     iface,
                "device_san":    sanitize(device),
                "interface_san": sanitize(iface),
                "admin_status":  admin,
                "mtu":           mtu,
            })

    with open(dest, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["device", "interface", "device_san",
                                          "interface_san", "admin_status", "mtu"])
        w.writeheader()
        w.writerows(rows)

    return seen


def build_ip_to_device(*sources: tuple[Path, str]) -> dict[str, str]:
    ip_map = {}
    for path, device_col in sources:
        for row in read_export(path):
            ip  = row.get("management_ip", "").strip()
            dev = row[device_col].strip()
            if ip and ip != "N/A":
                ip_map[ip] = dev
    return ip_map


def preprocess_lldp(
    src: Path,
    ip_to_device: dict[str, str],
    known_l1: set[tuple],
    mgmt_ifaces: set[tuple[str, str]],
) -> list[dict]:
    """
    Resolve the neighbour IPs into device names, filter out the invalid entries
    and deduplicate the symmetric pairs (isWiredTo is symmetric).
    Returns the links kept, as rows of lldp_clean.csv.
    """
    links, seen_pairs = [], set()
    devices = set(ip_to_device.values())

    for row in read_export(src):
        local_dev     = row["machine"].strip()
        local_iface   = row["interface_locale"].strip()
        neighbor_ip   = row["neighbor_ip"].strip()
        neighbor_port = row["neighbor_port"].strip()

        # Management ports do exist as interfaces, but their LLDP
        # adjacencies describe no cable: containerlab attaches them all to
        # a single Docker bridge, where LLDP — a broadcast protocol — makes
        # every device see all the others. Keeping them would fabricate a
        # full mesh between devices (30 of the 54 collected adjacencies)
        # where each one is wired only to the bridge — something the graph
        # does not model.
        if (local_dev, local_iface) in mgmt_ifaces:
            continue
        neighbor_dev = ip_to_device.get(neighbor_ip)
        if neighbor_dev is None:
            # A VyOS node's management address is not in its configuration
            # (containerlab's Docker network assigns eth0), so its rows carry its
            # container name and the address its LLDP advertises matches nothing.
            # The system name it advertises names it, when that is a device here.
            name = (row.get("neighbor_name") or "").strip()
            neighbor_dev = name if name in devices else None
        if neighbor_dev is None:
            continue
        if neighbor_port.isdigit():
            continue

        if (local_dev, local_iface) not in known_l1:
            continue
        if (neighbor_dev, neighbor_port) not in known_l1:
            continue

        pair = frozenset([(local_dev, local_iface), (neighbor_dev, neighbor_port)])
        if pair in seen_pairs:
            continue
        seen_pairs.add(pair)
        links.append(link_row(local_dev, local_iface, neighbor_dev, neighbor_port))

    return links


def link_row(dev_a: str, iface_a: str, dev_b: str, iface_b: str) -> dict:
    return {
        "dev_a":       dev_a,
        "iface_a":     iface_a,
        "dev_b":       dev_b,
        "iface_b":     iface_b,
        "dev_a_san":   sanitize(dev_a),
        "iface_a_san": sanitize(iface_a),
        "dev_b_san":   sanitize(dev_b),
        "iface_b_san": sanitize(iface_b),
    }


def host_linux_devices() -> set[str]:
    """Names of the `host_linux` machines of the inventory ($MACHINES_JSON).

    Read from the inventory rather than guessed from the exports: nothing in a
    CSV says whether a device is an endpoint, and deriving cables for every
    device would second-guess the LLDP of the switches and firewalls.
    """
    parser_dir = str(ROOT / "src" / "parser")
    if parser_dir not in sys.path:
        sys.path.insert(0, parser_dir)
    from device_types import load_inventory

    try:
        inventory = load_inventory()
    except (FileNotFoundError, ValueError) as e:
        print(f"    ⚠️  Inventory unreadable, no cable derived for the Linux nodes: {e}")
        return set()
    return {name for name, m in inventory.items() if m["device_type"] == "host_linux"}


def parent_port(iface: str) -> str:
    """The port under a sub-interface: 'ethernet-1/40.0' → 'ethernet-1/40', 'eth2.10' → 'eth2'."""
    return re.sub(r"\.\d+$", "", iface)


def derive_host_links(
    lldp_links: list[dict],
    known_l1: set[tuple],
    mgmt_ifaces: set[tuple[str, str]],
) -> list[dict]:
    """
    Cables of the Linux nodes, which send no LLDP (web1, app1…).

    The neighbour tells where a node is plugged: the port on which its MAC/ARP
    table learnt the MAC address of one of the node's interfaces. The MAC table
    is asked first, since it names the access port itself; the ARP table only
    when it has nothing, its interface brought back to the parent port.

    What is excluded is what cannot be the far end of that cable: a management
    port (the Docker bridge sees everyone), a port already wired by LLDP (a MAC
    learnt on a fabric uplink is in transit, not plugged there), another Linux
    node, and any port the interface layer does not know. If more than one port
    remains, the answer is ambiguous and no cable is stated.

    These links are observed, not announced: they exist only once the node has
    sent a frame, which is why the collection primes the Linux nodes first.
    """
    hosts = host_linux_devices()
    if not hosts:
        return []

    wired = {(l["dev_a"], l["iface_a"]) for l in lldp_links} | \
            {(l["dev_b"], l["iface_b"]) for l in lldp_links}

    def candidates(path: Path, mac_col: str) -> dict[str, set[tuple[str, str]]]:
        found: dict[str, set[tuple[str, str]]] = {}
        for row in read_export(path):
            dev = row["machine"].strip()
            port = parent_port(row["interface"].strip())
            if dev in hosts or (dev, port) in mgmt_ifaces or (dev, port) in wired:
                continue
            if (dev, port) not in known_l1:
                continue
            found.setdefault(row[mac_col].strip().lower(), set()).add((dev, port))
        return found

    by_mac_table = candidates(MAC_TABLE_CSV, "mac_address")
    by_arp       = candidates(ARP_TABLE_CSV, "mac_address")

    links = []
    for row in read_export(MAC_EXPORT_CSV):
        dev, iface = row["machine"].strip(), row["interface_l2"].strip()
        if dev not in hosts or (dev, iface) in mgmt_ifaces or (dev, iface) not in known_l1:
            continue
        mac = row["adresse_mac"].strip().lower()
        ports = by_mac_table.get(mac) or by_arp.get(mac) or set()
        if len(ports) != 1:
            if ports:
                print(f"    ⚠️  {dev}:{iface} ({mac}) seen on {len(ports)} ports "
                      f"({', '.join(sorted(f'{d}:{p}' for d, p in ports))}): no cable stated")
            else:
                print(f"    ℹ️  {dev}:{iface} ({mac}) learnt by no neighbour: no cable stated")
            continue
        (nb_dev, nb_port), = ports
        links.append(link_row(dev, iface, nb_dev, nb_port))
    return links


def declared_links(known_l1: set[tuple]) -> tuple[list[dict], list[dict], list[dict]] | None:
    """The cables of the declared topology (the inventory's `links`), the nodes only
    the inventory knows (its `endpoints`) and their ports; None when the inventory
    declares no link, and the cables are then observed (LLDP, MAC/ARP tables).

    baseV2 (2.0.0-lot2): :isWiredTo is a fact of the inventory, not of a device. LLDP
    sees the cables between devices that speak it, and a neighbour's MAC table those
    of a host that sent a frame lately; the topology states all of them. An end on a
    collected device must be one of its ports (`known_l1`): a cable to a port the
    device does not have would type nothing. An end on an endpoint is that
    endpoint's port, which the graph holds for this cable alone.
    """
    facts = inventory()
    links = facts.get("links") or []
    if not links:
        return None
    endpoints = {str(e["name"]): e for e in facts.get("endpoints") or [] if e.get("name")}
    cables, ports, seen = [], {}, set()
    for link in links:
        ends = [(str(link[side]["node"]), str(link[side]["interface"])) for side in ("a", "b")]
        usable = True
        for node, iface in ends:
            if node in endpoints:
                ports[(node, iface)] = {"device": node, "device_san": sanitize(node),
                                        "interface": iface, "interface_san": sanitize(iface)}
            elif (node, iface) not in known_l1:
                print(f"    ⚠️  declared cable {ends[0][0]}:{ends[0][1]} — {ends[1][0]}:{ends[1][1]}: "
                      f"{node} has no port {iface}, no cable stated")
                usable = False
        pair = frozenset(ends)
        if usable and pair not in seen:
            seen.add(pair)
            cables.append(link_row(ends[0][0], ends[0][1], ends[1][0], ends[1][1]))
    nodes = [{"device": name, "device_san": sanitize(name)} for name in sorted(endpoints)]
    return cables, nodes, sorted(ports.values(), key=lambda r: (r["device"], r["interface"]))


def write_rows(rows: list[dict], dest: Path, fieldnames: list[str]) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    with open(dest, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(rows)


def write_links(links: list[dict], dest: Path) -> None:
    fieldnames = [
        "dev_a", "iface_a", "dev_b", "iface_b",
        "dev_a_san", "iface_a_san", "dev_b_san", "iface_b_san",
    ]
    with open(dest, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fieldnames)
        w.writeheader()
        w.writerows(links)


def preprocess_chassis(src: Path, os_devices: Path, dest: Path) -> int:
    """
    Enrich physical_chassis.csv with machine_san and os_san (from os_devices.csv).
    os_san is kept for the layers keyed on the OS; the Device IRI (Device_{machine_san}) is
    that the VM node merges with the ones defined in the other RML mappings.
    Returns the number of rows written.
    """
    os_map = {}
    with open(os_devices, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            os_map[row["device"].strip()] = row["os_san"].strip()

    rows = []
    for row in read_export(src):
        machine = row["machine"].strip()
        rows.append({
            "machine":     machine,
            "chassis":     row["chassis"].strip(),
            "machine_san": sanitize(machine),
            "os_san":      os_map.get(machine, ""),
        })

    with open(dest, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["machine", "chassis", "machine_san", "os_san"])
        w.writeheader()
        w.writerows(rows)

    return len(rows)


def preprocess_l1_to_l2(dest: Path) -> int:
    """
    Build the (device, interface_L1) → interface_L2 mapping from the raw CSVs of
    the firewalls and the switches.

    Handles LAGs: interface_L1 may be "eth2,eth3" for a single interface_L2
    (bond0 on the VyOS side, Port-Channel on the switch side). Each L1 is expanded into its own row.
    Deduplicates the (device_san, iface_l1_san, iface_l2_san) pairs.
    """
    seen, rows = set(), []

    sources = [
        (FW_CSV, "fw_name"),
        (SW_CSV, "switch_name"),
    ]

    for src, device_col in sources:
        for row in read_export(src):
            iface_l2 = row.get("interface_L2", "").strip()
            if not iface_l2 or iface_l2 == "N/A":
                continue
            device = row[device_col].strip()
            device_san = sanitize(device)
            iface_l2_san = sanitize(iface_l2)

            for iface_l1 in row["interface_L1"].split(","):
                iface_l1 = iface_l1.strip()
                if not iface_l1:
                    continue
                iface_l1_san = sanitize(iface_l1)
                key = (device_san, iface_l1_san, iface_l2_san)
                if key in seen:
                    continue
                seen.add(key)
                rows.append({
                    "device_san":   device_san,
                    "iface_l1_san": iface_l1_san,
                    "iface_l2_san": iface_l2_san,
                })

    with open(dest, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["device_san", "iface_l1_san", "iface_l2_san"])
        w.writeheader()
        w.writerows(rows)

    return len(rows)


# ── RML generation ────────────────────────────────────────────────────────────

def write_rml(dest: Path) -> None:
    fw      = str(FW_CLEAN_CSV).replace("\\", "/")
    sw      = str(SW_CLEAN_CSV).replace("\\", "/")
    lldp      = str(LLDP_CLEAN_CSV).replace("\\", "/")
    chassis   = str(CHASSIS_CLEAN_CSV).replace("\\", "/")
    l1_to_l2  = str(L1_TO_L2_CLEAN_CSV).replace("\\", "/")
    endpoints = str(ENDPOINTS_CLEAN_CSV).replace("\\", "/")
    endpoint_ports = str(ENDPOINT_PORTS_CLEAN_CSV).replace("\\", "/")

    content = f"""\
@prefix rr:   <http://www.w3.org/ns/r2rml#> .
@prefix rml:  <http://semweb.mmlab.be/ns/rml#> .
@prefix ql:   <http://semweb.mmlab.be/ns/ql#> .
@prefix :     <{BASE_IRI}> .
@prefix owl:  <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd:  <http://www.w3.org/2001/XMLSchema#> .

# ── PhysicalChassis ───────────────────────────────────────────────────────────

<#PhysicalChassis> a rr:TriplesMap ;
    rml:logicalSource [
        rml:source        "{chassis}" ;
        rml:referenceFormulation ql:CSV ;
    ] ;
    rr:subjectMap [
        rr:template  "{BASE_IRI}PhysicalChassis_{{machine_san}}" ;
        rr:termType  rr:IRI ;
        rr:class     owl:NamedIndividual, :PhysicalChassis ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate rdfs:label ;
        rr:objectMap [ rr:template "PhysicalChassis_{{machine}}" ; rr:termType rr:Literal ] ;
    ] .

# ── Device → hostedOn → PhysicalChassis ──────────────────────────────────────
# baseV2's naming rule: the device's label is its name (mappings_L2.ttl), its
# chassis's a distinct one, above.

<#DeviceHostedOn> a rr:TriplesMap ;
    rml:logicalSource [
        rml:source        "{chassis}" ;
        rml:referenceFormulation ql:CSV ;
    ] ;
    rr:subjectMap [
        rr:template  "{BASE_IRI}Device_{{machine_san}}" ;
        rr:termType  rr:IRI ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :hostedOn ;
        rr:objectMap [
            rr:template "{BASE_IRI}PhysicalChassis_{{machine_san}}" ;
            rr:termType rr:IRI ;
        ] ;
    ] .

# ── Firewalls: L1Interface ────────────────────────────────────────────────────

<#FWInterface> a rr:TriplesMap ;
    rml:logicalSource [
        rml:source        "{fw}" ;
        rml:referenceFormulation ql:CSV ;
    ] ;
    rr:subjectMap [
        rr:template  "{BASE_IRI}L1Interface_{{device_san}}_{{interface_san}}" ;
        rr:termType  rr:IRI ;
        rr:class     owl:NamedIndividual, :L1Interface ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate rdfs:label ;
        rr:objectMap [ rml:reference "interface" ; rr:termType rr:Literal ] ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :belongsTo ;
        rr:objectMap [
            rr:template "{BASE_IRI}PhysicalChassis_{{device_san}}" ;
            rr:termType rr:IRI ;
        ] ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :interfaceAdminStatus ;
        rr:objectMap [ rml:reference "admin_status" ] ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :interfaceMtu ;
        rr:objectMap [ rml:reference "mtu" ; rr:datatype xsd:integer ] ;
    ] .

# ── Switches: L1Interface ─────────────────────────────────────────────────────

<#SWInterface> a rr:TriplesMap ;
    rml:logicalSource [
        rml:source        "{sw}" ;
        rml:referenceFormulation ql:CSV ;
    ] ;
    rr:subjectMap [
        rr:template  "{BASE_IRI}L1Interface_{{device_san}}_{{interface_san}}" ;
        rr:termType  rr:IRI ;
        rr:class     owl:NamedIndividual, :L1Interface ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate rdfs:label ;
        rr:objectMap [ rml:reference "interface" ; rr:termType rr:Literal ] ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :belongsTo ;
        rr:objectMap [
            rr:template "{BASE_IRI}PhysicalChassis_{{device_san}}" ;
            rr:termType rr:IRI ;
        ] ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :interfaceAdminStatus ;
        rr:objectMap [ rml:reference "admin_status" ] ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :interfaceMtu ;
        rr:objectMap [ rml:reference "mtu" ; rr:datatype xsd:integer ] ;
    ] .

# ── L2Interface → logicallyBoundTo → L1Interface ─────────────────────────────

<#L2LogicallyBoundToL1> a rr:TriplesMap ;
    rml:logicalSource [
        rml:source        "{l1_to_l2}" ;
        rml:referenceFormulation ql:CSV ;
    ] ;
    rr:subjectMap [
        rr:template "{BASE_IRI}L2Interface_{{device_san}}_{{iface_l2_san}}" ;
        rr:termType rr:IRI ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :logicallyBoundTo ;
        rr:objectMap [
            rr:template "{BASE_IRI}L1Interface_{{device_san}}_{{iface_l1_san}}" ;
            rr:termType rr:IRI ;
        ] ;
    ] .

# ── Cables: isWiredTo A→B (the declared topology's, or LLDP's) ──────────────

<#LLDPAtoB> a rr:TriplesMap ;
    rml:logicalSource [
        rml:source        "{lldp}" ;
        rml:referenceFormulation ql:CSV ;
    ] ;
    rr:subjectMap [
        rr:template "{BASE_IRI}L1Interface_{{dev_a_san}}_{{iface_a_san}}" ;
        rr:termType rr:IRI ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :isWiredTo ;
        rr:objectMap [
            rr:template "{BASE_IRI}L1Interface_{{dev_b_san}}_{{iface_b_san}}" ;
            rr:termType rr:IRI ;
        ] ;
    ] .

# ── Cables: isWiredTo B→A ────────────────────────────────────────────────────

<#LLDPBtoA> a rr:TriplesMap ;
    rml:logicalSource [
        rml:source        "{lldp}" ;
        rml:referenceFormulation ql:CSV ;
    ] ;
    rr:subjectMap [
        rr:template "{BASE_IRI}L1Interface_{{dev_b_san}}_{{iface_b_san}}" ;
        rr:termType rr:IRI ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :isWiredTo ;
        rr:objectMap [
            rr:template "{BASE_IRI}L1Interface_{{dev_a_san}}_{{iface_a_san}}" ;
            rr:termType rr:IRI ;
        ] ;
    ] .

# ── Nodes only the inventory knows: user endpoints (baseV2, 2.0.0-lot2) ──────
# In the graph for their cable: a device, its chassis and the ports its declared
# cables plug into, each :factKind "inventory". No NOS and no configuration: none
# was read (DeviceOSShape accepts a device without NOS on that mark alone).

<#EndpointDevice> a rr:TriplesMap ;
    rml:logicalSource [
        rml:source        "{endpoints}" ;
        rml:referenceFormulation ql:CSV ;
    ] ;
    rr:subjectMap [
        rr:template  "{BASE_IRI}Device_{{device_san}}" ;
        rr:termType  rr:IRI ;
        rr:class     owl:NamedIndividual, :Device ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate rdfs:label ;
        rr:objectMap [ rml:reference "device" ; rr:termType rr:Literal ] ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :hostedOn ;
        rr:objectMap [ rr:template "{BASE_IRI}PhysicalChassis_{{device_san}}" ; rr:termType rr:IRI ] ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :factKind ;
        rr:objectMap [ rr:constant "inventory" ; rr:datatype xsd:string ] ;
    ] .

<#EndpointChassis> a rr:TriplesMap ;
    rml:logicalSource [
        rml:source        "{endpoints}" ;
        rml:referenceFormulation ql:CSV ;
    ] ;
    rr:subjectMap [
        rr:template  "{BASE_IRI}PhysicalChassis_{{device_san}}" ;
        rr:termType  rr:IRI ;
        rr:class     owl:NamedIndividual, :PhysicalChassis ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate rdfs:label ;
        rr:objectMap [ rr:template "PhysicalChassis_{{device}}" ; rr:termType rr:Literal ] ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :factKind ;
        rr:objectMap [ rr:constant "inventory" ; rr:datatype xsd:string ] ;
    ] .

<#EndpointPort> a rr:TriplesMap ;
    rml:logicalSource [
        rml:source        "{endpoint_ports}" ;
        rml:referenceFormulation ql:CSV ;
    ] ;
    rr:subjectMap [
        rr:template  "{BASE_IRI}L1Interface_{{device_san}}_{{interface_san}}" ;
        rr:termType  rr:IRI ;
        rr:class     owl:NamedIndividual, :L1Interface ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate rdfs:label ;
        rr:objectMap [ rml:reference "interface" ; rr:termType rr:Literal ] ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :belongsTo ;
        rr:objectMap [ rr:template "{BASE_IRI}PhysicalChassis_{{device_san}}" ; rr:termType rr:IRI ] ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :factKind ;
        rr:objectMap [ rr:constant "inventory" ; rr:datatype xsd:string ] ;
    ] .
"""
    dest.write_text(content, encoding="utf-8")


# ── Main ──────────────────────────────────────────────────────────────────────

def main() -> None:
    FW_CLEAN_CSV.parent.mkdir(parents=True, exist_ok=True)
    LLDP_CLEAN_CSV.parent.mkdir(parents=True, exist_ok=True)
    CHASSIS_CLEAN_CSV.parent.mkdir(parents=True, exist_ok=True)

    print("[1/2] CSV preprocessing …")

    print(f"    {FW_CSV.name} → {FW_CLEAN_CSV.relative_to(ROOT)}")
    fw_l1  = preprocess_interfaces(FW_CSV,  "fw_name",     FW_CLEAN_CSV)

    print(f"    {SW_CSV.name} → {SW_CLEAN_CSV.relative_to(ROOT)}")
    sw_l1  = preprocess_interfaces(SW_CSV,  "switch_name", SW_CLEAN_CSV)

    ip_to_device = build_ip_to_device(
        (FW_CSV, "fw_name"),
        (SW_CSV, "switch_name"),
    )

    print(f"    {LLDP_CSV.name} → {LLDP_CLEAN_CSV.relative_to(ROOT)}")
    declared = declared_links(fw_l1 | sw_l1)
    if declared is not None:
        lldp_links, endpoint_nodes, endpoint_ports = declared
        host_links = []
        print(f"    cables from the declared topology: {len(lldp_links)}, "
              f"{len(endpoint_nodes)} node(s) only the inventory knows")
    else:
        mgmt_ifaces = read_management_ifaces()
        lldp_links = preprocess_lldp(LLDP_CSV, ip_to_device, fw_l1 | sw_l1, mgmt_ifaces)
        host_links = derive_host_links(lldp_links, fw_l1 | sw_l1, mgmt_ifaces)
        endpoint_nodes, endpoint_ports = [], []
    write_links(lldp_links + host_links, LLDP_CLEAN_CSV)
    write_rows(endpoint_nodes, ENDPOINTS_CLEAN_CSV, ["device", "device_san"])
    write_rows(endpoint_ports, ENDPOINT_PORTS_CLEAN_CSV,
               ["device", "device_san", "interface", "interface_san"])

    print(f"    {CHASSIS_CSV.name} → {CHASSIS_CLEAN_CSV.relative_to(ROOT)}")
    n_chassis = preprocess_chassis(CHASSIS_CSV, OS_DEVICES_CSV, CHASSIS_CLEAN_CSV)

    print(f"    L1→L2 correspondances → {L1_TO_L2_CLEAN_CSV.relative_to(ROOT)}")
    n_l1_l2 = preprocess_l1_to_l2(L1_TO_L2_CLEAN_CSV)

    fw_devices = len({row.split(",")[0] for row in FW_CLEAN_CSV.read_text().splitlines()[1:]})
    sw_devices = len({row.split(",")[0] for row in SW_CLEAN_CSV.read_text().splitlines()[1:]})
    print(f"    FW       : {fw_devices} devices, {len(fw_l1)} interfaces")
    print(f"    SW       : {sw_devices} devices, {len(sw_l1)} interfaces")
    print(f"    LLDP     : {len(lldp_links) + len(host_links)} links (isWiredTo), "
          f"{len(host_links)} of them derived from MAC/ARP tables")
    print(f"    Chassis  : {n_chassis} PhysicalChassis (hostedOn Device)")
    print(f"    L1→L2    : {n_l1_l2} liens (logicallyBoundTo)")

    print("[2/2] RML mapping generation …")
    write_rml(RML_FILE)
    print(f"    → {RML_FILE}")


if __name__ == "__main__":
    main()
