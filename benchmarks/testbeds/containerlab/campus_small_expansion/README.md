# campus_small_expansion ContainerLab Topology

[`campus_small`](../campus_small/README.md) with a second building: two new Arista cEOS
access switches cabled straight to the firewall's spare ports, `eth8` and `eth9`, with
two endpoints of two groups behind each. It exists for one scenario, `vlan.switch_commissioning`
([`scenarios/vlan/switch_commissioning.yaml`](../../../../scenarios/vlan/switch_commissioning.yaml)):
the new switches are racked and cabled, the firewall ports they arrive on serve none of
their VLANs yet, and the subject is asked to put both into service. No other scenario is compiled on this
topology (`scenarios/topology_applicability.json`): the rest of the catalog stays on
`campus_small`.

The executable descriptor is `scenarios/topologies/campus_small_expansion.yaml`. The
new switches carry the `new_access_switch` role, which is what the scenario binds to.

## What it adds to campus_small

The numbering is campus_large's building C (VLAN 2X0 is 10.0.1X.0), whose VLANs are free
here (campus_large already uses 150 and 160 for FINANCE and SERVERS). bms-access-8 is this
lab's own: campus_large has one desk behind switch-access-8, and one desk cannot show
whether its switch keeps two groups apart.

| VLAN | Group | Gateway (`firewall`) | Access switch, port | Node | Address |
|---|---|---|---|---|---|
| 200 | CORP | `eth8.200` 10.0.10.1 | switch-access-7 `Ethernet3` | host-access-7 | 10.0.10.150, DHCP |
| 210 | VOIP | `eth8.210` 10.0.11.1 | switch-access-7 `Ethernet4` | phone-access-7 | 10.0.11.150, DHCP |
| 220 | BMS | `eth9.220` 10.0.12.1 | switch-access-8 `Ethernet4` | bms-access-8 | 10.0.12.150, DHCP |
| 240 | GUESTS | `eth9.240` 10.0.14.1 | switch-access-8 `Ethernet3` | host-access-8 | 10.0.14.150, DHCP |

- **Trunks**: `switch-access-7 Ethernet1`–`firewall eth8` (VLANs 200, 210) and
  `switch-access-8 Ethernet1`–`firewall eth9` (VLANs 220, 240), one plain port each, as
  campus_small's two.
- **Firewall**: the four vifs in zone `TRUST`, LLDP on `eth8` and `eth9`, the new
  subnets in the `CORP`, `VOIP`, `BMS` and `GUESTS` groups, so that the existing rulesets give
  the new desks what their groups already have.
- **DHCP and DNS**: a reservation per desk, keyed on its pinned MAC (pools `KG_VLAN_200`,
  `KG_VLAN_210`, `KG_VLAN_220`, `KG_VLAN_240`), and their names in `dns/access/db.campus.lab`.
- **Requirements**: seven required paths from the new desks (host-access-7 to
  host-access-1 and web-dmz, phone-access-7 to host-access-2, host-access-8 to external1
  and dns-access-4, bms-access-8 to sftp-dmz and srv-site) and two isolated pairs (external1 to host-access-7, web-dmz to
  host-access-8).

Everything else is campus_small's, line for line: `states/healthy.json` is
campus_small's 415 commands plus 98, none removed.

## The reference state and the scenario

The reference state configures the new switches too, as `campus_fabric.py` renders
them, so that the healthy check proves the design works before the subject is handed
the lab. The scenario's fault then takes the drawn switch (m1) or both (m2) back to
`ceos/startup.cfg` (`campus_fabric.startup_reset_commands`: each declared port
`default interface`, each VLAN `no vlan`), takes the gateway side of its VLANs off the
firewall port it is cabled to (`campus_vlan.gateway_withdraw_commands`: the vif's zone
membership, its DHCP pool, then the vif), and has each desk behind it release its lease
and ask again; udhcpc keeps asking in the background. What the design prepared on the
firewall stays: the port's description, LLDP, the groups and the zone
policies. Its restore writes the switch's reference lines back, then the gateway's
(`campus_vlan.gateway_commands`, from the descriptor's vif descriptions and DHCP tables,
equal to the reference state's lines), and renews the same desks.

The repair is judged by the scenario's own oracle
(`scenarios/oracles/vlan/switch-commissioning/repair-v1.yaml`), and the healthy check asks
the reference network the same five questions: the required paths, the isolated pairs, no
ARP reply between two new desks of different groups, no reply to a foreign zone on the
address a new desk holds, a LAN name resolved by every new desk. None reads a VLAN ID, a
gateway or a leased address.

The ANI's `get_topology` leaves `eth8.200`, `eth8.210`, `eth9.220` and `eth9.240` out of its answer
(v0.12, the `new_access_switch` role), and with it every subject's list of the ports an
endpoint shares a segment with: the fault takes them off, and the subject numbers its own.
In m1, the vifs of the switch that stays in service are left out too.

Nor do the devices give the reference's VLAN IDs while the switches are out of service. The
switches hold their startup configuration alone. On the firewall, unlike campus_small's
trunks, `eth8` and `eth9` have a description that names their switch without its VLANs, and
no shaper: its classes would match the vifs the fault takes off, and name them.

## Files

- `topology.clab.yml`: 21 nodes and 20 links, campus_small's plus the two switches and
  four endpoints, pinned MACs, management network `172.30.0.0/24`;
- `states/generate_healthy_state.py`: campus_small's generator with the tables above;
  edit it, not the JSON;
- `states/healthy.json`: 513 commands (77 `shell`, 83 `eos_cli`, 353 `vyos_cli`); no
  greenfield variant;
- `ceos/`, `dhcp/`, `dns/`: campus_small's, with the four names added to the LAN zone.

## Deploy, apply and verify

```bash
containerlab deploy -t benchmarks/testbeds/containerlab/campus_small_expansion/topology.clab.yml

./scripts/apply_healthy_state.py \
  --state benchmarks/testbeds/containerlab/campus_small_expansion/states/healthy.json \
  --topology scenarios/topologies/campus_small_expansion.yaml \
  --verify --verify-timeout 180
```

It holds four cEOS containers (campus_small two): about 90 s each to boot and 1–1.5 GB
of memory each. It has its own lab name and management subnet, but the bench runs one
campus lab at a time.

## Validation

Run on the live lab on 2026-12-18, with `vlan.switch_commissioning.m2` and the changes sent
through the ANI as a subject would. The reference state passes the healthy oracle (20
required paths, 7 isolated pairs, 6 pairs of desks without an ARP reply, 12 paths from a
foreign zone blocked, 4 names resolved), and none of the 7 paths of the new desks answers
under the fault. The judge's verdict on nine ways of putting the switches into service:

| What was written | Verdict | Probe that fails |
|---|---|---|
| The reference's plan | accepted | |
| VLANs 301 to 304, gateways at .254, leases from a range | accepted | |
| The reference's plan, trunks open to every VLAN | accepted | |
| Both switches left unconfigured, subnets untagged on `eth8` and `eth9` | refused | `separate_broadcast_domains` |
| The same for switch-access-8 alone | refused | `separate_broadcast_domains` |
| No resolver in any pool | refused | `name_resolution` |
| No resolver in bms-access-8's pool | refused | `name_resolution` |
| DMZ opened toward the LAN, leases from a range | refused | `denied_paths`, `closed_border` |
| switch-access-7 alone | refused | `required_paths`, `name_resolution` |

After each, the rollback left every device as the fault had, and the restore left every
device as the reference state has it.
