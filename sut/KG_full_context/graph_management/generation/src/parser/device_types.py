#!/usr/bin/env python3
"""Which parser runs on which device — the dispatch table of the parsing stage.

A collected config is only readable by a parser that knows the platform that
wrote it: an SR Linux `operational_data.json` is native YANG, a VyOS
`full_config.json` is the VyOS configuration tree, a Linux node's is the text
output of `tc` and `ip`, and no parser can read another platform's file.
`type` (switch or firewall) does not say that, and it is a role rather than a
shape. Hence a field of its own in `data/machines.ani.json`:

    { "name": "leaf1", "host": "clab-sme01-small-leaf1",
      "device_type": "sr_linux", "enabled": true }

`device_type` names the sub-directory holding the parsers of that platform,
inside the directory of the domain being extracted:

    src/parser/arp/main_arp_parser.py       the orchestrator — no platform code
    src/parser/arp/sr_linux/parser.py       ARP of a Nokia SR Linux switch
    src/parser/arp/firewall_vyos/parser.py  ARP of a VyOS firewall

Every one of those modules exposes the same `parse(device, ...)` entry point
(see the README of the domain), so an orchestrator never imports a platform
module by name: it asks `parser_for(domain, device_type)` for the one matching
the device at hand. A platform is added by dropping a folder in each domain plus
one line in `DEVICE_TYPES` below.

Four platforms are kept here, and they are the four the labs of this benchmark
put on the wire: `sr_linux` for the switches of the sme01 labs, `switch_arista`
for the campus labs' Arista access and aggregation switches -- read through the
ANI's JSON views rather than upstream's NETCONF, see `arista_eos.py` -- with
`mlag`, the domain only they populate, `firewall_vyos` for the zoned firewalls,
and `host_linux` for the shaped WAN edge (`wan1`) whose
`tc` policy is where the QoS lab lives, and for the servers (web1, app1, dns-int,
dns-dmz) whose addresses, routes, cable and listening services the graph holds. Upstream `containerlab2kg` also carries
Juniper; it is deliberately NOT vendored here: no lab deploys it, so it would be
code no run can reach.

A platform that has nothing to say in a domain (a firewall has no MLAG, a switch
no NAT ruleset) simply has no folder there: `parser_for` returns None and the
orchestrator skips the device.

Evidence reaches these parsers through `build.py`, which lays out what the agent
read from the ANI in `data/network_configs/`. It writes a node only when its ANI
kind maps to a device type it knows (`DEVICE_TYPE_BY_KIND`), so that map and
`DEVICE_TYPES` here have to be extended together: a device type listed here with
no kind mapped to it never sees a file, and a kind mapped to a device type absent
here is rejected as unknown by `load_inventory`.
"""
from __future__ import annotations

import importlib
import json
import os
import sys
from pathlib import Path

PARSER_DIR = Path(__file__).resolve().parent
REPO_ROOT = PARSER_DIR.parent.parent
DEFAULT_INVENTORY = REPO_ROOT / "data" / "machines.ani.json"
DEFAULT_CONFIG_DIR = REPO_ROOT / "data" / "network_configs"

# Importing `<domain>.<device_type>.parser` requires src/parser/ on the path.
# Doing it here means every orchestrator gets it by importing this module, and
# stays runnable on its own (`python src/parser/arp/main_arp_parser.py`).
if str(PARSER_DIR) not in sys.path:
    sys.path.insert(0, str(PARSER_DIR))


