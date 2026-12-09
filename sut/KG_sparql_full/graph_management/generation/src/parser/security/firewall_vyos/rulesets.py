import json


# Under `firewall ipv4`, `name` holds the named rulesets; every other key is a
# netfilter chain container, each holding one or more tables. Kept in step with
# hooks.py, which reads the same tree from the other end.
RULESET_KEY = "name"


#: What a base-chain rule does when it decides on its own, rather than jumping into
#: a named ruleset (`jump-target`, a :HookPolicy). Any other action (`return`,
#: `continue`, `queue`) neither accepts nor drops and has no :fw_action value the
#: compiler or the verifier read; such a rule is reported and left out.
DIRECT_ACTIONS = ("accept", "drop", "reject")


def _rulesets(firewall):
    return firewall.get('ipv4', {}).get(RULESET_KEY, {}) or {}


def _rule_sort_key(kv):
    """Sort the rules in VyOS numeric order (10, 20, 35, 100…)."""
    return int(kv[0]) if str(kv[0]).isdigit() else kv[0]


def direct_rules(table_cfg, machine_name=None):
    """(rule_id, rule) of every rule of a base-chain table that decides on its own.

    `firewall ipv4 forward filter rule 10 action accept` is a rule of the chain
    itself: no ruleset is jumped to, so it is no :HookPolicy, and it is first
    match like any rule -- an agent's repair of a chain left at default-action
    drop is typically one of these. It used to reach the graph nowhere, so the
    graph said the chain dropped everything while the device accepted. Its number
    is shared with the jumps of the same chain: the two kinds interleave.
    """
    rules = (table_cfg or {}).get('rule') or {}
    for rule_id, rule in sorted(rules.items(), key=_rule_sort_key):
        rule = rule or {}
        if rule.get('jump-target'):
            continue
        action = str(rule.get('action', '')).strip()
        if action in DIRECT_ACTIONS:
            yield rule_id, rule
        elif machine_name is not None:
            print(f"⚠️ {machine_name}: base-chain rule {rule_id} with action "
                  f"{action or 'none'!r} neither accepts nor drops — left out.")


def _base_chains(firewall):
    """(name, config) of every base chain table that is a ruleset: one declaring
    a default-action, or holding a rule that decides on its own.

    A base chain is a ruleset: `firewall ipv4 forward filter default-action drop`
    states what happens to a packet traversing that hook and matching none of its
    rules, which is precisely what :rulesetDefaultAction is for. VyOS just files
    it under the chain rather than under `ipv4 name`, so reading `name` alone
    misses it — and a fault that sets it then changes nothing in the graph while
    cutting every forwarded packet on the device. A chain holding only its own
    rules, with no default-action (the platform's default then applies), is one
    too: those rules are its rules (policies.py).

    The name is `<chain>-<table>` ('forward-filter'), the same one hooks.py gives
    the :HookPolicy that applies it.
    """
    family = firewall.get('ipv4', {}) or {}
    for chain, chain_cfg in sorted(family.items()):
        if chain == RULESET_KEY or not isinstance(chain_cfg, dict):
            continue
        for table, cfg in sorted(chain_cfg.items()):
            if isinstance(cfg, dict) and (cfg.get('default-action')
                                          or any(True for _ in direct_rules(cfg))):
                yield f"{chain}-{table}", cfg


def parse_rulesets(json_data):
    """
    Returns one dict per declared ruleset (firewall.ipv4.name.<ruleset>):
      firewall_name | host_ip | ruleset_name | default_action | description
      | rule_count

    The default-action is the terminal action of the ruleset: without it, a list
    of 'accept' rules is ambiguous (an allow-list over a default drop, or
    redundant rules over a default accept). It is also the only information
    carried by a ruleset with no rule (e.g. LOCAL-OUT, TRUST-TRANSIT), which
    produces no row at all in fw_policies.csv.
    """
    machine_name = json_data.get('machine', 'N/A')
    host_ip = json_data.get('host', 'N/A')

    data_root = json_data.get('data', json_data)
    firewall = data_root.get('firewall', {})
    rulesets = _rulesets(firewall)
    base_chains = list(_base_chains(firewall))

    if not rulesets and not base_chains:
        print(f"⚠️ {machine_name}: no ruleset found.")
        return []

    results = []
    for name, cfg in sorted(rulesets.items()):
        cfg = cfg or {}
        results.append({
            'firewall_name':  machine_name,
            'host_ip':        host_ip,
            'ruleset_name':   name,
            'ruleset_kind':   'named',
            'default_action': cfg.get('default-action', 'N/A'),
            'description':    cfg.get('description', ''),
            'rule_count':     len(cfg.get('rule', {}) or {}),
        })

    # The base chains, on the same footing. `rule_count` counts every rule the
    # chain holds: its jumps reach the graph as the :HookPolicy each one is
    # (hooks.py), not as :FirewallRule — a jump names a ruleset, it matches no
    # address and no port, and FirewallRuleShape asks for both — and the rules
    # that decide on their own as :FirewallRule of this ruleset (policies.py).
    # A chain stating no default-action gets 'N/A', which reaches the graph as
    # no :rulesetDefaultAction at all.
    for name, cfg in base_chains:
        results.append({
            'firewall_name':  machine_name,
            'host_ip':        host_ip,
            'ruleset_name':   name,
            'ruleset_kind':   'base-chain',
            'default_action': cfg.get('default-action', 'N/A'),
            'description':    cfg.get('description', ''),
            'rule_count':     len(cfg.get('rule', {}) or {}),
        })

    return results


