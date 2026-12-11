"""Reconcile VyOS DHCP pools by their native seats.

A :DHCPPool is one `service dhcp-server shared-network-name <P> subnet <S>` node
and its :DHCPStaticMapping reservations are that node's `static-mapping` children.
The seat is (device, pool, subnet); the value is what the graph states on it: the
gateway, the resolvers, the domain and search list, the subnet-id and lease, and
the reservations.  The :DHCPService and :DNSService individuals the generator
derives from the pools are consequences: a service that lost a pool or a resolver
changed nothing of its own, and is claimed here so the generic audit does not
refuse the repair for a fact nobody writes.

Judged on fresh configured evidence like a firewall ruleset: a seat absent from
the evidence is unknown and refuses; a removal needs the complete subtree for its
rollback; an addition needs a proven vacancy.  Only VyOS is written: the DHCP
parsers read VyOS and SR Linux, but the lab's server is the firewall and the SR
Linux dialect has not been exercised on a device.
"""
from __future__ import annotations

import ipaddress

from collections import defaultdict
import re
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Any

from rdflib import RDF, RDFS, Literal, URIRef

from .backends import backend_for
from .context import GraphContext, _expand, _short
from .firewall_evidence import (_MISSING, _UNKNOWN, _field, _flatten, _keyed,
                                _path, _without_keys)
from .firewall_reconcile import VYOS_KINDS, _set_native_leaves
from .model import (Change, ChangeKind, Delta, NativeCommit, NativeMutation,
                    NativeSeat, Unrepresentable)
from .order import DHCP_LISTEN_RELEASE, SERVICES
from .registry import RDFS_LABEL

POOL_CLASS = ":DHCPPool"
SERVICE_CLASS = ":DHCPService"
MAPPING_CLASS = ":DHCPStaticMapping"
DNS_CLASS = ":DNSService"
MANAGES_POOL = ":managesPool"
MANAGES_SUBNET = ":managesSubnet"
GATEWAY = ":assignsDefaultGateway"
DNS_SERVER = ":dhcp_dns_server"
DOMAIN_NAME = ":dhcp_domain_name"
SUBNET_ID = ":dhcp_subnet_id"
LEASE = ":dhcp_lease_seconds"
DOMAIN_SEARCH = ":dhcp_domain_search"
RANGE_LOW = ":dhcp_range_low"
RANGE_HIGH = ":dhcp_range_high"
MAPPING_IN_POOL = ":mappingInPool"
RESERVES_ADDRESS = ":reservesAddress"
RESERVES_MAC = ":reservesForMac"
RESOLUTION_BY = ":domainResolutionBy"
RUNS_SERVICE = ":runsNetworkService"
LISTENS_ON = ":listensOn"

#: Predicates of the derived service individuals a pool change may move.
_SERVICE_CONSEQUENCES = frozenset({MANAGES_POOL, RESOLUTION_BY, ":factKind", RDFS_LABEL})


@dataclass(frozen=True, order=True)
class PoolSeat:
    target: str
    pool: str
    subnet: str


#: A host name as RFC 1123 has it: letters, digits and hyphens, in labels separated by
#: dots, each starting and ending with a letter or a digit. The name a reservation is
#: filed under on the device is one: VyOS refuses anything else ("Invalid static mapping
#: hostname"), which E16 kg_layer met in dhcp_provisioning.m1 with `GUEST1_Guest1` --
#: five commands sent and refused by the device, where the graph could have said why.
_HOST_LABEL = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
_HOST_NAME = re.compile(rf"{_HOST_LABEL}(?:\.{_HOST_LABEL})*")


@dataclass(frozen=True, order=True)
class Reservation:
    host: str
    mac: str
    address: str


@dataclass(frozen=True)
class PoolValue:
    gateway: str | None
    name_servers: tuple[str, ...]
    domain_name: str | None
    subnet_id: str | None
    lease: str | None
    domain_search: tuple[str, ...]
    reservations: tuple[Reservation, ...]


@dataclass(frozen=True)
class PoolNativeValue:
    """The configured subnet as the device holds it, and its complete leaves."""

    value: PoolValue
    leaves: tuple
    #: Other subnets under the same shared-network-name: a whole-network delete
    #: would take them too, so the reconciler deletes the subnet alone then.
    sibling_subnets: tuple[str, ...]
    #: The shared-network-name node's own leaves -- authoritative, description,
    #: ping-check, network-level options.  They hang above the subnet, so a
    #: whole-network delete destroys them and no subnet leaf brings them back.
    network_leaves: tuple = ()


@dataclass(frozen=True)
class DHCPNativeEvidence:
    """A key mapped to None proves the subnet is vacant; a missing key is unknown."""

    pools: Mapping[PoolSeat, PoolNativeValue | None] = field(default_factory=dict)
    #: device -> the addresses `service dhcp-server listen-address` holds, in the
    #: order the device lists them.  An empty tuple proves the server listens
    #: nowhere; a missing key is unknown and refuses rather than assumes.
    listen: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    #: (device, shared-network-name) pairs the device already holds.  A vacant seat
    #: whose network is listed here is a free subnet under a network that is not
    #: ours: creating it must not hand the whole network to the rollback.
    networks: frozenset[tuple[str, str]] = frozenset()


@dataclass(frozen=True)
class PoolRecord:
    owner: str
    seat: PoolSeat
    value: PoolValue
    #: The pool and its reservations: every individual whose facts the seat carries.
    owners: frozenset[str]


@dataclass
class DHCPReconciliation:
    handled: set[str]
    mutations: list[NativeMutation]
    commits: list[NativeCommit]
    unrepresentable: list[Unrepresentable]


# --- projection --------------------------------------------------------------------

