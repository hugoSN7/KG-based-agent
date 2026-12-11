"""Interface addresses: the baseV2 facts `address_reconcile` turns into native seats.

baseV2 has no address individual. An L3 interface states the address it holds as the
literal `:interfaceAddress "a.b.c.d/len"` and the subnet that address sits in as
`:interfaceInSubnet :Subnet_...`, whose `:subnetPrefix` restates the address's network.
An address therefore has no per-individual emitter: `address_reconcile` projects both
complete graphs onto native address members (device, interface, subinterface, cidr) and
emits the transitions, on live evidence. The base ontology's `:L3Address` emitter that
lived here is gone with the class.
"""
from __future__ import annotations

#: The individual that carries an address: an address is a fact of its interface.
CLASS = ":L3Interface"
#: The address, as `a.b.c.d/len` (or an IPv6 interface address).
HAS_ADDRESS = ":interfaceAddress"
#: The subnet the address sits in. Derived: its prefix restates the address's network.
IN_SUBNET = ":interfaceInSubnet"
#: A subnet's prefix.
SUBNET_PREFIX = ":subnetPrefix"

__all__ = ["CLASS", "HAS_ADDRESS", "IN_SUBNET", "SUBNET_PREFIX"]
