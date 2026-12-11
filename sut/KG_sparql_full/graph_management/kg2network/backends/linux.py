"""Linux endpoint dialect (iproute2).

Endpoints in the shipped labs carry a default route and nothing else:

    ip route replace default via 10.10.10.1

`replace` rather than `add` because it is idempotent: re-applying a plan must not fail
on "file exists", and the benchmark redeploys the lab between scenarios.
"""
from __future__ import annotations

from . import register

KIND = "linux"


class LinuxBackend:
    kind = KIND

    #: `ip route del <prefix> via <hop>` takes the whole multipath route, verified on
    #: the lab, so one path cannot be withdrawn on its own.
    path_selective_delete = False

    def static_route(self, *, prefix: str, next_hop: str | None, discard: bool,
                     group: str | None) -> str:
        destination = "default" if prefix in {"0.0.0.0/0", "default"} else prefix
        if discard:
            return f"ip route replace blackhole {destination}"
        if not next_hop:
            raise ValueError(f"Linux route to {destination} has no next hop")
        return f"ip route replace {destination} via {next_hop}"

    def delete_static_route(self, *, prefix: str, next_hop: str | None = None,
                            discard: bool = False) -> str:
        destination = "default" if prefix in {"0.0.0.0/0", "default"} else prefix
        # iproute2 matches on the whole selector, so naming the next hop removes that
        # path and leaves the other paths of a multipath route in place.
        if next_hop:
            return f"ip route del {destination} via {next_hop}"
        return f"ip route del {destination}"

    #: `ip route replace` sets the whole destination, so every path has to be in the
    #: one command; naming a single leg of an ECMP route silently removes the others.
    #: A single path renders exactly as `static_route` does, which keeps the shipped
    #: single-path states byte-identical.
    def multipath_route(self, *, prefix: str, next_hops: tuple[str, ...]) -> str | None:
        if not next_hops:
            return None
        destination = "default" if prefix in {"0.0.0.0/0", "default"} else prefix
        if len(next_hops) == 1:
            return f"ip route replace {destination} via {next_hops[0]}"
        legs = " ".join(f"nexthop via {hop}" for hop in next_hops)
        return f"ip route replace {destination} {legs}"

    def delete_next_hop_group(self, *, group: str) -> str | None:
        return None  # no group object to delete

    def next_hop_group(self, *, group: str, index: int, address: str) -> str | None:
        return None  # iproute2 has no equivalent; the next hop is named inline

    #: iproute2 names a VLAN subinterface as a device of its own (`eth0.100`), so the
    #: index folds into the device name exactly as it does on VyOS. The `dev` keyword
    #: is dropped because every one of the 24 interface lines in the shipped states
    #: spells it `ip link set eth1 up`, and a plan is compared against those.
    #: A Linux node's forwarding is a sysctl this compiler does not write; the
    #: reconciler reports the instance by name rather than approximating it.
    def routing_instance_admin_state(self, *, vrf: str, enabled: bool) -> str | None:
        return None

    def interface_admin_state(self, *, interface: str, subinterface: str | None,
                              enabled: bool) -> str:
        name = self._device(interface, subinterface)
        return f"ip link set {name} {'up' if enabled else 'down'}"

    def interface_mtu(self, *, interface: str, subinterface: str | None, layer: str,
                      mtu: int | None) -> str:
        # One MTU per Linux link, and it is the IP one: the host parser states it on the
        # L3 individual only (host_linux/parser.py, `mtu_L3`).
        name = self._device(interface, subinterface)
        if layer != "ip":
            raise ValueError(
                f"a Linux link has one MTU, the IP one; there is no {layer} MTU to set "
                f"on {name}")
        if mtu is None:
            # The kernel always runs a link at some MTU and keeps no "configured" leaf
            # to delete, so an absent value names no state to return to.
            raise ValueError(
                f"{name} on Linux has no default MTU to return to; the target graph "
                f"must state the MTU it wants on the L3 interface")
        return f"ip link set {name} mtu {int(mtu)}"

    def interface_address(self, *, interface: str, address: str,
                          subinterface: str | None) -> str:
        # `replace` for the same reason as routes: the plan must be re-appliable.
        return f"ip address replace {address} dev {self._device(interface, subinterface)}"

    def delete_interface_address(self, *, interface: str, address: str,
                                 subinterface: str | None) -> str:
        return f"ip address del {address} dev {self._device(interface, subinterface)}"

    @staticmethod
    def _device(interface: str, subinterface: str | None) -> str:
        """The name iproute2 addresses, subinterface folded in.

        The addressing methods used to drop the index and configure the parent port
        instead, which put a VLAN's address on the trunk.
        """
        return f"{interface}.{subinterface}" if subinterface else interface

    #: A Linux endpoint has no ruleset object in this ontology; filtering on a host is
    #: out of scope rather than unsupported syntax, so this reports it as such and the
    #: caller records an Unrepresentable instead of emitting something approximate.
    def firewall_rule(self, *, ruleset: str, order: int, action: str,
                      protocol: str | None, destination_port: str | None,
                      source: str | None, destination: str | None,
                      state: tuple[str, ...] = ()) -> list[str]:
        raise ValueError("filtering on a Linux endpoint is not modelled")

    def delete_firewall_rule(self, *, ruleset: str, order: int) -> list[str]:
        raise ValueError("filtering on a Linux endpoint is not modelled")

    def hook_binding_key(self, *, chain: str, ruleset: str, table: str | None = None,
                      order: int | None = None, interface: str | None = None) -> tuple:
        raise ValueError("filtering on a Linux endpoint is not modelled")

    def hook_binding(self, *, chain: str, ruleset: str, table: str | None = None,
                     order: int | None = None, interface: str | None = None
                     ) -> tuple[str, ...]:
        raise ValueError("filtering on a Linux endpoint is not modelled")

    def delete_hook_binding(self, *, chain: str, ruleset: str, table: str | None = None,
                            order: int | None = None, interface: str | None = None
                            ) -> str:
        raise ValueError("filtering on a Linux endpoint is not modelled")

    def delete_firewall_rule_matcher(self, *, ruleset: str, order: int,
                                     matcher: str, value: str | None = None) -> str:
        raise ValueError("filtering on a Linux endpoint is not modelled")

    def firewall_ruleset(self, *, ruleset: str, default_action: str) -> str:
        raise ValueError("filtering on a Linux endpoint is not modelled")

    def delete_firewall_ruleset(self, *, ruleset: str) -> str:
        raise ValueError("filtering on a Linux endpoint is not modelled")

    def zone_pair_binding(self, *, to_zone: str, from_zone: str,
                          ruleset: str) -> str:
        raise ValueError("zones on a Linux endpoint are not modelled")

    def delete_zone_pair_binding(self, *, to_zone: str, from_zone: str) -> str:
        raise ValueError("zones on a Linux endpoint are not modelled")

    def zone_default_action(self, *, zone: str, action: str) -> str:
        raise ValueError("filtering on a Linux endpoint is not modelled")

    def delete_zone_default_action(self, *, zone: str) -> str:
        raise ValueError("filtering on a Linux endpoint is not modelled")

    def zone_interface(self, *, zone: str, interface: str) -> str:
        raise ValueError("zones on a Linux endpoint are not modelled")

    def delete_zone_interface(self, *, zone: str, interface: str) -> str:
        raise ValueError("zones on a Linux endpoint are not modelled")

    #: `replace` for the same reason as routes and addresses; the rate spelling is
    #: lowercased because tc PRINTS "8Mbit" but the healthy states (and so the
    #: reference commands a plan is compared against) spell "8mbit" -- tc itself
    #: parses either.
    def qos_class(self, *, interface: str, classid: str, parent: str, rate: str,
                  ceil: str | None, priority: str | None) -> str:
        line = (f"tc class replace dev {interface} parent {parent} "
                f"classid {classid} htb rate {rate.lower()}")
        if ceil:
            line += f" ceil {ceil.lower()}"
        if priority:
            line += f" prio {priority}"
        return line

    def delete_qos_class(self, *, interface: str, classid: str) -> str:
        return f"tc class del dev {interface} classid {classid}"

    #: Plain `add` rather than `replace`: u32 filters have no stable identity without
    #: an explicit handle, so `replace` behaves as `add` anyway, and `add` is the
    #: spelling the shipped healthy states use -- a compiled plan stays
    #: byte-comparable to the reference commands.
    def qos_filter(self, *, interface: str, handle: str, priority: str, prefix: str,
                   classid: str) -> str:
        return (f"tc filter add dev {interface} parent {handle}: protocol ip "
                f"prio {priority} u32 match ip src {prefix} flowid {classid}")

    #: Deleting by priority takes EVERY u32 filter in that band, and HTB lets sibling
    #: classes share a priority (reproduced on the lab: two filters at prio 1, one
    #: delete, both gone). Naming a handle instead would only address filters this
    #: compiler installed -- the shipped states install theirs without one and tc
    #: assigns 800::800 upward -- so the band is the only handle available and the
    #: emitter refuses the delete when the graph shows the band is shared.
    def delete_qos_filter(self, *, interface: str, handle: str, priority: str,
                          classid: str) -> str:
        return (f"tc filter del dev {interface} parent {handle}: protocol ip "
                f"prio {priority} u32")


register(KIND, LinuxBackend())
