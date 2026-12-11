"""VyOS configuration-mode dialect.

Syntax taken from the config.boot files the converter emits for the kg-sw-fw lab, so
what is written here round-trips with a configuration the lab is known to accept:

    protocols {
        static {
            route 0.0.0.0/0   { next-hop 10.255.255.1 { } }
            route 10.0.0.0/16 { blackhole { } }
        }
    }

In configuration mode the same tree is addressed one path per line, which is what the
`set`/`delete` forms below produce. VyOS reaches a next hop by address, so unlike SR
Linux it needs no group.
"""
from __future__ import annotations

import shlex

from . import register
from .base import firewall_group

KIND = "vyosnetworks_vyos"

#: The VyOS configuration trees an interface name can live under, by the prefix
#: VyOS gives the name: an 802.3ad bundle (`bond0`, the campus labs' firewall-interne
#: holds its LAN VLANs on one), a dummy, and every other name an ethernet port.
VYOS_INTERFACE_FAMILIES = (("bond", "bonding"), ("dum", "dummy"), ("", "ethernet"))


def vyos_interface_family(interface: str) -> str:
    """`bonding`, `dummy` or `ethernet`: the tree a VyOS interface is configured under."""
    return next(family for prefix, family in VYOS_INTERFACE_FAMILIES
                if interface.startswith(prefix))

#: The same platform arrives under two names. `KIND` above is the concrete containerlab
#: kind (the clab YAML, standalone inventories); the abstract topology descriptor says
#: just "vyos", and that is what `get_topology` reports -- so it is the kind
#: apply_graph's inventory actually carries. One backend answers to both, because
#: registering only one makes every firewall-owned change Unrepresentable
#: ("no backend for platform") whenever the inventory came from the other source.
ABSTRACT_KIND = "vyos"


def base_chain_container(*, chain: str, table: str) -> str:
    """The rule container of a VyOS base chain, as a firewall rule seat names it.

    A rule lives under `firewall ipv4 name <ruleset>` or, written straight into a
    base chain (`firewall ipv4 forward filter rule 10 action accept`), under
    `firewall ipv4 <chain> <table>`. A rule seat names its container by one string:
    the ruleset name, or the two words of the chain. A VyOS ruleset name never
    holds whitespace (the firewall reconciler refuses one that does), so the space
    is unambiguous, and it is the device's own spelling of the path.
    """
    return f"{chain} {table}"


def base_chain_of(container: str) -> tuple[str, str] | None:
    """(chain, table) when a rule container names a base chain, else None."""
    words = str(container).split(" ")
    if len(words) == 2 and all(words):
        return words[0], words[1]
    return None


def _token(value: str) -> str:
    """One VyOS configuration word, or a refusal by name.

    These renderers interpolate graph literals, which no device ever vetted; the
    restore path guards device evidence the same way in `_set_native_leaves`.  A
    value that cannot be a single word is refused here, where the reconciler turns
    it into a named Unrepresentable, rather than at dispatch, where an unparseable
    word rejects the whole batch and every other repair queued for the device.
    """
    text = str(value)
    if not text or any(character in text for character in ("\x00", "\r", "\n", ";")):
        raise ValueError(f"{text!r} is not a VyOS configuration token")
    return shlex.quote(text)


