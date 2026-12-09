"""LLDP neighbours of a Nokia SR Linux switch (JSON-RPC, native YANG).

Colonnes : machine, interface_locale, neighbor_ip, neighbor_port

SR Linux specificity: the LLDP TLVs advertise NO `management-address` at all.
Yet generate_rml_L1.preprocess_lldp resolves `neighbor_ip` through ip_to_device and
silently discards every unresolved neighbour — leaving N/A would produce a graph
without a single link, without the slightest error message. The neighbour is
therefore resolved by its `system-name`, which SR Linux does advertise and which

The adjacencies seen on mgmt0 are kept here (the CSV stays faithful to what LLDP
reports): it is generate_rml_L1/L3 that discards them through MANAGEMENT_IFACES,
where the topological filtering is already documented.
"""


def _strip(key):
    """Remove the YANG module prefix: 'srl_nokia-lldp:interface' -> 'interface'."""
    return key.split(":", 1)[-1]


def _unwrap(node):
    if not isinstance(node, dict):
        return {}
    return {_strip(k): v for k, v in node.items()}


def _as_list(value):
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def parse_srl_lldp(json_data, name_to_ip=None):
    """LLDP neighbours from operational_data.json.

    `name_to_ip`: {device name -> management IP}, built from
    sw_interfaces_export.csv. Without it, no neighbour can be resolved.
    """
    machine_name = json_data.get("machine", "Unknown")
    name_to_ip = name_to_ip or {}

    lldp = _unwrap(json_data.get("data", {}).get("lldp"))
    results, unresolved = [], []

    for intf in _as_list(lldp.get("interface")):
        info = _unwrap(intf)
        local_iface = info.get("name")
        if not local_iface:
            continue

        for neighbor in _as_list(info.get("neighbor")):
            n = _unwrap(neighbor)
            system_name = (n.get("system-name") or "").strip()
            port_id = (n.get("port-id") or "").strip()

            neighbor_ip = name_to_ip.get(system_name, "N/A")
            if neighbor_ip == "N/A" and system_name:
                unresolved.append(system_name)

            results.append({
                "machine": machine_name,
                "interface_locale": local_iface,
                "neighbor_ip": neighbor_ip,
                "neighbor_port": port_id or "N/A",
            })

    # An unresolved neighbour is discarded silently downstream: it is reported
    # here, otherwise a KG without links stays indistinguishable from a lab
    if unresolved:
        print(f"   ⚠️ {machine_name}: {len(unresolved)} LLDP neighbour(s) not resolved "
              f"to a management IP: {sorted(set(unresolved))}")

    return results



def parse(device, mac_ip_lookup=None, snmp_id_map=None, name_to_ip=None):
    """Uniform entry point of the `lldp` domain (see src/parser/README.md).

    SR Linux advertises no management-address in its LLDP TLVs, so a neighbour is
    resolved by `system-name` through `name_to_ip` — `mac_ip_lookup`, which the
    two other platforms resolve on, has nothing to match here.
    """
    return parse_srl_lldp(device.content, name_to_ip=name_to_ip)


def p2p_prefixes(device):
    """No prefix to hand over for the point-to-point inference.

    SR Linux runs LLDP and reports its neighbours: there is nothing left to infer
    from its addressing (cf. the VyOS parser, which needs it).
    """
    return []