def _literals(ctx: GraphContext, iri: str, predicate: str) -> tuple[str, ...]:
    return tuple(sorted(str(value) for value in ctx.graph.objects(_expand(iri), _expand(predicate))
                        if isinstance(value, Literal) and str(value).upper() != "N/A"))


def _one_literal(ctx: GraphContext, iri: str, predicate: str) -> str | None:
    values = _literals(ctx, iri, predicate)
    if len(values) > 1:
        raise ValueError(f"{iri} states {len(values)} {predicate} values")
    return values[0] if values else None


def _listen_services(ctx: GraphContext) -> dict[str, str]:
    """device -> its one :DHCPService individual, for the devices that have one."""
    services: dict[str, str] = {}
    for node in ctx.graph.subjects(RDF.type, URIRef(str(_expand(SERVICE_CLASS)))):
        iri = _short(str(node))
        target = ctx.device_of(iri)
        if target is None:
            continue
        if services.setdefault(target, iri) != iri:
            raise ValueError(
                f"{target} runs {services[target]} and {iri}; one device states two "
                "DHCP services and the listen addresses of neither can be placed")
    return services


def _listen_targets(ctx: GraphContext) -> set[str]:
    try:
        return set(_listen_services(ctx))
    except ValueError:
        # The reconciler files this by name per touched individual; the evidence
        # stage must not raise past the apply boundary.
        return set()


def _listen_addresses(ctx: GraphContext, service: str) -> tuple[str, ...]:
    """The addresses :listensOn states: baseV2 writes each as the address literal.

    Not `_literals`: an object that is not an address is refused by the caller rather
    than dropped, since a silently shorter set would delete a live address.
    """
    addresses: list[str] = []
    for node in ctx.graph.objects(_expand(service), _expand(LISTENS_ON)):
        if not isinstance(node, Literal):
            raise ValueError(
                f"{service} points :listensOn at {_short(str(node))}; the predicate "
                "states an address literal")
        value = str(node)
        try:
            ipaddress.ip_address(value)
        except ValueError:
            raise ValueError(f"{service} listens on {value!r}, which is not an address")
        addresses.append(value)
    return tuple(sorted(set(addresses)))


def _listen_addresses_moved(ctx_before: GraphContext, ctx_after: GraphContext,
                            service: str) -> bool:
    """Whether what this service listens on differs between the two graphs.

    Compared on the resolved addresses rather than on the predicate, so a value
    re-spelled without moving does not arm the seat. A shape either side cannot resolve
    counts as moved, so the seat refuses it by name rather than skipping it silently.
    """
    try:
        return _listen_addresses(ctx_before, service) != _listen_addresses(ctx_after, service)
    except ValueError:
        return True


def _device_owns_address(ctx: GraphContext, target: str, address: str) -> bool:
    """Does this device carry `address` on an interface of its own, per the graph?

    VyOS refuses the entire `service dhcp-server` subtree when a listen-address is
    not configured on one of the device's own interfaces: measured on the lab, where
    `set service dhcp-server listen-address 10.9.9.9` discarded the candidate with
    "[[service dhcp-server]] failed". A listen address written blind therefore does
    not fail alone -- it takes every pool repair batched with it. This is the check
    kg2network had nowhere before.
    """
    for iri, value in ctx.interface_addresses():
        if value.split("/", 1)[0] != address:
            continue
        try:
            owner = ctx.device_of(iri)
        except ValueError:
            # An address two devices claim proves nothing about this one.
            continue
        # Read after the call, not before: `device_of` is what records the inference,
        # so a set captured ahead of the loop is always one answer behind.
        if iri in ctx.inferred_devices:
            # `device_of` answers from the IRI's naming convention when no relation
            # reaches a device. That is a spelling, not an attachment: an interface
            # named for a device but managed by none would satisfy exactly the check
            # this function exists to make, and VyOS would then discard the
            # dhcp-server subtree the graph said was safe. Only a relational path counts.
            continue
        if owner == target:
            return True
    return False


def _one_object(ctx: GraphContext, iri: str, predicate: str) -> str | None:
    values = tuple(ctx.graph.objects(_expand(iri), _expand(predicate)))
    if len(values) > 1:
        raise ValueError(f"{iri} states {len(values)} {predicate} objects")
    return _short(str(values[0])) if values else None


def _project(ctx: GraphContext) -> dict[str, PoolRecord]:
    records: dict[str, PoolRecord] = {}
    for node in ctx.graph.subjects(RDF.type, URIRef(str(_expand(POOL_CLASS)))):
        iri = _short(node)
        target = ctx.device_of(iri)
        label = ctx.graph.value(node, RDFS.label)
        subnet_iri = _one_object(ctx, iri, MANAGES_SUBNET)
        subnet = ctx.subnet_value(subnet_iri) if subnet_iri else None
        if target is None or not label or not subnet:
            # Without a device, a name and a subnet there is no native node to
            # address; the audit refuses the individual by class as before.
            continue
        # baseV2 states the gateway, and a reservation its address, as the literal.
        gateway = _one_literal(ctx, iri, GATEWAY)
        reservations: list[Reservation] = []
        owners = {iri}
        for mapping in ctx.graph.subjects(_expand(MAPPING_IN_POOL), node):
            mapping_iri = _short(mapping)
            host = ctx.graph.value(mapping, RDFS.label)
            mac_iri = _one_object(ctx, mapping_iri, RESERVES_MAC)
            mac = ctx.address_value(mac_iri) if mac_iri else None
            address = _one_literal(ctx, mapping_iri, RESERVES_ADDRESS)
            if not host or not mac or not address:
                raise ValueError(
                    f"{mapping_iri} is a reservation without a host, a MAC or an address")
            if len(str(host)) > 253 or _HOST_NAME.fullmatch(str(host)) is None:
                raise ValueError(
                    f"{mapping_iri} is named {str(host)!r}, which is not a host name a "
                    "DHCP reservation can carry: letters, digits and hyphens, in labels "
                    "separated by dots, each starting and ending with a letter or a digit")
            reservations.append(Reservation(str(host), mac, address))
            owners.add(mapping_iri)
            # The reservation is the only source the graph has for a client's MAC
            # individual; it comes and goes with it.
            owners.add(mac_iri)
        records[iri] = PoolRecord(
            owner=iri,
            seat=PoolSeat(target, str(label), subnet),
            value=PoolValue(
                gateway=gateway,
                name_servers=_literals(ctx, iri, DNS_SERVER),
                domain_name=_one_literal(ctx, iri, DOMAIN_NAME),
                subnet_id=_one_literal(ctx, iri, SUBNET_ID),
                lease=_one_literal(ctx, iri, LEASE),
                domain_search=_literals(ctx, iri, DOMAIN_SEARCH),
                reservations=tuple(sorted(reservations)),
            ),
            owners=frozenset(owners),
        )
    return records