class VyOSBackend:
    kind = KIND

    def static_route(self, *, prefix: str, next_hop: str | None, discard: bool,
                     group: str | None) -> str:
        base = f"set protocols static route {prefix}"
        if discard:
            return f"{base} blackhole"
        if not next_hop:
            raise ValueError(f"VyOS route to {prefix} has neither next hop nor blackhole")
        return f"{base} next-hop {next_hop}"

    #: A VyOS prefix is a tree node and each next hop is a leaf beneath it, so deleting
    #: the prefix takes every path with it. Naming the leaf keeps the siblings an ECMP
    #: route relies on, and only falls back to the whole prefix when the caller cannot
    #: say which path it means.
    def delete_static_route(self, *, prefix: str, next_hop: str | None = None,
                            discard: bool = False) -> str:
        if next_hop:
            return f"delete protocols static route {prefix} next-hop {next_hop}"
        if discard:
            return f"delete protocols static route {prefix} blackhole"
        return f"delete protocols static route {prefix}"

    def delete_next_hop_group(self, *, group: str) -> str | None:
        return None  # no group object to delete

    def next_hop_group(self, *, group: str, index: int, address: str) -> str | None:
        return None  # VyOS names the next hop inline; there is no group object

    #: VyOS has no `admin-state` leaf: the state is the *presence* of a `disable` node,
    #: so enabling is a `delete` and disabling a `set`. Emitting `set ... disable false`
    #: would be rejected -- the node takes no value.
    #: VyOS forwards or not as a whole: `system ip disable-forwarding` is the one
    #: switch, and like an interface `disable` it is a presence, so enabling is a
    #: delete. A named VRF has no such switch and is answered with None.
    def routing_instance_admin_state(self, *, vrf: str, enabled: bool) -> str | None:
        if vrf != "default":
            return None
        verb = "delete" if enabled else "set"
        return f"{verb} system ip disable-forwarding"

    @staticmethod
    def _interface(interface: str) -> str:
        """The config path of a VyOS interface: `interfaces bonding bond0`, `interfaces
        ethernet eth1` -- the tree is named by the interface's prefix."""
        return f"interfaces {vyos_interface_family(interface)} {interface}"

    def interface_admin_state(self, *, interface: str, subinterface: str | None,
                              enabled: bool) -> str:
        # The applied states spell a VLAN subinterface as a vif node (`set interfaces
        # ethernet eth1 vif 10 ...`), never as a dotted name -- the dotted path is not
        # in the 1.5 config tree and comes back "is not valid", which fails the whole
        # commit batch it rides in.
        verb = "delete" if enabled else "set"
        if subinterface:
            return f"{verb} {self._interface(interface)} vif {subinterface} disable"
        return f"{verb} {self._interface(interface)} disable"

    def interface_mtu(self, *, interface: str, subinterface: str | None, layer: str,
                      mtu: int | None) -> str:
        # VyOS's `mtu` is the Linux link MTU, the IP one, and the parser states it on
        # the L3 individual only (firewall_vyos/parser.py `_ip_mtu`). A VIF carries its
        # own leaf. A cleared value deletes it, back to the default of the interface.
        if layer != "ip":
            raise ValueError(
                f"VyOS has one MTU per interface or vif, the IP one; there is no "
                f"{layer} MTU to set on {interface}")
        base = (f"{self._interface(interface)} vif {subinterface} mtu" if subinterface
                else f"{self._interface(interface)} mtu")
        return f"delete {base}" if mtu is None else f"set {base} {int(mtu)}"

    #: Same vif ground truth as the admin state above: the applied states spell
    #: `set interfaces ethernet eth1 vif 10 address ...`, and the dotted name is not
    #: a node the 1.5 config tree accepts.
    def interface_address(self, *, interface: str, address: str,
                          subinterface: str | None) -> str:
        if subinterface:
            return (f"set {self._interface(interface)} vif {subinterface} "
                    f"address {address}")
        return f"set {self._interface(interface)} address {address}"

    def delete_interface_address(self, *, interface: str, address: str,
                                 subinterface: str | None) -> str:
        if subinterface:
            return (f"delete {self._interface(interface)} vif {subinterface} "
                    f"address {address}")
        return f"delete {self._interface(interface)} address {address}"

    #: A VyOS VLAN member is a vif on the parent port (`set interfaces ethernet eth1
    #: vif 10`, sme01-fw healthy.json). The vif then carries L3 facts of its own,
    #: which the address seat owns; deleting a vif that still carries any is refused
    #: upstream rather than compiled here.
    def vlan_member(self, *, port: str, vlan: int, tagged: bool) -> list[str]:
        return [f"set {self._interface(port)} vif {vlan}"]

    def delete_vlan_member(self, *, port: str, vlan: int, tagged: bool) -> list[str]:
        return [f"delete {self._interface(port)} vif {vlan}"]

    #: VyOS rules live in a named ruleset and are matched in ascending rule number, so
    #: the number is the position. Two rules that swap numbers swap precedence, which is
    #: a different policy rather than a reordering, and the emitter must preserve it.
    #: Named rulesets live under `firewall ipv4` on this VyOS line: the bare
    #: `set firewall name ...` tree is VyOS 1.3, and the lab's 1.5 image rejects it
    #: ("is not valid"), which the executor reads back as a failed command. Ground truth
    #: is the reviewed sme01-fw healthy state, where every ruleset line carries `ipv4` --
    #: as do the fault injector's and the kg-sw-fw config.boot's.
    #: A rule written straight into a base chain (`firewall ipv4 forward filter rule
    #: 5 action accept`) has the same leaves; only its parent differs, which
    #: `_rule_parent` resolves from the container the seat names.
    def firewall_rule(self, *, ruleset: str, order: int, action: str,
                      protocol: str | None, destination_port: str | None,
                      source: str | None, destination: str | None,
                      state: tuple[str, ...] = ()) -> list[str]:
        if action not in {"accept", "drop", "reject"}:
            raise ValueError(f"VyOS does not model firewall action {action!r}")
        if destination_port and protocol not in {"tcp", "udp", "tcp_udp"}:
            raise ValueError(
                "VyOS destination-port requires tcp, udp or tcp_udp protocol")
        base = f"set {' '.join(self._rule_parent(ruleset))} rule {order}"
        commands = [f"{base} action {action}"]
        # One line per state, which is how the device spells a condition holding
        # several values -- `state established,related` is VyOS 1.3 and this image
        # rejects it. Ahead of the matchers because it is the condition that makes
        # an accept safe: every ruleset of the shipped firewall opens with `rule 10
        # action accept` + established/related and nothing else, so a rule built
        # without it is an unconditional accept in front of a default drop.
        for value in state or ():
            commands.append(f"{base} state {value}")
        if protocol:
            commands.append(f"{base} protocol {protocol}")
        if destination_port:
            commands.append(f"{base} destination port {destination_port}")
        for side, value in (("source", source), ("destination", destination)):
            if value:
                # A group token is already the device's spelling below the side.
                path = value if firewall_group(value) else f"address {value}"
                commands.append(f"{base} {side} {path}")
        return commands

    def delete_firewall_rule(self, *, ruleset: str, order: int) -> list[str]:
        return [f"delete {' '.join(self._rule_parent(ruleset))} rule {order}"]

    @classmethod
    def _rule_parent(cls, ruleset: str) -> tuple[str, ...]:
        """The configuration path a rule's container lives at: a named ruleset, or a
        base chain (checked against the tables that chain holds)."""
        base = base_chain_of(ruleset)
        if base is None:
            return ("firewall", "ipv4", "name", ruleset)
        chain, table = base
        return tuple(cls._base_chain(chain=chain, table=table).split(" "))

    @staticmethod
    def _named_only(ruleset: str) -> str:
        if base_chain_of(ruleset) is not None:
            raise ValueError(
                f"{ruleset!r} is a VyOS base chain, not a named ruleset; its default "
                "action is the chain's own and it cannot be created or deleted")
        return ruleset

    #: The leaf each field lives under, so one matcher can be cleared without
    #: touching the rest of the rule.
    _MATCHER_PATHS = {
        "protocol": "protocol",
        "destination_port": "destination port",
        "source": "source address",
        "destination": "destination address",
        # Clearing the node takes every state under it, which is what dropping
        # the condition means; there is no per-value delete to reach for.
        "state": "state",
    }

    def delete_firewall_rule_matcher(self, *, ruleset: str, order: int,
                                     matcher: str, value: str | None = None) -> str:
        path = self._MATCHER_PATHS[matcher]
        if matcher in ("source", "destination") and firewall_group(value):
            path = f"{matcher} group"
        return f"delete {' '.join(self._rule_parent(ruleset))} rule {order} {path}"

    def firewall_ruleset(self, *, ruleset: str, default_action: str) -> str:
        if default_action not in {"accept", "drop", "reject", "return"}:
            raise ValueError(
                f"VyOS does not model ruleset default action {default_action!r}")
        return (f"set firewall ipv4 name {self._named_only(ruleset)} "
                f"default-action {default_action}")

    #: Deleting the name node takes every remaining rule with it; the rules' own
    #: removals sort first in a plan, so by the time this runs the ruleset is empty.
    def delete_firewall_ruleset(self, *, ruleset: str) -> str:
        return f"delete firewall ipv4 name {self._named_only(ruleset)}"


    # -- DHCP pools --------------------------------------------------------------
    #: One subnet node holds a pool's options, its identity and its reservations:
    #: `service dhcp-server shared-network-name <P> subnet <S>`. Multi-value options
    #: (name-server, domain-search) are replaced by deleting the node first; the
    #: reconciler spells that, these render one path each.
    #: The path forms are consumed by `_set_native_leaves`, which applies its own
    #: token guard word by word; the rendered forms below guard their own.
    def dhcp_pool_path(self, *, pool: str, subnet: str) -> tuple[str, ...]:
        return ("service", "dhcp-server", "shared-network-name", pool, "subnet", subnet)

    def dhcp_network_path(self, *, pool: str) -> tuple[str, ...]:
        return ("service", "dhcp-server", "shared-network-name", pool)

    def dhcp_pool_option(self, *, pool: str, subnet: str, option: str, value: str) -> str:
        return (f"set service dhcp-server shared-network-name {_token(pool)} "
                f"subnet {_token(subnet)} option {_token(option)} {_token(value)}")

    def delete_dhcp_pool_option(self, *, pool: str, subnet: str, option: str) -> str:
        return (f"delete service dhcp-server shared-network-name {_token(pool)} "
                f"subnet {_token(subnet)} option {_token(option)}")

    def dhcp_pool_leaf(self, *, pool: str, subnet: str, path: tuple[str, ...]) -> str:
        return (f"set service dhcp-server shared-network-name {_token(pool)} "
                f"subnet {_token(subnet)} " + " ".join(_token(word) for word in path))

    def delete_dhcp_pool_leaf(self, *, pool: str, subnet: str, path: tuple[str, ...]) -> str:
        return (f"delete service dhcp-server shared-network-name {_token(pool)} "
                f"subnet {_token(subnet)} " + " ".join(_token(word) for word in path))

    #: Without a subnet the whole shared network goes, reservations included; with
    #: one, only that subnet, which is what a network holding other subnets needs.
    def delete_dhcp_pool(self, *, pool: str, subnet: str | None = None) -> str:
        if subnet is None:
            return f"delete service dhcp-server shared-network-name {_token(pool)}"
        return (f"delete service dhcp-server shared-network-name {_token(pool)} "
                f"subnet {_token(subnet)}")

    #: `service dhcp-server listen-address <ip>`, one level above the shared
    #: networks: the server's own listening addresses, not a pool's. VyOS refuses
    #: the whole `service dhcp-server` subtree when an address here is not
    #: configured on one of this device's interfaces -- measured on the lab, where
    #: `set ... listen-address 10.9.9.9` discarded the candidate with
    #: "[[service dhcp-server]] failed" -- so a caller must prove the address is the
    #: device's own before emitting this.
    def dhcp_listen_address(self, *, address: str) -> str:
        return f"set service dhcp-server listen-address {_token(address)}"

    def delete_dhcp_listen_address(self, *, address: str) -> str:
        return f"delete service dhcp-server listen-address {_token(address)}"

    def firewall_rule_path(self, *, ruleset: str, order: int) -> tuple[str, ...]:
        return self._rule_parent(ruleset) + ("rule", str(order))

    def firewall_ruleset_path(self, *, ruleset: str) -> tuple[str, ...]:
        return ("firewall", "ipv4", "name", self._named_only(ruleset))

    def firewall_base_chain_default(self, *, chain: str, table: str,
                                    default_action: str) -> str:
        base = self._base_chain(chain=chain, table=table)
        if default_action not in {"accept", "drop"}:
            raise ValueError(
                "VyOS built-in chain default-action must be 'accept' or 'drop', "
                f"not {default_action!r}")
        return f"set {base} default-action {default_action}"

    def delete_firewall_base_chain_default(self, *, chain: str,
                                           table: str) -> str:
        return f"delete {self._base_chain(chain=chain, table=table)} default-action"

    #: Spellings transcribed from the shipped sme01-fw healthy state (the same
    #: source the firewall syntax above is held to): the pair reads `zone <to>
    #: from <from>`, and deleting the `from` node detaches the ruleset while
    #: leaving both zones and the ruleset in place.
    def zone_pair_binding(self, *, to_zone: str, from_zone: str,
                          ruleset: str) -> str:
        if to_zone == from_zone:
            # A zone has no `from` node naming itself; traffic staying inside the
            # zone is filtered through the intra-zone-filtering node instead.
            return (f"set firewall zone {to_zone} intra-zone-filtering "
                    f"firewall name {ruleset}")
        return (f"set firewall zone {to_zone} from {from_zone} "
                f"firewall name {ruleset}")

    def delete_zone_pair_binding(self, *, to_zone: str, from_zone: str) -> str:
        if to_zone == from_zone:
            return f"delete firewall zone {to_zone} intra-zone-filtering"
        return f"delete firewall zone {to_zone} from {from_zone}"

    #: A base chain jumps into a ruleset in two leaves -- the action and its target --
    #: so this returns both. The chain alone does not name the attachment point: VyOS
    #: nests the rules one level below it (`forward filter`, `prerouting raw`) and the
    #: two tables of a chain are two distinct places. The graph carries only
    #: :hookChain, so the emitter recovers the table from the hook's label and this
    #: refuses without it rather than guessing a table and writing to the wrong one.
    #: What addresses one binding here. A base chain keys its jump rules by rank, so
    #: two hooks differ when the chain, the table or the rank differ. The ruleset is
    #: what the rule carries rather than where it sits, and changing it rewrites the
    #: rule in place.
    def hook_binding_key(self, *, chain: str, ruleset: str, table: str | None = None,
                      order: int | None = None, interface: str | None = None) -> tuple:
        return (chain, table, order)

    def hook_binding(self, *, chain: str, ruleset: str, table: str | None = None,
                     order: int | None = None, interface: str | None = None
                     ) -> tuple[str, ...]:
        base = self._hook_rule(chain=chain, table=table, order=order)
        return (f"{base} action jump", f"{base} jump-target {ruleset}")

    def delete_hook_binding(self, *, chain: str, ruleset: str, table: str | None = None,
                            order: int | None = None, interface: str | None = None
                            ) -> str:
        self._hook_rule(chain=chain, table=table, order=order)
        return f"delete firewall ipv4 {chain} {table} rule {order}"

    #: The tables each base chain holds, from the VyOS firewall CLI structure. Not
    #: anchored to a shipped state the way every other spelling in this backend is,
    #: because no lab here deploys a base-chain hook -- so this is transcribed from
    #: the platform rather than measured, and it is checked rather than assumed:
    #: `:hookTable` carries no closed vocabulary in SHACL, deliberately, since VyOS
    #: names a processing stage and SR Linux an address family. An unchecked value
    #: reaches the device as `set firewall ipv4 forward bogus rule 10`, which fails
    #: the whole batch it rides in at commit.
    _CHAIN_TABLES = {
        "forward": ("filter",),
        "input": ("filter",),
        "output": ("filter", "raw"),
        "prerouting": ("raw",),
    }

    @staticmethod
    def _base_chain(*, chain: str, table: str | None) -> str:
        if table is None:
            raise ValueError(
                f"the {chain} hook names no table; a VyOS base chain holds its rules "
                f"under a table and the graph does not say which")
        allowed = VyOSBackend._CHAIN_TABLES.get(chain)
        if allowed is None:
            raise ValueError(
                f"{chain!r} is not a VyOS base chain; it holds no rules to jump from")
        if table not in allowed:
            raise ValueError(
                f"the VyOS {chain} chain holds no {table!r} table; it holds "
                f"{' and '.join(allowed)}")
        return f"firewall ipv4 {chain} {table}"

    @staticmethod
    def _hook_rule(*, chain: str, table: str | None, order: int | None) -> str:
        base = VyOSBackend._base_chain(chain=chain, table=table)
        if order is None:
            raise ValueError(
                f"the {chain} {table} jump hook states no order; numbered rules "
                "and the built-in chain default are different native seats")
        return f"set {base} rule {order}"

    def zone_default_action(self, *, zone: str, action: str) -> str:
        return f"set firewall zone {zone} default-action {action}"

    def delete_zone_default_action(self, *, zone: str) -> str:
        return f"delete firewall zone {zone} default-action"

    def zone_interface(self, *, zone: str, interface: str) -> str:
        return f"set firewall zone {zone} interface {interface}"

    def delete_zone_interface(self, *, zone: str, interface: str) -> str:
        return f"delete firewall zone {zone} interface {interface}"

    #: VyOS 1.5 moved shaping under `set qos policy shaper ...`, but no shipped lab
    #: state exercises that tree, and the 1.3 `traffic-policy` spelling is exactly
    #: the kind of stale syntax this backend already had to shed once (see the
    #: firewall note above). Refused rather than guessed until a live commit
    #: verifies the tree.
    def qos_class(self, *, interface: str, classid: str, parent: str, rate: str,
                  ceil: str | None, priority: str | None) -> str:
        raise ValueError("VyOS shaping syntax is unverified on the shipped image")

    def delete_qos_class(self, *, interface: str, classid: str) -> str:
        raise ValueError("VyOS shaping syntax is unverified on the shipped image")

    def qos_filter(self, *, interface: str, handle: str, priority: str, prefix: str,
                   classid: str) -> str:
        raise ValueError("VyOS shaping syntax is unverified on the shipped image")

    def delete_qos_filter(self, *, interface: str, handle: str,
                          priority: str, classid: str) -> str:
        raise ValueError("VyOS shaping syntax is unverified on the shipped image")


_BACKEND = VyOSBackend()
register(KIND, _BACKEND)
register(ABSTRACT_KIND, _BACKEND)
