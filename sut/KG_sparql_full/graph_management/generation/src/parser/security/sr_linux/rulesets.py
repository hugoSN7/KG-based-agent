"""ACL filters of a Nokia SR Linux switch, as firewall rulesets.

Counterpart of security/firewall_vyos/rulesets.py, feeding the same tables. An
SR Linux `acl acl-filter` is a firewall ruleset: a named, ordered list of match
/ action entries that something applies at a traversal point. Calling it by a
different name in the graph would split one question — "what filters this
traffic?" — across two vocabularies for no reason other than the vendor.

Only the filters an `acl interface` binding names are emitted, and that is the
whole difference with VyOS. `firewall ipv4 name` is an operator-owned namespace:
everything in it was written by whoever configured the box, so rulesets.py there
keeps even a ruleset applied nowhere — its absence from the application table is
itself the finding. `acl acl-filter` is not: the platform ships `cpm` in the
factory config (108 entries across ipv4 and ipv6) and containerlab adds its own
on top. Reading the namespace wholesale would fill the graph with several hundred
control-plane rules describing the deployment rather than the network.

The binding is what recovers operator intent here, and it is the same criterion
hooks.py already applies: a filter reaches the graph when something applies it.
A declared but unbound filter is consequently invisible — the price of not
carrying the plumbing, and worth stating.

    parse(device)              -> [ ruleset rows ]
    parse_applications(device) -> [] — SR Linux has no zone model
    parse_networks(device)     -> [] — nor address groups
"""
from .policies import DEFAULT_ACTION, bound_filters, filter_key


def parse_acl_rulesets(json_data):
    """One row per bound ACL filter: the ruleset it is.

    `default_action` is 'accept', which is the platform's behaviour and not a
    configured value: SR Linux offers no `default-action` node on an acl-filter
    at all — the YANG tree has description, subinterface-specific,
    statistics-per-entry and entry, nothing else — and a packet matching no entry
    of an applied filter is forwarded. Measured on the device rather than taken
    from documentation: a filter bound to a subinterface whose only entry matches
    an unrelated prefix leaves the traffic untouched.

    Stating it is what keeps the ruleset readable. :rulesetDefaultAction exists
    precisely so that a list of 'drop' entries cannot be misread as a deny-list
    over an implicit deny; leaving it out here would recreate the ambiguity for
    every SR Linux filter.
    """
    machine_name = json_data.get('machine', 'N/A')
    host_ip = json_data.get('host', 'N/A')

    filters = bound_filters(json_data)
    if not filters:
        print(f"⚠️ {machine_name}: no bound ACL filter found.")
        return []

    results = []
    for acl_filter in filters:
        results.append({
            'firewall_name':  machine_name,
            'host_ip':        host_ip,
            'ruleset_name':   filter_key(acl_filter),
            'ruleset_kind':   'named',
            'default_action': DEFAULT_ACTION,
            'description':    acl_filter.get('description', ''),
            'rule_count':     len(acl_filter.get('entry') or []),
        })

    return results


def parse(device):
    """Uniform entry point of `security/rulesets` (see src/parser/README.md)."""
    return parse_acl_rulesets(device.full_config)


def parse_applications(device):
    """Zone pairs — none: SR Linux has no zone model.

    Where its filters are applied is stated by `acl interface`, which
    security/sr_linux/hooks.py reads into fw_hooks.csv as the :HookPolicy each
    binding is. Returning [] here is the accurate answer, not a gap.
    """
    return []


def parse_networks(device):
    """Network groups — none: SR Linux matches on prefixes written in the entry.

    The prefixes still reach the graph as :AddressObject, created by
    policies.py::parse_addresses from the entries that name them.
    """
    return []


if __name__ == "__main__":
    # Relative import above: run it as a module, from src/parser/
    #   python -m security.sr_linux.rulesets [config.json]
    import json
    import sys

    file_path = sys.argv[1] if len(sys.argv) > 1 else \
        'data/network_configs/spine1/full_config.json'
    with open(file_path, 'r', encoding='utf-8') as f:
        data = json.load(f)

    print(f"{'Ruleset':<28} {'Default':<10} {'Entries'}")
    print("-" * 55)
    for r in parse_acl_rulesets(data):
        print(f"{r['ruleset_name']:<28} {r['default_action']:<10} {r['rule_count']}")
