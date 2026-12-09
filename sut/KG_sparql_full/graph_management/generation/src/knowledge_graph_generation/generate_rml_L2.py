#!/usr/bin/env python3
"""
Extract the devices from the interface CSVs, join them with the OS each one
reports in software_info.csv, produce os_devices.csv, then generate two clean CSVs
and the RML mapping (mappings_L2.ttl):

  - l2interface_clean.csv : one L2Interface per unique (device, interface_L2),
    built from fw_interfaces_export.csv and sw_interfaces_export.csv.
  - mac_clean.csv : every MAC address table entry, joined with os_devices.

Pipeline:
  1. Reading of fw_interfaces_export.csv, sw_interfaces_export.csv and
     software_info.csv (OS family, vendor and version, as collected).
  2. Deduplication of the devices → export_csv/os/os_devices.csv.
  3. Deduplication of the (device, interface_L2) → export_csv/interfaces/l2interface_clean.csv.
  4. Reading of mac_address_table.csv and join → export_csv/mac_table/mac_clean.csv.
  5. Writing of the RML mapping → src/Knowledge_graph_generation/rml/mappings_L2.ttl.
"""

import csv
import re
from pathlib import Path

from csv_inputs import read_at, read_export

# ── Paths ─────────────────────────────────────────────────────────────────────

ROOT                  = Path(__file__).resolve().parents[2]
FW_CSV                = ROOT / "export_csv/interfaces/fw_interfaces_export.csv"
SW_CSV                = ROOT / "export_csv/interfaces/sw_interfaces_export.csv"
OS_CLEAN_CSV          = ROOT / "export_csv/os/os_devices.csv"
L2INTERFACE_CLEAN_CSV = ROOT / "export_csv/interfaces/l2interface_clean.csv"
VLAN_NUMBER_CLEAN_CSV = ROOT / "export_csv/interfaces/vlan_number_clean.csv"
L2_TO_L3_CLEAN_CSV    = ROOT / "export_csv/interfaces/l2_to_l3_clean.csv"
ACCESS_VLAN_CLEAN_CSV = ROOT / "export_csv/interfaces/access_vlan_clean.csv"
TRUNK_VLAN_CLEAN_CSV  = ROOT / "export_csv/interfaces/trunk_vlan_clean.csv"
MAC_EXPORT_CSV        = ROOT / "export_csv/mac_addresses/mac_export.csv"
MAC_IFACE_CLEAN_CSV   = ROOT / "export_csv/mac_addresses/mac_iface_clean.csv"
MAC_CSV               = ROOT / "export_csv/mac_table/mac_address_table.csv"
MAC_CLEAN_CSV         = ROOT / "export_csv/mac_table/mac_clean.csv"
MLAG_CSV              = ROOT / "export_csv/mlag/mlag_port-channel.csv"
MLAG_CLEAN_CSV        = ROOT / "export_csv/mlag/mlag_clean.csv"
MLAG_CONFIG_CSV       = ROOT / "export_csv/mlag/mlag_config.csv"
MLAG_CTRL_CLEAN_CSV   = ROOT / "export_csv/mlag/mlag_control_clean.csv"
SOFTWARE_INFO_CSV     = ROOT / "export_csv/software/software_info.csv"

RML_FILE = Path(__file__).parent / "rml/mappings_L2.ttl"

BASE_IRI = "http://www.semanticweb.org/ternardin/ontologies/2026/4/network-management#"


# ── Helpers ───────────────────────────────────────────────────────────────────

def sanitize(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_\-]", "_", name)


# ── OS extraction ─────────────────────────────────────────────────────────────

UNKNOWN_OS = {"os": "N/A", "os_vendor": "N/A", "os_version": "N/A", "ip_forwarding": "N/A"}


def read_os_info() -> dict[str, dict[str, str]]:
    """
    Family, vendor and version of each device, from software_info.csv (parse stage).

    No OS family and no vendor name appears in this module: every one of those
    values is stated by the device itself (the mfg-name of its Chassis component
    for EOS, the `show version` line for VyOS) and normalised by the parsers, which
    are the vendor-specific layer. A generator holding "EOS is made by Arista"
    would write in code an answer the collection already carries, and would need
    editing for every NOS added to the lab.
    """
    info: dict[str, dict[str, str]] = {}
    if not SOFTWARE_INFO_CSV.exists():
        print(f"    ⚠️  {SOFTWARE_INFO_CSV.name} missing: OS of every device unknown.")
        return info
    for row in read_export(SOFTWARE_INFO_CSV):
        info[row["machine"].strip()] = {
            # :NetworkOS is the family; the vendor and the version are its
            # properties. The three stay apart all the way from the parser.
            "os":         (row.get("os_family")  or "N/A").strip() or "N/A",
            "os_vendor":  (row.get("os_vendor")  or "N/A").strip() or "N/A",
            "os_version": (row.get("os_version") or "N/A").strip() or "N/A",
            # baseV2's :ipForwarding, a flag of the device ("true"/"false").
            "ip_forwarding": (row.get("ip_forwarding") or "N/A").strip() or "N/A",
        }
    return info


