#!/usr/bin/env python3
"""Reading the parse-stage exports, where a missing file is a normal outcome.

The parse stage runs a domain only for the device types that ship a parser for
it (`src/parser/parser_all.py`, `device_types_of`): a lab of SR Linux switches
writes no `fw_policies.csv`, one of VyOS firewalls no `mlag_config.csv`. So the
set of CSVs on disk depends on what the lab deploys, and the generators cannot
assume any single one of them exists.

They used to, and it went unnoticed for as long as `export_csv/` was never
emptied: the CSVs of a previous lab stayed on disk and were read as if they had
just been produced, so the graph described devices that were no longer deployed.
Now that the parse stage cleans up after itself, absence is visible — and it is
this, not a crash, that the generators have to handle.

Applies only to the *inputs* of the generation. A `*_clean.csv` written by an
earlier generator (os_devices.csv above all) is a different matter: it is
missing only when the steps ran out of order, which is a bug and is still raised
as one.
"""
from __future__ import annotations

import csv
from pathlib import Path

# Reported once per file, so that a layer coming out empty says so instead of
# looking like a silent success — while a domain legitimately absent from the
# lab does not print the same warning at each of the sites reading it.
_announced: set[Path] = set()


def read_export(path, delimiter: str = ";") -> list[dict]:
    """Rows of a parser export, or none if this lab produced none.

    `delimiter` is `;` for the parse-stage exports; the `*_clean.csv` written by
    the generators use the csv default.
    """
    path = Path(path)
    if not path.exists():
        if path not in _announced:
            _announced.add(path)
            print(f"    ℹ️  {path.name} absent: no parser wrote it for this lab.")
        return []
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f, delimiter=delimiter))


# ── What the inventory states beside the machines (baseV2) ───────────────────

def inventory() -> dict:
    """The inventory `build.write_evidence` wrote ($MACHINES_JSON), or {} without one.

    Besides its machines it carries what no device states and baseV2 asks the graph
    for: `read_at` (the instant the devices were read, the :observedAt of the ARP and
    MAC tables), `links` (the declared cables, :isWiredTo) and `endpoints` (the nodes
    only the inventory knows, :factKind "inventory").
    """
    import json
    import os

    path = os.environ.get("MACHINES_JSON")
    if not path or not Path(path).exists():
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def read_at() -> str:
    """The instant the devices were read (xsd:dateTime lexical form), or "N/A",
    which morph-kgc reads as a null: a table then states no :observedAt, and
    ObservedTableShape reports it rather than a made-up instant."""
    return str(inventory().get("read_at") or "N/A")
