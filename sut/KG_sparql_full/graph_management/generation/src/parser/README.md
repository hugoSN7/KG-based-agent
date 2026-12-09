# `src/parser/` — from the collected configs to the export CSVs

Stage 2 of the pipeline. It reads what `src/collector/` wrote under
`data/network_configs/<node>/` and produces the CSV tables of `export_csv/`,
which the Knowledge Graph generation then maps to RDF.

```
data/network_configs/<node>/*.json   →   export_csv/<domain>/*.csv
```

---

## The layout: one directory per domain, one folder per device type inside it

A collected config is only readable by a parser that knows the platform that
wrote it. An SR Linux `operational_data.json` is native YANG, a Linux node's is the
text output of `tc` and `ip`, and neither parser can read the other's file. So each
domain — the kind of data being extracted — holds one folder per platform:

```
src/parser/
├── device_types.py                the registry and the dispatch
├── devices.py                     what an orchestrator hands to a parser
├── parser_all.py                  runs every domain the inventory calls for
│
├── arp/
│   ├── main_arp_parser.py         the orchestrator — no platform code at all
│   └── sr_linux/parser.py         ARP of a Nokia SR Linux switch
├── interfaces/
│   └── …                          same shape
└── …
```

The orchestrator never imports a platform module by name. It asks
`device_types.parser_for(domain, device_type)` for the one matching the device at
hand, so a platform is added by dropping a folder in each domain — no orchestrator
changes.

## The dispatch field: `device_type`

Each machine of the inventory `build.py` writes (`data/machines.ani.json`) names the folder its
parsers live in:

```json
{
  "name": "leaf1",
  "host": "clab-sme01-small-leaf1",
  "device_type": "sr_linux",
  "enabled": true
}
```

`type` says what the device does, `collector` says how the file was fetched —
neither says how the file is *shaped*, which is what a parser needs. Hence a
field of its own. The known values are declared in `device_types.py`:

| `device_type` | Role | Devices |
|---|---|---|
| `sr_linux` | switch | Nokia SR Linux |
| `switch_arista` | switch | Arista EOS: the campus labs' access and aggregation switches |
| `host_linux` | firewall | Linux node: shaped WAN edge (`wan1`), servers (`web1`, `app1`, `dns-int`, `dns-dmz`) |

`host_linux` has the `firewall` role because `role` selects which export family a
node's interfaces land in, not what the node is. See `device_types.py`.

A missing or misspelled value **stops the parsing at load time** rather than
leaving the node parsed by nobody:

```
ValueError: Missing or unknown `device_type` in data/machines.ani.json:
            'leaf1' -> 'srlinux'. Expected one of: sr_linux, host_linux.
```

That strictness is deliberate, and matches the `collector` field: an empty CSV
builds a KG silently missing a device instead of failing.

## The contract of a parser

Every module in a `<domain>/<device_type>/` folder exposes the same entry point:

```python
def parse(device, …) -> list[dict]      # or one dict, per domain
```

`device` is a `Device` ([devices.py](devices.py)) — the identity of the node and
its collected files, loaded lazily:

| | |
|---|---|
| `device.name` | logical name, as in the inventory |
| `device.host` | management hostname |
| `device.device_type` | `sr_linux`, `host_linux` |
| `device.role` | `switch` or `firewall`, from the registry |
| `device.content` | operational data if collected, else the config |
| `device.full_config` | `full_config.json` |
| `device.operational` | `operational_data.json` |
| `device.load(name)` | any other file the collection wrote for that node |

The exact signature and returned columns are the domain's, and are written out at
the top of its orchestrator.

## Domains

| Domain | Exports | Implemented for |
|---|---|---|
| `interfaces` | `interfaces/{sw,fw}_interfaces_export.csv` | SR Linux, Arista, VyOS, Linux |
| `mac` | `mac_addresses/mac_export.csv` | SR Linux, Arista, Linux |
| `lldp` | `lldp/lldp_neighbors.csv` | SR Linux, Arista |
| `arp` | `arp/arp_table.csv` | SR Linux |
| `cos` | `cos/fw_cos.csv` | Linux |
| `software` | `software/software_info.csv` | SR Linux, Arista, Linux |
| `mac_table` | `mac_table/mac_address_table.csv` | SR Linux, Arista |
| `users` | `users/users_mac_ip.csv` | — (derived from the CSVs above) |
| `dhcp` | `dhcp/dhcp_pools.csv`, `dhcp/dhcp_static_mappings.csv`, `dhcp/dhcp_service.csv` | SR Linux, VyOS |
| `routing_table` | `routing_table/routing_table.csv` | SR Linux, VyOS, Linux |
| `routing_instance` | `routing_table/routing_instance.csv` | SR Linux, VyOS, Linux |
| `PhysicalChassis` | `PhysicalChassis/physical_chassis.csv` | SR Linux, Arista, Linux |
| `security` | `security/fw_{hooks,rulesets,policies}.csv` | SR Linux, VyOS |
| `port_channel` | `port_channels/port_channels_export.csv` | Arista, VyOS |
| `mlag` | `mlag/mlag_config.csv`, `mlag/mlag_port-channel.csv` | Arista |