def extract_devices(path: Path, device_col: str,
                    os_info: dict[str, dict[str, str]]) -> list[dict]:
    seen, rows = set(), []
    # A lab deploying only switches has no fw_interfaces_export.csv, and one
    # deploying only firewalls no sw_interfaces_export.csv: absent means "no
    # device of that role here", not a broken run (see csv_inputs).
    for row in read_export(path):
        device = row[device_col].strip()
        if not device or device in seen:
            continue
        seen.add(device)
        reported = os_info.get(device)
        if reported is None:
            print(f"    ⚠️  {device}: absent from {SOFTWARE_INFO_CSV.name}, "
                  f"its OS stays unknown.")
            reported = UNKNOWN_OS
        rows.append({
            "device":     device,
            # morph-kgc reads 'N/A' as a null: an unknown family, vendor or
            # version therefore yields no triple at all, and the minCount 1
            # shape on :osVersion reports it — rather than a fake value that
            # would validate.
            "os":         reported["os"],
            "os_vendor":  reported["os_vendor"],
            "os_version": reported["os_version"],
            "ip_forwarding": reported.get("ip_forwarding", "N/A"),
            "device_san": sanitize(device),
            "os_san":     sanitize(reported["os"]),
            # The instant the device was read: the :observedAt of its MAC table.
            "observed_at": read_at(),
        })
    return rows


def build_os_csv() -> int:
    os_info = read_os_info()
    rows  = extract_devices(FW_CSV, "fw_name",     os_info)
    rows += extract_devices(SW_CSV, "switch_name", os_info)

    # :osVersion sits on the :NetworkOS node, shared by the whole family. If two
    # devices of one family report different versions the node gets two values and
    # the maxCount 1 shape rejects it. Warn here so the cause is readable without
    # having to go back to the graph.
    by_family: dict[str, set[str]] = {}
    for r in rows:
        by_family.setdefault(r["os"], set()).add(r["os_version"])
    for family, found in by_family.items():
        if len(found) > 1:
            print(f"    ⚠️  {family}: diverging versions {sorted(found)} — "
                  f":osVersion being carried by the OS node, SHACL will reject it.")

    OS_CLEAN_CSV.parent.mkdir(parents=True, exist_ok=True)
    with open(OS_CLEAN_CSV, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["device", "os", "os_vendor", "os_version",
                                          "ip_forwarding", "device_san", "os_san",
                                          "observed_at"])
        w.writeheader()
        w.writerows(rows)

    return len(rows)


def build_device_os_map() -> dict[str, dict]:
    device_os = {}
    with open(OS_CLEAN_CSV, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            device_os[row["device"]] = {
                "os":         row["os"],
                "os_san":     row["os_san"],
                "device_san": row["device_san"],
            }
    return device_os


# ── L2Interface extraction ────────────────────────────────────────────────────

#: The modes of the parsers' `mode` column that :interfaceMode states, most binding
#: first. ROUTED and MANAGEMENT describe a port that bridges nothing, which has no
#: 802.1Q mode, so it states none.
L2_MODES = ("TRUNK", "ACCESS")


def l2_mode(modes: set[str]) -> str:
    """The :interfaceMode of a port, from the modes of every row the parsers gave it.

    A trunk wins: a VyOS port with an address of its own and vifs has a ROUTED row and
    TRUNK rows, and the tagged frames are what its neighbour has to accept. "N/A" when
    no row says ACCESS or TRUNK, which the mapping leaves without a triple.
    """
    for mode in L2_MODES:
        if mode in modes:
            return mode.lower()
    return "N/A"


def l1_states_it(row: dict, name: str) -> bool:
    """Whether the port of the same `name` under this row states its own admin status:
    then that port carries the stanza's status, and the layers above of the same name
    carry none (baseV2, AdminStatusOneLayerShape)."""
    ports = [p.strip() for p in row.get("interface_L1", "").split(",")]
    states = [v.strip() for v in row.get("admin_status_L1", "").split(",")]
    if name not in ports or len(states) != len(ports):
        return False
    return states[ports.index(name)] not in ("", "N/A")


def is_vlan_id(value: str) -> bool:
    return value.isdigit() and 1 <= int(value) <= 4094


def write_vlan_membership(rows: list[dict]) -> None:
    """The VLANs of each port, stated the way its mode carries them (baseV2, 2.0.0-lot2):
    an access port's one VLAN as :accessVlan, a trunk's VLANs as :trunkAllowedVlan.
    A port with no mode (routed, or an SR Linux access port whose VLAN is its
    mac-vrf) states none, and an access port the rows give several VLANs states none
    either: :accessVlan is functional, and picking one would state what the device
    does not."""
    vlans_of: dict[tuple[str, str], list[str]] = {}
    mode_of: dict[tuple[str, str], str] = {}
    for r in rows:
        key = (r["device_san"], r["iface_l2_san"])
        mode_of[key] = r["mode"]
        if is_vlan_id(r["vlan"]) and r["vlan"] not in vlans_of.setdefault(key, []):
            vlans_of[key].append(r["vlan"])
    access = [{"device_san": d, "iface_l2_san": i, "vlan": v[0]}
              for (d, i), v in vlans_of.items() if mode_of[(d, i)] == "access" and len(v) == 1]
    trunk = [{"device_san": d, "iface_l2_san": i, "vlan": vlan}
             for (d, i), v in vlans_of.items() if mode_of[(d, i)] == "trunk" for vlan in v]
    for path, table in ((ACCESS_VLAN_CLEAN_CSV, access), (TRUNK_VLAN_CLEAN_CSV, trunk)):
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=["device_san", "iface_l2_san", "vlan"])
            w.writeheader()
            w.writerows(table)