# --- native evidence ---------------------------------------------------------------

def _vyos_root(source: Any) -> Any:
    if not isinstance(source, Mapping):
        return _UNKNOWN
    service = _field(source, "service")
    if service is not _MISSING:
        return source if service is not _UNKNOWN else _UNKNOWN
    data = _field(source, "data")
    if isinstance(data, Mapping):
        return data
    if data is _UNKNOWN:
        return _UNKNOWN
    return source


def _values(node: Any) -> tuple[str, ...] | object:
    """Repeated leaves in the order the device lists them.

    `name-server` and `domain-search` are ordered VyOS multi-value nodes: the first
    name-server is the preferred resolver and the search list is tried in order.
    Sorting here would lose the only order this compiler can observe, and a rollback
    would reissue the option with a preference the device never had.
    """
    if node is _MISSING:
        return ()
    if node is _UNKNOWN:
        return _UNKNOWN
    if isinstance(node, list):
        if any(isinstance(item, (Mapping, list)) for item in node):
            return _UNKNOWN
        return tuple(str(item) for item in node)
    if isinstance(node, (str, int, float)):
        return (str(node),)
    return _UNKNOWN


def _scalar_of(node: Any) -> str | None | object:
    values = _values(node)
    if values is _UNKNOWN:
        return _UNKNOWN
    if not values:
        return None
    return values[0] if len(values) == 1 else _UNKNOWN


def _parse_pool(source: Any, seat: PoolSeat):
    """The configured subnet, and whether its shared-network-name is on the device.

    The two vacancies are not the same fact.  A subnet missing under a network that
    is already configured was never ours to create the network for, so an addition
    there owes the rollback only the subnet; a missing network is created whole by
    the forward and goes whole on the way back.
    """
    root = _vyos_root(source)
    if root is _UNKNOWN:
        return _UNKNOWN, False
    networks = _path(root, "service", "dhcp-server", "shared-network-name")
    network = _keyed(networks, seat.pool, ("shared-network-name", "tagnode"))
    if network is _MISSING:
        return None, False
    if network is _UNKNOWN or not isinstance(network, Mapping):
        return _UNKNOWN, False
    network_leaves = _flatten(
        _without_keys(network, {"subnet", "shared-network-name", "tagnode"}))
    if network_leaves is None:
        return _UNKNOWN, True
    subnets = _field(network, "subnet")
    subnet = _keyed(subnets, seat.subnet, ("subnet", "tagnode"))
    if subnet is _MISSING:
        return None, True
    if subnet is _UNKNOWN or not isinstance(subnet, Mapping):
        return _UNKNOWN, True
    siblings: list[str] = []
    if isinstance(subnets, Mapping):
        siblings = [str(key).split(":", 1)[-1] for key in subnets
                    if str(key).split(":", 1)[-1] != seat.subnet]
    elif isinstance(subnets, list):
        for entry in subnets:
            if not isinstance(entry, Mapping):
                return _UNKNOWN, True
            identity = _field(entry, "subnet")
            if identity in (_MISSING, _UNKNOWN):
                return _UNKNOWN, True
            if str(identity) != seat.subnet:
                siblings.append(str(identity))
    leaves = _flatten(_without_keys(subnet, {"subnet", "tagnode"}))
    if leaves is None:
        return _UNKNOWN, True
    option = _field(subnet, "option")
    option = {} if option is _MISSING else option
    if not isinstance(option, Mapping):
        return _UNKNOWN, True
    gateway = _scalar_of(_field(option, "default-router"))
    name_servers = _values(_field(option, "name-server"))
    domain_name = _scalar_of(_field(option, "domain-name"))
    domain_search = _values(_field(option, "domain-search"))
    subnet_id = _scalar_of(_field(subnet, "subnet-id"))
    lease = _scalar_of(_field(subnet, "lease"))
    mappings = _field(subnet, "static-mapping")
    reservations: list[Reservation] = []
    if mappings not in (_MISSING,):
        if not isinstance(mappings, Mapping):
            return _UNKNOWN, True
        for host, body in mappings.items():
            if not isinstance(body, Mapping):
                return _UNKNOWN, True
            mac = _scalar_of(_field(body, "mac"))
            address = _scalar_of(_field(body, "ip-address"))
            if mac in (None, _UNKNOWN) or address in (None, _UNKNOWN):
                return _UNKNOWN, True
            reservations.append(Reservation(str(host).split(":", 1)[-1], str(mac), str(address)))
    fields = (gateway, name_servers, domain_name, domain_search, subnet_id, lease)
    if any(value is _UNKNOWN for value in fields):
        return _UNKNOWN, True
    return PoolNativeValue(
        value=PoolValue(
            gateway=gateway, name_servers=name_servers, domain_name=domain_name,
            subnet_id=subnet_id, lease=lease, domain_search=domain_search,
            reservations=tuple(sorted(reservations))),
        leaves=leaves,
        sibling_subnets=tuple(sorted(siblings)),
        network_leaves=network_leaves,
    ), True