A `routing_instance` row is one instance: its name, administrative state, type and
member subinterfaces. Only SR Linux states the last two (`type mac-vrf`, `interface
ethernet-1/30.0`; members ','-joined); the L3 stage writes them as `:vrfType` on the
`:Routing_Table` and `:interfaceInVrf` from each member it made an `:L3Interface` of.

An `interfaces` row holds one IPv4 address. An interface with several (an EOS
`secondary`, a second VyOS `address`, a second `ip address add` on Linux, a second
SR Linux `ip-prefix`) gets one row per address, the same interface on each. The L3
stage gives that interface one `:interfaceAddress` per (device, interface, ip), and every interface table keys on the interface. Until 2026-11-19 the
Linux and SR Linux parsers kept the first address, the Arista one the primary, and
the VyOS one joined them in one cell (`"a,b"`); see
`tests/test_multi_address_interfaces.py`.

The domains of the platforms the labs of this benchmark deploy. `security` is
the one a switch reaches: an SR Linux `acl acl-filter` is a firewall ruleset and an
`acl interface` binding is an application of one, so the ACLs a fault installs on a
leaf land in the same three tables a VyOS firewall fills. Its fourth orchestrator,
`main_fw_zones.py`, stays VyOS-only — SR Linux has no zone model — and skips the
switches with the usual `⏭️` line.

The Arista parsers read what the ANI returns for an `arista_ceos` node --
`operational_data.json` the `show ... | json` views, `full_config.json` the running
configuration in EOS's JSON -- rather than upstream's NETCONF/OpenConfig documents,
and they share one reader of both, `arista_eos.py`. Their rows are upstream's
Arista model: a port-channel is the L2 interface over its members, and each VLAN a
port carries is a row with `Vlan<id>` for its L3. `mlag` is the domain only they
populate; its orchestrator pairs the two members of a domain on the port-channels
both declare. Upstream's Juniper parsers are not vendored: no lab deploys one.

`host_linux` is a containerlab `linux` node — the shaped WAN edge of the QoS lab,
whose `tc` policy is the only place that lab's QoS exists, and the servers `web1`,
`app1`, `dns-int` and `dns-dmz`. The two are told apart by the envelope's
`forwarding` field, which `build.py` sets from the roles the topology descriptor
gives the node — not by `net.ipv4.ip_forward`, which containerlab sets on every
Linux node: a server gets `:ipForwarding false` and `routing_enabled=False`
routes.

The WAN edge's domains are the reason the device type exists, and each one is there
because something breaks without it: `cos` is the point, `software` puts the node in
os_devices.csv (without which generate_rml_QoS filters its rules out), `interfaces`
types the L2Interface the rules are activated on, and `PhysicalChassis` gives those
interfaces a chassis to belong to. The last two were found by SHACL, not by reading
the code.

`software` also reads the node's listening sockets (`ss -Hlntu`, the `sockets`
command of the ANI's Linux read): a bind on port 53 of a data-plane address
(loopback and management binds aside) makes the node a DNS server, as bind is on
`dns-int` and `dns-dmz`. The addresses go to the `dns_addresses` column, and the KG
keys the `DNSService` on them — the same individual a DHCP pool announcing that
resolver points at.

`mac` reads `link/ether` from `ip -o link show`. Besides the MAC of each
L2Interface, it is what places a server on the topology: a server sends no LLDP, so
`generate_rml_L1.derive_host_links` states its `isWiredTo` from the neighbour port
whose MAC table (or, failing that, ARP table, sub-interface brought back to its
port) learnt that MAC. Management ports, ports already wired by LLDP and other Linux
nodes are excluded, and a MAC seen on more than one remaining port states no cable.
Such a cable is observed rather than announced: it exists only once the server has
sent a frame. Upstream primes the tables with a ping from each Linux node before
collecting; this SUT has no second channel to the network and does not, so a server
that has been silent since the lab was deployed simply gets no cable.

An SR Linux lab parses ten of the eleven: `cos` is the one entry no switch feeds,
and a lab with no `wan1` skips it. Skipped, not failed.

