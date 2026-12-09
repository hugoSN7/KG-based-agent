"""Routing table of a Nokia SR Linux switch (JSON-RPC, native YANG).

Columns: machine, vrf, prefix, next_hop, exit_interface, protocol, metric,
         preference, routing_enabled, discard

`vrf` is the network-instance the route was read out of, as the switch names it.
The same leaf of the same node feeds routing_instance/sr_linux/parser.py, so a
route and its table agree on the name they are keyed by.

SR Linux does not give the next-hop IP in the route: the route carries a
`next-hop-group`, which has to be resolved in two hops within the same
network-instance:

    route.next-hop-group  ->  next-hop-group[index].next-hop[].next-hop
                          ->  next-hop[index].ip-address
                          ->  next-hop[index].subinterface

The same next-hop entry states the exit interface beside the address, so the
resolution that yields one yields the other. Reporting it is what keeps the
graph saying what the device says: the KG stage can also DERIVE an exit
interface by finding the connected network that contains the next-hop, and that
derivation is right whenever it answers, but it is our inference rather than the
switch's own statement -- and it has nothing to answer with when the next-hop is
reached recursively or when two interfaces share a subnet.

The name is reported verbatim, subinterface suffix included ('mgmt0.0',
'ethernet-1/57.0'). Reconciling it with the interface inventory is the KG
stage's job (generate_rml_L3.match_reported_interface): this parser states what
the platform states and invents no spelling of its own.
"""


# "Attached" route types: the device sits directly on the segment.
# Vocabulary aligned with that of shapes:AttachedRouteNoNextHopShape, which forbids
# these routes from carrying a next-hop.
ATTACHED_PROTOCOLS = {"local", "connected", "directly_connected"}


def _strip(key):
    return key.split(":", 1)[-1]


def _unwrap(node):
    if not isinstance(node, dict):
        return {}
    return {_strip(k): v for k, v in node.items()}


def _as_list(value):
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _build_next_hop_index(route_table):
    """Return {next-hop-group index -> [(next-hop IP, exit interface), ...]}.

    One entry per member of the group, in the order the group lists them. A
    group is how SR Linux states that a prefix has several paths at once: on
    the lab, to-leaf1 = {10.255.0.4, 10.255.0.6}. Keeping the first member and
    stopping there states a single path the device never said, and a consumer
    that compares the graph against the switch's own group content then finds
    a hop set that is not the one it holds. A member whose `next-hop` entry
    resolves to no address is left out rather than reported as 'N/A': the list
    then says less than the device, which is a subset of its statement, where
    an 'N/A' beside real addresses would be a leg the device never named.

    The interface rides along with the address because it is the same lookup:
    one `next-hop` entry states `ip-address` and `subinterface` together. A
    next-hop with no subinterface yields '' rather than being dropped -- the
    address is still usable, and an absent interface must stay absent instead of
    being replaced by a neighbour's.
    """
    next_hops = {}
    for nh in _as_list(route_table.get("next-hop")):
        data = _unwrap(nh)
        index = str(data.get("index", ""))
        ip = data.get("ip-address")
        if index and ip:
            next_hops[index] = (ip, str(data.get("subinterface") or ""))

    groups = {}
    for grp in _as_list(route_table.get("next-hop-group")):
        data = _unwrap(grp)
        index = str(data.get("index", ""))
        if not index:
            continue
        members = []
        for member in _as_list(data.get("next-hop")):
            nh_index = str(_unwrap(member).get("next-hop", ""))
            if nh_index in next_hops:
                members.append(next_hops[nh_index])
        if members:
            groups[index] = members
    return groups


def _discard_groups(route_table):
    """Indices of the next-hop groups whose every member is a discard hop.

    A blackhole static route (`next-hop-groups group <g> blackhole true`) reaches
    the route table as a group with one member, a next-hop of type `discard` that
    carries no address. `_build_next_hop_index` keeps hops by their address and so
    sees such a group as empty; without this the row said "hop N/A, discard false",
    a route the device drops reported as a route that forwards nowhere. A group that
    mixes discard and addressed hops is not one thing and is left to the address index.
    """
    discard_hops = set()
    for nh in _as_list(route_table.get("next-hop")):
        data = _unwrap(nh)
        index = str(data.get("index", ""))
        if index and _strip(str(data.get("type", ""))) == "discard" and not data.get("ip-address"):
            discard_hops.add(index)
    groups = set()
    for grp in _as_list(route_table.get("next-hop-group")):
        data = _unwrap(grp)
        index = str(data.get("index", ""))
        members = [str(_unwrap(member).get("next-hop", ""))
                   for member in _as_list(data.get("next-hop"))]
        if index and members and all(member in discard_hops for member in members):
            groups.add(index)
    return groups


