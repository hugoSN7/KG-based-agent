import json

from .rulesets import _base_chains, direct_rules


def ensure_list(item):
    if item is None:
        return []
    return item if isinstance(item, list) else [item]


def _address_name(block):
    """
    Name of the VyOS address object for a source/destination:
      - address-group  -> the group name
      - literal address -> the address itself (a single string)
      - nothing        -> 'any'
    """
    if not block:
        return 'any'
    grp = (block.get('group') or {}).get('address-group')
    if grp:
        return grp
    addr = block.get('address')
    if addr:
        return ",".join(addr) if isinstance(addr, list) else str(addr)
    return 'any'


def _rule_address(block):
    """
    Name of the address object of a source/destination, network-groups included.

    _address_name() only recognises address-groups and literal addresses: a
    network-group comes out of it as 'any', which inverts the meaning of a rule
    resting on one — 'CORP may reach BMS' would read as 'everyone may reach
    everyone'. Every rule is resolved through this function, whatever path
    reaches its ruleset; rulesets.py imports it for the same reason.
    """
    if block:
        grp = (block.get('group') or {}).get('network-group')
        if grp:
            return ",".join(grp) if isinstance(grp, list) else str(grp)
    return _address_name(block)


def _flow(rule):
    """Protocol of the rule (tcp/udp/icmp/…), 'any' by default."""
    return str(rule.get('protocol', 'any')).lower()


def _states(rule):
    """Connection states the rule matches on, normalised, sorted, ',' separated.

    This is a condition, not an attribute. On this firewall every ruleset opens
    with `rule 10 action accept` + `state established,related` and nothing else --
    no source, no destination, no port, no protocol -- so the state IS the whole
    rule. Read without it that rule says "accept anything from anywhere", it is
    first in a ruleset whose default-action is drop, and first match wins: the
    ruleset's real policy and its default become unreachable, and a strict
    firewall reads as an open one.

    VyOS has rendered the node three ways across releases, and the shape is not
    the operator's choice: 1.4/1.5 write a list, 1.3 a dict of enable flags, and
    a single value comes back as a string. All three are read rather than one
    guessed at, because the wrong guess here does not lose a value, it inverts a
    rule.
    """
    state = rule.get('state')
    if isinstance(state, dict):
        # 1.3: {'established': 'enable', 'invalid': 'disable'} -- 'disable' is a
        # state deliberately NOT matched, which is the opposite of matching it.
        values = [k for k, v in state.items() if str(v).lower() != 'disable']
    elif isinstance(state, str):
        values = [state]
    else:
        values = list(state or [])
    # ',' and not the ';' of the export: the CSV would gain a column.
    return ",".join(sorted(v.lower() for v in values if v))


def _ports(rule):
    """
    List of the destination ports of the rule. VyOS accepts a comma-separated
    list ('80,443,8080') and/or ranges ('1000-2000').
    Returns ['N/A'] when there is no port (e.g. an icmp rule).
    """
    dport = (rule.get('destination') or {}).get('port')
    if dport is None:
        return ['N/A']
    tokens = []
    for chunk in ensure_list(dport):
        tokens += str(chunk).split(',')
    ports = [t.strip() for t in tokens if t.strip()]
    return ports or ['N/A']


def _rule_sort_key(kv):
    """Sort the rules in VyOS numeric order (10, 20, 35, 100…)."""
    return int(kv[0]) if str(kv[0]).isdigit() else kv[0]


def _iter_rules(firewall):
    """
    Iterate over every rule of every declared ruleset:
      firewall.ipv4.name.<ruleset>.rule.<id> = { ... }

    Yield (ruleset_name, rule_id, rule).

    This used to walk the zones and follow them down to a ruleset, which meant a
    ruleset no zone pair named was never visited — and a ruleset reached from a
    base chain (`firewall ipv4 forward filter rule N jump-target X`) is exactly
    that. Its rules were absent from the graph while the ruleset itself was
    present with its default-action, so the graph said a filter was consulted
    without saying what it filtered.

    No zone is reported here, and none is reported on the rule at all: a rule
    belongs to a ruleset, and it is the ruleset's *application* that is oriented.
    rulesets.parse_ruleset_applications() reads those pairs into
    :ZonePairPolicy, which is where `:policyFromZone` / `:policyToZone` live and
    the only place that answers when a ruleset serves several pairs, or none.
    """
    rulesets = firewall.get('ipv4', {}).get('name', {}) or {}
    for ruleset_name, cfg in sorted(rulesets.items()):
        rules = ((cfg or {}).get('rule') or {})
        for rule_id, rule in sorted(rules.items(), key=_rule_sort_key):
            yield ruleset_name, rule_id, (rule or {}), 'named'
    # The rules a base chain holds of its own (`firewall ipv4 forward filter rule
    # 10 action accept`): rules of the chain's ruleset, `<chain>-<table>`, which
    # rulesets.py declares and hooks.py applies. Its jumps are hooks, not rules.
    for chain_name, cfg in _base_chains(firewall):
        for rule_id, rule in direct_rules(cfg):
            yield chain_name, rule_id, rule, 'base-chain'


