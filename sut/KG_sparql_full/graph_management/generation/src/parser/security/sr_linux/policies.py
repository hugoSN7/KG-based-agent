"""Entries of a Nokia SR Linux ACL filter, as firewall rules.

Counterpart of security/firewall_vyos/policies.py, feeding the same table. An
`acl acl-filter` entry is a firewall rule: a sequence id, a match, an action. It
belongs to its filter the way a VyOS rule belongs to its ruleset, and reaches the
graph through the same :ruleInRuleset.

Only the entries of a *bound* filter are emitted — see rulesets.py for why the
binding is the criterion on this platform rather than mere declaration.

No zone is reported, here or by the VyOS parser: a rule carries none at all. The
point is sharper on this platform — SR Linux has no zone model whatsoever, and
the place its filters are applied is an interface, stated by :HookPolicy.

`state` is always empty too, and for a stronger reason: SR Linux ACLs are
stateless, the model has no connection-tracking node at all. The column exists
for VyOS, which does. What this platform can still do is narrow an entry on a
match field no column carries — see _unread_matchers(), which reports it.

    parse(device)           -> [ rule rows, one per port ]
    parse_addresses(device) -> [ the prefixes those rules match on ]
"""

# A packet matching no entry of an applied filter is forwarded. SR Linux states
# no default-action on an acl-filter — the node does not exist in the model — so
# this is the platform's behaviour, verified on the device (rulesets.py).
DEFAULT_ACTION = "accept"

# The matcher meaning "every address" / "every port", mirroring what the VyOS
# parser writes when a rule constrains neither. The KG stage turns them into the
# global AddressObject_any and PortObject_any.
ANY = "any"
NO_PORT = "N/A"


def _strip(key):
    """Remove the YANG module prefix: 'srl_nokia-acl:acl' -> 'acl'."""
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


def _acl(json_data):
    data_root = json_data.get('data', json_data)
    return _unwrap(_unwrap(data_root).get('acl'))


def filter_key(acl_filter):
    """Name of the ruleset for a filter, disambiguated by address family.

    `acl-filter` is keyed by (name, type) — the same name may carry an ipv4 and
    an ipv6 filter, which are two different rulesets with two different entry
    lists. The IRI has to separate them, and hooks.py builds its `ruleset_name`
    the same way.
    """
    name = acl_filter.get('name', '')
    acl_type = acl_filter.get('type', '')
    return f"{name}-{acl_type}" if acl_type else name


def _bound_keys(json_data):
    """{(name, type)} of every filter an `acl interface` binding names."""
    keys = set()
    for entry in _as_list(_acl(json_data).get('interface')):
        entry = _unwrap(entry)
        for direction in ('input', 'output'):
            block = _unwrap(entry.get(direction))
            for acl_filter in _as_list(block.get('acl-filter')):
                acl_filter = _unwrap(acl_filter)
                name = acl_filter.get('name')
                if name:
                    keys.add((name, acl_filter.get('type', '')))
    return keys


def bound_filters(json_data):
    """The declared filters that at least one interface binding applies.

    This is what keeps the platform's own `cpm` filter — 51 ipv4 entries plus 57
    ipv6, shipped in the factory config and extended by containerlab — out of the
    graph, without naming it: the control-plane filter is applied by the platform
    outside the `acl interface` path, so no binding names it.
    """
    bound = _bound_keys(json_data)
    return [
        f for f in (_unwrap(x) for x in _as_list(_acl(json_data).get('acl-filter')))
        if (f.get('name'), f.get('type', '')) in bound
    ]


def _entry_sort_key(entry):
    seq = entry.get('sequence-id')
    return (0, seq) if isinstance(seq, int) else (1, str(seq))


def _prefix(match_ipv4, side):
    """Prefix matched on `source-ip` / `destination-ip`, 'any' when unconstrained.

    Only `prefix` is read. The model also allows `address` + `mask`, which no
    generator in this pipeline emits; a filter using it would come out as 'any',
    so it is worth knowing rather than assuming — hence this note instead of a
    silent fallback.
    """
    block = _unwrap(match_ipv4.get(side))
    return block.get('prefix') or ANY


def _protocol(match_ipv4):
    proto = match_ipv4.get('protocol')
    return str(proto).lower() if proto is not None else ANY


def _ports(match):
    """Destination ports the entry matches, ['N/A'] when it constrains none.

    `operator eq` with a single value is the only form this reads as a port
    number; a range (`range start/end`) describes a span the :PortObject side of
    the model has no room for yet, and is reported as unconstrained rather than
    flattened into a number that would be wrong.
    """
    transport = _unwrap(match.get('transport'))
    dport = _unwrap(transport.get('destination-port'))
    value = dport.get('value')
    if value is None:
        return [NO_PORT]
    return [str(value)]


# The match sub-keys this parser turns into columns. Anything else in an entry's
# match narrows the rule in a way the row does not carry.
KNOWN_MATCH = {
    "ipv4":      {"source-ip", "destination-ip", "protocol"},
    "ipv6":      {"source-ip", "destination-ip", "protocol"},
    "transport": {"destination-port"},
}