There used to be a `vlans` domain, removed because its parsers re-derived `mode`
and `vlans` from the interface tree the `interfaces` parsers already read — a
second computation of two columns rather than a domain of its own, and a second
place to fix whenever the VLAN of a port got harder to work out. The VLANs of the
graph come from the `vlans` column of the interface CSVs, which
`generate_rml_L2.py` turns into `:VLANid` / `:accessVlan` / `:trunkAllowedVlan` and `generate_rml_L3.py`
into `:onVlan`. The `mode` column gives each L2 interface its `:interfaceMode` since
2026-11-20: "access" or "trunk" when a row of the port says ACCESS or TRUNK (TRUNK
first, `l2_mode`), nothing for a port whose rows say ROUTED, MANAGEMENT or N/A; see
`tests/test_interface_mode.py`. A VLAN as an object in its own right — its name, its admin state,
a VLAN defined with no member port — has no home yet, and would need the ontology
to grow one.

The order in `parser_all.py` matters: `mac` and `lldp` read the interface CSVs
back, and `users` reads the MAC and ARP tables.

## The management plane is left out

Every parser marks the port containerlab wires to its management network with
`mode` = `MANAGEMENT` (`mgmt0` on SR Linux, `eth0` on Linux and VyOS). Once every
domain has run, `parser_all.py` calls `management_plane.py`, which removes from the
exports what belongs to those ports: the interface rows, the ARP, MAC and LLDP entries
learnt on them, the routes that leave through them, reach their subnet or go through a
next hop in it, and a routing instance other than `default` left with no other route
(SR Linux's `mgmt`). Only the local side is judged: LLDP names a neighbour by its
management address, and the rows that stay keep their `management_ip`, which is how a
cable is resolved to the device at its far end. A firewall's own `mgmt` zone and the
`mgmt_vlan` are data plane and stay. Rebuilt offline from the E16 evidence of five
scenarios (sme01-small, -fw, -dns and -qos), the graphs lose 48 to 66 management nodes
and nothing else, and pass SHACL.

An unaddressed data port is still its own L3 interface on Linux and VyOS (ethernet,
dummy, bond without VIFs): `remove_ip.m2` removes web1's address, and without the node
the graph had nowhere to put it back.

## Where the evidence comes from

Upstream this tree sits behind a `collect` stage that opens its own session to
every device. That stage does not exist here: `build.py` writes
`data/network_configs/` from what the agent read through the ANI, so the benchmark
counts every read. A node becomes a file only when its ANI kind maps to a device
type in `build.py`'s `DEVICE_TYPE_BY_KIND`; that map and `DEVICE_TYPES` in
`device_types.py` are extended together.

---

## Adding a platform

1. Add it to `DEVICE_TYPES` in [`device_types.py`](device_types.py), with its
   role (`switch` or `firewall`).
2. Create `<domain>/<device_type>/parser.py` in each domain it has something to
   say in. A domain it has nothing in needs no folder — the orchestrator skips
   the device and says so.
3. Point the machines at it in `data/machines.json`:
   `"device_type": "<device_type>"`.

Nothing else changes: no orchestrator, no list of platforms anywhere. Only the
platforms named by the inventory are ever imported, so an unimplemented one costs
nothing.

A platform also brings back the domains only it populates. Upstream
`containerlab2kg` has Juniper parsers for `nat`, `security`, `port_channel`, `ip`
and `ip_prefixes`; vendoring it means copying its folders **and** any orchestrator
the tree lacks across, then adding them to `PARSERS` -- as `mlag` was, with the
Arista platform. `build.py`'s `DEVICE_TYPE_BY_KIND` needs the matching ANI kind, or
the parsers are there and never see a file.

## Adding a domain

Create the directory, its `main_*.py` — start from
[`arp/main_arp_parser.py`](arp/main_arp_parser.py), the shortest one — and one
folder per platform. Add it to `PARSERS` in `parser_all.py`, after the domains
whose CSVs it reads.

## Running it

```bash
python src/parser/parser_all.py                      # every domain the lab calls for
python src/parser/parser_all.py path/to/other.json   # another inventory
python src/parser/arp/main_arp_parser.py             # a single domain
python -m cos.host_linux.parser                      # one parser, from src/parser/
```

`parser_all.py` starts by echoing what it understood, which is the quickest check
that the inventory says what you meant:

```
  Inventaire : 4 machine(s) → Switches Nokia SR Linux
  Domaines sans parser pour ce lab : cos
```

| Message | Cause |
|---|---|
| ``Missing or unknown `device_type` …`` | Field absent or misspelled on the named machine. |
| `Inventaire introuvable : …` | `data/machines.ani.json` does not exist: `build.py` writes it at every build (it is git-ignored). |
| `⚠️ <node>: nothing collected in …` | The inventory names the node but the collection wrote nothing for it. |
| `⏭️ <platform>: no parser in src/parser/<domain>/<device_type>/` | Normal for a domain that platform has nothing in; a missing folder otherwise. |
| `⏭️ <node>: no interface row` | The `interfaces` domain has not run yet — respect the order of `PARSERS`. |