def build_l2interface_clean(device_os: dict[str, dict]) -> tuple[int, set[tuple[str, str]]]:
    """
    One row per (device, interface_L2, vlan) from fw/sw_interfaces_export.
    Excludes PortChannel/AE members (physical interfaces aggregated behind a
    port-channel). Management ports are kept: they are real interfaces of the
    devices.
    Also returns the set of valid (device, iface_l2) used to filter ip_mac_clean.
    """
    # Pass 1: collect the PortChannel/AE members to exclude, per device, and the modes
    # of each port's rows (one per VLAN or address), which decide its :interfaceMode.
    portchannel_members: dict[str, set[str]] = {}
    port_modes: dict[tuple[str, str], set[str]] = {}
    for path, device_col in [(FW_CSV, "fw_name"), (SW_CSV, "switch_name")]:
        for row in read_export(path):
            device   = row[device_col].strip()
            iface_l2 = row["interface_L2"].strip()
            iface_l1 = row["interface_L1"].strip()
            if iface_l2.lower().startswith(("port-channel", "ae", "bond")):
                for member in iface_l1.split(","):
                    portchannel_members.setdefault(device, set()).add(member.strip())
            port_modes.setdefault((device, iface_l2), set()).add(row["mode"].strip().upper())

    # Pass 2: build the filtered rows
    seen: set[tuple[str, str, str]] = set()
    valid_interfaces: set[tuple[str, str]] = set()
    rows = []
    for path, device_col in [(FW_CSV, "fw_name"), (SW_CSV, "switch_name")]:
        for row in read_export(path):
            device   = row[device_col].strip()
            iface_l2 = row["interface_L2"].strip()
            vlan     = row["vlans"].strip()

            if not iface_l2 or iface_l2 == "N/A":
                continue
            if iface_l2 in portchannel_members.get(device, set()):
                continue
            if device not in device_os:
                continue

            key = (device, iface_l2, vlan)
            if key in seen:
                continue
            seen.add(key)
            info = device_os[device]
            valid_interfaces.add((device, iface_l2))
            rows.append({
                "device":       device,
                "os":           info["os"],
                "device_san":   info["device_san"],
                "os_san":       info["os_san"],
                "interface_l2": iface_l2,
                "iface_l2_san": sanitize(iface_l2),
                "vlan":         vlan,
                # The L2 state, not the L1 one below it: a bundle can be shut over
                # live member ports, and the ontology carries the two separately for
                # exactly that reason. One row per VLAN of a trunk repeats the same
                # value, which costs nothing — the triples merge in the graph.
                # baseV2 (AdminStatusOneLayerShape): one status per stanza, on its
                # lowest layer. The L2 side of a port named as the port (eth1 on eth1)
                # is the port's stanza, whose status the L1 interface carries.
                "admin_status": ("N/A" if l1_states_it(row, iface_l2)
                                 else row.get("admin_status_L2", "N/A").strip() or "N/A"),
                # Same for the L2 MTU: the parsers state one per L2 interface or
                # none, so the rows of a trunk never disagree on it.
                "mtu":          row.get("mtu_L2", "N/A").strip() or "N/A",
                # Access or trunk, the same on every row of the port: write_vlan_membership
                # names a port's VLANs the same way for both, and a write to the port
                # has to match its mode (on SR Linux a VLAN id is configurable only
                # under vlan-tagging). Hugo, 2026-11-20.
                "mode":         l2_mode(port_modes.get((device, iface_l2), set())),
            })

    write_vlan_membership(rows)

    L2INTERFACE_CLEAN_CSV.parent.mkdir(parents=True, exist_ok=True)
    with open(L2INTERFACE_CLEAN_CSV, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["device", "os", "device_san", "os_san",
                                          "interface_l2", "iface_l2_san", "vlan",
                                          "admin_status", "mtu", "mode"])
        w.writeheader()
        w.writerows(rows)

    # ── :vlanNumber source, restricted to real VLAN ids ───────────────────────
    # The 'vlan' column is not always one: a trunk carries its allowed range
    # ("1..4094" on the MLAG peer-link) and a routed port carries "N/A". Typing
    # those as xsd:integer would emit an ill-formed literal, so they are filtered
    # out here rather than in the mapping — rr:datatype cannot be conditional.
    # A VLANid node built from such a value keeps no :vlanNumber and is reported
    # by SHACL, which is the point: the node itself is the defect.
    vlan_numbers = sorted({r["vlan"] for r in rows if is_vlan_id(r["vlan"])}, key=int)
    with open(VLAN_NUMBER_CLEAN_CSV, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["vlan"])
        w.writeheader()
        w.writerows({"vlan": v} for v in vlan_numbers)

    return len(rows), valid_interfaces


# ── L2Interface → L3Interface association ────────────────────────────────────

#: An SVI's name: EOS's `Vlan<id>`, SR Linux's `irb<n>.<m>`. It rests on its VLAN.
SVI_NAME = re.compile(r"^(Vlan\d+|irb\d+(\.\d+)?)$", re.IGNORECASE)