def parse_ruleset_applications(json_data):
    """
    Returns one dict per application point of a ruleset:
      firewall_name | host_ip | ruleset_name | from_zone | to_zone
      | application_type

    application_type:
      - 'inter-zone' : zone.<to_zone>.from.<from_zone>.firewall.name
      - 'intra-zone' : zone.<zone>.intra-zone-filtering.firewall.name
                       (from_zone == to_zone)

    One ruleset may be applied in several places (LOCAL-OUT is applied 'from
    local' on every destination zone), hence a dedicated table rather than a
    column of fw_rulesets.csv. A ruleset that is declared but applied nowhere
    does not appear here: comparing with fw_rulesets.csv reveals it.
    """
    machine_name = json_data.get('machine', 'N/A')
    host_ip = json_data.get('host', 'N/A')

    data_root = json_data.get('data', json_data)
    zones = data_root.get('firewall', {}).get('zone', {}) or {}

    results = []
    for zone_name, zone in sorted(zones.items()):
        zone = zone or {}

        from_block = zone.get('from', {}) or {}
        for from_zone, fcfg in sorted(from_block.items()):
            ruleset_name = ((fcfg or {}).get('firewall') or {}).get('name')
            if not ruleset_name:
                continue
            results.append({
                'firewall_name':    machine_name,
                'host_ip':          host_ip,
                'ruleset_name':     ruleset_name,
                'from_zone':        from_zone,
                'to_zone':          zone_name,
                'application_type': 'inter-zone',
            })

        intra = zone.get('intra-zone-filtering') or {}
        ruleset_name = (intra.get('firewall') or {}).get('name')
        if ruleset_name:
            results.append({
                'firewall_name':    machine_name,
                'host_ip':          host_ip,
                'ruleset_name':     ruleset_name,
                'from_zone':        zone_name,
                'to_zone':          zone_name,
                'application_type': 'intra-zone',
            })

    return results


def parse_network_objects(json_data):
    """
    Returns the network-groups as {firewall_name, name, ip_prefix}, the same
    schema as parse_address_objects() (policies.py), which only covers the
    address-groups.

    These are the user groups referenced by the intra-zone rules: without them, a
    source_address='CORP' would resolve to no prefix. Groups that are declared
    but referenced by no rule are kept — a group without a rule (GUESTS)
    documents precisely what is not opened to it.
    """
    machine_name = json_data.get('machine', 'N/A')
    data_root = json_data.get('data', json_data)
    firewall = data_root.get('firewall', {})

    grp_block = firewall.get('group', {}).get('network-group', {}) or {}

    results = []
    for name, cfg in sorted(grp_block.items()):
        network = (cfg or {}).get('network')
        if isinstance(network, list):
            network = ",".join(network)
        results.append({
            'firewall_name': machine_name,
            'name':          name,
            'ip_prefix':     network or name,
        })

    return results



def parse(device):
    """Uniform entry point of `security/rulesets` (see src/parser/README.md)."""
    return parse_rulesets(device.full_config)


def parse_applications(device):
    """Where each ruleset is applied (zone pairs)."""
    return parse_ruleset_applications(device.full_config)


def parse_networks(device):
    """The network groups the rules refer to."""
    return parse_network_objects(device.full_config)


if __name__ == "__main__":
    # Relative import above: run it as a module, from src/parser/
    #   python -m security.firewall_vyos.rulesets [config.json]
    import sys
    file_path = sys.argv[1] if len(sys.argv) > 1 else \
        'data/network_configs/firewall-interne/full_config.json'

    with open(file_path, 'r', encoding='utf-8') as f:
        data = json.load(f)

    print(f"{'Ruleset':<16} {'Default':<10} {'Rules':<6} {'Description'}")
    print("-" * 80)
    for r in parse_rulesets(data):
        print(f"{r['ruleset_name']:<16} {r['default_action']:<10} "
              f"{r['rule_count']:<6} {r['description']}")

    print("\nPoints d'application :")
    print(f"{'Ruleset':<16} {'From':<10} {'To':<10} {'Type'}")
    print("-" * 80)
    for a in parse_ruleset_applications(data):
        print(f"{a['ruleset_name']:<16} {a['from_zone']:<10} "
              f"{a['to_zone']:<10} {a['application_type']}")

    print("\nNetwork groups:")
    for n in parse_network_objects(data):
        print(f"  {n['name']:<20} -> {n['ip_prefix']}")
