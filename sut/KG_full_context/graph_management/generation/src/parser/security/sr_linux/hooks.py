"""ACL bindings of a Nokia SR Linux switch: where a filter is consulted.

Counterpart of security/firewall_vyos/hooks.py for SR Linux, feeding the SAME
table. SR Linux has no zone model at all: what it states is the chain form
directly, one filter per interface, direction and address family —

    acl interface ethernet-1/1.0 input acl-filter WEB-IN type ipv4

— which is the same fact as a VyOS `firewall ipv4 forward filter rule 10
jump-target WEB-IN`: this ruleset is consulted here. The ontology makes them one
SubKind (:HookPolicy) for that reason, and the difference between them is only
where the hook attaches — the device there, an interface here.

This is the first parser of the `security` domain for a switch. It is in this
domain rather than a new one because an ACL filter *is* a firewall ruleset: the
question a consumer asks of it ("what applies this ruleset?") is the same one,
and answering it from two tables would be answering it twice.

Columns produced (see security/main_fw_hooks.py for the table):
  firewall_name | host_ip | hook_name | chain | hook_table | hook_order
  | ruleset_name | attach_kind | attach_name | description

`hook_order` is always empty: SR Linux binds by (interface, direction, filter
name, type), and there is no rank among the bindings of one direction. The
ontology makes :hookOrder optional for exactly this case.

The `cpm` filter every SR Linux carries is deliberately absent: it is applied to
the control-plane path by the platform, not by an `acl interface` statement, so
it has no attachment point to state. It reaches the graph — if it ever does — as
a ruleset, not as an application of one.
"""

# The two directions SR Linux binds a filter in, and the :hookChain value each
# one is. The netfilter vocabulary carries over unchanged: an ACL bound `input`
# on an interface is consulted on the input hook, and says so with the same word.
DIRECTIONS = {"input": "input", "output": "output"}

DEVICE_COL = "firewall_name"

# Sibling module of the same platform: the ruleset a binding names has to be
# spelled exactly as rulesets.py declares it, or :policyUsesRuleset points at a
# node nothing types. `acl-filter` is keyed by (name, type), so the type is part
# of the identity — one name may carry an ipv4 filter and an ipv6 one.
from .policies import filter_key  # noqa: E402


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


def _acl_interfaces(json_data):
    """The `acl interface` list of a collected running config, [] if absent.

    Absent is the normal case: a switch with no ACL bound anywhere still has an
    `acl` container, holding its filters and its policers and nothing else.
    """
    data_root = json_data.get('data', json_data)
    acl = _unwrap(_unwrap(data_root).get('acl'))
    return _as_list(acl.get('interface'))


def _hook_name(interface_id, direction, acl_type, filter_name):
    """Identity of the binding inside its device.

    All four parts are needed: the list is keyed by interface, direction, and
    then by the *pair* (name, type), so one direction of one interface may carry
    an ipv4 filter and an ipv6 one — and two filters of the same type under
    different names.
    """
    return "-".join(str(part) for part in
                    (interface_id, direction, acl_type, filter_name) if part)


def parse_hooks(json_data):
    """Returns one dict per (interface, direction, filter) binding."""
    machine_name = json_data.get('machine', 'N/A')
    host_ip = json_data.get('host', 'N/A')

    results = []
    for entry in _acl_interfaces(json_data):
        entry = _unwrap(entry)
        interface_id = entry.get('interface-id')
        if not interface_id:
            continue

        for key, chain in DIRECTIONS.items():
            direction = _unwrap(entry.get(key))
            for acl_filter in _as_list(direction.get('acl-filter')):
                acl_filter = _unwrap(acl_filter)
                name = acl_filter.get('name')
                if not name:
                    continue
                acl_type = acl_filter.get('type', '')
                ruleset_name = filter_key(acl_filter)

                results.append({
                    'firewall_name': machine_name,
                    'host_ip':       host_ip,
                    'hook_name':     _hook_name(interface_id, key, acl_type, name),
                    'chain':         chain,
                    'hook_table':    acl_type,
                    'hook_order':    '',
                    'ruleset_name':  ruleset_name,
                    'attach_kind':   'interface',
                    'attach_name':   interface_id,
                    'description':   '',
                })

    if not results:
        print(f"⚠️ {machine_name}: no ACL binding found.")

    return results


def parse(device):
    """Uniform entry point of `security/hooks` (see src/parser/README.md)."""
    return parse_hooks(device.full_config)


if __name__ == "__main__":
    import json
    import sys

    file_path = sys.argv[1] if len(sys.argv) > 1 else \
        'data/network_configs/leaf1/full_config.json'

    with open(file_path, 'r', encoding='utf-8') as f:
        data = json.load(f)

    print(f"{'Hook':<40} {'Chain':<8} {'Ruleset':<20} {'Applies at'}")
    print("-" * 95)
    for h in parse_hooks(data):
        print(f"{h['hook_name']:<40} {h['chain']:<8} {h['ruleset_name']:<20} "
              f"{h['attach_kind']}:{h['attach_name']}")
