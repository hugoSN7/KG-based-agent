"""How the KG's literals are interpreted: the datatype map of the translation.

OWL gives a literal its value through the lexical-to-value mapping of its
datatype. The KG stores most network values as plain strings, so the
translation states their mapping explicitly, here and nowhere else:

=========================  ==========================  =============================
data property              lexical form                value in the theory
=========================  ==========================  =============================
hasIpValue, ip_address,    dotted quad                 32-bit bit-vector
dhcp_range_low/high,
dhcp_dns_server
addr_prefix                CIDR, bare host, any        interval [low, high] of BV32
port_spec                  "80", "1024-65535"          interval [low, high] of Int
fw_flow, nat_protocol      tcp, udp, icmp, tcp_udp,    IANA protocol number(s),
                           any, other IANA names       or "any"
fw_action, ruleset/zone    accept|permit, drop|deny|   accept | drop | other
DefaultAction              reject, anything else
=========================  ==========================  =============================

Two values live only in ``rdfs:label``, an annotation OWL gives no semantics:
the prefix of a ``Subnet`` and the kind of a ``NATAction`` ("masquerade"). They
are interpreted as well and reported (KG_LABEL_INTERPRETED). Every other data
property keeps its XSD value (integer, boolean or string). A literal that its
interpretation cannot read is reported (KG_UNINTERPRETED_LITERAL) and left out
of the theory.
"""

from __future__ import annotations

import ipaddress
import socket
from dataclasses import dataclass

from rdflib import Literal
from rdflib.namespace import XSD

FULL_SPACE = (0, (1 << 32) - 1, 0)
ACTIONS = ("accept", "drop", "other")
ACCEPT_ACTIONS = {"accept", "permit"}
DROP_ACTIONS = {"drop", "deny", "reject"}
PROTO_IDS = {"icmp": 1, "tcp": 6, "udp": 17}
PROTO_NAMES = {value: key for key, value in PROTO_IDS.items()}
ANY_TEXTS = {"", "any"}


@dataclass(frozen=True)
class Interpretation:
    kind: str  # ipv4 | prefix | port_range | protocol | action | text
    symbol: str  # name of the interpreted relation in the theory

    @property
    def any_symbol(self) -> str:
        """For protocols: the unary relation of the values that mean "any"."""
        return self.symbol.rsplit("_proto", 1)[0] + "_any"


# Data property (local name) -> interpretation of its literals.
INTERPRETATIONS: dict[str, Interpretation] = {
    "hasIpValue": Interpretation("ipv4", "hasIpValue_ipv4"),
    "ip_address": Interpretation("ipv4", "ip_address_ipv4"),
    "dhcp_range_low": Interpretation("ipv4", "dhcp_range_low_ipv4"),
    "dhcp_range_high": Interpretation("ipv4", "dhcp_range_high_ipv4"),
    "dhcp_dns_server": Interpretation("ipv4", "dhcp_dns_server_ipv4"),
    "addr_prefix": Interpretation("prefix", "addr_prefix_range"),
    "port_spec": Interpretation("port_range", "port_spec_range"),
    "fw_flow": Interpretation("protocol", "fw_flow_proto"),
    "nat_protocol": Interpretation("protocol", "nat_protocol_proto"),
    "fw_action": Interpretation("action", "fw_action_value"),
    "rulesetDefaultAction": Interpretation("action", "rulesetDefaultAction_value"),
    "zoneDefaultAction": Interpretation("action", "zoneDefaultAction_value"),
}

# Class (local name) -> interpretation of the rdfs:label of its members.
LABEL_INTERPRETATIONS: dict[str, Interpretation] = {
    "Subnet": Interpretation("prefix", "subnetPrefix"),
    "NATAction": Interpretation("text", "natActionLabel"),
}

_INT_TYPES = {
    XSD.integer, XSD.int, XSD.long, XSD.short, XSD.byte, XSD.nonNegativeInteger, XSD.positiveInteger,
    XSD.nonPositiveInteger, XSD.negativeInteger, XSD.unsignedInt, XSD.unsignedLong, XSD.unsignedShort,
    XSD.unsignedByte,
}