def dhcp_native_evidence(
        device_data: Mapping[str, Any] | None,
        ctx_before: GraphContext,
        ctx_after: GraphContext) -> DHCPNativeEvidence:
    """The configured subnet behind every pool seat either graph names, on VyOS."""
    try:
        seats = {record.seat for record in _project(ctx_before).values()}
        seats.update(record.seat for record in _project(ctx_after).values())
    except ValueError:
        # reconcile_dhcp runs the same projection under a guard and files a named
        # Unrepresentable per touched individual.  Raising out of the evidence stage
        # instead would replace that structured refusal with a bare exception at the
        # apply boundary, where only the episode's generic error handler sees it.
        return DHCPNativeEvidence()
    pools: dict[PoolSeat, PoolNativeValue | None] = {}
    networks: set[tuple[str, str]] = set()
    listen: dict[str, tuple[str, ...]] = {}
    for seat in sorted(seats):
        kinds = {ctx_before.kind_of(seat.target), ctx_after.kind_of(seat.target)}
        if kinds - VYOS_KINDS:
            continue
        record = (device_data or {}).get(seat.target)
        if not isinstance(record, Mapping) or record.get("ok") is False \
                or (record.get("kind") is not None and record.get("kind") not in VYOS_KINDS) \
                or not isinstance(record.get("running"), Mapping):
            continue
        observed, network_present = _parse_pool(record["running"], seat)
        if observed is not _UNKNOWN:
            pools[seat] = observed
            if network_present:
                networks.add((seat.target, seat.pool))
    for target in sorted(_listen_targets(ctx_before) | _listen_targets(ctx_after)):
        kinds = {ctx_before.kind_of(target), ctx_after.kind_of(target)}
        if kinds - VYOS_KINDS:
            continue
        record = (device_data or {}).get(target)
        if not isinstance(record, Mapping) or record.get("ok") is False \
                or (record.get("kind") is not None and record.get("kind") not in VYOS_KINDS) \
                or not isinstance(record.get("running"), Mapping):
            continue
        root = _vyos_root(record["running"])
        if root is _UNKNOWN:
            continue
        server = _field(_field(root, "service"), "dhcp-server")
        if server is _UNKNOWN:
            continue
        if server is _MISSING:
            # No dhcp-server node at all: the server listens nowhere, which is a
            # fact, not an unread device.
            listen[target] = ()
            continue
        # `_values`, not `_scalar_of`: one address is a bare string and several are
        # a list, and this lab holds two.  Reading it as a scalar would answer
        # _UNKNOWN on every real server and refuse the seat forever.
        observed = _values(_field(server, "listen-address"))
        if observed is _UNKNOWN:
            continue
        listen[target] = observed
    return DHCPNativeEvidence(pools=pools, networks=frozenset(networks), listen=listen)


# --- reconciliation ----------------------------------------------------------------

_FIELDS = ("gateway", "name_servers", "domain_name", "subnet_id", "lease",
           "domain_search", "reservations")

#: Fields whose VyOS node keeps the order it was set in.  The graph states them as
#: an unordered set of literals, so graph and device are compared set-wise and the
#: device's own order is what a rollback replays.
_ORDERED_FIELDS = frozenset({"name_servers", "domain_search"})

#: The leaf paths those fields occupy under the subnet node.
_ORDERED_PATHS = {("option", "name-server"): "name_servers",
                  ("option", "domain-search"): "domain_search"}


def _comparable(value: PoolValue) -> PoolValue:
    """The value with its ordered options sorted, for a graph/device comparison."""
    return replace(value, name_servers=tuple(sorted(value.name_servers)),
                   domain_search=tuple(sorted(value.domain_search)))


def _ordered_leaves(native: PoolNativeValue) -> tuple:
    """The observed leaves with the ordered options back in the device's order.

    `_flatten` sorts repeated leaves, which is right for a set-valued node and wrong
    for these two; the parsed value kept the order the device listed.
    """
    leaves: list = []
    replayed: set[tuple[str, ...]] = set()
    for path, value in native.leaves:
        name = _ORDERED_PATHS.get(path)
        if name is None:
            leaves.append((path, value))
        elif path not in replayed:
            replayed.add(path)
            leaves.extend((path, item) for item in getattr(native.value, name))
    return tuple(leaves)


