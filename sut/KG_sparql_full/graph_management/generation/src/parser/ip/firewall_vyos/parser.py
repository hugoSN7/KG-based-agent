def parse_fw_ip(rows):
    """
    rows: list of dicts from fw_interfaces_export.csv (DictReader, ';' delimiter).

    Returns [{machine, interface_l3, adresse_ip}] — one row per unique (machine, L3, ip).
    MANAGEMENT-mode interfaces and 'N/A' L3 interfaces are excluded.
    """
    seen = set()
    results = []
    for row in rows:
        if row.get("mode", "").strip() == "MANAGEMENT":
            continue
        machine     = row["fw_name"].strip()
        interface_l3 = row["interface_L3"].strip()
        ip           = row["ip"].strip()
        if not interface_l3 or interface_l3 == "N/A" or not ip or ip == "N/A":
            continue
        key = (machine, interface_l3, ip)
        if key in seen:
            continue
        seen.add(key)
        results.append({"machine": machine, "interface_l3": interface_l3, "adresse_ip": ip})
    return results



def parse(device, rows):
    """Uniform entry point of the `ip` domain (see src/parser/README.md).

    This domain reads back the interface CSV rather than the collected config;
    `rows` is already restricted to this device.
    """
    return parse_fw_ip(rows)
