"""What a platform backend must provide.

Every method returns the command text for one platform. A single logical change may
need several lines on one platform and one on another, so the firewall methods return a
list: ANI rejects a command carrying ';' or a newline, and joining them here would push
that failure to the device.
"""
from __future__ import annotations

import re
from typing import Protocol

#: A firewall matcher naming one of the device's own groups instead of a prefix, in
#: the device's spelling below ``source``/``destination``: ``group address-group
#: SRV-FTP``. A VyOS rule references the group by name; the group's members are the
#: group's own configuration, which a rule edit neither reads nor writes.
FIREWALL_GROUP = re.compile(
    r"^group (address-group|network-group) ([A-Za-z0-9][A-Za-z0-9_.-]*)$")


def firewall_group(value: str | None) -> tuple[str, str] | None:
    """``(kind, name)`` when a matcher value names a native group, else None."""
    found = FIREWALL_GROUP.match(value) if isinstance(value, str) else None
    return (found.group(1), found.group(2)) if found else None


def native_block(rendered: str | list[str] | tuple[str, ...]) -> tuple[str, ...]:
    """A backend's rendering of one native change as the block of lines it executes.

    One line on most platforms; a modal one (Arista EOS: `interface Ethernet3`, then
    `shutdown`) renders the mode it needs first, and returns the lines as a list.
    """
    return (rendered,) if isinstance(rendered, str) else tuple(rendered)


