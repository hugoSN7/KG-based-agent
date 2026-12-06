"""Parsing of the interfaces of a Nokia SR Linux switch (JSON-RPC, native YANG).

Counterpart of interfaces/switch_arista/parser.py (Arista/OpenConfig) for SR Linux. Both feed
the SAME CSV (sw_interfaces_export.csv, `switch_name` column): SR Linux is a
switch, and L1/L2/L3 read the (FW_CSV, SW_CSV) pair hard-coded in about a dozen
places. A third family of CSVs would mean changing every one of them.

Columns emitted (order = column order of the CSV):
  switch_name | interface_L1 | interface_L2 | interface_L3 | mode | vlans | ip |
  subnet | admin_status_L1 | admin_status_L2 | admin_status_L3 |
  mtu_L1 | mtu_L2 | mtu_L3 | management_ip
"""
import ipaddress
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import admin_status as adm  # noqa: E402
import mtu  # noqa: E402

DEVICE_COL = "switch_name"
MGMT_IFACE = "mgmt0"


def _strip(key):
    """Remove the YANG module prefix: 'srl_nokia-interfaces:interface' -> 'interface'."""
    return key.split(":", 1)[-1]


def _unwrap(node):
    """Normalise a YANG node: keys without their module prefix."""
    if not isinstance(node, dict):
        return {}
    return {_strip(k): v for k, v in node.items()}


def _as_list(value):
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _interfaces(node):
    """Extract the interface list of an `/interface` container (state or config)."""
    return _as_list(_unwrap(node).get("interface"))


def _ipv4_pairs(subif):
    """Every IPv4 address of a subinterface, [(ip, subnet), ...], in the order it lists them.

    A subinterface with several addresses gets one row per address, the same subinterface
    on each: the L3 stage makes one L3Address per (device, interface, ip), each attached to
    it, and every interface table keys on the interface. Until 2026-11-19 only the first
    address was kept.
    """
    ipv4 = _unwrap(_unwrap(subif).get("ipv4"))
    pairs = []
    for addr in _as_list(ipv4.get("address")):
        prefix = _unwrap(addr).get("ip-prefix")
        if not prefix:
            continue
        try:
            iface = ipaddress.ip_interface(prefix)
        except ValueError:
            continue
        if (str(iface.ip), str(iface.network)) not in pairs:
            pairs.append((str(iface.ip), str(iface.network)))
    return pairs


def _ip_and_subnet(subif):
    """Return (ip, subnet) of the 1st IPv4 address of a subinterface, else (N/A, N/A)."""
    pairs = _ipv4_pairs(subif)
    return pairs[0] if pairs else ("N/A", "N/A")


def _vlan_id(subif):
    """Encapsulation VLAN of a subinterface (single-tagged), else None."""
    encap = _unwrap(_unwrap(_unwrap(subif).get("vlan")).get("encap"))
    tagged = _unwrap(encap.get("single-tagged"))
    vid = tagged.get("vlan-id")
    return str(vid) if vid is not None else None


def _network_instances(data):
    """The network-instance list of the collected `/network-instance` state.

    `network_instance` with an underscore: that key is the name the collector
    gives the path in operational_data.json (STATE_PATHS), not a YANG one.
    """
    return _as_list(_unwrap(_unwrap(data).get("network_instance")).get("network-instance"))


def _bridge_domains(data, interfaces):
    """Return (subinterface -> bridge domain, bridge domain -> VLAN id).

    An untagged access port carries no encapsulation of its own: on SR Linux its
    VLAN is a property of the `mac-vrf` network-instance it is bound to, which is
    also where an IRB subinterface gets the VLAN it routes for. Without this join
    every access port of a layer-2 lab reports "no VLAN" — the ports that matter
    most being precisely the ones losing the information.

    The VLAN id of a bridge domain is read off its *tagged* members (the fabric
    trunks), never off its name: `vlan10` is a naming convention of one lab, the
    encapsulation is the protocol fact.
    """
    encap_by_subif = {}
    for intf in interfaces:
        info = _unwrap(intf)
        name = info.get("name")
        for sub in _as_list(info.get("subinterface")):
            vid = _vlan_id(sub)
            if vid:
                encap_by_subif[f"{name}.{_unwrap(sub).get('index', 0)}"] = vid

    subif_domain, domain_vlan = {}, {}
    for instance in _network_instances(data):
        inst = _unwrap(instance)
        if _strip(str(inst.get("type", ""))) != "mac-vrf":
            continue
        domain = inst.get("name")
        for member in _as_list(inst.get("interface")):
            subif = _unwrap(member).get("name")
            if not subif:
                continue
            subif_domain[subif] = domain
            if subif in encap_by_subif:
                domain_vlan.setdefault(domain, encap_by_subif[subif])

    return subif_domain, domain_vlan


