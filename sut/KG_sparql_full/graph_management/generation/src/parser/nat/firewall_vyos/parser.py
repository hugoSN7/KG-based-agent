#!/usr/bin/env python3
import json


def _resolve_address(block):
    """VyOS source/destination address (literal), or 'any'."""
    if not block:
        return "any"
    addr = block.get("address")
    if addr:
        return ",".join(addr) if isinstance(addr, list) else addr
    return "any"


def _translation(rule):
    """Translation action: 'masquerade', or the translated address/port."""
    tr = rule.get("translation") or {}
    addr = tr.get("address")
    port = tr.get("port")
    if not addr:
        return "N/A"
    return f"{addr}:{port}" if port else addr


def _match_port(rule):
    """The port the rule matches on, source or destination side.

    A NAT rule keys on one side only — a source rule on `source`, a destination
    rule on `destination` — so whichever block carries a port is the one that
    matched. Without it the graph states that the rule translates *everything*
    arriving on the interface, which is what VyOS's own `publish-web` rule shows
    is false: it redirects tcp/80 and nothing else.
    """
    for side in ("destination", "source"):
        port = (rule.get(side) or {}).get("port")
        if port:
            return ",".join(str(p) for p in port) if isinstance(port, list) else str(port)
    return "N/A"


def _translated_port(rule):
    """The port the rule translates to, when it rewrites one."""
    port = (rule.get("translation") or {}).get("port")
    if not port:
        return "N/A"
    return ",".join(str(p) for p in port) if isinstance(port, list) else str(port)


def parse_nat_rules(json_data):
    """
    Extract the source/destination NAT rules from the full_config.json of a
    VyOS firewall.

    VyOS model:
      nat.source.rule.<id>      = { description, outbound-interface.name, source, translation }
      nat.destination.rule.<id> = { description, inbound-interface.name, destination, translation }

    Columns kept (pipeline compatibility):
      firewall_name | host_ip | nat_type | rule_set | from_zone | to_zone
      | rule_name | src_address | dst_address | action | protocol
      | original_port | translated_port
      - from_zone : inbound interface (destination NAT), otherwise 'N/A'
      - to_zone   : outbound interface (source NAT), otherwise 'N/A'
      - rule_set  : 'source' / 'destination' (VyOS has no rule-set grouping)
    """
    machine_name = json_data.get("machine", "N/A")
    host_ip = json_data.get("host", "N/A")

    data_root = json_data.get("data", json_data)
    nat = data_root.get("nat", {})
    if not nat:
        print(f"⚠️  {machine_name}: no NAT section found.")
        return []

    results = []
    for nat_type in ("source", "destination"):
        rules = (nat.get(nat_type, {}) or {}).get("rule", {})
        for rule_id, rule in sorted((rules or {}).items(),
                                    key=lambda kv: int(kv[0]) if kv[0].isdigit() else kv[0]):
            rule = rule or {}
            out_if = (rule.get("outbound-interface") or {}).get("name", "N/A")
            in_if = (rule.get("inbound-interface") or {}).get("name", "N/A")
            description = rule.get("description", "")
            rule_name = f"{rule_id} ({description})" if description else rule_id

            results.append({
                "firewall_name": machine_name,
                "host_ip":       host_ip,
                "nat_type":      nat_type,
                "rule_set":      nat_type,
                "from_zone":     in_if,
                "to_zone":       out_if,
                "rule_name":     rule_name,
                "src_address":   _resolve_address(rule.get("source")),
                "dst_address":   _resolve_address(rule.get("destination")),
                "action":        _translation(rule),
                # The match criteria the columns above did not carry. A rule with
                # none reports "N/A", which morph-kgc drops — an unqualified rule
                # really does apply to every protocol and every port.
                "protocol":        rule.get("protocol", "N/A") or "N/A",
                "original_port":   _match_port(rule),
                "translated_port": _translated_port(rule),
            })

    return results



def parse(device):
    """Uniform entry point of the `nat` domain (see src/parser/README.md)."""
    return parse_nat_rules(device.full_config)


if __name__ == "__main__":
    import sys
    path = sys.argv[1] if len(sys.argv) > 1 else \
        "data/network_configs/firewall-DMZ-internet/full_config.json"

    with open(path, encoding="utf-8") as f:
        data = json.load(f)

    for row in parse_nat_rules(data):
        print(row)