def parse_fw_policies(json_data):
    """
    Returns a list of dicts (one row per port) describing every firewall rule of
    a VyOS firewall (full_config.json), whatever applies the ruleset holding it.

    Columns produced (consumed by generate_rml_L4.py):
      firewall_name | host_ip | ruleset_name | ruleset_kind | policy_name
      | order | source_address | destination_address | port | flow | action
      | state

    `ruleset_name` and `order` identify the rule on the device — one configured
    rule, one row set, one :FirewallRule node. The zone pair used to be that
    identity, which meant a ruleset serving two zone pairs produced two nodes for
    one rule, and a ruleset serving none produced no node at all; it is now
    carried only by the ruleset's application (see _iter_rules). `ruleset_kind`
    says whether the ruleset is a named one or a base chain ('base-chain'), whose
    rule numbers live in another namespace than `ipv4 name`'s.

    A rule with several destination ports produces several rows
    (multi-valued :fwDestinationPort / :fw_flow on the KG side).
    """
    machine_name = json_data.get('machine', 'N/A')
    host_ip = json_data.get('host', 'N/A')

    data_root = json_data.get('data', json_data)
    firewall = data_root.get('firewall', {})

    # The rulesets alone gate this now: a firewall filtering only through base
    # chains declares no zone, and returning early on that emptied the table for
    # exactly the configuration this parser was changed to read. A firewall whose
    # only rules sit in a base chain has no `ipv4 name` either.
    if not (firewall.get('ipv4', {}).get('name', {})) \
            and not any(True for _ in _base_chains(firewall)):
        print(f"⚠️ {machine_name}: no security policy found.")
        return []

    # The base-chain rules that neither accept nor drop are reported once here.
    for _chain_name, cfg in _base_chains(firewall):
        for _ in direct_rules(cfg, machine_name):
            pass

    results = []
    for ruleset_name, rule_id, rule, ruleset_kind in _iter_rules(firewall):
        description = rule.get('description', '')
        policy_name = f"{ruleset_name}-{rule_id}"
        if description:
            policy_name += f" ({description})"

        action = rule.get('action', 'N/A')
        flow = _flow(rule)
        state = _states(rule)
        src = _rule_address(rule.get('source'))
        dst = _rule_address(rule.get('destination'))

        for port in _ports(rule):
            results.append({
                'firewall_name':       machine_name,
                'host_ip':             host_ip,
                'ruleset_name':        ruleset_name,
                'ruleset_kind':        ruleset_kind,
                'policy_name':         policy_name,
                'order':               rule_id,
                'source_address':      src,
                'destination_address': dst,
                'port':                port,
                'flow':                flow,
                'action':              action,
                # Empty when the rule constrains no state, which is the honest
                # reading: it then matches every state. The clean step writes no
                # row for it rather than an "any" nobody configured.
                'state':               state,
            })

    return results


def parse_address_objects(json_data):
    """
    Returns the address objects of the VyOS firewall as
    {firewall_name, name, ip_prefix}, built from:
      - firewall.group.address-group   (name -> concrete address)
      - the literal addresses used in the rules (name = address)

    'any' is not emitted: the AddressObject_any node is global on the KG side.
    """
    machine_name = json_data.get('machine', 'N/A')
    data_root = json_data.get('data', json_data)
    firewall = data_root.get('firewall', {})

    objs = {}  # name -> ip_prefix

    # 1) declared address-groups
    grp_block = firewall.get('group', {}).get('address-group', {}) or {}
    for name, cfg in grp_block.items():
        addr = (cfg or {}).get('address')
        if isinstance(addr, list):
            addr = ",".join(addr)
        objs[name] = addr or name

    # 2) literal addresses referenced in the rules
    for _rs, _rid, rule, _kind in _iter_rules(firewall):
        for side in ('source', 'destination'):
            block = rule.get(side) or {}
            if (block.get('group') or {}).get('address-group'):
                continue  # already covered by a group
            addr = block.get('address')
            if addr:
                name = ",".join(addr) if isinstance(addr, list) else str(addr)
                objs.setdefault(name, name)

    return [
        {'firewall_name': machine_name, 'name': name, 'ip_prefix': prefix}
        for name, prefix in objs.items()
    ]



def parse(device):
    """Uniform entry point of `security/policies` (see src/parser/README.md)."""
    return parse_fw_policies(device.full_config)


def parse_addresses(device):
    """The address objects the policies refer to."""
    return parse_address_objects(device.full_config)


if __name__ == "__main__":
    import sys
    file_path = sys.argv[1] if len(sys.argv) > 1 else \
        'data/network_configs/firewall-DMZ-internet/full_config.json'

    with open(file_path, 'r', encoding='utf-8') as f:
        data = json.load(f)

    policies = parse_fw_policies(data)
    print(f"{'Ruleset':<20} {'Policy':<28} {'Port':<8} {'Flow':<6} {'Action'}")
    print("-" * 80)
    for p in policies:
        print(f"{p['ruleset_name']:<20} {p['policy_name']:<28} "
              f"{p['port']:<8} {p['flow']:<6} {p['action']}")

    print("\nObjets-adresses :")
    for a in parse_address_objects(data):
        print(f"  {a['name']:<20} -> {a['ip_prefix']}")