# device_type -> (role, human label). `role` is what splits the exports having a
# switch and a firewall flavour (sw_interfaces_export.csv vs
# fw_interfaces_export.csv): it is read here rather than from the `type` field
# so that the two can never disagree.
DEVICE_TYPES = {
    "sr_linux":      ("switch",   "Switches Nokia SR Linux"),
    # The campus labs' access and aggregation switches, read through the ANI in
    # JSON (`show ... | json` views and the running configuration); see
    # src/parser/arista_eos.py.
    "switch_arista": ("switch",   "Switches Arista EOS"),
    "firewall_vyos": ("firewall", "Firewalls VyOS"),
    # A containerlab Linux node: the shaped WAN edge of the QoS lab (`wan1`, whose `tc`
    # policy is the only place that lab's QoS exists), which forwards, and the servers
    # (web1, app1, dns-int, dns-dmz), which do not; the envelope's `forwarding` field
    # tells them apart (see software/host_linux). Its
    # role is `firewall` because `role` selects the export family, not because the node
    # is one: the exports split in two (sw_interfaces_export.csv /
    # fw_interfaces_export.csv) and generate_rml_L2 and L3 read that pair hard-coded in
    # about a dozen places. A third family would mean changing every one of them to
    # describe a single node, and the `cos` domain -- the reason this device type
    # exists -- already keys its rows on `firewall_name`.
    "host_linux":    ("firewall", "Linux nodes (WAN edge, servers)"),
}
KNOWN_DEVICE_TYPES = tuple(DEVICE_TYPES)


def role_of(device_type: str) -> str:
    """`switch` or `firewall` for a known device type."""
    return DEVICE_TYPES[device_type][0]


def label_of(device_type: str) -> str:
    return DEVICE_TYPES[device_type][1]


def load_inventory(inventory_file=None) -> dict[str, dict]:
    """`{machine name: machine}` for the enabled machines, `device_type` validated.

    A machine whose `device_type` is missing or unknown is rejected here rather
    than handed to whichever parser happens to be around: the parser would read
    a shape it does not know and return nothing, and an empty CSV builds a KG
    silently missing the device instead of failing.

    With no argument the inventory is `$MACHINES_JSON`, or `data/machines.ani.json`.
    parser_all.py sets the variable when it is given another one, so that the
    orchestrators it runs as subprocesses read the same inventory it did.
    """
    path = Path(inventory_file or os.environ.get("MACHINES_JSON") or DEFAULT_INVENTORY)
    if not path.exists():
        raise FileNotFoundError(f"Inventaire introuvable : {path}")
    with open(path, encoding="utf-8") as f:
        cfg = json.load(f)

    machines = [m for m in cfg.get("machines", []) if m.get("enabled", True)]

    unknown = [m for m in machines if m.get("device_type") not in DEVICE_TYPES]
    if unknown:
        details = ", ".join(f"{m.get('name')!r} -> {m.get('device_type')!r}" for m in unknown)
        raise ValueError(
            f"Missing or unknown `device_type` in {path}: {details}. "
            f"Expected one of: {', '.join(KNOWN_DEVICE_TYPES)}."
        )

    return {m["name"]: m for m in machines}


def device_types_in_use(inventory: dict[str, dict]) -> list[str]:
    """The device types this inventory names, in registry order."""
    wanted = {m["device_type"] for m in inventory.values()}
    return [dt for dt in DEVICE_TYPES if dt in wanted]


def parser_for(domain: str, device_type: str, module: str = "parser"):
    """The parser of `device_type` for `domain`, or None if it has none.

    `module` is the file inside `<domain>/<device_type>/`; it is `parser.py`
    everywhere except where a domain exports several independent tables
    (security -> policies.py, rulesets.py, zones.py, hooks.py).

    None is the normal answer for a platform that has nothing in this domain, as
    well as for a folder that is still empty — the caller skips the device
    either way. An ImportError raised *inside* an existing parser is not
    swallowed: that is a broken parser, not an absent one.
    """
    module_name = f"{domain}.{device_type}.{module}"
    try:
        return importlib.import_module(module_name)
    except ModuleNotFoundError as e:
        if e.name in (module_name, f"{domain}.{device_type}", domain):
            return None
        raise  # the parser exists but one of its own imports is missing


def device_types_of(domain: str) -> list[str]:
    """The device types `domain` ships a parser folder for, in registry order.

    Read off the filesystem, so that adding a platform to a domain is a matter
    of creating its folder — nothing here lists them one by one.
    """
    domain_dir = PARSER_DIR / domain
    return [
        dt for dt in DEVICE_TYPES
        if (domain_dir / dt).is_dir() and any((domain_dir / dt).glob("*.py"))
    ]
