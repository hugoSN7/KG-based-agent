"""The MLAG domain of an Arista EOS switch, read off its running configuration.

`mlag configuration` names the domain, the peer SVI (`local-interface`), the peer's
address and the peer-link; each port-channel's `mlag N` line is its MLAG id. Every
value is configured, not negotiated: whether the pair is up is the `mlag` view's
business and is not stated here.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import arista_eos as eos  # noqa: E402


def _configuration(device):
    block = eos.running(device).get("mlag configuration")
    return eos.lines(block) if block is not None else []


def parse(device):
    """The MLAG configuration of the switch, or None when it has none.

    Columns: machine, domain_id, local_intf, peer_address, peer_link_intf,
             heartbeat_peer_address, dual_primary_action, reload_delay_mlag_configured
    """
    lines = _configuration(device)
    domain = eos.value_of(lines, "domain-id")
    if not domain:
        return None
    return {
        "machine": device.name,
        "domain_id": domain,
        "local_intf": eos.value_of(lines, "local-interface") or "N/A",
        "peer_address": eos.value_of(lines, "peer-address") or "N/A",
        "peer_link_intf": eos.value_of(lines, "peer-link") or "N/A",
        "heartbeat_peer_address": eos.value_of(lines, "peer-address heartbeat") or "N/A",
        "dual_primary_action": eos.value_of(lines, "dual-primary detection delay") or "N/A",
        "reload_delay_mlag_configured": eos.value_of(lines, "reload-delay mlag") or "N/A",
    }


def parse_port_channels(device):
    """The port-channels the switch shares in its MLAG domain, peer-link excluded.

    Each entry: {machine, port_channel, mlag_id, members}
    """
    peer_link = eos.value_of(_configuration(device), "peer-link")
    if not peer_link:
        return []
    config = eos.interfaces(device)
    bundles = eos.bundles(config)
    result = []
    for name, lines in config.items():
        mlag_id = eos.value_of(lines, "mlag")
        if not name.startswith("Port-Channel") or name == peer_link or not mlag_id:
            continue
        result.append({"machine": device.name, "port_channel": name, "mlag_id": mlag_id,
                       "members": ",".join(bundles.get(name, []))})
    return sorted(result, key=lambda entry: int(entry["mlag_id"]))
