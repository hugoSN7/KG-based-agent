# campus_medium_iot ContainerLab Topology

[`campus_medium`](../campus_medium/README.md) with a sixth LAN VLAN, 170, for four IoT
devices, one behind each access switch. It exists for one scenario,
`vlan.vlan_rollout`
([`scenarios/vlan/vlan_rollout.yaml`](../../../../scenarios/vlan/vlan_rollout.yaml)):
the VLAN is gone from every switch and from the firewall, and the subject is asked to
create one for the devices again, on every switch, with its gateway in zone `TRUST` and a
DHCP pool. No other scenario is compiled on this topology
(`scenarios/topology_applicability.json`): the rest of the catalog stays on
`campus_medium`.

The executable descriptor is `scenarios/topologies/campus_medium_iot.yaml`. The VLAN's
segment, `iot_vlan`, is marked `new_vlan: true`, and the scenario binds to that mark.

Why campus_medium: the firewall reaches the whole LAN through one LACP bundle (`bond0`)
over the MLAG pair, so a VLAN that spans every switch needs one gateway vif. On
campus_small, each access switch has its own firewall port, so that VLAN would need a
VyOS bridge across those ports, and the KG SUT's VyOS backend has no bridges.

## What it adds to campus_medium

| VLAN | Group | Gateway (`firewall`) | Access switch, port | Node | Address |
|---|---|---|---|---|---|
| 170 | IOT | `bond0.170` 10.0.7.1/24, zone `TRUST` | switch-access-1 `Ethernet5` | iot-access-1 | 10.0.7.151, DHCP |
| | | | switch-access-2 `Ethernet5` | iot-access-2 | 10.0.7.152, DHCP |
| | | | switch-access-3 `Ethernet5` | iot-access-3 | 10.0.7.153, DHCP |
| | | | switch-access-4 `Ethernet5` | iot-access-4 | 10.0.7.154, DHCP |

- **Switches**: VLAN 170 (`KG_VLAN_170`) on all six. It is allowed on every access
  switch's uplink (`Port-Channel1`) and on every aggregate port-channel toward the access
  switches and the firewall (`Port-Channel1`–`5`). The MLAG peer-link (`Port-Channel999`)
  has no allowed list, so it carries every VLAN, a new one included, and neither the fault
  nor the subject touches it. The devices' ports are untagged access ports.
- **Firewall**: the vif `bond0.170` in zone `TRUST`. The IoT subnet is in no address group,
  so `TRUST-INTRA`'s default drop keeps the devices apart from the other user groups.
  Its rule 40 still lets them ping the LAN resolver, and `TRUST-DMZ`, `TRUST-UNTRUST` and
  the NAT rule for 10.0.0.0/8 give them the DMZ web server and the Internet.
- **DHCP**: a shared-network `KG_VLAN_170` (subnet-id 170) with the default router, the
  LAN resolver 10.0.3.53, the domain `campus.lab`, and a reservation per device keyed on
  its pinned MAC (`02:00:0a:00:07:97`–`9a`).
- **No DNS name**: the devices are absent from `campus.lab` on purpose. No probe may read
  their declared address (see below).
- **Requirements**: twelve required paths, from each device to dns-access-4, web-dmz
  and external1. No required path, isolation requirement or DNS record ends at a device.

Everything else is campus_medium's. `states/healthy.json` is campus_medium's 653
commands plus 60, none removed. What changed: the trunks' allowed lists gained 170, and
bond0's description changed.

## The reference state and the scenario

The reference state holds the VLAN, as `campus_vlan.py` and `campus_fabric.py` render it,
so that the healthy check proves the design works before the subject is handed the lab.

The fault takes it away, one switch at a time
(`campus_vlan.switch_withdraw_commands`): each trunk `allowed vlan remove 170`, the
devices' ports `default interface`, then `no vlan 170`. It then takes the gateway side
off the firewall in one commit (`campus_vlan.gateway_withdraw_commands`): the vif's zone
membership, its DHCP shared-network, then the vif. Finally it has each device release its
lease and ask again, and udhcpc keeps asking in the background.

The restore writes the same lines back (`switch_restore_commands`, `gateway_commands`,
equal to the reference state's lines) and renews the devices.

The subject may recreate the VLAN under any ID and in any subnet, so the oracles read
neither:

- the devices are only sources of required paths, and the destinations keep their
  addresses;
- the broadcast domain is a TTL-1 mesh between the devices, pinged on the addresses they
  hold when measured;
- the border is checked on those live addresses: external1, web-dmz and srv-site toward
  each device, and host-access-1 (CORP) both ways;
- a device must resolve `host-access-1.campus.lab` through the resolver its lease names.

Nor does the subject read the reference's ID, unless the precise wording gives it: the ANI's
`get_topology` leaves `bond0.170` out of its answer (v0.12, the `new_vlan` mark), and with it
every subject's list of the ports an endpoint shares a segment with. The run of 2026-12-17
(seed 745301852) was made before that and read it.

## Files

- `topology.clab.yml`: 23 nodes and 28 links, campus_medium's plus the four devices on
  each access switch's `eth5`, pinned MACs, management network `172.27.1.0/24`, next to
  campus_medium's `172.27.0.0/24`: every other `172.2x.0.0/24` is another testbed's, a
  Docker network's on the bench host (`172.25.0.0/24`), the next /16 Docker's default
  pools hand out (`172.20`), or holds the MLAG peer SVI (`172.31.0.0/30`);
- `states/generate_healthy_state.py`: campus_medium's generator, with VLAN 170's gateway,
  zone and DHCP lines from `campus_vlan`; edit it or the descriptor, not the JSON;
- `states/healthy.json`: 713 commands (77 `shell`, 293 `eos_cli`, 343 `vyos_cli`); no
  greenfield variant;
- `ceos/`, `dhcp/`, `dns/`: campus_medium's, unchanged.

## Deploy, apply and verify

```bash
containerlab deploy -t benchmarks/testbeds/containerlab/campus_medium_iot/topology.clab.yml

./scripts/apply_healthy_state.py \
  --state benchmarks/testbeds/containerlab/campus_medium_iot/states/healthy.json \
  --topology scenarios/topologies/campus_medium_iot.yaml \
  --verify --verify-timeout 180
```

It holds campus_medium's six cEOS containers: about 90 s each to boot and 1–1.5 GB of
memory each. It has its own lab name and management subnet, but the bench runs one
campus lab at a time.

## Validation

Not yet run on a lab.
