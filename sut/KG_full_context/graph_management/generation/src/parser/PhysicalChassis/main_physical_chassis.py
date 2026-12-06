#!/usr/bin/env python3
"""Physical chassis of each device → export_csv/PhysicalChassis/physical_chassis.csv.

Holds no platform knowledge: each device is parsed by the module of its
`device_type` in this directory. Which file states the hardware differs per
platform (OpenConfig components, `show version`…) and is decided there.

    src/parser/PhysicalChassis/<device_type>/parser.py
        parse(device) -> {machine, chassis} | None
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from devices import EXPORT_ROOT, export_csv, iter_parsers  # noqa: E402

DOMAIN = "PhysicalChassis"
EXPORT_PATH = EXPORT_ROOT / "PhysicalChassis" / "physical_chassis.csv"
FIELDNAMES = ["machine", "chassis"]


def process_all():
    print("🔍 Extracting the chassis information...")
    results = []

    for device, parser in iter_parsers(DOMAIN):
        try:
            result = parser.parse(device)
        except Exception as e:
            print(f"   ❌ Erreur {device.name}: {e}")
            continue
        if not result:
            print(f"   ⏭️  {device.name}: no chassis information collected")
            continue
        results.append(result)
        print(f"   ✅ {result['machine']} : chassis={result['chassis']}")

    return results


if __name__ == "__main__":
    export_csv(process_all(), EXPORT_PATH, FIELDNAMES, "entry/entries")
