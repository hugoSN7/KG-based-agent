#!/usr/bin/env python3
"""Users behind the access ports → export_csv/users/users_mac_ip.csv.

The only domain with no per-device-type parser: it reads back the MAC and ARP
tables the earlier domains wrote, and never touches a collected config — so
there is nothing here that depends on the platform of a device.
"""
import csv
import sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from devices import EXPORT_ROOT  # noqa: E402

MAC_TABLE_CSV = EXPORT_ROOT / "mac_table" / "mac_address_table.csv"
ARP_TABLE_CSV = EXPORT_ROOT / "arp" / "arp_table.csv"
OUTPUT_CSV    = EXPORT_ROOT / "users" / "users_mac_ip.csv"
FIELDNAMES    = ["user_name", "mac_address", "ip_address"]


def _load_csv(path) -> list[dict]:
    """Rows of a CSV written by an earlier domain, or none if it has none.

    This domain runs whatever the deployed platforms are (it has no parser of
    its own), but the domains it reads back do not: a lab whose device types
    ship no `mac_table` parser never writes that CSV at all. Missing is
    therefore the normal case, not a failure — an empty user list is the right
    answer, and crashing here would fail the whole parsing stage over a domain
    that had nothing to say.
    """
    path = Path(path)
    if not path.exists():
        print(f"   ℹ️  {path.relative_to(EXPORT_ROOT)} absent: domain not parsed for this lab.")
        return []
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f, delimiter=";"))


def _build_arp_lookup(arp_rows: list[dict]) -> dict[str, str]:
    """mac_address → ip_address (first one found)."""
    lookup = {}
    for row in arp_rows:
        mac = row.get("mac_address", "").strip()
        ip  = row.get("ip_address", "").strip()
        if mac and ip and mac not in lookup:
            lookup[mac] = ip
    return lookup


def _is_user_facing(row: dict) -> bool:
    """
    Keep only the dynamic entries on the Ethernet interfaces of the access
    switches (excludes Port-Channel = uplinks, and Management).
    """
    machine   = row.get("machine", "")
    interface = row.get("interface", "")
    etype     = row.get("entry_type", "")
    return (
        "access" in machine.lower()
        and interface.startswith("Ethernet")
        and etype == "dynamique"
    )


def _generate_name(vlan: str, index: int) -> str:
    return f"user_vlan{vlan}_{index:03d}"


def build_users(mac_rows: list[dict], arp_lookup: dict[str, str]) -> list[dict]:
    # Deduplicate by MAC (one host may show up on several switches)
    seen: dict[str, dict] = {}
    for row in mac_rows:
        if not _is_user_facing(row):
            continue
        mac = row["mac_address"].strip()
        if mac not in seen:
            seen[mac] = {"mac": mac, "vlan": row.get("vlan", "N/A")}

    # Group by VLAN to generate the names
    by_vlan: dict[str, list[str]] = defaultdict(list)
    for mac, info in seen.items():
        by_vlan[info["vlan"]].append(mac)

    users = []
    for vlan in sorted(by_vlan, key=lambda v: int(v) if v.isdigit() else 9999):
        for idx, mac in enumerate(sorted(by_vlan[vlan]), start=1):
            users.append({
                "user_name":   _generate_name(vlan, idx),
                "mac_address": mac,
                "ip_address":  arp_lookup.get(mac, "N/A"),
            })
    return users


def export(users: list[dict]) -> None:
    Path(OUTPUT_CSV).parent.mkdir(parents=True, exist_ok=True)
    with open(OUTPUT_CSV, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDNAMES, delimiter=";")
        writer.writeheader()
        writer.writerows(users)
    print(f"✨ {OUTPUT_CSV} generated ({len(users)} user(s))")


if __name__ == "__main__":
    print("🔍 Building the users CSV...")
    mac_rows   = _load_csv(MAC_TABLE_CSV)
    arp_rows   = _load_csv(ARP_TABLE_CSV)
    arp_lookup = _build_arp_lookup(arp_rows)
    users      = build_users(mac_rows, arp_lookup)

    for u in users:
        ip_info = f"  →  {u['ip_address']}" if u['ip_address'] != "N/A" else "  (no ARP IP)"
        print(f"   {u['user_name']}  {u['mac_address']}{ip_info}")

    export(users)