def build_l2_to_l3_clean(device_os: dict[str, dict]) -> int:
    """
    One row per unique (device, interface_L2, interface_L3).
    Excludes N/A values. Produces l2_to_l3_clean.csv.

    baseV2 (2.0.0): :boundToL2 is functional, and an SVI rests on its VLAN (:onVlan),
    not on the ports carrying the VLAN. An SVI (by its name, or by resting on more
    than one port) is therefore bound to no L2 interface here.
    """
    seen: set[tuple[str, str, str]] = set()
    rows = []
    for path, device_col in [(FW_CSV, "fw_name"), (SW_CSV, "switch_name")]:
        for row in read_export(path):
            device   = row[device_col].strip()
            iface_l2 = row["interface_L2"].strip()
            iface_l3 = row["interface_L3"].strip()

            if not iface_l2 or iface_l2 == "N/A":
                continue
            if not iface_l3 or iface_l3 == "N/A":
                continue
            if device not in device_os:
                continue

            if SVI_NAME.match(iface_l3):
                continue
            key = (device, iface_l2, iface_l3)
            if key in seen:
                continue
            seen.add(key)
            rows.append({
                "device_san":   sanitize(device),
                "iface_l2_san": sanitize(iface_l2),
                "iface_l3_san": sanitize(iface_l3),
            })
    under: dict[tuple[str, str], int] = {}
    for r in rows:
        under[(r["device_san"], r["iface_l3_san"])] = under.get((r["device_san"], r["iface_l3_san"]), 0) + 1
    rows = [r for r in rows if under[(r["device_san"], r["iface_l3_san"])] == 1]

    L2_TO_L3_CLEAN_CSV.parent.mkdir(parents=True, exist_ok=True)
    with open(L2_TO_L3_CLEAN_CSV, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["device_san", "iface_l2_san", "iface_l3_san"])
        w.writeheader()
        w.writerows(rows)

    return len(rows)


# ── MAC ↔ L2Interface association ────────────────────────────────────────────

def build_mac_iface_clean(device_os: dict[str, dict]) -> int:
    """
    Read mac_export.csv (machine; interface_l2; mac address) and produce
    mac_iface_clean.csv with every row whose MAC is valid.
    """
    rows = []
    for row in read_export(MAC_EXPORT_CSV):
        device = row["machine"].strip()
        mac    = row["adresse_mac"].strip()
        iface  = row["interface_l2"].strip()
        if not mac or mac in ("N/A", "Introuvable") or device not in device_os:
            continue
        info = device_os[device]
        rows.append({
            "device":       device,
            "os":           info["os"],
            "device_san":   info["device_san"],
            "os_san":       info["os_san"],
            "mac_address":  mac,
            "mac_san":      sanitize(mac),
            "interface_l2": iface,
            "iface_l2_san": sanitize(iface),
        })

    MAC_IFACE_CLEAN_CSV.parent.mkdir(parents=True, exist_ok=True)
    with open(MAC_IFACE_CLEAN_CSV, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["device", "os", "device_san", "os_san",
                                          "mac_address", "mac_san",
                                          "interface_l2", "iface_l2_san"])
        w.writeheader()
        w.writerows(rows)

    return len(rows)


# ── MAC extraction ────────────────────────────────────────────────────────────

def build_mac_clean(device_os: dict[str, dict]) -> int:
    """Every MAC address table entry, joined with os_devices."""
    rows = []
    for row in read_export(MAC_CSV):
        device = row["machine"].strip()
        if device not in device_os:
            continue
        info  = device_os[device]
        mac   = row["mac_address"].strip()
        iface = row["interface"].strip()
        rows.append({
            "device":       device,
            "os":           info["os"],
            "device_san":   info["device_san"],
            "os_san":       info["os_san"],
            "mac_address":  mac,
            "mac_san":      sanitize(mac),
            "vlan":         row["vlan"].strip(),
            "interface_l2": iface,
            "iface_l2_san": sanitize(iface),
        })

    MAC_CLEAN_CSV.parent.mkdir(parents=True, exist_ok=True)
    with open(MAC_CLEAN_CSV, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["device", "os", "device_san", "os_san",
                                          "mac_address", "mac_san",
                                          "vlan", "interface_l2", "iface_l2_san"])
        w.writeheader()
        w.writerows(rows)

    return len(rows)


# ── MLAG extraction ──────────────────────────────────────────────────────────

def build_mlag_clean(device_os: dict[str, dict]) -> int:
    """
    Expand each mlag_port-channel.csv row into two rows (one per machine).
    Filters out the machines missing from device_os.
    """
    rows = []
    for row in read_export(MLAG_CSV):
        domain_id   = row["domain_id"].strip()
        port_channel = row["port_channel"].strip()
        mlag_id     = row["mlag_id"].strip()
        domain_san  = sanitize(domain_id)
        pc_san      = sanitize(port_channel)
        for machine_col in ("machine_1", "machine_2"):
            device = row[machine_col].strip()
            if not device or device not in device_os:
                continue
            rows.append({
                "device":          device,
                "device_san":      device_os[device]["device_san"],
                "os_san":          device_os[device]["os_san"],
                "port_channel":    port_channel,
                "port_channel_san": pc_san,
                "mlag_id":         mlag_id,
                "domain_id":       domain_id,
                "domain_san":      domain_san,
            })

    MLAG_CLEAN_CSV.parent.mkdir(parents=True, exist_ok=True)
    with open(MLAG_CLEAN_CSV, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["device", "device_san", "os_san",
                                          "port_channel", "port_channel_san",
                                          "mlag_id", "domain_id", "domain_san"])
        w.writeheader()
        w.writerows(rows)

    return len(rows)


