"""Routing table of a Linux node collected through `docker exec`.

Columns: machine, vrf, prefix, next_hop, exit_interface, protocol, metric,
         preference, routing_enabled, discard

`vrf` is "default": the collector runs `ip route` without a `table`, so what it
prints is the main table and this parser reports no other.

Reads the text of `ip -o -4 route show` — the `route` key of the collected
payload. iproute2 in this image has no `-j`, so the text is the interface, as it
already is for `tc` in the `cos` domain.

`-o` puts a multipath route on a single line, its legs introduced by `nexthop`
and separated by a backslash:

    10.10.0.0/16 \\\tnexthop via 10.255.1.0 dev eth1 weight 1 \\\tnexthop via 10.255.1.2 dev eth3 weight 1

One leg becomes one row. The CSV carries a single `next_hop` per row and
generate_rml_L3 keys a :Route on (device, vrf, prefix, next_hop), so the two rows
become two Route individuals sharing a prefix — which is what an ECMP route is.
Keeping one leg would state a single path the node does not have, and keeping
both in one row would need a next-hop list the whole stage does not have.

The `dev` of a leg is that leg's exit interface, and it is read from the same
token run as its `via` — the two are paired per leg and never zipped after the
fact, because a leg whose `via` is missing would otherwise shift every following
interface onto the wrong next-hop. Reporting it is what keeps the graph saying
what the node says: the KG stage can also DERIVE the interface from the
connected network containing the next-hop, but that is our inference, and it has
nothing to answer with for a recursive next-hop or two interfaces on one subnet.

The management route is not filtered: `ip route` reports the containerlab
management default like any other, and the SR Linux switches already carry
theirs in the graph (`0.0.0.0/0 via 172.26.0.1`, exit interface `mgmt0`). This
parser reports what the table holds; deciding what is plumbing rather than
network is the KG stage's job, and it has to make that call the same way for
every platform.
"""
import re
import sys
from pathlib import Path

# The same answer as the software domain, so that the two layers
# never disagree on whether this node routes.
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from software.host_linux.parser import forwards  # noqa: E402

# What `ip route` prints instead of a prefix when the route drops what it
# matches. `throw` belongs here too: it ends the lookup in its table, so it
# routes nothing either.
DISCARD_TYPES = {"blackhole", "unreachable", "prohibit", "throw"}

# A route with no `via` is delivered on the wire: the node is on the segment.
# Spelling aligned with ATTACHED_PROTOCOLS of the SR Linux parser and with
# shapes:AttachedRouteNoNextHopShape, which forbids those routes a next-hop.
ATTACHED = "connected"

# iproute2 omits `proto boot`, the protocol a route added by hand gets — which
# is every route of this lab's WAN edge. An absent `proto` is therefore not an
# absent protocol, and 'static' is what the other parsers call the same thing.
DEFAULT_PROTOCOL = "static"


def _normalise_prefix(prefix):
    """`ip route` spellings → the CIDR the rest of the stage joins on."""
    if prefix == "default":
        return "0.0.0.0/0"
    # A host route is printed without its length ("10.10.10.10 via …").
    return prefix if "/" in prefix else f"{prefix}/32"


def _field(text, name):
    m = re.search(rf"\b{name} (\S+)", text)
    return m.group(1) if m else None


def parse_linux_routing(json_data):
    """One row per (prefix, next-hop) of `ip -o -4 route show`."""
    machine_name = json_data.get("machine", "Unknown")
    text = json_data.get("data", {}).get("route", "")
    routing_enabled = forwards(json_data)

    entries = []
    for raw in text.splitlines():
        # The backslashes joining the legs of a multipath route are separators,
        # not part of any value.
        line = raw.replace("\\", " ").strip()
        if not line:
            continue

        head, *legs = re.split(r"\bnexthop\b", line)
        tokens = head.split()
        if not tokens:
            continue

        discard = tokens[0] in DISCARD_TYPES
        if discard:
            if len(tokens) < 2:
                continue
            prefix = _normalise_prefix(tokens[1])
        else:
            prefix = _normalise_prefix(tokens[0])

        # `proto` and `metric` describe the route; `via` and `dev` describe one
        # leg of it, and only the single-path form keeps them in the head.
        protocol = _field(head, "proto") or DEFAULT_PROTOCOL
        metric = _field(head, "metric") or "N/A"

        # Paired at the source, not zipped afterwards: `via` and `dev` belong to
        # the same leg, and dropping a leg with no `via` from one list alone
        # would slide every later interface onto the wrong next-hop.
        sources = legs if legs else [head]
        hops = [(_field(src, "via"), _field(src, "dev")) for src in sources]
        hops = [(via, dev or "") for via, dev in hops if via]
        next_hops = [via for via, _ in hops]

        if discard or not next_hops:
            entries.append({
                "machine":         machine_name,
                # `ip route` without `table` prints the main table, and the
                # collector runs it without one.
                "vrf":             "default",
                "prefix":          prefix,
                "next_hop":        "N/A",
                # A route that drops routes nothing, and an attached one is
                # delivered on the wire rather than sent through a next-hop:
                # neither states an exit interface here. `dev` is on the line for
                # the attached case, but the shapes ask for :routeExitInterface
                # exactly where a next-hop exists, and generate_rml_L3 leaves
                # those routes to the derivation as before.
                "exit_interface":  "",
                # A route that drops keeps the protocol that installed it; one
                # delivered on the wire is attached, whatever `proto` says —
                # `proto kernel scope link` and `proto static … dev eth1` are
                # both a segment the node sits on.
                "protocol":        protocol if discard else ATTACHED,
                "metric":          metric,
                # Linux has no administrative distance. 'N/A' is read as a null
                # downstream, so the route comes out without :routePreference
                # rather than with an invented 0.
                "preference":      "N/A",
                "routing_enabled": routing_enabled,
                "discard":         discard,
            })
            continue

        for hop, dev in hops:
            entries.append({
                "machine":         machine_name,
                "vrf":             "default",
                "prefix":          prefix,
                "next_hop":        hop,
                "exit_interface":  dev,
                "protocol":        protocol,
                "metric":          metric,
                "preference":      "N/A",
                # True on the WAN edge, false on an endpoint, whose default
                # route only serves its own traffic (see software.forwards).
                "routing_enabled": routing_enabled,
                "discard":         False,
            })

    return entries


def parse(device):
    """Uniform entry point of the `routing_table` domain (see src/parser/README.md)."""
    return parse_linux_routing(device.content)
