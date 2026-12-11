"""Nokia SR Linux CLI dialect.

Syntax taken from the reviewed healthy states the benchmark ships, not from vendor
documentation, so what is emitted here is what the lab is known to accept:

    set / network-instance default static-routes route 10.10.30.0/24 \
        next-hop-group to-leaf2 admin-state enable
    set / network-instance default next-hop-groups group to-leaf2 \
        nexthop 1 ip-address 10.255.0.0 admin-state enable

SR Linux reaches a next hop through a *named group*, never through a bare address, so
a route whose graph gives only `:routeNextHop` needs a group defined alongside it.
"""
from __future__ import annotations

from . import register
from .base import firewall_group

KIND = "nokia_srlinux"

#: The network instance every shipped lab configures. Kept as a constant with a name
#: rather than inlined, because a VRF-aware graph would set it per route and the call
#: sites are then the only thing that changes.
DEFAULT_NETWORK_INSTANCE = "default"


#: The address families an ``acl acl-filter`` is keyed by beside its name.
SRL_ACL_FAMILIES = ("ipv4", "ipv6", "mac")


def srl_filter_identity(ruleset: str) -> tuple[str, str]:
    """Split the graph's ruleset name into the native ``(name, type)`` pair.

    An SR Linux ``acl acl-filter`` is keyed by name and type together, and the
    security parser spells a ruleset as ``<name>-<type>`` so the ipv4 and ipv6
    filters of one name stay two RDF resources
    (generation/src/parser/security/sr_linux/policies.py, ``filter_key``). The
    device path carries the two apart; passing the graph label through verbatim
    addresses a different, usually nonexistent filter, which is what the first
    SR Linux evidence reading did on every drop_traffic and disable_routing.m2
    graph (``ibn-subnet-guard-ipv4`` looked up as a filter of that name, found
    nothing, and reported the seat vacant). A name without the suffix cannot
    come from the parser and is refused rather than guessed.
    """
    name, separator, family = ruleset.rpartition("-")
    if not separator or not name or family not in SRL_ACL_FAMILIES:
        raise ValueError(
            f"SR Linux ruleset identity {ruleset!r} does not name a native filter: "
            f"expected the parser's '<name>-<type>' form with type in "
            f"{', '.join(SRL_ACL_FAMILIES)}")
    return name, family