def literal_sort(datatype: object) -> str:
    """The theory sort of a data property from its declared range."""
    if datatype in _INT_TYPES:
        return "int"
    if datatype == XSD.boolean:
        return "bool"
    return "string"


def coerce(literal: Literal, sort: str) -> object | None:
    """The value of ``literal`` in ``sort``, or None when its lexical form does
    not belong to it (a plain "10" is read as the integer 10 when the property's
    range is an integer type)."""
    text = str(literal).strip()
    if sort == "int":
        try:
            return int(text)
        except ValueError:
            return None
    if sort == "bool":
        lowered = text.lower()
        if lowered in ("true", "1"):
            return True
        if lowered in ("false", "0"):
            return False
        return None
    return str(literal)


def normalize_action(value: str | None) -> str | None:
    """accept | drop for a known firewall action, None otherwise."""
    if not value:
        return None
    text = str(value).strip().lower()
    if text in ACCEPT_ACTIONS:
        return "accept"
    if text in DROP_ACTIONS:
        return "drop"
    return None


def action_value(text: str) -> str:
    return normalize_action(text) or "other"


def parse_port_spec(spec: object) -> int | tuple[int, int] | str | None:
    """A port_spec ("80", "1024-65535") as a match value: an int, an inclusive
    (low, high) range, "any" for every port, or None when unreadable."""
    rng = parse_port_range(spec)
    if rng is None:
        return None
    low, high = rng
    if (low, high) == (0, 65535):
        return "any"
    return low if low == high else (low, high)


def parse_port_range(spec: object) -> tuple[int, int] | None:
    text = str(spec).strip() if spec is not None else ""
    try:
        low, high = (int(part) for part in text.split("-", 1)) if "-" in text else (int(text),) * 2
    except ValueError:
        return None
    if not 0 <= low <= high <= 65535:
        return None
    return low, high


def parse_ipv4(text: object) -> int | None:
    try:
        address = ipaddress.ip_address(str(text).strip())
    except ValueError:
        return None
    return int(address) if address.version == 4 else None


def parse_prefix(text: object) -> tuple[int, int, int] | None:
    """(low, high, length) of a CIDR, a bare host (/32) or "any" (0.0.0.0/0)."""
    value = str(text).strip()
    if value.lower() in ANY_TEXTS:
        return FULL_SPACE
    try:
        network = ipaddress.ip_network(value, strict=False)
    except ValueError:
        return None
    if network.version != 4:
        return None
    return int(network.network_address), int(network.broadcast_address), network.prefixlen


def parse_protocols(text: object) -> list[int] | str | None:
    """IANA numbers of a flow value, "any", or None when unknown."""
    value = str(text).strip().lower()
    if value in ANY_TEXTS:
        return "any"
    if value == "tcp_udp":
        return [PROTO_IDS["tcp"], PROTO_IDS["udp"]]
    if value in PROTO_IDS:
        return [PROTO_IDS[value]]
    try:
        return [socket.getprotobyname(value)]
    except OSError:
        return None


def interpret(kind: str, literal: object) -> list[tuple] | None:
    """The interpreted tuples of one literal (several for tcp_udp), None when unreadable."""
    if kind == "ipv4":
        value = parse_ipv4(literal)
        return None if value is None else [(value,)]
    if kind == "prefix":
        value = parse_prefix(literal)
        return None if value is None else [value]
    if kind == "port_range":
        value = parse_port_range(literal)
        return None if value is None else [value]
    if kind == "protocol":
        value = parse_protocols(literal)
        if value is None:
            return None
        return [("any",)] if value == "any" else [(n,) for n in value]
    if kind == "action":
        return [(action_value(str(literal)),)]
    if kind == "text":
        return [(str(literal).strip().lower(),)]
    raise ValueError(f"unknown interpretation kind {kind}")


def ip_text(value: int) -> str:
    return str(ipaddress.ip_address(value))


def prefix_text(low: int, high: int) -> str:
    """CIDR text of an interval when it is one, else "low-high"."""
    size = high - low + 1
    if size > 0 and size & (size - 1) == 0 and low % size == 0:
        return f"{ip_text(low)}/{32 - size.bit_length() + 1}"
    return f"{ip_text(low)}-{ip_text(high)}"
