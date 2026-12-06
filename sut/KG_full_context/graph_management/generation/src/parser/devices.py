#!/usr/bin/env python3
"""What a domain orchestrator hands to a platform parser.

Every `main_*.py` follows the same three steps: walk the collected devices, ask
`device_types.parser_for()` for the module that knows the platform of each, and
write the rows they return to one CSV. This module carries the first step, so
that each orchestrator holds only what is specific to its domain.

`Device` is the single argument every `parse()` takes. It bundles the identity
of the node, its device type, and its collected files — loaded lazily and
cached, because a parser reads whichever files its platform writes:
`operational_data.json` for an OpenConfig switch, `full_config.json` plus the
text dumps (`interfaces_data.json`, `lldp_data.json`…) for a VyOS firewall.
"""
from __future__ import annotations

import csv
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from device_types import (  # noqa: E402
    DEFAULT_CONFIG_DIR,
    REPO_ROOT,
    label_of,
    load_inventory,
    parser_for,
    role_of,
)

OPERATIONAL_FILE = "operational_data.json"
CONFIG_FILE = "full_config.json"

# Anchored on the repo root rather than the working directory, so that an
# orchestrator writes the same file whether it is run by parser_all.py or by
# hand from anywhere.
EXPORT_ROOT = REPO_ROOT / "export_csv"


@dataclass
class Device:
    """A collected node, with its device type and its files."""

    name: str
    host: str
    device_type: str
    role: str                      # switch | firewall, from the device type
    directory: Path
    _cache: dict = field(default_factory=dict, repr=False)

    # ---- collected files ------------------------------------------------
    def load(self, filename: str) -> dict:
        """The JSON of `filename` in this node's directory, `{}` if absent."""
        if filename not in self._cache:
            path = self.directory / filename
            try:
                with open(path, encoding="utf-8") as f:
                    self._cache[filename] = json.load(f)
            except FileNotFoundError:
                self._cache[filename] = {}
        return self._cache[filename]

    @property
    def operational_path(self) -> Path:
        return self.directory / OPERATIONAL_FILE

    @property
    def config_path(self) -> Path:
        return self.directory / CONFIG_FILE

    @property
    def full_config(self) -> dict:
        return self.load(CONFIG_FILE)

    @property
    def operational(self) -> dict:
        return self.load(OPERATIONAL_FILE)

    @property
    def content(self) -> dict:
        """The node's primary file: operational data when collected, else config.

        The collection envelope carries `machine` and `host`; a file written
        without them is completed here, several parsers reading them back off
        the content they are given.
        """
        data = self.operational if self.operational_path.exists() else self.full_config
        if isinstance(data, dict):
            data.setdefault("machine", self.name)
            data.setdefault("host", self.host)
            data.setdefault("type", self.role)
        return data

    @property
    def has_data(self) -> bool:
        return self.operational_path.exists() or self.config_path.exists()


def iter_devices(inventory_file=None, base_dir=DEFAULT_CONFIG_DIR):
    """Every enabled machine of the inventory that has been collected.

    Iterating the inventory rather than the output directory is what makes
    `device_type` reachable at all — the collected files do not carry it. A node
    the inventory names but the collection never wrote is reported and skipped:
    the parsers have nothing to read for it.
    """
    inventory = load_inventory(inventory_file)
    base = Path(base_dir)

    for name in sorted(inventory):
        machine = inventory[name]
        device = Device(
            name=name,
            host=machine.get("host", "N/A"),
            device_type=machine["device_type"],
            role=role_of(machine["device_type"]),
            directory=base / name,
        )
        if not device.has_data:
            print(f"   ⚠️  {name}: nothing collected in {device.directory} — skipped")
            continue
        yield device


def iter_parsers(domain: str, module: str = "parser",
                 inventory_file=None, base_dir=DEFAULT_CONFIG_DIR):
    """`(device, parser)` for every device whose device type parses `domain`.

    A device type with no parser folder in this domain is skipped with a single
    line saying so, once per device type: a switch has no NAT table and a
    firewall no MLAG, and that is not an error to report per node.
    """
    announced: set[str] = set()

    for device in iter_devices(inventory_file, base_dir):
        parser = parser_for(domain, device.device_type, module)
        if parser is None:
            if device.device_type not in announced:
                announced.add(device.device_type)
                print(f"   ⏭️  {label_of(device.device_type)}: no parser in "
                      f"src/parser/{domain}/{device.device_type}/ — skipped")
            continue
        yield device, parser


def export_csv(rows, path, fieldnames, label="entry/entries", extrasaction="raise"):
    """Write `rows` to `path` in the ';' format every export of the stage uses.

    An empty `rows` still writes the file, with its header alone. The CSV carries a
    signal, not only data, and three states have to stay distinguishable downstream:
    header + rows (found something), header alone (ran, nothing to report), absent
    (the parser failed or never ran). Returning early on empty merges the last two,
    and the RML generators read that as a broken upstream stage — deliberately, cf.
    the `run main_nat.py` hint they raise. On a lab with no firewall the empty case
    is the norm rather than the exception, so the distinction has to hold.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with open(path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames, delimiter=";",
                                    extrasaction=extrasaction)
            writer.writeheader()
            writer.writerows(rows)
        if rows:
            print(f"✨ CSV generated: {path} ({len(rows)} {label})")
        else:
            print(f"⚠️  No {label}: {path} written with its header only.")
    except Exception as e:
        # A half-written file would read as "ran, nothing to report" — the very state
        # the header-only convention reserves for a success. Remove it so the absence
        # keeps meaning failure, which the RML stage reports loudly.
        path.unlink(missing_ok=True)
        print(f"❌ Erreur export CSV {path}: {e}")


def read_csv(path) -> list[dict]:
    """Rows of a CSV produced by an earlier domain, `[]` if it does not exist."""
    path = Path(path)
    if not path.exists():
        print(f"   ⚠️  Introuvable : {path}")
        return []
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f, delimiter=";"))


# The `interfaces` domain exports one file per role, with a column of its own for
# the device name. Three later domains (ip, mac, lldp) read those files back, so
# the pairing is stated here once.
INTERFACE_CSV_BY_ROLE = {
    "switch":   (EXPORT_ROOT / "interfaces" / "sw_interfaces_export.csv", "switch_name"),
    "firewall": (EXPORT_ROOT / "interfaces" / "fw_interfaces_export.csv", "fw_name"),
}


_interface_rows: dict[str, list[dict]] = {}


def interface_rows(role: str) -> list[dict]:
    """Rows of the interface CSV of `role`, each with a normalised `machine` key.

    Read once per role and per process: the file does not change while an
    orchestrator runs, and several of them ask for it device by device.
    """
    if role not in _interface_rows:
        path, device_col = INTERFACE_CSV_BY_ROLE[role]
        rows = read_csv(path)
        for row in rows:
            row["machine"] = row.get(device_col, "").strip()
        _interface_rows[role] = rows
    return _interface_rows[role]


def interface_rows_of(device: Device) -> list[dict]:
    """The interface rows of one device, read back from its role's CSV."""
    return [r for r in interface_rows(device.role) if r["machine"] == device.name]
