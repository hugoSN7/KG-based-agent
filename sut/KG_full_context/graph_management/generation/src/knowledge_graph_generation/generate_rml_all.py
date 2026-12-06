#!/usr/bin/env python3
"""
Call every generate_rml_* script in order to produce the whole set of RML
mapping files.

Order: L2 → L1 → L3 → L4 → software → QoS
  - L2 PRODUCES os_devices.csv (device → OS/IRI mapping) -> it must run first.
  - L1 depends on os_devices.csv (chassis enrichment → VirtualMachine).
  - L3, L4, software and QoS all depend on os_devices.csv (produced by L2).
"""

import generate_rml_L1
import generate_rml_L2
import generate_rml_L3
import generate_rml_L4
import generate_rml_software
import generate_rml_QoS


def main() -> None:
    print("=== RML L2 ===")
    generate_rml_L2.main()

    print("\n=== RML L1 ===")
    generate_rml_L1.main()

    print("\n=== RML L3 ===")
    generate_rml_L3.main()

    print("\n=== RML L4 ===")
    generate_rml_L4.main()

    print("\n=== RML Software ===")
    generate_rml_software.main()

    print("\n=== RML QoS ===")
    generate_rml_QoS.main()


if __name__ == "__main__":
    main()