def build_mlag_control_clean(device_os: dict[str, dict]) -> int:
    """
    MLAG control plane, one row per member device (gap B7).

    The parser already extracted it into mlag_config.csv; the generator simply
    never consumed it. Nothing here is collected anew.

    All three values were *derivable* from the graph before, but by rules that hold
    in this lab rather than by construction — which is why they are worth stating.
    The peer-link was "the port-channel of an MLAG member carrying no MlagId", which
    any non-MLAG LAG on an aggregation switch would make ambiguous. The control VLAN
    was "the VLAN whose SVI addresses are not shared across the pair", which any user
    VLAN using per-switch addresses instead of an anycast gateway would break. These
    values, by contrast, are read off the device.

    Note peer-address designates the *other* switch: aggregate-1 carries 172.31.0.2,
    which is aggregate-2's own SVI address.
    """
    rows = []
    for row in read_export(MLAG_CONFIG_CSV):
        device = row["machine"].strip()
        if device not in device_os:
            continue
        info = device_os[device]
        peer_link  = row["peer_link_intf"].strip()
        peer_addr  = row["peer_address"].strip()
        local_intf = row["local_intf"].strip()
        # 'N/A' is the parser's absence marker; morph-kgc reads it as null, so a
        # template over it yields no triple rather than a phantom node.
        rows.append({
            "device":           device,
            "device_san":       info["device_san"],
            "os_san":           info["os_san"],
            "domain_id":        row["domain_id"].strip(),
            "domain_san":       sanitize(row["domain_id"].strip()),
            "peer_link":        peer_link,
            "peer_link_san":    sanitize(peer_link),
            "peer_address":     peer_addr,
            "peer_address_san": sanitize(peer_addr),
            "local_intf":       local_intf,
            "local_intf_san":   sanitize(local_intf),
        })

    # Written even with no row: the RML mapping names this file as a source, and
    # morph-kgc fails on a source that does not exist. A header-only CSV maps to
    # no triple, which is the intended outcome for a lab without MLAG.
    MLAG_CTRL_CLEAN_CSV.parent.mkdir(parents=True, exist_ok=True)
    with open(MLAG_CTRL_CLEAN_CSV, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["device", "device_san", "os_san",
                                          "domain_id", "domain_san",
                                          "peer_link", "peer_link_san",
                                          "peer_address", "peer_address_san",
                                          "local_intf", "local_intf_san"])
        w.writeheader()
        w.writerows(rows)

    return len(rows)



# ── RML generation ────────────────────────────────────────────────────────────

