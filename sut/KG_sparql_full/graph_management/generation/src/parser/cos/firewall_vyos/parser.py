import json


def _match_dscp(mcfg):
    """DSCP of a VyOS match criterion, if any (match.<name>.ip.dscp or .dscp)."""
    mcfg = mcfg or {}
    dscp = (mcfg.get('ip') or {}).get('dscp') or mcfg.get('dscp')
    if dscp is None:
        return 'N/A'
    return ",".join(dscp) if isinstance(dscp, list) else str(dscp)


def _match_application(mcfg):
    """
    Application label of a VyOS match criterion: protocol (+ destination port)
    from match.<name>.ip.{protocol,destination.port}. 'N/A' when absent.
    """
    ip = (mcfg or {}).get('ip') or {}
    proto = ip.get('protocol')
    if not proto:
        return 'N/A'
    dport = (ip.get('destination') or {}).get('port')
    return f"{proto}/{dport}" if dport else str(proto)


def parse_fw_cos(json_data):
    """
    Quality-of-Service (CoS) configuration of a VyOS firewall (full_config.json).

    VyOS model:
      qos.interface.<iface>.<direction> = <shaper>
      qos.policy.shaper.<shaper> = { bandwidth, description,
                                     class.<id> = { bandwidth, ceiling, description,
                                                    priority, match.<name>.{vif, ip.dscp,
                                                    ip.protocol, ...} },
                                     default = { bandwidth, priority } }

    Columns produced (consumed by generate_rml_QoS.py):
      firewall_name | host_ip | interface | shaping_rate | shaping_ceiling
      | scheduler_map | forwarding_class | queue_number | interface_unit
      | scheduler_name | transmit_rate | ceiling_rate | priority | dscp | application
      - dscp / application: VyOS classification when present (ip.dscp / ip.protocol),
        otherwise 'N/A' (here VyOS classifies by VLAN 'vif').
      - ceiling_rate    : the class 'ceiling' — the maximum this class may reach by
        borrowing what a sibling is not using, as opposed to its 'bandwidth', which
        is what it is owed under contention. A shaper maps onto HTB, so the two are
        `rate` and `ceil`; recording only the first makes a class pinned to its
        guarantee indistinguishable from one free to use the whole link.
      - shaping_ceiling : 'N/A', and not because it went unread. The VyOS policy
        level states a 'bandwidth' and no ceiling at all, so the circuit has none
        to report — unlike a `tc` root, which carries both.
    """
    machine_name = json_data.get('machine', 'N/A')
    host_ip = json_data.get('host', 'N/A')

    data_root = json_data.get('data', json_data)
    qos = data_root.get('qos', {})
    if not qos:
        print(f"⚠️ {machine_name}: no CoS/QoS configuration found.")
        return []

    iface_map = qos.get('interface', {}) or {}
    shapers = qos.get('policy', {}).get('shaper', {}) or {}

    results = []
    for interface, directions in iface_map.items():
        for _direction, shaper_name in (directions or {}).items():
            shaper = shapers.get(shaper_name, {}) or {}
            shaping_rate = shaper.get('bandwidth', 'N/A')

            def _row(fc, qnum, unit, sched, rate, ceil, prio,
                     dscp='N/A', application='N/A'):
                return {
                    'firewall_name':    machine_name,
                    'host_ip':          host_ip,
                    'interface':        interface,
                    'shaping_rate':     shaping_rate,
                    # No VyOS equivalent: the policy states a bandwidth and no
                    # ceiling, so the circuit has none rather than one left unread.
                    'shaping_ceiling':  'N/A',
                    'scheduler_map':    shaper_name,
                    'forwarding_class': fc,
                    'queue_number':     qnum,
                    'interface_unit':   unit,
                    'scheduler_name':   sched,
                    'transmit_rate':    rate,
                    'ceiling_rate':     ceil,
                    'priority':         prio,
                    'dscp':             dscp,
                    'application':      application,
                }

            for cid, ccfg in (shaper.get('class', {}) or {}).items():
                ccfg = ccfg or {}
                match = ccfg.get('match', {}) or {'N/A': {}}
                for mname, mcfg in match.items():
                    unit = (mcfg or {}).get('vif', 'N/A')
                    results.append(_row(
                        ccfg.get('description', 'N/A'), cid, unit, mname,
                        ccfg.get('bandwidth', 'N/A'), ccfg.get('ceiling', 'N/A'),
                        ccfg.get('priority', 'N/A'),
                        _match_dscp(mcfg), _match_application(mcfg)))

            default = shaper.get('default')
            if default:
                results.append(_row(
                    'default', 'default', 'N/A', 'default',
                    default.get('bandwidth', 'N/A'), default.get('ceiling', 'N/A'),
                    default.get('priority', 'N/A')))

    return results



def parse(device):
    """Uniform entry point of the `cos` domain (see src/parser/README.md)."""
    return parse_fw_cos(device.full_config)


if __name__ == "__main__":
    import sys
    file_path = sys.argv[1] if len(sys.argv) > 1 else \
        'data/network_configs/firewall-interne/full_config.json'

    with open(file_path, 'r', encoding='utf-8') as f:
        data = json.load(f)

    entries = parse_fw_cos(data)
    print(f"{'Class':<14} {'Queue':<7} {'Unit':<6} {'Sched':<10} {'Rate':<8} "
          f"{'Ceiling':<8} {'Priority'}")
    print("-" * 70)
    for e in entries:
        print(f"{e['forwarding_class']:<14} {e['queue_number']:<7} {e['interface_unit']:<6} "
              f"{e['scheduler_name']:<10} {e['transmit_rate']:<8} "
              f"{e['ceiling_rate']:<8} {e['priority']}")