def parse_srl_routing(json_data, routing_enabled=None):
    """Active routes of an SR Linux switch, from operational_data.json.

    Only the active routes are kept: the RIB also holds inactive routes (the same
    prefix learned from several sources), which do not describe the real forwarding
    state and would create duplicate prefixes.
    """
    machine_name = json_data.get("machine", "Unknown")
    instances = _as_list(
        _unwrap(json_data.get("data", {}).get("network_instance")).get("network-instance")
    )

    entries = []
    for inst in instances:
        ni = _unwrap(inst)
        route_table = _unwrap(ni.get("route-table"))
        ipv4 = _unwrap(route_table.get("ipv4-unicast"))
        routes = _as_list(ipv4.get("route"))
        if not routes:
            continue

        nh_by_group = _build_next_hop_index(route_table)
        discard_groups = _discard_groups(route_table)
        # `ip-forwarding` absent = routing not enabled on this instance.
        ni_forwarding = bool(_unwrap(ni.get("ip-forwarding")))
        enabled = ni_forwarding if routing_enabled is None else routing_enabled

        # The instance the loop above is standing in. Reported, not inferred:
        # the routes of `mgmt` are the mgmt table's, and filing them under
        # `default` states routes the default instance does not hold -- and puts
        # two instances' static routes to one prefix into one hop set, which a
        # consumer reads as ECMP legs of a single route.
        vrf = str(ni.get("name") or "default")

        for route in routes:
            r = _unwrap(route)
            if not r.get("active", False):
                continue

            protocol = _strip(str(r.get("route-type", "N/A")))
            group = str(r.get("next-hop-group", ""))

            # An attached route has no next-hop: the device is ON the segment and
            # reaches the destination by ARP over the wire. SR Linux nevertheless
            # reports a `direct` entry whose ip-address is that of its OWN
            # interface — the next-hop table also serves it to designate the local
            # interface. Copying it over would produce "to reach 172.20.20.0/24,
            # send to 172.20.20.5", i.e. the device addressing itself.
            attached = protocol in ATTACHED_PROTOCOLS
            # The device says discard either by the route type or by the group it
            # bound the route to; a blackhole static route says it the second way.
            discard = protocol in ("blackhole", "discard") or group in discard_groups
            # One row per member of the group, the prefix repeated on each: a
            # group of two is the device saying "two paths", and the CSV has no
            # other column to say it in. The KG stage keys a route on (device,
            # vrf, prefix, next_hop), so the two rows become two individuals
            # rather than one overwriting the other. A group that resolved to no
            # member keeps the single 'N/A' row the unresolved case always had;
            # an attached route forwards nothing, so whatever its group lists it
            # is one row with no hop.
            if discard:
                legs = [("N/A", "")]
            elif attached:
                # baseV2 (ConnectedRouteShape): a connected route names its exit
                # interface, read in the table. The `direct` entry's subinterface
                # is that interface; its address (the device's own) is not a hop.
                ifaces = sorted({iface for _, iface in nh_by_group.get(group) or [] if iface})
                legs = [("N/A", ifaces[0] if len(ifaces) == 1 else "")]
            else:
                legs = nh_by_group.get(group) or [("N/A", "")]
            for hop_ip, hop_iface in legs:
                entries.append({
                    "machine": machine_name,
                    "vrf": vrf,
                    "prefix": r.get("ipv4-prefix", "N/A"),
                    "next_hop": hop_ip,
                    "exit_interface": hop_iface,
                    "protocol": protocol,
                    "metric": r.get("metric", "N/A"),
                    "preference": r.get("preference", "N/A"),
                    "routing_enabled": enabled,
                    "discard": discard,
                })

    return entries



def parse(device):
    """Uniform entry point of the `routing_table` domain (see src/parser/README.md).

    `routing_enabled` is left to the parser: unlike Arista, SR Linux states it per
    network-instance in the same file as the routes.
    """
    return parse_srl_routing(device.content)
