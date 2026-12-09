#!/usr/bin/env python3
"""Entry point of the parsing stage: run every domain the inventory calls for.

Reads the inventory `build.py` writes (`data/machines.ani.json`), checks the
`device_type` of each machine, and runs the orchestrator of each domain. A domain
none of the deployed device types parses is skipped rather than run for nothing —
the repo keeps the parsers of every supported platform (see `device_types.py`),
the lab decides which ones have anything to read.

Only the platforms the labs of this benchmark deploy are vendored here —
`sr_linux`, `switch_arista`, `firewall_vyos` and `host_linux` (see
`device_types.py`). `mlag` is Arista-only: the campus labs' aggregates are the one
MLAG pair any lab deploys.

Which entries do anything depends on the lab, and that is the normal case rather
than a gap. `security` and `nat` need the VyOS firewall of `sme01-fw`; `cos`
needs a firewall or the `wan1` edge of `sme01-qos`; `mac_table` needs a switch
that bridges. A leaf-spine lab of SR Linux switches skips all four.

The domains run in order: the later ones read back the CSVs of the earlier
(`ip`, `mac` and `lldp` need the interfaces, `users` needs the MAC and ARP
tables), so reordering this list breaks them.

Once they have all run, the lab's management plane is removed from the exports
(`management_plane.py`): the parsers mark the management port of each device, and
nothing that belongs to it reaches the graph.

Usage:
    python src/parser/parser_all.py [path/to/machines.json]
"""
import os
import subprocess
import sys
from pathlib import Path

PARSER_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = PARSER_DIR.parent.parent

sys.path.insert(0, str(PARSER_DIR))
from device_types import (  # noqa: E402
    device_types_in_use,
    device_types_of,
    label_of,
    load_inventory,
)
# Imported rather than recomputed: the directory emptied below has to be exactly
# the one the orchestrators write to, or the clean-up misses the stale files.
from devices import EXPORT_ROOT  # noqa: E402
from management_plane import drop_management_plane  # noqa: E402

# (domain, orchestrator). The domain is the directory holding the per-device-type
# parsers, which is what decides whether the orchestrator has anything to do.
PARSERS = [
    ("interfaces",      "src/parser/interfaces/main_interface_parser.py"),
    ("mac",             "src/parser/mac/main_mac_parser.py"),
    ("port_channel",    "src/parser/port_channel/main_port_channel.py"),
    ("mlag",            "src/parser/mlag/main_mlag_parser.py"),
    ("lldp",            "src/parser/lldp/main_lldp_parser.py"),
    ("arp",             "src/parser/arp/main_arp_parser.py"),
    ("cos",             "src/parser/cos/main_cos_parser.py"),
    ("security",        "src/parser/security/main_fw_policies.py"),
    ("security",        "src/parser/security/main_fw_rulesets.py"),
    ("security",        "src/parser/security/main_fw_zones.py"),
    ("security",        "src/parser/security/main_fw_hooks.py"),
    ("nat",             "src/parser/nat/main_nat.py"),
    ("software",        "src/parser/software/software_parser.py"),
    ("mac_table",       "src/parser/mac_table/main_mac_table_parser.py"),
    # `users` has no per-device-type parser: it derives its rows from the MAC and
    # ARP tables above, so it runs whatever the deployed platforms are.
    (None,              "src/parser/users/users_builder.py"),
    ("dhcp",            "src/parser/dhcp/main_dhcp_parser.py"),
    ("dhcp",            "src/parser/dhcp/main_dhcp_static_mapping_parser.py"),
    ("dhcp",            "src/parser/dhcp/main_dhcp_service_parser.py"),
    ("routing_table",   "src/parser/routing_table/main_routing_parser.py"),
    ("routing_instance", "src/parser/routing_instance/main_routing_instance_parser.py"),
    ("PhysicalChassis", "src/parser/PhysicalChassis/main_physical_chassis.py"),
    ("ip",              "src/parser/ip/main_ip_parser.py"),
]


def clean_exports() -> None:
    """Delete the CSVs of the previous run before re-exporting.

    A domain this lab has no parser for is skipped, and a skipped domain
    rewrites nothing: its CSV from an earlier lab stays on disk and the `kg`
    stage maps it as if it had just been produced. Collecting a lab of SR Linux
    switches after one of Arista switches and VyOS firewalls then yields a graph
    holding both — the firewalls of a lab that is no longer deployed included.

    The `kg` stage does the same on data/knowledge_graph/ (`main.py clean_kg_dir`);
    the CSVs it derives there (`*_clean.csv`) live under export_csv/ too and are
    regenerated right after this stage, so they are removed with the rest.
    """
    if not EXPORT_ROOT.exists():
        return
    removed = list(EXPORT_ROOT.rglob("*.csv"))
    for csv_file in removed:
        csv_file.unlink()
    if removed:
        print(f"🧹 Cleaning {EXPORT_ROOT.relative_to(PROJECT_ROOT)}/: "
              f"{len(removed)} CSV file(s) removed before re-export.")


def run_parser(script_path: str, inventory: str | None) -> bool:
    path = PROJECT_ROOT / script_path
    env = os.environ.copy()
    # src/parser on the path so the orchestrator can import its device-type
    # parsers (`<domain>.<device_type>.parser`) and the shared helpers.
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{PARSER_DIR}:{existing}" if existing else str(PARSER_DIR)
    if inventory:
        env["MACHINES_JSON"] = inventory

    result = subprocess.run([sys.executable, str(path)], cwd=PROJECT_ROOT, env=env)
    return result.returncode == 0


def main() -> int:
    inventory_file = sys.argv[1] if len(sys.argv) > 1 else None

    print("=" * 60)
    print("  Parsing of the collected configurations")
    print("=" * 60)

    try:
        inventory = load_inventory(inventory_file)
    except Exception as e:  # absent, malformed or invalid inventory
        print(f"❌ Inventaire inutilisable : {type(e).__name__}: {e}")
        return 1

    deployed = device_types_in_use(inventory)
    print(f"  Inventaire : {len(inventory)} machine(s) → "
          f"{', '.join(label_of(dt) for dt in deployed)}")

    # A domain is worth running when at least one deployed device type ships a
    # parser for it. Without this check, a lab of switches would still run the
    # NAT and security orchestrators, which would find nothing and write nothing.
    planned = []
    skipped = []
    for domain, script in PARSERS:
        if domain is None or any(dt in device_types_of(domain) for dt in deployed):
            planned.append((domain, script))
        else:
            skipped.append(domain)
    if skipped:
        print(f"  Domaines sans parser pour ce lab : {', '.join(sorted(set(skipped)))}")

    clean_exports()

    success, failure = [], []

    for _, script in planned:
        name = Path(script).name
        print(f"\n{'─' * 60}")
        print(f"▶  {name}")
        print(f"{'─' * 60}")

        ok = run_parser(script, inventory_file)
        (success if ok else failure).append(name)

    # After every domain, not after the interfaces: `lldp`, `mac` and `users` read
    # the management rows back while they parse.
    removed = drop_management_plane(EXPORT_ROOT)
    if removed:
        print(f"\n  Management plane left out of the graph: "
              + ", ".join(f"{name} ({count})" for name, count in sorted(removed.items())))

    print(f"\n{'=' * 60}")
    print(f"  Result: {len(success)}/{len(planned)} parser(s) succeeded")
    if failure:
        print(f"  Failures: {', '.join(failure)}")
    print("=" * 60)

    return 1 if failure else 0


if __name__ == "__main__":
    sys.exit(main())
