"""Base-chain hooks of a VyOS firewall: where a chain jumps into a ruleset.

Sibling of policies.py and rulesets.py, which read the *zone* model
(`firewall zone <to> from <from> firewall name <ruleset>`). This module reads
the layer below it: the netfilter base chains VyOS renders under
`firewall ipv4 <chain> <table>`, whose `action jump` / `jump-target` rules name
a ruleset directly.

Both state the same kind of fact — this ruleset is consulted here — and the
ontology reifies both as a :RulesetApplication. They are two parsers because
they are two configuration paths, and the second is not derivable from the
first: a base chain can consult a ruleset no zone pair covers, and it is stated
on the device whether or not the zone model is used at all.

Columns produced (see security/main_fw_hooks.py for the table):
  firewall_name | host_ip | hook_name | chain | hook_table | hook_order
  | ruleset_name | attach_kind | attach_name | description

A VyOS base chain is device-wide — it is not bound to an interface — so every
row attaches at the device (:VirtualMachine in the ontology, `attach_kind`
'device'), which is what distinguishes it from an SR Linux ACL binding.

Run it as a module (`python -m security.firewall_vyos.hooks config.json`, from
src/parser/): it shares rulesets.py's reading of a chain's own rules.
"""

from .rulesets import direct_rules

# Under `firewall ipv4`, `name` is where the rulesets themselves are declared
# (rulesets.py reads it). Every other key is a netfilter chain container.
RULESET_KEY = "name"

# The traversal points :hookChain accepts (the SHACL sh:in of HookPolicyShape).
# Which of them a release actually renders is a version matter — 1.5 offers
# forward/input/output filter plus output/prerouting raw, and has no
# postrouting at all — so nothing is hard-coded to a release: the tree is walked
# as found and each chain is checked against this vocabulary, so a chain a later
# release adds surfaces as a named warning instead of a silent drop.
KNOWN_CHAINS = ("forward", "input", "output", "prerouting", "postrouting")

# IPv4 only, as everywhere else in this domain (rulesets.py reads
# `firewall.ipv4.name`). An IPv6 base chain would be a second address family
# through the whole chain of tables, not a column here.
FAMILY_KEY = "ipv4"


def _tables(chain_cfg):
    """(table name, table config) of one chain container.

    VyOS nests the rules one level below the chain — `forward filter`,
    `prerouting raw` — and the two tables of a chain are two distinct
    attachment points, not one. A container holding `rule` or `default-action`
    directly is yielded as its own unnamed table, so that a release flattening
    this path is read rather than skipped without a word.
    """
    if not isinstance(chain_cfg, dict):
        return
    if "rule" in chain_cfg or "default-action" in chain_cfg:
        yield "", chain_cfg
        return
    for table, cfg in sorted(chain_cfg.items()):
        if isinstance(cfg, dict):
            yield table, cfg


def _rule_sort_key(kv):
    """Sort the rules in VyOS numeric order (10, 20, 35, 100…)."""
    return int(kv[0]) if str(kv[0]).isdigit() else kv[0]


def _hook_name(chain, table, rule_id=""):
    """Identity of the hook inside its device: chain, table and rank.

    Without a rank this names the base chain itself ('forward-filter'), which is
    also the name rulesets.py gives it as a :FirewallRuleset — the two have to
    agree or the hook applies a ruleset no row declares.
    """
    return "-".join(part for part in (chain, table, str(rule_id)) if part)


def parse_hooks(json_data):
    """Returns one dict per base-chain rule that jumps into a named ruleset.

    Only `jump-target` rules produce a row: a chain rule that accepts or drops
    on its own applies no ruleset, and so is no application of one. The rule
    number is kept as `hook_order` because it is policy rather than
    bookkeeping — first match wins, so it decides which ruleset a packet is
    offered to first.
    """
    machine_name = json_data.get('machine', 'N/A')
    host_ip = json_data.get('host', 'N/A')

    data_root = json_data.get('data', json_data)
    family = (data_root.get('firewall', {}) or {}).get(FAMILY_KEY, {}) or {}

    results = []
    for chain, chain_cfg in sorted(family.items()):
        if chain == RULESET_KEY:
            continue
        if chain not in KNOWN_CHAINS:
            print(f"⚠️ {machine_name}: unknown chain "
                  f"'firewall {FAMILY_KEY} {chain}' — ignored.")
            continue

        for table, table_cfg in _tables(chain_cfg):
            # The chain itself, before any of its rules. A base chain declaring
            # a default-action IS a ruleset — it says what happens to a packet
            # matching none of its rules — and it is consulted at exactly the
            # hook it sits on. Without this row, `firewall ipv4 forward filter
            # default-action drop` reaches the graph nowhere: it is not under
            # `ipv4 name`, so no ruleset row declares it, and it jumps to
            # nothing, so no rule row does either.
            #
            # No `hook_order`: a chain holds one base ruleset, there is nothing
            # to rank it against. The jump rules below rank the rulesets they
            # hand off to, which is a different ordering.
            #
            # A chain with no default-action but rules that accept or drop on
            # their own is that ruleset too: those rules are its rules
            # (policies.py), and this row is what applies them at the hook.
            if table_cfg.get('default-action') or any(True for _ in direct_rules(table_cfg)):
                chain_ruleset = _hook_name(chain, table)
                results.append({
                    'firewall_name': machine_name,
                    'host_ip':       host_ip,
                    'hook_name':     chain_ruleset,
                    'chain':         chain,
                    'hook_table':    table,
                    'hook_order':    '',
                    'ruleset_name':  chain_ruleset,
                    'attach_kind':   'device',
                    'attach_name':   machine_name,
                    'description':   '',
                })

            rules = (table_cfg.get('rule') or {})
            for rule_id, rule in sorted(rules.items(), key=_rule_sort_key):
                rule = rule or {}
                target = rule.get('jump-target')
                if not target:
                    continue

                results.append({
                    'firewall_name': machine_name,
                    'host_ip':       host_ip,
                    'hook_name':     _hook_name(chain, table, rule_id),
                    'chain':         chain,
                    'hook_table':    table,
                    'hook_order':    rule_id,
                    'ruleset_name':  target,
                    'attach_kind':   'device',
                    'attach_name':   machine_name,
                    'description':   rule.get('description', ''),
                })

    if not results:
        print(f"⚠️ {machine_name}: no base-chain hook found.")

    return results


def parse(device):
    """Uniform entry point of `security/hooks` (see src/parser/README.md)."""
    return parse_hooks(device.full_config)


if __name__ == "__main__":
    import json
    import sys

    file_path = sys.argv[1] if len(sys.argv) > 1 else \
        'data/network_configs/fw-int/full_config.json'

    with open(file_path, 'r', encoding='utf-8') as f:
        data = json.load(f)

    print(f"{'Hook':<24} {'Chain':<12} {'Order':<7} {'Ruleset':<20} {'Applies at'}")
    print("-" * 90)
    for h in parse_hooks(data):
        print(f"{h['hook_name']:<24} {h['chain']:<12} {str(h['hook_order']):<7} "
              f"{h['ruleset_name']:<20} {h['attach_kind']}:{h['attach_name']}")