class SRLinuxBackend:
    kind = KIND

    #: The delete command names only the prefix, so a single path cannot be
    #: withdrawn; ECMP lives in a next-hop group the route points at.
    path_selective_delete = False

    def __init__(self, network_instance: str = DEFAULT_NETWORK_INSTANCE) -> None:
        self.ni = network_instance

    #: The name is namespaced so a rollback that deletes it cannot collide with a group
    #: an operator created; one shared group is enough because a blackhole has no per-
    #: route parameters.
    DISCARD_GROUP = "kgnet-blackhole"

    def discard_group(self) -> tuple[str, str] | None:
        return (self.DISCARD_GROUP,
                f"set / network-instance {self.ni} next-hop-groups group "
                f"{self.DISCARD_GROUP} blackhole")

    def static_route(self, *, prefix: str, next_hop: str | None, discard: bool,
                     group: str | None) -> str:
        base = f"set / network-instance {self.ni} static-routes route {prefix}"
        if discard:
            # `route <p> blackhole` is not in this release's schema (verified on the
            # live lab: parsing error at 'blackhole'); the discard rides a blackhole
            # next-hop group that `discard_group` defines.  Reconciliation may pass a
            # different observed blackhole group: rollback must restore that exact
            # native binding rather than silently retargeting it to our default.
            return (f"{base} next-hop-group {group or self.DISCARD_GROUP} "
                    "admin-state enable")
        if group:
            return f"{base} next-hop-group {group} admin-state enable"
        # No group and no discard: the graph named a next hop but nothing groups it.
        # Emitting a bare address would be rejected by the CLI, so the emitter is
        # expected to have supplied a group; this branch exists to fail loudly.
        raise ValueError(f"SR Linux route to {prefix} needs a next-hop-group")

    #: SR Linux keys a static route by prefix alone and expresses several paths as
    #: nexthops inside one next-hop-group, so the prefix already *is* the leaf and the
    #: path arguments carry no extra selectivity here. They are accepted so the emitter
    #: can pass the same call to every backend.
    def delete_static_route(self, *, prefix: str, next_hop: str | None = None,
                            discard: bool = False) -> str:
        return f"delete / network-instance {self.ni} static-routes route {prefix}"

    def delete_next_hop_group(self, *, group: str) -> str | None:
        return f"delete / network-instance {self.ni} next-hop-groups group {group}"

    def next_hop_group(self, *, group: str, index: int, address: str) -> str | None:
        return (f"set / network-instance {self.ni} next-hop-groups group {group} "
                f"nexthop {index} ip-address {address} admin-state enable")

    #: `admin-state enable|disable` is the same leaf on the port and on a subinterface,
    #: which is why one method covers both. Ground truth is in-tree: the collected
    #: configurations under `generation/data/network_configs/*/full_config.json` carry
    #: `"admin-state": "enable"` at both levels, and the routing lines above already
    #: end in `admin-state enable`.
    def routing_instance_admin_state(self, *, vrf: str, enabled: bool) -> str:
        state = "enable" if enabled else "disable"
        return f"set / network-instance {vrf} admin-state {state}"

    def interface_admin_state(self, *, interface: str, subinterface: str | None,
                              enabled: bool) -> str:
        state = "enable" if enabled else "disable"
        base = f"set / interface {interface}"
        if subinterface is not None:
            return f"{base} subinterface {subinterface} admin-state {state}"
        return f"{base} admin-state {state}"

    def interface_mtu(self, *, interface: str, subinterface: str | None, layer: str,
                      mtu: int | None) -> str:
        # The port MTU is the interface's own `mtu` leaf; the IP MTU is the `ip-mtu` of
        # the subinterface holding the address (index 0 when the graph names none, as
        # for addresses below). A cleared value deletes the leaf, which is how SR Linux
        # returns to its default (9232 on a port, 1500 as ip-mtu).
        if layer == "port":
            path = f"/ interface {interface} mtu"
        elif layer == "ip":
            index = subinterface if subinterface is not None else "0"
            path = f"/ interface {interface} subinterface {index} ip-mtu"
        else:
            # The generator reads the L2 MTU from the `l2-mtu` of every bridged
            # subinterface of the port, and states it only when they agree: one value
            # in the graph is several leaves on the device.
            raise ValueError(
                f"the L2 MTU of {interface} is the l2-mtu of each of its bridged "
                f"subinterfaces; setting it as one value is not a change this compiler "
                f"expresses")
        return f"delete {path}" if mtu is None else f"set {path} {int(mtu)}"

    #: SR Linux carries addresses on a subinterface, never on the port itself, and the
    #: shipped states use index 0 throughout. A graph that models the subinterface
    #: supplies it; otherwise 0 is the only value the labs use.
    def interface_address(self, *, interface: str, address: str,
                          subinterface: str | None) -> str:
        index = subinterface if subinterface is not None else "0"
        return (f"set / interface {interface} subinterface {index} "
                f"ipv4 address {address}")

    def delete_interface_address(self, *, interface: str, address: str,
                                 subinterface: str | None) -> str:
        index = subinterface if subinterface is not None else "0"
        return (f"delete / interface {interface} subinterface {index} "
                f"ipv4 address {address}")

    #: VLAN membership is a bridged subinterface bound into the VLAN's mac-vrf. The
    #: shipped states (sme01-vlan healthy.json) spell a trunk member as a tagged
    #: subinterface whose index is the VLAN id, and an access member as the untagged
    #: subinterface 0; the port's own `vlan-tagging` mode is left as the device has it.
    def vlan_member(self, *, port: str, vlan: int, tagged: bool) -> list[str]:
        index = vlan if tagged else 0
        lines = [
            f"set / interface {port} subinterface {index} type bridged",
            f"set / interface {port} subinterface {index} admin-state enable",
        ]
        if tagged:
            lines.append(f"set / interface {port} subinterface {index} vlan encap "
                         f"single-tagged vlan-id {vlan}")
        lines.append(f"set / network-instance vlan{vlan} interface {port}.{index}")
        return lines

    def delete_vlan_member(self, *, port: str, vlan: int, tagged: bool) -> list[str]:
        index = vlan if tagged else 0
        return [
            f"delete / network-instance vlan{vlan} interface {port}.{index}",
            f"delete / interface {port} subinterface {index}",
        ]

    #: SR Linux filters with ACL entries in a named policy, numbered like VyOS rules.
    #: Syntax follows the ACL sections of the shipped configurations; no shipped healthy
    #: state installs one, so unlike the routing methods this is not covered by a ground
    #: truth in-tree and should be exercised against a device before being relied on.
    def firewall_rule(self, *, ruleset: str, order: int, action: str,
                      protocol: str | None, destination_port: str | None,
                      source: str | None, destination: str | None,
                      state: tuple[str, ...] = ()) -> list[str]:
        if action not in {"accept", "drop"}:
            raise ValueError(f"SR Linux does not model ACL action {action!r}")
        for value in (source, destination):
            if firewall_group(value):
                raise ValueError(
                    f"an ACL entry matches a prefix; {value!r} names a VyOS group, "
                    "which SR Linux has no spelling for")
        if destination_port and protocol not in {"tcp", "udp"}:
            raise ValueError(
                "SR Linux destination-port requires tcp or udp protocol")
        if state:
            # SR Linux ACLs are stateless -- the model has no connection-tracking
            # node to write to. Dropping the condition silently would install the
            # rule matching more than the graph says, which on an accept is the
            # inversion this argument exists to prevent.
            raise ValueError(
                f"SR Linux ACLs are stateless; entry {order} of {ruleset} cannot "
                f"match on state {', '.join(state)}")
        # The `value` leaf takes exactly one port number; a comma list is VyOS
        # spelling and a range would need the unmodelled `range start/end` form.
        # Interpolating either produced a command the device rejects at commit.
        if destination_port and not destination_port.isdigit():
            raise ValueError(
                f"SR Linux destination-port takes a single port number, got "
                f"{destination_port!r}; lists and ranges are not modelled")
        name, family = srl_filter_identity(ruleset)
        if family != "ipv4" and any((protocol, destination_port, source, destination)):
            raise ValueError(
                f"entry matchers are modelled for ipv4 filters only; {ruleset!r} "
                f"names a {family} filter")
        base = f"set / acl acl-filter {name} type {family} entry {order}"
        commands = [f"{base} action {action}"]
        if protocol:
            commands.append(f"{base} match ipv4 protocol {protocol}")
        if destination_port:
            commands.append(f"{base} match transport destination-port value {destination_port}")
        if source:
            commands.append(f"{base} match ipv4 source-ip prefix {source}")
        if destination:
            commands.append(f"{base} match ipv4 destination-ip prefix {destination}")
        return commands

    def delete_firewall_rule(self, *, ruleset: str, order: int) -> list[str]:
        name, family = srl_filter_identity(ruleset)
        return [f"delete / acl acl-filter {name} type {family} entry {order}"]

    _MATCHER_PATHS = {
        "protocol": "match ipv4 protocol",
        "destination_port": "match transport destination-port",
        "source": "match ipv4 source-ip",
        "destination": "match ipv4 destination-ip",
    }

    def delete_firewall_rule_matcher(self, *, ruleset: str, order: int,
                                     matcher: str, value: str | None = None) -> str:
        path = self._MATCHER_PATHS[matcher]
        name, family = srl_filter_identity(ruleset)
        if family != "ipv4":
            raise ValueError(
                f"entry matchers are modelled for ipv4 filters only; {ruleset!r} "
                f"names a {family} filter")
        return f"delete / acl acl-filter {name} type {family} entry {order} {path}"

    #: An ACL filter has no default-action leaf: a packet no entry matches is
    #: accepted, which is the "accept" the security parser states for it. Creating
    #: the filter is therefore the container alone, and any other default is a
    #: claim the device cannot hold and is refused by name.
    def firewall_ruleset(self, *, ruleset: str, default_action: str) -> str:
        if default_action != "accept":
            raise ValueError(
                f"default action {default_action!r} is not modelled for SR Linux: "
                "an ACL accepts what no entry matches")
        name, family = srl_filter_identity(ruleset)
        return f"set / acl acl-filter {name} type {family}"

    #: Deleting the filter takes its entries with it; the entries' own removals
    #: sort first in a plan, and the ruleset preimage proves no unseen entry is
    #: destroyed with the container.
    def delete_firewall_ruleset(self, *, ruleset: str) -> str:
        name, family = srl_filter_identity(ruleset)
        return f"delete / acl acl-filter {name} type {family}"

    def firewall_rule_path(self, *, ruleset: str, order: int) -> tuple[str, ...]:
        name, family = srl_filter_identity(ruleset)
        return ("/", "acl", "acl-filter", name, "type", family, "entry", str(order))

    def firewall_ruleset_path(self, *, ruleset: str) -> tuple[str, ...]:
        name, family = srl_filter_identity(ruleset)
        return ("/", "acl", "acl-filter", name, "type", family)

    #: Zones are the VyOS security model; the zone parsers never produce them for
    #: SR Linux, so one appearing here is a generator surprise. Same refusal
    #: policy as the ruleset methods above.
    def zone_pair_binding(self, *, to_zone: str, from_zone: str,
                          ruleset: str) -> str:
        raise ValueError("zones are not modelled for SR Linux")

    def delete_zone_pair_binding(self, *, to_zone: str, from_zone: str) -> str:
        raise ValueError("zones are not modelled for SR Linux")

    #: SR Linux has no zone model but it does have the chain form: an ACL filter is
    #: bound to one interface and one direction. There is no rank to state -- the
    #: binding is keyed by (interface, direction, filter) -- so an order is accepted
    #: and ignored rather than refused, and the interface is what this cannot do
    #: without.
    #: What addresses one binding here. An ACL binding is keyed by the interface, the
    #: direction and the filter it names, so naming a different filter is a different
    #: binding rather than an edit of this one -- the old filter keeps applying until
    #: it is withdrawn.
    def hook_binding_key(self, *, chain: str, ruleset: str, table: str | None = None,
                      order: int | None = None, interface: str | None = None) -> tuple:
        # The family is part of the path, so an ACL rebound from ipv4 to ipv6 is a
        # different binding and the old one has to come off: keyed without it, the
        # rekey looks like a no-op and the device keeps enforcing both.
        return (interface, chain, ruleset,
                table or self._DEFAULT_FAMILY)

    def hook_binding(self, *, chain: str, ruleset: str, table: str | None = None,
                     order: int | None = None, interface: str | None = None
                     ) -> tuple[str, ...]:
        # The filter line is last, and callers that want the binding alone take it
        # from there (hook_policy._undo).
        line = self.acl_filter_binding(chain=chain, interface=interface,
                                       ruleset=ruleset, table=table)
        assert interface is not None  # _acl_binding refuses a hook that names none
        return self.acl_interface_ref(interface=interface) + (line,)

    #: Binding a filter into an ``acl interface`` entry the device already has. The
    #: list key is free-form, so an entry that exists needs nothing derived from its
    #: name -- which is why this is separate from ``acl_interface_ref`` and does not
    #: refuse a key that carries no subinterface.
    def acl_filter_binding(self, *, chain: str, ruleset: str,
                           table: str | None = None,
                           interface: str | None = None) -> str:
        return "set " + self._acl_binding(chain=chain, interface=interface,
                                          ruleset=ruleset, table=table)

    def acl_interface_ref(self, *, interface: str) -> tuple[str, ...]:
        """The two lines that attach an ``acl interface`` entry to its port.

        ``interface-id`` is a free-form list key: it names the entry, it does not
        attach it. The attachment is the separate ``interface-ref`` container, and a
        filter bound into an entry that carries none is consulted on no traffic at
        all -- which is why the lab's own injector writes both lines before it binds
        the filter. The key the security parser reports is the device's own
        ``<port>.<index>``; a key that carries no subinterface names no attachment
        this can render, and is refused rather than defaulted to 0.
        """
        port, separator, index = interface.rpartition(".")
        if not separator or not port or not index.isdigit():
            raise ValueError(
                f"SR Linux ACL binding key {interface!r} names no attachment: "
                f"expected the device's '<port>.<index>' form")
        return (f"set / acl interface {interface} interface-ref interface {port}",
                f"set / acl interface {interface} interface-ref subinterface {index}")

    #: Removing the whole list entry takes its attachment and every filter bound in
    #: it. It is the compensation for a binding that had to create the entry, and it
    #: is the spelling the scenarios' own restore-configs use.
    def delete_acl_interface(self, *, interface: str) -> str:
        return f"delete / acl interface {interface}"

    def delete_hook_binding(self, *, chain: str, ruleset: str, table: str | None = None,
                            order: int | None = None, interface: str | None = None
                            ) -> str:
        binding = self._acl_binding(chain=chain, interface=interface,
                                    ruleset=ruleset, table=table)
        return f"delete {binding}"

    #: What `:hookTable` means on this platform: the ACL's address family, not a
    #: netfilter processing stage. `ipv4` is what every filter this compiler has seen
    #: uses and what the property's absence means, since the graphs that predate it
    #: carry no family at all.
    _FAMILIES = ("ipv4", "ipv6", "mac")
    _DEFAULT_FAMILY = "ipv4"

    @staticmethod
    def _acl_binding(*, chain: str, interface: str | None, ruleset: str,
                     table: str | None = None) -> str:
        if not interface:
            raise ValueError(
                "an SR Linux ACL binding attaches to an interface and this hook names "
                "none; a device-wide base chain is a VyOS form")
        if chain not in ("input", "output"):
            raise ValueError(
                f"SR Linux binds an ACL on input or output, not on {chain!r}")
        family = table or SRLinuxBackend._DEFAULT_FAMILY
        if family not in SRLinuxBackend._FAMILIES:
            raise ValueError(
                f"{family!r} is not an SR Linux ACL family; the filter types are "
                f"{', '.join(SRLinuxBackend._FAMILIES)}")
        return f"/ acl interface {interface} {chain} acl-filter {ruleset} type {family}"

    def zone_default_action(self, *, zone: str, action: str) -> str:
        raise ValueError("zones are not modelled for SR Linux")

    def delete_zone_default_action(self, *, zone: str) -> str:
        raise ValueError("zones are not modelled for SR Linux")

    def zone_interface(self, *, zone: str, interface: str) -> str:
        raise ValueError("zones are not modelled for SR Linux")

    def delete_zone_interface(self, *, zone: str, interface: str) -> str:
        raise ValueError("zones are not modelled for SR Linux")

    #: The cos parsers cover VyOS shapers and Linux HTB only -- no shipped state
    #: carries SR Linux queuing, so its schema paths are unverified. Same policy as
    #: the ruleset methods above: refuse, so the plan says so instead of guessing.
    def qos_class(self, *, interface: str, classid: str, parent: str, rate: str,
                  ceil: str | None, priority: str | None) -> str:
        raise ValueError("queuing is not modelled for SR Linux")

    def delete_qos_class(self, *, interface: str, classid: str) -> str:
        raise ValueError("queuing is not modelled for SR Linux")

    def qos_filter(self, *, interface: str, handle: str, priority: str, prefix: str,
                   classid: str) -> str:
        raise ValueError("queuing is not modelled for SR Linux")

    def delete_qos_filter(self, *, interface: str, handle: str,
                          priority: str, classid: str) -> str:
        raise ValueError("queuing is not modelled for SR Linux")


register(KIND, SRLinuxBackend())