def _creation_lines(backend, seat: PoolSeat, value: PoolValue) -> tuple[str, ...]:
    if value.subnet_id is None:
        raise ValueError(
            f"pool {seat.pool} subnet {seat.subnet} states no :dhcp_subnet_id; VyOS "
            "refuses a subnet without a subnet-id, so the pool cannot be created")
    if not value.reservations:
        raise ValueError(
            f"pool {seat.pool} subnet {seat.subnet} states no reservation and this "
            "compiler writes no range; a pool that hands out nothing is not created")
    lines = [backend.dhcp_pool_leaf(pool=seat.pool, subnet=seat.subnet,
                                    path=("subnet-id", value.subnet_id))]
    if value.gateway:
        lines.append(backend.dhcp_pool_option(pool=seat.pool, subnet=seat.subnet,
                                              option="default-router", value=value.gateway))
    # A proven-vacant seat has no device order to replay, and the graph states these
    # as an unordered set of literals; the creation writes them sorted and says so,
    # rather than pretending to know which resolver was preferred.
    for server in value.name_servers:
        lines.append(backend.dhcp_pool_option(pool=seat.pool, subnet=seat.subnet,
                                              option="name-server", value=server))
    if value.domain_name:
        lines.append(backend.dhcp_pool_option(pool=seat.pool, subnet=seat.subnet,
                                              option="domain-name", value=value.domain_name))
    for domain in value.domain_search:
        lines.append(backend.dhcp_pool_option(pool=seat.pool, subnet=seat.subnet,
                                              option="domain-search", value=domain))
    if value.lease:
        lines.append(backend.dhcp_pool_leaf(pool=seat.pool, subnet=seat.subnet,
                                            path=("lease", value.lease)))
    for reservation in value.reservations:
        lines.append(backend.dhcp_pool_leaf(
            pool=seat.pool, subnet=seat.subnet,
            path=("static-mapping", reservation.host, "mac", reservation.mac)))
        lines.append(backend.dhcp_pool_leaf(
            pool=seat.pool, subnet=seat.subnet,
            path=("static-mapping", reservation.host, "ip-address", reservation.address)))
    return tuple(lines)


def _option_transition(backend, seat: PoolSeat, option: str,
                       old: tuple[str, ...], new: tuple[str, ...]) -> tuple[str, ...]:
    """Replace a multi-valued option: delete the node, then set every new value.

    `name-server` and `domain-search` are multi-value nodes; adding beside the
    old value would keep it, so the option is replaced, not extended.
    """
    lines: list[str] = []
    if old:
        lines.append(backend.delete_dhcp_pool_option(pool=seat.pool, subnet=seat.subnet,
                                                     option=option))
    for value in new:
        lines.append(backend.dhcp_pool_option(pool=seat.pool, subnet=seat.subnet,
                                              option=option, value=value))
    return tuple(lines)


def _scalar_transition(backend, seat: PoolSeat, option: str,
                       new: str | None, *, leaf: bool = False) -> tuple[str, ...]:
    if new is None:
        if leaf:
            return (backend.delete_dhcp_pool_leaf(pool=seat.pool, subnet=seat.subnet,
                                                  path=(option,)),)
        return (backend.delete_dhcp_pool_option(pool=seat.pool, subnet=seat.subnet,
                                                option=option),)
    if leaf:
        return (backend.dhcp_pool_leaf(pool=seat.pool, subnet=seat.subnet,
                                       path=(option, new)),)
    return (backend.dhcp_pool_option(pool=seat.pool, subnet=seat.subnet,
                                     option=option, value=new),)


def _reservation_transition(backend, seat: PoolSeat, old: tuple[Reservation, ...],
                            new: tuple[Reservation, ...]) -> tuple[str, ...]:
    lines: list[str] = []
    old_by_host = {item.host: item for item in old}
    new_by_host = {item.host: item for item in new}
    for host in sorted(set(old_by_host) - set(new_by_host)):
        lines.append(backend.delete_dhcp_pool_leaf(
            pool=seat.pool, subnet=seat.subnet, path=("static-mapping", host)))
    for host in sorted(new_by_host):
        target = new_by_host[host]
        if old_by_host.get(host) == target:
            continue
        lines.append(backend.dhcp_pool_leaf(
            pool=seat.pool, subnet=seat.subnet,
            path=("static-mapping", host, "mac", target.mac)))
        lines.append(backend.dhcp_pool_leaf(
            pool=seat.pool, subnet=seat.subnet,
            path=("static-mapping", host, "ip-address", target.address)))
    return tuple(lines)


def _field_mutation(backend, seat: PoolSeat, name: str, old: PoolValue,
                    new: PoolValue, observed: PoolValue, owners: frozenset[str]
                    ) -> NativeMutation:
    before, after = getattr(old, name), getattr(new, name)
    seen = getattr(observed, name)
    matched = (sorted(seen) == sorted(before) if name in _ORDERED_FIELDS
               else seen == before)
    if not matched:
        raise ValueError(
            f"device differs from the source graph on {name} of pool {seat.pool} "
            f"subnet {seat.subnet}: observed {seen!r}, graph {before!r}")
    if name == "gateway":
        forward = _scalar_transition(backend, seat, "default-router", after)
        rollback = _scalar_transition(backend, seat, "default-router", before)
    elif name == "domain_name":
        forward = _scalar_transition(backend, seat, "domain-name", after)
        rollback = _scalar_transition(backend, seat, "domain-name", before)
    elif name == "name_servers":
        # The rollback replays `seen`, not `before`: they hold the same addresses
        # -- checked above -- but only the device's tuple carries the preference
        # order, and the graph's is lexicographic.
        forward = _option_transition(backend, seat, "name-server", before, after)
        rollback = _option_transition(backend, seat, "name-server", after, seen)
    elif name == "domain_search":
        forward = _option_transition(backend, seat, "domain-search", before, after)
        rollback = _option_transition(backend, seat, "domain-search", after, seen)
    elif name == "lease":
        forward = _scalar_transition(backend, seat, "lease", after, leaf=True)
        rollback = _scalar_transition(backend, seat, "lease", before, leaf=True)
    elif name == "subnet_id":
        if after is None:
            raise ValueError(
                f"pool {seat.pool} subnet {seat.subnet} drops its subnet-id; VyOS "
                "refuses a subnet without one")
        forward = _scalar_transition(backend, seat, "subnet-id", after, leaf=True)
        rollback = _scalar_transition(backend, seat, "subnet-id", before, leaf=True)
    elif name == "reservations":
        forward = _reservation_transition(backend, seat, before, after)
        rollback = _reservation_transition(backend, seat, after, before)
    else:  # pragma: no cover - the field list above is closed
        raise ValueError(f"unknown pool field {name}")
    return NativeMutation(
        target=seat.target,
        seat=NativeSeat("dhcp-pool-option", (seat.pool, seat.subnet, name)),
        forward=forward,
        rollback=rollback,
        reason=f"{name} of DHCP pool {seat.pool} subnet {seat.subnet} differs from the target graph",
        order=SERVICES,
        provenance=owners,
    )


