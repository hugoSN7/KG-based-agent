import json
import re


def ensure_list(item):
    if item is None:
        return []
    return item if isinstance(item, list) else [item]


# A CIDR, to spot the prefix a `show ip route` line is about. Deliberately
# demanding four octets AND a length: a next-hop ('10.255.1.1') and a metric
# bracket ('[1/0]') both live on the same line and neither may be read as one.
_PREFIX_RE = re.compile(r"\b(\d{1,3}(?:\.\d{1,3}){3}/\d{1,2})\b")
# `via <address>, <interface>` — the pair FRR prints once per installed path.
_VIA_RE = re.compile(r"\bvia\s+(\d{1,3}(?:\.\d{1,3}){3})\s*,\s*([^\s,]+)")


def fib_exit_interfaces(routes_data):
    """{(prefix, next_hop) -> interface} from the text of `show ip route`.

    The FIB is where a VyOS route acquires an interface. The configuration
    declares an intent — 'for this prefix, go via 10.255.1.1' — and the router
    resolves that next-hop against its connected routes to find it reachable on
    eth1; that resolution is what gets installed, and only the installed form
    names the port:

        S>* 10.10.10.0/24 [1/0] via 10.255.1.1, eth1, weight 1, 00:01:01

    Keyed on the pair, never on the prefix alone: an ECMP route has one line per
    path and each names its own interface, so a prefix-only key would hand every
    path the last interface seen. A pair the FIB does not hold yields nothing,
    and the KG stage derives as before — a missing interface is recoverable, a
    wrong one is not.

    Only the exit interface is taken from here. The FIB also holds routes the
    configuration never declared (`K>*` kernel, `C>*` connected), and admitting
    those would change which routes exist in the graph rather than enrich the
    ones that do; that is a modelling decision, not this function's business.
    """
    text = (routes_data or {}).get("data", {}).get("output", "")
    index = {}
    prefix = None
    for line in text.splitlines():
        if not line.strip():
            continue
        found = _PREFIX_RE.search(line)
        if found:
            prefix = found.group(1)
        # A continuation line of a multipath route carries its paths but repeats
        # no prefix, so the last one seen still applies.
        if not prefix:
            continue
        for hop, interface in _VIA_RE.findall(line):
            index[(prefix, hop)] = interface
    return index


def parse_fw_routing(json_data, fib=None):
    """
    Static routes of a VyOS firewall (full_config.json).

    VyOS model: protocols.static.route.<CIDR>.next-hop.<IP> = { ... }

    Columns: machine, vrf, prefix, next_hop, exit_interface, protocol, metric,
             preference, routing_enabled

    `vrf` is "default": these routes are read from `protocols static route`,
    which is the main table. A VyOS `vrf name <X> protocols static route` is a
    different node and this parser reads none, so it reports none.

    `exit_interface` comes from `fib`, the index `fib_exit_interfaces` builds
    over `show ip route` — the configuration alone cannot answer it. A static
    route may be written against an interface ('set protocols static route
    <CIDR> interface <if>', and 'next-hop <IP> interface <if>' for a link-local
    hop) and both forms are read here first, because a stated interface is the
    operator's own word and outranks the resolution of it; the ordinary form
    declares a next-hop alone and is answered by the FIB.

    With neither -- `routes_data.json` absent, or a pair the FIB does not hold
    -- the column stays empty and generate_rml_L3 derives it from the connected
    network containing the next-hop, as the whole stage did before any platform
    reported one.

    The VyOS 'distance' goes to 'preference', not to 'metric': it is the
    administrative distance, the one that arbitrates between protocols, and
    OpenConfig names it 'preference' precisely (its own 'metric' being the cost
    internal to a protocol). One notion under two vendor names must land in a single
    column, otherwise :routePreference and :routeMetric each carry a mix of both.
    VyOS reports no protocol metric for a static route, so 'metric' stays empty here.
    """
    machine_name = json_data.get('machine', 'N/A')

    data_root = json_data.get('data', json_data)
    static_block = data_root.get('protocols', {}).get('static', {})
    routes = static_block.get('route', {})
    if not routes:
        return []

    results = []
    for prefix, rcfg in routes.items():
        rcfg = rcfg or {}
        next_hops = rcfg.get('next-hop', {})
        # next-hop may be a dict {ip: {...}} or a single string
        if isinstance(next_hops, dict):
            hops = list(next_hops.keys())
        else:
            hops = ensure_list(next_hops)

        # A reject route drops what it matches instead of routing it: it therefore
        # has neither a next-hop nor an exit interface. VyOS offers two forms of it
        # under 'protocols static route <CIDR>' — 'blackhole' (drop silently) and
        # 'reject' (drop and send back an ICMP unreachable). Without this case, the
        # route comes out with an 'N/A' next-hop, which is not an address.
        discard_cfg = rcfg.get('blackhole', rcfg.get('reject'))
        is_discard = 'blackhole' in rcfg or 'reject' in rcfg

        distance = rcfg.get('distance', 'N/A')
        if is_discard:
            results.append({
                'machine':         machine_name,
                'vrf':             'default',
                'prefix':          prefix,
                'next_hop':        'N/A',
                # A reject route routes nothing, so it leaves through nothing.
                'exit_interface':  '',
                'protocol':        'STATIC',
                'metric':          'N/A',
                'preference':      (discard_cfg or {}).get('distance', distance),
                'routing_enabled': True,
                'discard':         True,
            })
            continue

        # The interface form, when the operator used it: stated on the route
        # itself, or on the next-hop for a link-local one. Absent otherwise, and
        # absent is left absent -- deriving it is the KG stage's decision, not a
        # value this parser may invent.
        route_iface = str(rcfg.get('interface') or '')
        if isinstance(route_iface, str) and route_iface in ('', 'None'):
            route_iface = ''
        for nh in hops or ['N/A']:
            nh_cfg = next_hops.get(nh, {}) if isinstance(next_hops, dict) else {}
            stated = str((nh_cfg or {}).get('interface') or '') or route_iface
            results.append({
                'machine':         machine_name,
                'vrf':             'default',
                'prefix':          prefix,
                'next_hop':        nh,
                'exit_interface':  stated or (fib or {}).get((prefix, nh), ''),
                'protocol':        'STATIC',
                'metric':          'N/A',
                'preference':      (nh_cfg or {}).get('distance', distance),
                'routing_enabled': True,
                'discard':         False,
            })

    return results



def parse(device):
    """Uniform entry point of the `routing_table` domain (see src/parser/README.md).

    Two files, because the two halves of a route live apart on this platform:
    the configuration says which routes exist, the FIB says which port each one
    leaves through. `routes_data.json` is already collected (`show ip route`, in
    restapi_collector.SHOW_COMMANDS); it only enriches the routes the
    configuration declares, and never adds one of its own.
    """
    return parse_fw_routing(device.full_config,
                            fib_exit_interfaces(device.load("routes_data.json")))


if __name__ == "__main__":
    import sys
    path = sys.argv[1] if len(sys.argv) > 1 else \
        'data/network_configs/firewall-interne/full_config.json'
    with open(path, encoding='utf-8') as f:
        data = json.load(f)
    entries = parse_fw_routing(data)
    print(f"{'Prefix':<20} {'Next-hop':<20} {'Proto':<10} {'Metric':<8} {'Pref'}")
    print('-' * 70)
    for e in entries:
        print(f"{e['prefix']:<20} {e['next_hop']:<20} {e['protocol']:<10} {str(e['metric']):<8} {e['preference']}")
