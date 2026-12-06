"""LLDP neighbours of an Arista EOS switch, from the ANI's JSON evidence.

Colonnes : machine, interface_locale, neighbor_ip, neighbor_port, neighbor_name

EOS advertises its management address in the LLDP TLVs (`managementAddresses`),
which is what the neighbour is keyed on; `name_to_ip` resolves the `systemName`
of a neighbour that advertises none. The `systemName` itself is kept as
`neighbor_name`: a VyOS neighbour's rows carry no management IP to match the
address it advertises (see generate_rml_L1.preprocess_lldp). The port is the neighbour's own interface
name (`interfaceId_v2`, `Ethernet1`), which is how its interface rows name it.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import arista_eos as eos  # noqa: E402


def parse_eos_lldp(device, name_to_ip=None):
    name_to_ip = name_to_ip or {}
    neighbors = eos.view(device, "lldp").get("lldpNeighbors") or {}
    results, unresolved = [], []
    for local, entry in sorted(neighbors.items(), key=lambda item: eos.natural(item[0])):
        for info in (entry or {}).get("lldpNeighborInfo") or []:
            system_name = str(info.get("systemName") or "").strip()
            addresses = [a.get("address") for a in info.get("managementAddresses") or []
                         if a.get("addressType") == "ipv4" and a.get("address")]
            neighbor_ip = addresses[0] if addresses else name_to_ip.get(system_name, "N/A")
            if neighbor_ip == "N/A" and system_name:
                unresolved.append(system_name)
            port = (info.get("neighborInterfaceInfo") or {})
            port_id = str(port.get("interfaceId_v2") or port.get("interfaceId") or "").strip().strip('"')
            results.append({"machine": device.name, "interface_locale": local,
                            "neighbor_ip": neighbor_ip, "neighbor_port": port_id or "N/A",
                            "neighbor_name": system_name})
    if unresolved:
        print(f"   ⚠️ {device.name}: {len(unresolved)} LLDP neighbour(s) not resolved "
              f"to a management IP: {sorted(set(unresolved))}")
    return results


def parse(device, mac_ip_lookup=None, snmp_id_map=None, name_to_ip=None):
    """Uniform entry point of the `lldp` domain (see src/parser/README.md)."""
    return parse_eos_lldp(device, name_to_ip=name_to_ip)


def p2p_prefixes(device):
    """No prefix to hand over: a layer-2 switch has no routed point-to-point link,
    and its cables are all seen by LLDP."""
    return []
