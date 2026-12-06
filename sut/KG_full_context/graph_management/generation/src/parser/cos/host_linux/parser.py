#!/usr/bin/env python3
"""Class-of-Service of a Linux node: tc/HTB -> fw_cos.csv.

Reads the text output of `tc qdisc/class/filter show dev <iface>`; iproute2 in
this image has no `-j`, so the text is the interface.

Vocabulary mapping, following the README's own distinction between the circuit
and the policy:
  root class (1:1)  -> the circuit  -> shaping_rate + shaping_ceiling, per interface
  leaf classes      -> the policy   -> one QoSRule each, transmit_rate +
                                       ceiling_rate + priority
  u32 filters       -> which traffic falls in a class -> the Discriminant

An HTB class carries two bandwidths and they say different things. `rate` is the
guaranteed minimum: under contention the class gets it whatever else happens.
`ceil` is the maximum it may reach by *borrowing* the capacity a sibling is not
using -- the mechanism the whole hierarchy exists for. A class with ceil == rate
is pinned to its guarantee and can never use an idle link; one with ceil > rate
can. Both were read here from the start and only `rate` was emitted, so those two
policies produced the same graph.
"""
import re

# In an IPv4 header, a u32 match is expressed as an offset: 12 is the source
# address, 16 the destination. `match 0a0a0a00/ffffff00 at 12` therefore reads
# "source 10.10.10.0/24" — the business intent of the whole lab, and the one
# thing the current :Discriminant has no property for.
U32_OFFSET = {12: "source", 16: "destination"}

# `match ip dsfield 0xb8 0xfc` is printed back as a raw key on the first 32 bits
# of the header, `match 00b80000/00fc0000 at 0`: the second byte is the former ToS
# field, whose upper six bits are the DSCP. Only a mask that stays inside that
# byte and covers the six bits is a DSCP match; anything else at offset 0
# (version, IHL, total length) is not one and is left unread.
TOS_BYTE_MASK = 0x00FF0000
DSCP_MASK = 0x00FC0000


def _dscp(hex_value, hex_mask):
    """('00b80000', '00fc0000') -> '46', or None if the key is not a DSCP match."""
    value = int(hex_value, 16)
    mask = int(hex_mask, 16)
    if mask & ~TOS_BYTE_MASK or mask & DSCP_MASK != DSCP_MASK:
        return None
    return str(((value & DSCP_MASK) >> 16) >> 2)


def _prefix(hex_value, hex_mask):
    """('0a0a0a00', 'ffffff00') -> '10.10.10.0/24'."""
    value = int(hex_value, 16)
    mask = int(hex_mask, 16)
    dotted = ".".join(str((value >> shift) & 0xFF) for shift in (24, 16, 8, 0))
    return f"{dotted}/{bin(mask).count('1')}"


def parse_classes(text):
    """{classid: {parent, prio, rate, ceil}} from `tc class show`."""
    classes = {}
    for line in text.splitlines():
        m = re.match(r"class htb (\S+) (?:parent (\S+)|root)", line)
        if not m:
            continue
        info = {"parent": m.group(2), "prio": None, "rate": None, "ceil": None}
        for key in ("prio", "rate", "ceil"):
            v = re.search(rf"\b{key} (\S+)", line)
            if v:
                info[key] = v.group(1)
        classes[m.group(1)] = info
    return classes


def parse_filters(text):
    """{flowid: {direction, prefix, dscp, preference}} from `tc filter show`.

    Only the u32 entries carrying both a flowid and a match are kept: `tc`
    repeats the same filter over several header lines, and only the last one
    names the class it sends traffic to. The `match` lines under a header are
    merged into one entry: a filter keyed on a source prefix *and* a DSCP prints
    two of them, and keeping only the last would drop half of the criterion.
    """
    filters, flowid, preference = {}, None, "N/A"
    for line in text.splitlines():
        f = re.search(r"flowid (\S+)", line)
        if f:
            flowid = f.group(1)
            # The band the filter sits in, printed on the same header line as its
            # flowid. It is what `tc filter del ... pref N` addresses, and deleting
            # by it removes every filter of the band, so the KG has to carry it for
            # a rollback to be exact. Read per header, never carried over: a header
            # that prints no `pref` reports none rather than its predecessor's.
            p = re.search(r"\bpref (\d+)", line)
            preference = p.group(1) if p else "N/A"
        m = re.search(r"match ([0-9a-f]{8})/([0-9a-f]{8}) at (\d+)", line)
        if m and flowid:
            entry = filters.setdefault(flowid, {
                "direction": None, "prefix": None, "dscp": None,
                "preference": preference,
            })
            offset = int(m.group(3))
            if offset == 0:
                entry["dscp"] = _dscp(m.group(1), m.group(2)) or entry["dscp"]
            else:
                entry["direction"] = U32_OFFSET.get(offset, f"offset-{offset}")
                entry["prefix"] = _prefix(m.group(1), m.group(2))
    return filters