def _unread_matchers(match):
    """Sub-keys of an entry's match that no column of fw_policies.csv carries.

    SR Linux has no connection tracking: `state established` does not exist in
    this model, so the VyOS failure that hides a stateful rule behind an
    unconditional accept cannot occur here in that form. The mechanism can. An
    entry narrowed on something this parser does not read is emitted as though it
    were not narrowed at all, and an entry that matched only on it -- `tcp-flags
    ack`, the stateless way to say "return traffic only" -- comes out as accept
    from anywhere to anywhere, which is the same inversion by another route.

    No such filter is deployed by any lab here today, and the mapping is not
    guessed at: `tcp-flags ack` is an approximation of `state established`, not a
    synonym, and writing one as the other would put a wrong fact in the graph
    rather than a missing one. So this reports instead of translating -- the call
    hooks.py makes for an unknown chain, and _prefix() for `address` + `mask`.
    """
    unread = []
    for family, block in sorted(match.items()):
        known = KNOWN_MATCH.get(family)
        if known is None:
            unread.append(family)
            continue
        unread += [f"{family}.{key}" for key in sorted(_unwrap(block)) if key not in known]
    return unread


def _action(entry):
    """'accept' or 'drop' — the key present under `action`."""
    action = _unwrap(entry.get('action'))
    for name in ('drop', 'accept'):
        if name in action:
            return name
    return next(iter(action), 'N/A')


def parse_acl_policies(json_data):
    """One row per (bound filter entry × port) — the columns of fw_policies.csv."""
    machine_name = json_data.get('machine', 'N/A')
    host_ip = json_data.get('host', 'N/A')

    results = []
    for acl_filter in bound_filters(json_data):
        ruleset_name = filter_key(acl_filter)
        for entry in sorted((_unwrap(e) for e in _as_list(acl_filter.get('entry'))),
                            key=_entry_sort_key):
            seq = entry.get('sequence-id')
            if seq is None:
                continue
            match = _unwrap(entry.get('match'))
            match_ipv4 = _unwrap(match.get('ipv4'))

            # Named, not dropped in silence: the row about to be written says the
            # entry matches on less than it does, and a rule that reads as wider
            # than it is cannot be spotted downstream from the row alone.
            unread = _unread_matchers(match)
            if unread:
                print(f"⚠️ {machine_name}: {ruleset_name} entry {seq} also matches on "
                      f"{', '.join(unread)}, which no column carries — the rule "
                      f"reaches the graph less constrained than it is.")

            description = entry.get('description', '')
            policy_name = f"{ruleset_name}-{seq}"
            if description:
                policy_name += f" ({description})"

            for port in _ports(match):
                results.append({
                    'firewall_name':       machine_name,
                    'host_ip':             host_ip,
                    'ruleset_name':        ruleset_name,
                    'policy_name':         policy_name,
                    'order':               seq,
                    'source_address':      _prefix(match_ipv4, 'source-ip'),
                    'destination_address': _prefix(match_ipv4, 'destination-ip'),
                    'port':                port,
                    'flow':                _protocol(match_ipv4),
                    'action':              _action(entry),
                })

    if not results:
        print(f"⚠️ {machine_name}: no ACL entry to report.")

    return results


def parse_acl_addresses(json_data):
    """The prefixes the entries match on, as address objects naming themselves.

    SR Linux writes the prefix inline in the entry — there is no address-group to
    resolve — so an object is its own prefix, the convention parse_address_objects()
    already uses for the literals of a VyOS rule. 'any' is not emitted: the
    AddressObject_any node is global on the KG side.
    """
    machine_name = json_data.get('machine', 'N/A')

    prefixes = set()
    for acl_filter in bound_filters(json_data):
        for entry in (_unwrap(e) for e in _as_list(acl_filter.get('entry'))):
            match_ipv4 = _unwrap(_unwrap(entry.get('match')).get('ipv4'))
            for side in ('source-ip', 'destination-ip'):
                value = _prefix(match_ipv4, side)
                if value != ANY:
                    prefixes.add(value)

    return [{'firewall_name': machine_name, 'name': p, 'ip_prefix': p}
            for p in sorted(prefixes)]


def parse(device):
    """Uniform entry point of `security/policies` (see src/parser/README.md)."""
    return parse_acl_policies(device.full_config)


def parse_addresses(device):
    """The address objects the entries refer to."""
    return parse_acl_addresses(device.full_config)


if __name__ == "__main__":
    # Relative import above: run it as a module, from src/parser/
    #   python -m security.sr_linux.policies [config.json]
    import json
    import sys

    file_path = sys.argv[1] if len(sys.argv) > 1 else \
        'data/network_configs/spine1/full_config.json'
    with open(file_path, 'r', encoding='utf-8') as f:
        data = json.load(f)

    print(f"{'Rule':<34} {'Src':<18} {'Dst':<18} {'Proto':<6} {'Action'}")
    print("-" * 90)
    for p in parse_acl_policies(data):
        print(f"{p['policy_name']:<34} {p['source_address']:<18} "
              f"{p['destination_address']:<18} {p['flow']:<6} {p['action']}")