def write_rml(dest: Path) -> None:
    os_csv           = str(OS_CLEAN_CSV).replace("\\", "/")
    L2Interface_csv  = str(L2INTERFACE_CLEAN_CSV).replace("\\", "/")
    vlan_number_csv  = str(VLAN_NUMBER_CLEAN_CSV).replace("\\", "/")
    l2_to_l3_csv     = str(L2_TO_L3_CLEAN_CSV).replace("\\", "/")
    access_vlan_csv  = str(ACCESS_VLAN_CLEAN_CSV).replace("\\", "/")
    trunk_vlan_csv   = str(TRUNK_VLAN_CLEAN_CSV).replace("\\", "/")
    ip_mac_csv       = str(MAC_IFACE_CLEAN_CSV).replace("\\", "/")
    mac_csv          = str(MAC_CLEAN_CSV).replace("\\", "/")
    mlag_csv         = str(MLAG_CLEAN_CSV).replace("\\", "/")
    mlag_ctrl_csv    = str(MLAG_CTRL_CLEAN_CSV).replace("\\", "/")

    content = f"""\
@prefix rr:   <http://www.w3.org/ns/r2rml#> .
@prefix rml:  <http://semweb.mmlab.be/ns/rml#> .
@prefix ql:   <http://semweb.mmlab.be/ns/ql#> .
@prefix :     <{BASE_IRI}> .
@prefix owl:  <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd:  <http://www.w3.org/2001/XMLSchema#> .

# ── Device: individuals ──────────────────────────────────────────────────────
# Mind the two levels, which the IRI prefix keeps apart (baseV2's naming rule: an
# IRI starts with the exact name of its most specific class):
#   :Device_<device>    — the device, one per device, labelled by its name
#   :NetworkOS_<os>     — the PRODUCT, typed :NetworkOS, one per family, shared
# :runsOS goes from the former to the latter. :ipForwarding (baseV2, point 4) says
# whether the device routes between its interfaces.

<#Device> a rr:TriplesMap ;
    rml:logicalSource [
        rml:source        "{os_csv}" ;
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
        rr:predicate :runsOS ;
        rr:objectMap [
            rr:template "{BASE_IRI}NetworkOS_{{os_san}}" ;
            rr:termType rr:IRI ;
        ] ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :ipForwarding ;
        rr:objectMap [ rml:reference "ip_forwarding" ; rr:datatype xsd:boolean ] ;
    ] .

# ── NetworkOS: the product, deduplicated by morph-kgc on the IRI ──────────────
# The CSV holds one row per device, so :osVendor is re-emitted on every row — but
# all rows of one family produce the same subject and the same value, so the graph
# keeps a single node per family.
# :osVendor and :osVersion carry no language tag (range xsd:string).

<#NetworkOS> a rr:TriplesMap ;
    rml:logicalSource [
        rml:source        "{os_csv}" ;
        rml:referenceFormulation ql:CSV ;
    ] ;
    rr:subjectMap [
        rr:template  "{BASE_IRI}NetworkOS_{{os_san}}" ;
        rr:termType  rr:IRI ;
        rr:class     owl:NamedIndividual, :NetworkOS ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate rdfs:label ;
        rr:objectMap [ rml:reference "os" ; rr:termType rr:Literal ] ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :osVendor ;
        rr:objectMap [ rml:reference "os_vendor" ] ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :osVersion ;
        rr:objectMap [ rml:reference "os_version" ] ;
    ] .

# ── L2Interface: individuals and l2ManagedBy link ────────────────────────────

<#L2Interface> a rr:TriplesMap ;
    rml:logicalSource [
        rml:source        "{L2Interface_csv}" ;
        rml:referenceFormulation ql:CSV ;
    ] ;
    rr:subjectMap [
        rr:template  "{BASE_IRI}L2Interface_{{device_san}}_{{iface_l2_san}}" ;
        rr:termType  rr:IRI ;
        rr:class     owl:NamedIndividual, :L2Interface ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate rdfs:label ;
        rr:objectMap [ rml:reference "interface_l2" ; rr:termType rr:Literal ] ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :l2ManagedBy ;
        rr:objectMap [
            rr:template "{BASE_IRI}Device_{{device_san}}" ;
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
    ] ;
    rr:predicateObjectMap [
        rr:predicate :interfaceMode ;
        rr:objectMap [ rml:reference "mode" ] ;
    ] .

# ── L3Interface → boundToL2 → L2Interface ────────────────────────────────────

<#L3BoundToL2> a rr:TriplesMap ;
    rml:logicalSource [
        rml:source        "{l2_to_l3_csv}" ;
        rml:referenceFormulation ql:CSV ;
    ] ;
    rr:subjectMap [
        rr:template  "{BASE_IRI}L3Interface_{{device_san}}_{{iface_l3_san}}" ;
        rr:termType  rr:IRI ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :boundToL2 ;
        rr:objectMap [
            rr:template "{BASE_IRI}L2Interface_{{device_san}}_{{iface_l2_san}}" ;
            rr:termType rr:IRI ;
        ] ;
    ] .

# ── MACAddress: individuals and attachTo link ─────────────────────────────────

<#MACAddress> a rr:TriplesMap ;
    rml:logicalSource [
        rml:source        "{ip_mac_csv}" ;
        rml:referenceFormulation ql:CSV ;
    ] ;
    rr:subjectMap [
        rr:template  "{BASE_IRI}MACAddress_{{mac_san}}" ;
        rr:termType  rr:IRI ;
        rr:class     owl:NamedIndividual, :MACAddress ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate rdfs:label ;
        rr:objectMap [ rml:reference "mac_address" ; rr:termType rr:Literal ] ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :hasMacValue ;
        rr:objectMap [ rml:reference "mac_address" ; rr:datatype xsd:string ] ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :attachTo ;
        rr:objectMap [
            rr:template "{BASE_IRI}L2Interface_{{device_san}}_{{iface_l2_san}}" ;
            rr:termType rr:IRI ;
        ] ;
    ] .

# ── VLANid: individuals, real VLAN ids only ──────────────────────────────────

<#VLANid> a rr:TriplesMap ;
    rml:logicalSource [
        rml:source        "{vlan_number_csv}" ;
        rml:referenceFormulation ql:CSV ;
    ] ;
    rr:subjectMap [
        rr:template  "{BASE_IRI}VLANid_{{vlan}}" ;
        rr:termType  rr:IRI ;
        rr:class     owl:NamedIndividual, :VLANid ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate rdfs:label ;
        rr:objectMap [ rml:reference "vlan" ; rr:termType rr:Literal ] ;
    ] .

# ── L2Interface → accessVlan / trunkAllowedVlan → VLANid (baseV2) ─────────────
# The port names its VLANs the way its mode carries them: one access VLAN, or the
# list a trunk allows (AccessVlanShape, TrunkAllowedVlanShape).

<#L2InterfaceAccessVlan> a rr:TriplesMap ;
    rml:logicalSource [
        rml:source        "{access_vlan_csv}" ;
        rml:referenceFormulation ql:CSV ;
    ] ;
    rr:subjectMap [
        rr:template  "{BASE_IRI}L2Interface_{{device_san}}_{{iface_l2_san}}" ;
        rr:termType  rr:IRI ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :accessVlan ;
        rr:objectMap [ rr:template "{BASE_IRI}VLANid_{{vlan}}" ; rr:termType rr:IRI ] ;
    ] .

<#L2InterfaceTrunkAllowedVlan> a rr:TriplesMap ;
    rml:logicalSource [
        rml:source        "{trunk_vlan_csv}" ;
        rml:referenceFormulation ql:CSV ;
    ] ;
    rr:subjectMap [
        rr:template  "{BASE_IRI}L2Interface_{{device_san}}_{{iface_l2_san}}" ;
        rr:termType  rr:IRI ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :trunkAllowedVlan ;
        rr:objectMap [ rr:template "{BASE_IRI}VLANid_{{vlan}}" ; rr:termType rr:IRI ] ;
    ] .

# ── VLANid → vlanNumber (real VLAN ids only) ─────────────────────────────────
# Same VLANid IRI as <#VLANid>, from the filtered source: a trunk's allowed
# range or a routed port's "N/A" is not a VLAN id and gets no integer value.

<#VLANidNumber> a rr:TriplesMap ;
    rml:logicalSource [
        rml:source        "{vlan_number_csv}" ;
        rml:referenceFormulation ql:CSV ;
    ] ;
    rr:subjectMap [
        rr:template  "{BASE_IRI}VLANid_{{vlan}}" ;
        rr:termType  rr:IRI ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :vlanNumber ;
        rr:objectMap [ rml:reference "vlan" ; rr:datatype xsd:integer ] ;
    ] .

# ── MLAGDomain: individuals ───────────────────────────────────────────────────

<#MLAGDomain> a rr:TriplesMap ;
    rml:logicalSource [
        rml:source        "{mlag_csv}" ;
        rml:referenceFormulation ql:CSV ;
    ] ;
    rr:subjectMap [
        rr:template  "{BASE_IRI}MLAGDomain_{{domain_san}}" ;
        rr:termType  rr:IRI ;
        rr:class     owl:NamedIndividual, :MLAGDomain ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate rdfs:label ;
        rr:objectMap [ rml:reference "domain_id" ; rr:termType rr:Literal ] ;
    ] .

# ── Device: links → MLAGDomain ───────────────────────────────────────────────

<#DeviceLinks> a rr:TriplesMap ;
    rml:logicalSource [
        rml:source        "{mlag_csv}" ;
        rml:referenceFormulation ql:CSV ;
    ] ;
    rr:subjectMap [
        rr:template  "{BASE_IRI}Device_{{device_san}}" ;
        rr:termType  rr:IRI ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :links ;
        rr:objectMap [
            rr:template "{BASE_IRI}MLAGDomain_{{domain_san}}" ;
            rr:termType rr:IRI ;
        ] ;
    ] .

# ── MLAG control plane: peer-link, peer address, keepalive SVI (gap B7) ──────
# Carried by the member device, not by the domain, because that is where EOS puts
# it: 'mlag configuration' holds peer-link-intf, peer-address and local-intf per
# switch, while domain-id names the pair. The existing :links already ties the
# device to its :MLAGDomain.
# :mlagPeerAddress points at the OTHER switch — aggregate-1 carries 172.31.0.2,
# which is aggregate-2's own SVI address. It is a pointer to the peer, not a
# second name for one's own address.
# The control VLAN is deliberately not a property of its own: it derives soundly
# from the keepalive SVI now that C2 is closed —
#   ?vm :mlagLocalInterface ?svi . ?svi :onVlan ?vlan  → :VLANid_4094
# which is a structural path, unlike the heuristic it replaces.

<#MlagControlPlane> a rr:TriplesMap ;
    rml:logicalSource [
        rml:source        "{mlag_ctrl_csv}" ;
        rml:referenceFormulation ql:CSV ;
    ] ;
    rr:subjectMap [
        rr:template  "{BASE_IRI}Device_{{device_san}}" ;
        rr:termType  rr:IRI ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :mlagPeerLink ;
        rr:objectMap [
            rr:template "{BASE_IRI}L2Interface_{{device_san}}_{{peer_link_san}}" ;
            rr:termType rr:IRI ;
        ] ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :mlagPeerAddress ;
        rr:objectMap [ rml:reference "peer_address" ; rr:datatype xsd:string ] ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :mlagLocalInterface ;
        rr:objectMap [
            rr:template "{BASE_IRI}L3Interface_{{device_san}}_{{local_intf_san}}" ;
            rr:termType rr:IRI ;
        ] ;
    ] .

# ── MlagId: individuals, mlagBelongsToDomain and interfaceTaggedWithMlag ──────

<#MlagId> a rr:TriplesMap ;
    rml:logicalSource [
        rml:source        "{mlag_csv}" ;
        rml:referenceFormulation ql:CSV ;
    ] ;
    rr:subjectMap [
        rr:template  "{BASE_IRI}MlagId_{{domain_san}}_{{mlag_id}}" ;
        rr:termType  rr:IRI ;
        rr:class     owl:NamedIndividual, :MlagId ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate rdfs:label ;
        rr:objectMap [ rml:reference "mlag_id" ; rr:termType rr:Literal ] ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :mlagBelongsToDomain ;
        rr:objectMap [
            rr:template "{BASE_IRI}MLAGDomain_{{domain_san}}" ;
            rr:termType rr:IRI ;
        ] ;
    ] .

# ── L2Interface: interfaceTaggedWithMlag → MlagId link ───────────────────────

<#MlagTaggedWith> a rr:TriplesMap ;
    rml:logicalSource [
        rml:source        "{mlag_csv}" ;
        rml:referenceFormulation ql:CSV ;
    ] ;
    rr:subjectMap [
        rr:template  "{BASE_IRI}L2Interface_{{device_san}}_{{port_channel_san}}" ;
        rr:termType  rr:IRI ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :interfaceTaggedWithMlag ;
        rr:objectMap [
            rr:template "{BASE_IRI}MlagId_{{domain_san}}_{{mlag_id}}" ;
            rr:termType rr:IRI ;
        ] ;
    ] .

# ── MACTable: one individual per device, read at one instant (baseV2) ─────────

<#MACTable> a rr:TriplesMap ;
    rml:logicalSource [
        rml:source        "{os_csv}" ;
        rml:referenceFormulation ql:CSV ;
    ] ;
    rr:subjectMap [
        rr:template  "{BASE_IRI}MACTable_{{device_san}}" ;
        rr:termType  rr:IRI ;
        rr:class     owl:NamedIndividual, :MACTable ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate rdfs:label ;
        rr:objectMap [ rr:template "MACTable_{{device}}" ; rr:termType rr:Literal ] ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :observedAt ;
        rr:objectMap [ rml:reference "observed_at" ; rr:datatype xsd:dateTime ] ;
    ] .

# ── Device: hasMACTable → MACTable link ──────────────────────────────────────

<#VMHasMACTable> a rr:TriplesMap ;
    rml:logicalSource [
        rml:source        "{os_csv}" ;
        rml:referenceFormulation ql:CSV ;
    ] ;
    rr:subjectMap [
        rr:template  "{BASE_IRI}Device_{{device_san}}" ;
        rr:termType  rr:IRI ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :hasMACTable ;
        rr:objectMap [
            rr:template "{BASE_IRI}MACTable_{{device_san}}" ;
            rr:termType rr:IRI ;
        ] ;
    ] .

# ── MACTableEntry: individuals with mac / vlan / interface properties ─────────
# No rr:language here: these properties declare rdfs:range xsd:string in the
# ontology. A language tag would make the value an rdf:langString, disjoint from
# xsd:string, and render the graph inconsistent for the OWL reasoner.

<#MACTableEntry> a rr:TriplesMap ;
    rml:logicalSource [
        rml:source        "{mac_csv}" ;
        rml:referenceFormulation ql:CSV ;
    ] ;
    rr:subjectMap [
        rr:template  "{BASE_IRI}MACTableEntry_{{device_san}}_{{mac_san}}_{{vlan}}_{{iface_l2_san}}" ;
        rr:termType  rr:IRI ;
        rr:class     owl:NamedIndividual, :MACTableEntry ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :mac_address ;
        rr:objectMap [ rml:reference "mac_address" ] ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :vlan ;
        rr:objectMap [ rml:reference "vlan" ] ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :interface_l2 ;
        rr:objectMap [ rml:reference "interface_l2" ] ;
    ] .

# ── MACTable: hasMACEntry → MACTableEntry link ────────────────────────────────

<#MACTableHasEntry> a rr:TriplesMap ;
    rml:logicalSource [
        rml:source        "{mac_csv}" ;
        rml:referenceFormulation ql:CSV ;
    ] ;
    rr:subjectMap [
        rr:template  "{BASE_IRI}MACTable_{{device_san}}" ;
        rr:termType  rr:IRI ;
    ] ;
    rr:predicateObjectMap [
        rr:predicate :hasMACEntry ;
        rr:objectMap [
            rr:template "{BASE_IRI}MACTableEntry_{{device_san}}_{{mac_san}}_{{vlan}}_{{iface_l2_san}}" ;
            rr:termType rr:IRI ;
        ] ;
    ] .
"""
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(content, encoding="utf-8")