def _load_configured(source_path):
    """The interfaces declared in the running config, keyed by name, or None if unreadable.

    It is the config — not the state — that defines the topology: an SR Linux
    chassis exposes 58 `ethernet-1/x` ports of which only 2 or 3 are wired.
    Filtering on the state (`oper-state == up`) would also make every interface
    that a fault injection brings down disappear from the KG, even though it is
    still part of the described topology.

    The nodes themselves are kept, not just their names, because the same file
    answers a second question: `admin-state`. That one is a configured fact, so the
    running datastore is its source and the state datastore only its echo.
    """
    if not source_path:
        return None
    path = Path(source_path)
    if not path.exists():
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, ValueError) as e:
        print(f"   ⚠️ Running config unreadable ({path}): {e}")
        return None

    configured = {}
    for intf in _interfaces(cfg.get("data", {})):
        info = _unwrap(intf)
        name = info.get("name")
        if name:
            configured[name] = info
    return configured or None


def _subinterfaces_by_index(info):
    """Subinterfaces of an unwrapped interface node, keyed by their index as a string."""
    return {str(_unwrap(sub).get("index", 0)): _unwrap(sub)
            for sub in _as_list(info.get("subinterface"))}


def _lag_membership(interfaces):
    """Return (members per LAG, LAG per port) from `ethernet.aggregate-id`."""
    lag_members, port_to_lag = {}, {}
    for intf in interfaces:
        data = _unwrap(intf)
        name = data.get("name")
        # `aggregate-id` is a leaf: the name of the parent LAG.
        agg_id = _unwrap(data.get("ethernet")).get("aggregate-id")
        if name and isinstance(agg_id, str):
            lag_members.setdefault(agg_id, []).append(name)
            port_to_lag[name] = agg_id
    return lag_members, port_to_lag