def _delete_lines(backend, seat: PoolSeat, native: PoolNativeValue) -> tuple[str, ...]:
    if native.sibling_subnets:
        return (backend.delete_dhcp_pool(pool=seat.pool, subnet=seat.subnet),)
    return (backend.delete_dhcp_pool(pool=seat.pool),)


def _restore_lines(backend, seat: PoolSeat, native: PoolNativeValue) -> tuple[str, ...]:
    lines = _set_native_leaves(backend.dhcp_pool_path(pool=seat.pool, subnet=seat.subnet),
                               _ordered_leaves(native))
    if native.sibling_subnets or not native.network_leaves:
        return lines
    # Without a sibling the forward deletes the whole shared-network-name, which
    # takes the network node's own leaves with it.  They sit above the subnet, so
    # the subnet's leaves cannot restore them; the rollback sets them back first,
    # the way the network was built.
    return _set_native_leaves(backend.dhcp_network_path(pool=seat.pool),
                              native.network_leaves) + lines


def _consequence_classes(subject) -> bool:
    return bool(subject.classes & {SERVICE_CLASS, DNS_CLASS})


def _closure_by_product(change: Change) -> bool:
    """Whether `diff` only pulled this individual in as the referrer of a changed one.

    The same test as `compile._unchanged_referrer`, which the generic audit applies to
    such a change and then ignores it; repeated here because compile imports this
    module."""
    return (change.kind is ChangeKind.MODIFIED
            and change.before is not None and change.after is not None
            and change.before.properties == change.after.properties)


def _dhcp_services(ctx: GraphContext) -> list[str]:
    """The graph's DHCP services a device runs, as `:<service> (<device>)`."""
    named = []
    for node in sorted(ctx.graph.subjects(RDF.type, URIRef(str(_expand(SERVICE_CLASS))))):
        service = _short(node)
        try:
            device = ctx.device_of(service)
        except ValueError:
            device = None
        if device:
            named.append(f"{service} ({device})")
    return named


def _pool_gaps(ctx: GraphContext, pool: str) -> list[str]:
    """What a pool lacks to be a native `shared-network-name <P> subnet <S>` node.

    The projection needs a device, a name and a subnet, and skips a pool missing any of
    them; this says which, in the graph's own terms, so the agent knows what to add.
    """
    node = _expand(pool)
    gaps = []
    try:
        device = ctx.device_of(pool)
    except ValueError as exc:
        gaps.append(str(exc))
        device = ""
    if device is None:
        services = _dhcp_services(ctx)
        gaps.append(
            "it reaches no device: a pool is written on the device that runs the DHCP "
            f"service managing it, so link it as <service> {MANAGES_POOL} {pool}"
            + (f" (the graph's DHCP services: {', '.join(services)})" if services
               else " (no device in the graph runs a DHCP service)"))
    if not ctx.graph.value(node, RDFS.label):
        gaps.append("it states no rdfs:label, the pool's shared-network-name on the device")
    try:
        subnet = _one_object(ctx, pool, MANAGES_SUBNET)
    except ValueError as exc:
        gaps.append(str(exc))
    else:
        if subnet is None:
            gaps.append(f"it states no {MANAGES_SUBNET}, the subnet the pool serves")
        elif not ctx.subnet_value(subnet):
            gaps.append(f"its {MANAGES_SUBNET} {subnet} carries no subnet value")
    return gaps


def _unseated_reason(ctx: GraphContext, iri: str, classes) -> str:
    """Why a changed pool or reservation has no native seat, for its refusal."""
    if MAPPING_CLASS in classes:
        try:
            pool = _one_object(ctx, iri, MAPPING_IN_POOL)
        except ValueError as exc:
            return f"reservation {iri}: {exc}"
        if pool is None:
            return f"reservation {iri} is in no pool: it states no {MAPPING_IN_POOL}"
        gaps = _pool_gaps(ctx, pool)
        subject = f"reservation {iri} sits in pool {pool}, which cannot be written"
    else:
        gaps = _pool_gaps(ctx, iri)
        subject = f"DHCP pool {iri} cannot be written"
    return f"{subject}: {'; '.join(gaps) or 'it has no native seat'}"


