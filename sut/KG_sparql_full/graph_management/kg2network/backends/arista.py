"""Arista EOS dialect: the campus labs' layer-2 access and aggregation switches.

EOS configuration is modal: a line applies in the mode the lines before it entered,
so a port's setting is two lines, `interface Ethernet3` then `shutdown`. The ANI
applies a target's commands in order in one configuration session
(`ContainerLabExecutor.run_eos_cli_batch`), which is what makes a block of lines one
command here. The methods the reconcilers read as native blocks -- admin state, MTU,
VLAN membership -- therefore return the block as a list. The single-line paths (an
interface address, a route, a firewall rule) cannot carry the mode they need and
refuse, which the reconcilers report as unrepresentable: the campus switches are pure
layer 2, and the only address on one is the MLAG peer SVI's.

Ground truth is the reference state benchmarks/testbeds/campus_fabric.py renders,
applied live on cEOS 4.36.1F.
"""
from __future__ import annotations

from . import register

KIND = "arista_ceos"

_LAYER_TWO = "an Arista switch of these labs is pure layer 2"


def _interface(interface: str, subinterface: str | None) -> str:
    # EOS has no dotted subinterface on a switchport; a VLAN's L3 interface is its SVI,
    # `Vlan<id>`, which the graph names as an interface of its own.
    if subinterface:
        raise ValueError(f"EOS has no subinterface {interface}.{subinterface} on a switchport")
    return f"interface {interface}"


class AristaBackend:
    kind = KIND
    path_selective_delete = True

    # -- interface state -------------------------------------------------------
    def interface_admin_state(self, *, interface: str, subinterface: str | None,
                              enabled: bool) -> list[str]:
        return [_interface(interface, subinterface), "no shutdown" if enabled else "shutdown"]

    def interface_mtu(self, *, interface: str, subinterface: str | None, layer: str,
                      mtu: int | None) -> list[str]:
        # EOS's `mtu` is the IP MTU, the one the parser states on the L3 interface.
        if layer != "ip":
            raise ValueError(
                f"EOS's interface `mtu` is the IP MTU; there is no {layer} MTU to set on "
                f"{interface} here")
        return [_interface(interface, subinterface),
                "no mtu" if mtu is None else f"mtu {int(mtu)}"]

    def routing_instance_admin_state(self, *, vrf: str, enabled: bool) -> str | None:
        return None  # `ip routing` is not a switch these labs ever turn on

    # -- VLAN membership ---------------------------------------------------------
    #: A trunk's VLANs are its `allowed vlan` list, an access port's its one access VLAN.
    #: Moving an access port is a leave (back to VLAN 1) then a join: VLAN_LEAVE sorts
    #: before VLAN_JOIN, and both land in the target's one session, committed together.
    def vlan_member(self, *, port: str, vlan: int, tagged: bool) -> list[str]:
        if tagged:
            return [f"interface {port}", f"switchport trunk allowed vlan add {vlan}"]
        return [f"interface {port}", f"switchport access vlan {vlan}"]

    def delete_vlan_member(self, *, port: str, vlan: int, tagged: bool) -> list[str]:
        if tagged:
            return [f"interface {port}", f"switchport trunk allowed vlan remove {vlan}"]
        return [f"interface {port}", "no switchport access vlan"]

    # -- what a layer-2 switch does not carry --------------------------------------
    def static_route(self, *, prefix: str, next_hop: str | None, discard: bool,
                     group: str | None) -> str:
        raise ValueError(f"no static route: {_LAYER_TWO}")

    def delete_static_route(self, *, prefix: str, next_hop: str | None = None,
                            discard: bool = False) -> str:
        raise ValueError(f"no static route: {_LAYER_TWO}")

    def next_hop_group(self, *, group: str, index: int, address: str) -> str | None:
        return None

    def delete_next_hop_group(self, *, group: str) -> str | None:
        return None

    def interface_address(self, *, interface: str, address: str,
                          subinterface: str | None) -> str:
        raise ValueError(
            f"an address on {interface} is two EOS lines (the interface, then the "
            f"address), which a single-command path cannot carry; {_LAYER_TWO}")

    def delete_interface_address(self, *, interface: str, address: str,
                                 subinterface: str | None) -> str:
        raise ValueError(
            f"an address on {interface} is two EOS lines (the interface, then the "
            f"address), which a single-command path cannot carry; {_LAYER_TWO}")

    def _filtering(self, *args, **kwargs):
        raise ValueError(f"no filtering policy is modelled on an Arista switch: {_LAYER_TWO}")

    firewall_rule = delete_firewall_rule = delete_firewall_rule_matcher = _filtering
    firewall_ruleset = delete_firewall_ruleset = _filtering
    firewall_rule_path = firewall_ruleset_path = _filtering
    firewall_base_chain_default = delete_firewall_base_chain_default = _filtering
    zone_pair_binding = delete_zone_pair_binding = _filtering
    zone_interface = delete_zone_interface = _filtering
    hook_binding = delete_hook_binding = hook_binding_key = _filtering

    def _qos(self, *args, **kwargs):
        raise ValueError(f"no QoS policy is modelled on an Arista switch: {_LAYER_TWO}")

    qos_class = delete_qos_class = qos_filter = delete_qos_filter = _qos


register(KIND, AristaBackend())