def parse_srl_interfaces(json_data, machine_name, switch_ip, source_path=None):
    """Interfaces of an SR Linux switch, from operational_data.json.

    `source_path` must point at the full_config.json of the same node: it
    determines which interfaces are actually configured, and it carries the
    administrative state and the MTUs (cf. _load_configured).
    """
    data = json_data.get("data", {})
    interfaces = _interfaces(data.get("interface"))
    if not interfaces:
        return []

    configured = _load_configured(source_path)
    lag_members, port_to_lag = _lag_membership(interfaces)
    subif_domain, domain_vlan = _bridge_domains(data, interfaces)
    state_by_name = {n: i for i in (_unwrap(x) for x in interfaces)
                     if (n := i.get("name"))}

    def admin_of(iface_name, index=None):
        """Admin state of an interface, or of one of its subinterfaces.

        Running config first, state datastore as the fallback: the config is what
        an operator wrote, the state merely reflects it — but a node reachable
        without its config (source_path absent or unreadable) should still report
        the state it is in rather than nothing at all.
        """
        for source in ((configured or {}), state_by_name):
            info = source.get(iface_name)
            if not info:
                continue
            node = info if index is None else _subinterfaces_by_index(info).get(str(index))
            if node and node.get("admin-state") is not None:
                return adm.from_flag(node.get("admin-state"))
        return adm.UNKNOWN

    def mtu_of(iface_name, leaf, index=None):
        """A configured MTU leaf of an interface or of one of its subinterfaces.

        Running config only, with no fallback on the state datastore, unlike
        admin_of: the state reports the platform default (9232 on a port, 1500 as
        ip-mtu) on every interface, and a default is not a fact of the interface.
        """
        info = (configured or {}).get(iface_name)
        if not info:
            return mtu.UNKNOWN
        node = info if index is None else _subinterfaces_by_index(info).get(str(index))
        return mtu.from_value((node or {}).get(leaf))

    def l2_mtu_of(iface_name):
        """The L2 MTU of an interface, from the `l2-mtu` of its bridged subinterfaces.

        SR Linux states it per subinterface, while the L2Interface of this graph is
        the interface itself, one per port whatever the number of VLANs it bridges.
        A value is kept only when every bridged subinterface states the same one:
        a trunk whose VLANs differ — or where some are left at the default — has no
        single L2 MTU, and asserting one of them would claim it for the others.
        """
        info = (configured or {}).get(iface_name) or {}
        values = {mtu.from_value(sub.get("l2-mtu"))
                  for sub in _subinterfaces_by_index(info).values()
                  if _strip(str(sub.get("type", ""))) == "bridged"}
        return values.pop() if len(values) == 1 else mtu.UNKNOWN

    # Management IP: this is the join key of the LLDP neighbours (cf.
    # lldp/sr_linux/parser.py) and it must match the `host` of machines.json.
    mgmt_ip = switch_ip
    for intf in interfaces:
        if _unwrap(intf).get("name") != MGMT_IFACE:
            continue
        for subif in _as_list(_unwrap(intf).get("subinterface")):
            ip, _ = _ip_and_subnet(subif)
            if ip != "N/A":
                mgmt_ip = ip
                break

    rows = []
    for intf in interfaces:
        info = _unwrap(intf)
        name = info.get("name")
        if not name:
            continue
        if configured is not None and name not in configured:
            continue

        base = {DEVICE_COL: machine_name, "management_ip": mgmt_ip}
        subifs = _as_list(info.get("subinterface"))

        if name == MGMT_IFACE:
            # Every address of the port, each with the subinterface it was read from:
            # management_plane.py reads the subnets off these rows to leave the
            # management plane out of the graph.
            addressed = [(_unwrap(x).get("index", 0), pair) for x in subifs for pair in _ipv4_pairs(x)]
            # One physical port, one L2, one L3: the same admin state answers for
            # the three layers, since there is no subinterface to shut on its own.
            admin = admin_of(name)
            for index, (ip, subnet) in addressed or [(None, ("N/A", "N/A"))]:
                rows.append({**base,
                             "interface_L1": name, "interface_L2": name, "interface_L3": name,
                             "mode": "MANAGEMENT", "vlans": "N/A", "ip": ip, "subnet": subnet,
                             "admin_status_L1": admin, "admin_status_L2": admin,
                             "admin_status_L3": admin,
                             "mtu_L1": mtu_of(name, "mtu"), "mtu_L2": l2_mtu_of(name),
                             # The MTUs differ per layer, and the IP one belongs to the
                             # subinterface the address was read from.
                             "mtu_L3": (mtu_of(name, "ip-mtu", index)
                                        if index is not None else mtu.UNKNOWN)})
            continue

        # Port that is a LAG member: carried by the LAG on the L2 side, never
        # emitted on its own.
        if name in port_to_lag:
            continue

        members = sorted(lag_members.get(name, []))
        interface_L1 = ",".join(members) if members else name
        # A LAG shuts on two levels: the bundle itself (L2) and each member port
        # (L1). Draining one member is exactly the case where the two differ, so
        # the member states are listed one per port, aligned with interface_L1.
        admin_l2 = admin_of(name)
        admin_l1 = adm.join([admin_of(m) for m in members]) if members else admin_l2
        # The port MTU is an L1 fact, so a LAG lists its members' own values, one
        # per port; the bundle's L2 MTU comes from its bridged subinterfaces.
        mtu_l1 = mtu.join([mtu_of(m, "mtu") for m in members]) if members else mtu_of(name, "mtu")
        mtu_l2 = l2_mtu_of(name)

        if not subifs:
            # Port that is wired but has no L2/L3 configuration: it exists
            # physically (L1) and that is all. `N/A` is the value recognised by
            # morph-kgc (na_values) and therefore produces no triple.
            rows.append({**base,
                         "interface_L1": interface_L1, "interface_L2": name,
                         "interface_L3": "N/A", "mode": "N/A", "vlans": "N/A",
                         "ip": "N/A", "subnet": "N/A",
                         "admin_status_L1": admin_l1, "admin_status_L2": admin_l2,
                         "admin_status_L3": adm.UNKNOWN,
                         "mtu_L1": mtu_l1, "mtu_L2": mtu_l2, "mtu_L3": mtu.UNKNOWN})
            continue

        # `vlan-tagging` is the interface-level switch between a 802.1Q trunk and
        # an untagged port. It is the configured fact, so it decides the mode —
        # the presence of an encapsulation on a subinterface only follows from it.
        tagged = bool(info.get("vlan-tagging"))

        for subif in subifs:
            sub = _unwrap(subif)
            index = sub.get("index", 0)
            pairs = _ipv4_pairs(subif)
            # Own encapsulation first, then the VLAN of the bridge domain this
            # subinterface is bound to: that second case covers both the untagged
            # access ports and the IRB, which routes for a VLAN it does not tag.
            vlan = _vlan_id(subif) or domain_vlan.get(subif_domain.get(f"{name}.{index}"))
            bridged = _strip(str(sub.get("type", ""))) == "bridged"

            if pairs:
                # An IRB subinterface is bridged AND addressed; it is the routed
                # side of the VLAN, so the address wins over the membership.
                mode = "ROUTED"
            elif tagged:
                mode = "TRUNK"
            elif bridged:
                mode = "ACCESS"
            else:
                mode = "N/A"
            # One row per address; a subinterface with none keeps one row.
            for ip, subnet in pairs or [("N/A", "N/A")]:
                rows.append({**base,
                             "interface_L1": interface_L1, "interface_L2": name,
                             "interface_L3": f"{name}.{index}",
                             "mode": mode, "vlans": vlan or "N/A",
                             "ip": ip, "subnet": subnet,
                             "admin_status_L1": admin_l1, "admin_status_L2": admin_l2,
                             "admin_status_L3": admin_of(name, index),
                             "mtu_L1": mtu_l1, "mtu_L2": mtu_l2,
                             "mtu_L3": mtu_of(name, "ip-mtu", index)})

    # Column order: main_interface_parser takes the columns from the first row, so the
    # key insertion order IS the header of the CSV.
    order = [DEVICE_COL, "interface_L1", "interface_L2", "interface_L3",
             "mode", "vlans", "ip", "subnet",
             "admin_status_L1", "admin_status_L2", "admin_status_L3",
             "mtu_L1", "mtu_L2", "mtu_L3", "management_ip"]
    return [{k: row[k] for k in order} for row in rows]



def parse(device):
    """Uniform entry point of the `interfaces` domain (see src/parser/README.md).

    The running config decides which of the 58 ports of the chassis are actually
    part of the topology, so it is read alongside the operational data.
    """
    return parse_srl_interfaces(device.content, device.name, device.host,
                                source_path=device.config_path)