class Backend(Protocol):
    kind: str

    #: Whether `delete_static_route` withdraws the one path it names rather than the
    #: whole destination. False on a platform that keys a destination: Linux accepts
    #: `ip route del <prefix> via <hop>` but removes the multipath route entirely, and
    #: the SR Linux command names only the prefix. Declared rather than inferred from
    #: the rendered text, because Linux renders the two forms differently and then
    #: ignores the difference. A route emitter refuses to withdraw one path of several
    #: where this is False.
    path_selective_delete: bool = True

    #: The VLAN an access port is in when its configuration names none, None where the
    #: platform has no such default. The port is in it through the absence of a line,
    #: so neither leaving it nor joining it once the port has left its own VLAN changes
    #: the configuration, and a device answers such a block alone with no difference,
    #: which the ANI reports as a failed change (EOS: VLAN 1). Read with getattr: the
    #: backends implement this protocol structurally and do not inherit its defaults.
    default_access_vlan: int | None = None

    # -- routing ---------------------------------------------------------------
    def static_route(self, *, prefix: str, next_hop: str | None, discard: bool,
                     group: str | None) -> str:
        """Command that installs a static route."""

    def delete_static_route(self, *, prefix: str, next_hop: str | None = None,
                            discard: bool = False) -> str:
        """Command that removes it again.

        `next_hop`/`discard` name the single path to withdraw. A platform that keys a
        route by prefix alone ignores them; one that hangs each path under the prefix
        uses them so the siblings of an ECMP route survive.
        """

    def next_hop_group(self, *, group: str, index: int, address: str) -> str | None:
        """Command that defines a next-hop group, or None if the platform has none."""

    def delete_next_hop_group(self, *, group: str) -> str | None:
        """Command that removes a group this compiler created, or None if the platform
        has no group object. Only ever used to compensate a group we minted: deleting one
        the device already had would take every other route riding it down with it."""

    def discard_group(self) -> tuple[str, str] | None:
        """(group name, command defining it) when the platform expresses a discard as a
        special next-hop group, or None when `static_route(discard=True)` is one line.

        SR Linux is the case that needs it: `route <p> blackhole` is not in this
        release's schema -- the schema hangs `blackhole` under `next-hop-groups group`
        -- so a discard route is a route pointing at a blackhole group. Verified against
        the live device: the inline form is a parsing error, the group form withdraws
        the traffic and rolls back cleanly."""
        return None

    def multipath_route(self, *, prefix: str, next_hops: tuple[str, ...]) -> str | None:
        """One command carrying every path of a destination, or None.

        Only for a platform whose install REPLACES a destination instead of adding a
        path to it. A platform that names each path separately leaves this undefined
        and the caller falls back to `static_route` per path.
        """
        return None

    # -- interface state -------------------------------------------------------
    def interface_admin_state(self, *, interface: str, subinterface: str | None,
                              enabled: bool) -> str:
        """Command that administratively enables or disables an interface.

        `subinterface` is the index the graph carries on an L3 interface named after a
        dot (`ethernet-1/1.0`, `bond0.100`); None addresses the port itself. Whether the
        two are distinct objects or one dotted name is the platform's business, which is
        why the caller passes them apart and each backend rejoins them its own way.

        One method for both directions rather than an enable/disable pair: every platform
        writes the two as the same path with the value flipped, so a pair would duplicate
        the path and let the two spellings drift.
        """

    def interface_mtu(self, *, interface: str, subinterface: str | None, layer: str,
                      mtu: int | None) -> str:
        """Command that sets one layer's MTU on an interface, or clears it to the platform
        default when `mtu` is None.

        `layer` comes from the class of the individual carrying `:interfaceMtu`, which is
        what says WHICH MTU the value is (ontologyMultiLayers.ttl): "port" for an
        :L1Interface (the media MTU), "l2" for an :L2Interface, "ip" for an :L3Interface
        (the IP MTU, the one Linux and VyOS simply call `mtu`). A layer the platform has
        no leaf for raises ValueError, which the reconciler reports as unrepresentable:
        writing the value into another layer's leaf would set a different MTU than the
        graph states. Clearing raises where the platform has no configured default to
        return to.
        """

    def routing_instance_admin_state(self, *, vrf: str, enabled: bool) -> str | None:
        """Command that administratively enables or disables a routing instance.

        None when the platform has no such switch for that instance, which the caller
        reports by name rather than approximating with an interface state.
        """
        return None

    # -- addressing ------------------------------------------------------------
    def interface_address(self, *, interface: str, address: str,
                          subinterface: str | None) -> str:
        """Command that assigns an IPv4 address to an interface."""

    def delete_interface_address(self, *, interface: str, address: str,
                                 subinterface: str | None) -> str:
        """Command that removes it again."""

    # -- filtering -------------------------------------------------------------
    def firewall_rule(self, *, ruleset: str, order: int, action: str,
                      protocol: str | None, destination_port: str | None,
                      source: str | None, destination: str | None,
                      state: tuple[str, ...] = ()) -> list[str]:
        """Commands installing one rule at a position in an ordered ruleset.

        `state` carries the connection states the rule matches on, empty when it
        constrains none. A platform with no connection tracking refuses a
        non-empty one rather than dropping it: the states are often a rule's only
        condition, and installing it without them widens the rule instead of
        narrowing it.
        """

    def delete_firewall_rule(self, *, ruleset: str, order: int) -> list[str]:
        """Commands removing the whole rule, every matcher it carries included."""

    def delete_firewall_rule_matcher(self, *, ruleset: str, order: int,
                                     matcher: str, value: str | None = None) -> str:
        """Command clearing ONE matcher of a rule, leaving the rest of it alone.

        `matcher` is one of the field names this protocol's `firewall_rule` takes:
        protocol, destination_port, source, destination. `value` is what the matcher
        held, for a platform whose path depends on it (a VyOS group lives under
        `source group`, an address under `source address`).

        A rule on the device carries matchers the graph has no vocabulary for --
        `state established`, `icmp type-name` -- and 37 of the 57 rules in the
        shipped firewall state do. Rebuilding a rule by deleting it and setting
        the six fields back destroys those, and on the return-traffic rule that
        turns a first-match ruleset into accept-any while the plan reports
        success. So a modification clears only what the graph says was dropped.
        """

    def firewall_ruleset(self, *, ruleset: str, default_action: str) -> str:
        """Command installing a named ruleset with its default action."""

    def delete_firewall_ruleset(self, *, ruleset: str) -> str:
        """Command removing the whole ruleset, any remaining rules included."""

    def firewall_rule_path(self, *, ruleset: str, order: int) -> tuple[str, ...]:
        """The configuration path of one rule, as the tokens a `set` line starts with.

        Used to restore the observed leaves of a rule exactly, whatever the graph
        modelled of it: the leaves come from the device, the path from here.
        """

    def firewall_ruleset_path(self, *, ruleset: str) -> tuple[str, ...]:
        """The configuration path of one ruleset, for restoring its own leaves."""


    def firewall_base_chain_default(self, *, chain: str, table: str,
                                    default_action: str) -> str:
        """Command setting the terminal action of one built-in firewall chain.

        A built-in chain is not a named ruleset.  Keeping this operation separate
        prevents ``forward/filter`` from being rendered under ``ipv4 name`` merely
        because both RDF resources carry the display label ``forward-filter``.
        """

    def delete_firewall_base_chain_default(self, *, chain: str,
                                           table: str) -> str:
        """Command removing exactly one built-in chain's default-action leaf."""

    # -- zones -----------------------------------------------------------------
    def zone_pair_binding(self, *, to_zone: str, from_zone: str,
                          ruleset: str) -> str:
        """Command binding a ruleset to the traffic from one zone into another.

        The argument order mirrors the platform's: VyOS spells the pair
        `zone <to> from <from>`, while the ruleset is conventionally named
        `<from>-TO-<to>` -- the caller passes the ruleset name the graph states
        rather than assembling it, so the convention cannot drift into a guess.
        """

    def delete_zone_pair_binding(self, *, to_zone: str, from_zone: str) -> str:
        """Command removing the binding again, the ruleset itself untouched."""

    def zone_interface(self, *, zone: str, interface: str) -> str:
        """Command placing an interface into a zone (creating the zone if new)."""

    def delete_zone_interface(self, *, zone: str, interface: str) -> str:
        """Command removing it from the zone.

        Taking a zone's LAST interface refuses to commit on VyOS; the failure is
        loud at the device, which is the intended reading for an edit this
        compiler has no zone-deletion story for yet.
        """

    # -- VLAN membership --------------------------------------------------------
    def vlan_member(self, *, port: str, vlan: int, tagged: bool) -> list[str] | None:
        """Commands binding ``port`` into VLAN ``vlan``, in executable order.

        ``tagged`` is the port's live mode: a trunk carries the VLAN as a tagged
        subinterface, an access port as its untagged subinterface. None when the
        platform does not model VLAN membership.
        """
        return None

    def delete_vlan_member(self, *, port: str, vlan: int, tagged: bool) -> list[str] | None:
        """Commands taking ``port`` out of VLAN ``vlan``; the exact inverse of
        :meth:`vlan_member` for the same mode."""
        return None

    def vlan_declaration(self, *, vlan: int) -> list[str] | None:
        """Commands declaring VLAN ``vlan`` in the device's own VLAN database, the one
        its ports join it from; None when the platform has no declaration this compiler
        writes (an SR Linux VLAN is a mac-vrf with settings of its own).

        The graph holds no VLAN database per device: one :VLANid per number is shared by
        every device. A declaration is therefore never what a graph edit asks for on its
        own but what a join needs, written when the live device lacks the VLAN.
        """
        return None

    def delete_vlan_declaration(self, *, vlan: int) -> list[str] | None:
        """The exact inverse of :meth:`vlan_declaration`: only ever a compensation, for a
        VLAN this compiler declared on a device that did not have it."""
        return None

    def port_mode(self, *, port: str, trunk: bool, implicit_allowed: bool) -> list[str] | None:
        """Commands putting switchport ``port`` in trunk (802.1Q-tagged) mode, or in access
        mode when ``trunk`` is False; None when the platform does not write a port's mode.

        ``implicit_allowed`` is True when the port's live configuration names no trunk
        allowed list. Contract: a trunk this makes carries no VLAN beyond the explicit
        list it already had -- none when it had none -- so that the trunk carries exactly
        the VLANs the joins after it add.
        """
        return None

    def revert_port_mode(self, *, port: str, trunk: bool, implicit_allowed: bool) -> list[str] | None:
        """The exact inverse of :meth:`port_mode` called with the same arguments."""
        return None

    # -- traffic shaping -------------------------------------------------------
    #: Where a ruleset is consulted, stated directly rather than through a zone pair.
    #: A VyOS base chain jumps into it from a numbered rule; an SR Linux interface binds
    #: it as an ACL filter. Both forms are :HookPolicy in the graph and the difference
    #: between them lives here.
    def hook_binding(self, *, chain: str, ruleset: str, table: str | None = None,
                     order: int | None = None, interface: str | None = None
                     ) -> tuple[str, ...]:
        """Every line that installs one binding, in the order the device wants them."""

    def delete_hook_binding(self, *, chain: str, ruleset: str, table: str | None = None,
                            order: int | None = None, interface: str | None = None
                            ) -> str:
        """The single line that withdraws the binding `hook_binding` installs."""

    def hook_binding_key(self, *, chain: str, ruleset: str, table: str | None = None,
                         order: int | None = None, interface: str | None = None
                         ) -> tuple:
        """What addresses one binding natively, so two hooks can be told apart.

        Not an identity in the ontology's sense: it is the address the device keys the
        binding by, and the platforms disagree about it. A VyOS jump rule is keyed by
        its rank and rewrites in place when only its target changes; an SR Linux ACL
        binding is keyed by the filter it names as well, so naming another filter is a
        different binding and the first keeps applying until it is withdrawn. An
        emitter that assumed one shape left the old binding standing on the other.
        """

    def qos_class(self, *, interface: str, classid: str, parent: str, rate: str,
                  ceil: str | None, priority: str | None) -> str:
        """Command that installs or rewrites one shaping class on an interface.

        `rate`/`ceil` arrive as the platform printed them ("8Mbit"); normalising the
        spelling is the backend's business. `ceil` is None when the graph names no
        circuit rate and `priority` when the class states none -- both mean "emit no
        token for it", never "invent a value". What the platform then does is its own
        semantics: HTB reads an omitted ceil as ceil=rate, so on a class whose device
        carried a wider ceiling the rewrite narrows it -- the graph simply cannot
        state a leaf ceiling (no ontology property), and the circuit rate the emitter
        passes as `ceil` is the closest graph-derivable truth.
        """

    def delete_qos_class(self, *, interface: str, classid: str) -> str:
        """Command that removes it again.

        Only safe once no classifier steers traffic into the class -- the kernel
        refuses with "HTB class in use" otherwise -- which is why the emitter orders
        the classifier's removal first.
        """

    def qos_filter(self, *, interface: str, handle: str, priority: str, prefix: str,
                   classid: str) -> str:
        """Command that installs the classifier steering a prefix into a class."""

    def delete_qos_filter(self, *, interface: str, handle: str,
                          priority: str, classid: str) -> str:
        """Command that removes the classifier at that priority again."""