def parse_tc(machine, host, interface, qdisc_txt, class_txt, filter_txt):
    root = re.search(r"qdisc (\S+) (\S+) root", qdisc_txt)
    if not root or root.group(1) != "htb":
        return []
    handle = root.group(2)
    # `default 0x20` is hexadecimal: class 1:20 in this lab is minor 0x20 = 32
    # decimal, and reading it as 20 would designate a class that does not exist.
    default = re.search(r"default (\S+)", qdisc_txt)
    default_minor = str(int(default.group(1), 16)) if default else None

    classes = parse_classes(class_txt)
    filters = parse_filters(filter_txt)

    # The circuit: the root class, shared by every rule on this interface. Its own
    # ceil is read too -- on a root the two are usually equal, and it is exactly
    # that "usually" which made the value look redundant and kept it out of the
    # graph. A circuit whose ceiling is moved without its rate is the same blind
    # spot one level up.
    root_class = next((c for c in classes.values() if c["parent"] is None), None)
    circuit = (root_class or {}).get("rate") or "N/A"
    circuit_ceiling = (root_class or {}).get("ceil") or "N/A"

    rows = []
    for classid, info in sorted(classes.items()):
        if info["parent"] is None:
            continue  # the circuit itself is not a policy rule
        minor = classid.split(":")[1]
        match = filters.get(classid)
        is_default = default_minor is not None and int(minor, 16) == int(default_minor)
        rows.append({
            "firewall_name":    machine,
            "host_ip":          host,
            "interface":        interface,
            "shaping_rate":     circuit,
            "shaping_ceiling":  circuit_ceiling,
            "scheduler_map":    handle,
            "forwarding_class": classid,
            "queue_number":     minor,
            "interface_unit":   "N/A",
            "scheduler_name":   classid,
            "transmit_rate":    info["rate"] or "N/A",
            # The class ceiling. `tc` always prints one, but a platform that does
            # not is reported as unknown rather than defaulted to the rate: "no
            # ceiling configured" and "ceiling equal to the rate" restore
            # differently, and HTB only makes them look alike.
            "ceiling_rate":     info["ceil"] or "N/A",
            "priority":         info["prio"] or "N/A",
            # The DSCP the u32 filter matches on, when it matches on one.
            "dscp":             (match or {}).get("dscp") or "N/A",
            "application":      "N/A",
            # New column: what the u32 filter matches on. "default" for the class
            # the qdisc sends everything else to — it has no filter of its own,
            # and calling that "no criterion" would lose the distinction between
            # a catch-all and an unclassified rule.
            "source_prefix":    match["prefix"] if match and match["direction"] == "source"
                                else ("default" if is_default else "N/A"),
            # The band of the filter above, absent for the default class (which
            # has no filter) and for a class no filter feeds.
            "filter_preference": match["preference"] if match else "N/A",
        })
    return rows


def parse_tc_all(json_data):
    """Every shaped interface of the node, one row per HTB leaf class.

    An interface with no HTB root returns nothing: `noqueue` is the absence of a
    policy, not a policy with no rule.
    """
    machine = json_data.get("machine", "Unknown")
    host = json_data.get("host", "N/A")
    rows = []
    for iface, cmds in (json_data.get("data", {}).get("interfaces") or {}).items():
        rows.extend(parse_tc(machine, host, iface,
                             cmds.get("qdisc", ""), cmds.get("class", ""),
                             cmds.get("filter", "")))
    return rows


def parse(device):
    """Uniform entry point of the `cos` domain (see src/parser/README.md)."""
    return parse_tc_all(device.content)