# ── Main ──────────────────────────────────────────────────────────────────────

def main() -> None:
    print("[1/5] Device extraction and OS CSV generation …")
    n_devices = build_os_csv()
    print(f"    {n_devices} devices → {OS_CLEAN_CSV.relative_to(ROOT)}")

    device_os = build_device_os_map()

    print("[2/7] Building l2interface_clean.csv …")
    n_l2, valid_interfaces = build_l2interface_clean(device_os)
    print(f"    {n_l2} rows → {L2INTERFACE_CLEAN_CSV.relative_to(ROOT)}")

    print("[3/7] Building l2_to_l3_clean.csv …")
    n_l2_l3 = build_l2_to_l3_clean(device_os)
    print(f"    {n_l2_l3} paires → {L2_TO_L3_CLEAN_CSV.relative_to(ROOT)}")

    print("[4/7] Building mac_iface_clean.csv …")
    n_ip_mac = build_mac_iface_clean(device_os)
    print(f"    {n_ip_mac} entries → {MAC_IFACE_CLEAN_CSV.relative_to(ROOT)}")

    print("[5/7] Building mac_clean.csv …")
    n_mac = build_mac_clean(device_os)
    print(f"    {n_mac} entries → {MAC_CLEAN_CSV.relative_to(ROOT)}")

    print("[6/7] Building mlag_clean.csv …")
    n_mlag = build_mlag_clean(device_os)
    print(f"    {n_mlag} rows → {MLAG_CLEAN_CSV.relative_to(ROOT)}")

    n_ctrl = build_mlag_control_clean(device_os)
    print(f"    {n_ctrl} rows → {MLAG_CTRL_CLEAN_CSV.relative_to(ROOT)}")

    print("[7/7] RML mapping generation …")
    write_rml(RML_FILE)
    print(f"    → {RML_FILE}")


if __name__ == "__main__":
    main()