def reconcile_dhcp(delta: Delta, ctx_before: GraphContext, ctx_after: GraphContext, *,
                   evidence: DHCPNativeEvidence | None = None) -> DHCPReconciliation:
    """Atomic DHCP pool transitions for a real before/after graph pair."""
    evidence = evidence or DHCPNativeEvidence()
    result = DHCPReconciliation(set(), [], [], [])
    if ctx_before is ctx_after:
        return result
    change_by_iri = {change.subject.iri: change for change in delta.changes}
    touched = {
        iri for iri, change in change_by_iri.items()
        if change.subject.classes & {POOL_CLASS, MAPPING_CLASS, SERVICE_CLASS, DNS_CLASS}
    }
    if not touched:
        return result

    def refuse(owner: str, why: str) -> None:
        change = change_by_iri.get(owner)
        result.unrepresentable.append(Unrepresentable(
            iri=owner,
            classes=tuple(sorted(change.subject.classes)) if change else (),
            kind=change.kind.value if change else "modified",
            why=why))

    try:
        old, new = _project(ctx_before), _project(ctx_after)
    except ValueError as exc:
        for owner in sorted(touched):
            refuse(owner, f"{type(exc).__name__}: {exc}")
        result.handled |= touched
        return result

    # A changed pool or reservation the projection could not seat - no device, no name
    # or no subnet - is refused here by what it lacks. Left to the generic audit it read
    # "no emitter registered for this class", which told an agent this compiler cannot
    # create pools at all, when the pool it had created only lacked the DHCP service
    # managing it (E10 2026-10-03, dhcp_provisioning.high.m1). Either way the change is
    # refused; only the reason changes. A closure by-product stays the generic audit's,
    # which ignores it.
    seated = {owner for record in (*old.values(), *new.values()) for owner in record.owners}
    for iri in sorted(touched - seated):
        change = change_by_iri[iri]
        classes = change.subject.classes
        if not classes & {POOL_CLASS, MAPPING_CLASS} or _closure_by_product(change):
            continue
        ctx = ctx_before if change.kind is ChangeKind.REMOVED else ctx_after
        refuse(iri, _unseated_reason(ctx, iri, classes))
        result.handled.add(iri)

    listen_services: set[str] = set()
    old_by_seat = {record.seat: record for record in old.values()}
    new_by_seat = {record.seat: record for record in new.values()}
    resolver_addresses: set[str] = set()
    for record in list(old.values()) + list(new.values()):
        resolver_addresses.update(record.value.name_servers)

    # The derived service individuals: claimed when what moved on them is a
    # consequence of a pool change, refused by name when something of their own did.
    for iri in sorted(touched):
        change = change_by_iri[iri]
        subject = change.subject
        if SERVICE_CLASS in subject.classes:
            others = change.changed_predicates - _SERVICE_CONSEQUENCES if change.kind is ChangeKind.MODIFIED else frozenset()
            if change.kind is not ChangeKind.MODIFIED:
                refuse(iri, f"a DHCP service appears or disappears as a whole; this compiler "
                            "writes pools, not the service")
            else:
                if LISTENS_ON in others:
                    # Handled below against fresh evidence; taken out of `others` only
                    # so the generic refusal does not also fire for it.
                    others = others - {LISTENS_ON}
                    listen_services.add(iri)
                elif _listen_addresses_moved(ctx_before, ctx_after, iri):
                    # The service's own triples are identical and `diff` pulled it in
                    # as a referrer, yet what it listens on resolves differently: armed
                    # on the resolved addresses, not on the predicate alone.
                    listen_services.add(iri)
                if others:
                    refuse(iri, f"{', '.join(sorted(others))} changed on the DHCP service; only "
                                "its pools, resolvers and listen addresses are written")
            result.handled.add(iri)
        elif DNS_CLASS in subject.classes:
            # Keyed on the address alone by the generator (NS_DNSService_<a_b_c_d>);
            # the label repeats it. Either spelling names the resolver.
            candidates = {ctx_after.address_value(iri), ctx_before.address_value(iri),
                          iri.rsplit("NS_DNSService_", 1)[-1].replace("_", "."),
                          str(subject.value(RDFS_LABEL) or "").split("_", 1)[-1]}
            candidates.discard(None)
            if candidates & resolver_addresses or any(c.upper() in ("N/A", "N.A") for c in candidates):
                result.handled.add(iri)
            else:
                refuse(iri, f"resolver service {iri} names no address a pool hands out")
                result.handled.add(iri)

    by_target: dict[str, list[NativeMutation]] = defaultdict(list)
    for seat in sorted(set(old_by_seat) | set(new_by_seat)):
        before = old_by_seat.get(seat)
        after = new_by_seat.get(seat)
        owners = (before.owners if before else frozenset()) | (after.owners if after else frozenset())
        if not owners & touched:
            continue
        result.handled |= owners
        if before is not None and after is not None and before.value == after.value:
            continue
        backend = backend_for(ctx_after.kind_of(seat.target) if after else ctx_before.kind_of(seat.target))
        if backend is None or not hasattr(backend, "dhcp_pool_option"):
            for owner in sorted(owners):
                refuse(owner, f"{ctx_after.kind_of(seat.target)} has no DHCP dialect in this compiler")
            continue
        try:
            if "/" in seat.pool:
                # The generator labels a range-backed pool `<network>/<range>`, and
                # that is not a node name on the device: looking it up finds nothing
                # and the modified branch would assert a vacancy it never observed,
                # while an addition would write an illegal shared-network-name.  The
                # network this pool sits in is not derivable from the label alone.
                raise ValueError(
                    f"DHCP pool label {seat.pool!r} is not a VyOS shared-network-name; "
                    "this compiler writes no range and cannot name the network the "
                    "pool belongs to")
            if seat not in evidence.pools:
                raise ValueError(
                    f"no fresh configured evidence for DHCP pool {seat.pool} subnet "
                    f"{seat.subnet} on {seat.target}; the graph is not a preimage")
            native = evidence.pools[seat]
            if before is None:
                if native is not None:
                    raise ValueError(
                        f"DHCP pool {seat.pool} subnet {seat.subnet} is already configured on "
                        f"{seat.target} outside the source graph")
                by_target[seat.target].append(NativeMutation(
                    target=seat.target,
                    seat=NativeSeat("dhcp-pool", (seat.pool, seat.subnet)),
                    forward=_creation_lines(backend, seat, after.value),
                    # The exact inverse of that forward.  When the shared-network-name
                    # was already on the device the forward only added a subnet under
                    # it, so deleting the network would take sibling subnets and
                    # network leaves the graph never named; only a network this
                    # forward creates goes whole.
                    rollback=(backend.delete_dhcp_pool(
                        pool=seat.pool,
                        subnet=(seat.subnet if (seat.target, seat.pool) in evidence.networks
                                else None)),),
                    reason=f"DHCP pool {seat.pool} subnet {seat.subnet} is present in the target graph",
                    order=SERVICES,
                    provenance=owners,
                ))
            elif after is None:
                if native is None:
                    raise ValueError(
                        f"native evidence says DHCP pool {seat.pool} subnet {seat.subnet} is "
                        "vacant; nothing to remove and nothing to restore")
                if _comparable(native.value) != _comparable(before.value):
                    raise ValueError(
                        f"device differs from the source graph on DHCP pool {seat.pool} "
                        f"subnet {seat.subnet}; refusing to remove what the graph did not state")
                by_target[seat.target].append(NativeMutation(
                    target=seat.target,
                    seat=NativeSeat("dhcp-pool", (seat.pool, seat.subnet)),
                    forward=_delete_lines(backend, seat, native),
                    rollback=_restore_lines(backend, seat, native),
                    reason=f"DHCP pool {seat.pool} subnet {seat.subnet} is absent from the target graph",
                    order=SERVICES,
                    provenance=owners,
                ))
            else:
                if native is None:
                    raise ValueError(
                        f"native evidence says DHCP pool {seat.pool} subnet {seat.subnet} is "
                        "vacant, but the source graph states it")
                for name in _FIELDS:
                    if getattr(before.value, name) != getattr(after.value, name):
                        by_target[seat.target].append(_field_mutation(
                            backend, seat, name, before.value, after.value, native.value, owners))
        except ValueError as exc:
            for owner in sorted(owners):
                refuse(owner, f"{type(exc).__name__}: {exc}")

    for service in sorted(listen_services):
        try:
            # Inside the guard: device_of raises rather than returning None when two
            # inventory devices could own the individual, and resolving it a line
            # earlier let that leave reconcile_dhcp instead of becoming a refusal the
            # plan carries. No graph reaches here with only the service ambiguous --
            # the pool projection or the service's own ADD refuses first -- so this
            # is a guard against a shape that has not occurred rather than a fix for
            # one that has.
            target = ctx_after.device_of(service) or ctx_before.device_of(service)
            if target is None:
                raise ValueError(f"no device runs {service}; its listen addresses have no target")
            if ctx_after.kind_of(target) not in VYOS_KINDS:
                raise ValueError(
                    f"{target} is not a VyOS device; only VyOS states dhcp-server "
                    "listen addresses in this compiler")
            observed = evidence.listen.get(target)
            if observed is None:
                raise ValueError(
                    f"the addresses {target} listens on are unknown; a listen address is "
                    "written only against a fresh read of service dhcp-server")
            before_addresses = set(_listen_addresses(ctx_before, service))
            after_addresses = set(_listen_addresses(ctx_after, service))
            backend = backend_for(ctx_after.kind_of(target))
            if backend is None or not hasattr(backend, "dhcp_listen_address"):
                raise ValueError(f"no DHCP listen-address backend for {target}")
            for address in sorted(after_addresses - before_addresses):
                if address in observed:
                    # Already there: emitting a set whose rollback deletes it would
                    # destroy an address this compiler did not create.
                    continue
                if not _device_owns_address(ctx_after, target, address):
                    raise ValueError(
                        f"{service} would listen on {address}, which the graph does not "
                        f"place on any interface of {target}; VyOS rejects the whole "
                        "dhcp-server subtree for such an address, taking every pool "
                        "repair with it")
                by_target[target].append(NativeMutation(
                    target=target,
                    seat=NativeSeat("dhcp-listen-address", (address,)),
                    forward=(backend.dhcp_listen_address(address=address),),
                    rollback=(backend.delete_dhcp_listen_address(address=address),),
                    reason=f"the DHCP server on {target} listens on {address} in the target graph",
                    order=SERVICES,
                    provenance=frozenset({service}),
                ))
            for address in sorted(before_addresses - after_addresses):
                if address not in observed:
                    # Already absent: the seat is where the target graph wants it.
                    continue
                by_target[target].append(NativeMutation(
                    target=target,
                    seat=NativeSeat("dhcp-listen-address", (address,)),
                    forward=(backend.delete_dhcp_listen_address(address=address),),
                    rollback=(backend.dhcp_listen_address(address=address),),
                    reason=f"the DHCP server on {target} no longer listens on {address} "
                           "in the target graph",
                    # Ahead of ADDRESSING, not at SERVICES with the install. The seat
                    # depends on an interface of this device carrying the address, so
                    # a plan that also takes the address off the interface must stop
                    # listening first -- and the reversed rollback must restore the
                    # address before it puts the listener back. At SERVICES both
                    # directions issued the order VyOS refuses.
                    order=DHCP_LISTEN_RELEASE,
                    provenance=frozenset({service}),
                ))
        except ValueError as exc:
            refuse(service, f"{type(exc).__name__}: {exc}")

    if result.unrepresentable:
        # One failed seat withholds the whole DHCP transaction: the pools share a
        # server, and a half-repaired service is not a state either graph describes.
        return DHCPReconciliation(result.handled, [], [], result.unrepresentable)
    for target, mutations in sorted(by_target.items()):
        if len(mutations) == 1:
            result.mutations.append(mutations[0])
            continue
        # A commit already carries its mutations.  Listing them in `result.mutations`
        # as well dispatches every line twice -- Plan.to_ani ranks mutations before
        # commits at the same order and target -- and the second group re-issues the
        # `delete` lines against nodes the first group removed.  VyOS commits a batch
        # only when every line succeeded, so that group is discarded whole and the
        # agent is told the apply failed after the device was already changed.  Same
        # split as interface_reconcile's zone memberships.
        result.commits.append(NativeCommit(
            target=target, mutations=tuple(mutations),
            reason=f"atomically reconcile the DHCP pools on {target}", order=SERVICES))
    return result
