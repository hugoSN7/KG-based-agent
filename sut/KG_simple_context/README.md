# KG_simple_context

[KG_full_context](../KG_full_context/) with its knowledge graph written in a smaller ontology.
`KGSimpleContextAgent` ([agent.py](agent.py)) is a subclass of `KGFullContextAgent`, so a defect fixed
there is fixed here. Hugo asked for it on 2026-11-20, suspecting that the pipeline's ontology
(37 classes, about 130 relations, an interface split over 3 to 5 nodes) loses the model.

| KG_full_context | here |
|---|---|
| the graph's nodes as JSON: 367 nodes of 37 classes on campus_small | the same graph rewritten as 92 objects of 8 classes ([simple.py](simple.py)) |
| the prompt's `# Ontology` is `kg_constraint_agentic_ai_v2`'s, 170 sentences (14,424 characters of prompt) | it describes the 8 classes and their keys (5,270 characters of prompt) |
| a device's tool name is the label of its PhysicalChassis, and every node names its `device` | a Device's `id` is its tool name, and every other object names its `device` |

The rest is KG_full_context's:
- the evidence, the pipeline and its stages (`graph.build_graph`, learned tables primed first);
- the rebuild after each write that applied a change (`GraphMessages`);
- the lines on the nodes the graph does not describe;
- the 5 tools, but for the description of `update_object`'s `node` and of `execute_validation`'s
  icmp `source`, which name a Device's id;
- no read tool.

So the two subjects differ only in how the same graph is written.

## The ontology

`simple.simplify` rewrites the nodes `graph.graph_nodes` reads off the Turtle:

- **Device**: a PhysicalChassis and its VirtualMachine. `os` (NetworkOS), `processes`
  (NetworkProcess), `services` (DHCP and DNS NetworkService, a DHCP service with what it listens on,
  its resolver and its pools), `vrfs` (Routing_Table, with its admin status), `arp_table` and
  `mac_table` (the ARPTable/ARPEntry and MACTable/MACTableEntry nodes), `mlag`.
- **Interface**: the L1, L2 and L3 interfaces of one name on one device. Pointing at them, written on
  the Interface:
  - `addresses`, the L3Address nodes, each as `ip/prefix length` of its subnet;
  - `vlans`, the VLANid nodes that are `taggedWith` the interface;
  - `mac`, the MACAddress that `attachTo` it.

  The interface's own relations, written there too:
  - `vlan` (`onVlan`), `bound_to` (`boundToL2`, `logicallyBoundTo` to another name);
  - `zone`, `shaping_rate`, `mlag_id`;
  - `cabled_to` (`isWiredTo`), as `<device>:<interface>`.

  `admin_status` and `mtu` are one value when the layers agree, one per layer otherwise. A
  sub-interface (`eth1.100`, `ethernet-1/1.30`), a VLAN interface (`Vlan100`, `irb0.10`) and a port
  channel are Interfaces of their own, since the graph names them so.
- **Zone** (SecurityZone).
- **Ruleset** (FirewallRuleset):
  - `applied`, its ZonePairPolicy (`from_zone`, `to_zone`) or HookPolicy;
  - `rules`, its FirewallRules in fw_order as numbers, the source and destination address objects
    and the port objects written in place (`CORP (10.0.0.0/24)`).
- **Route**, **NATRule**.
- **DHCPPool**, with its DHCPStaticMappings inside it.
- **QoSRule**, with its Discriminant (`match`), Priority, TransmitRate and ShapingRates written in place.

A value devices share is no object: it is written where it is used, as a string or a number. That
covers an address, a subnet, a VLAN, a MAC, an address object, a port, a rate, a priority and an OS.

Nothing is inferred: each key is a triple of the graph, renamed, or a triple of a node written in its
place. What no object shows is left out on purpose (`simple.DROPPED`), and counted:
- `factKind` on every node: the observed facts are the `arp_table` and `mac_table`;
- `addrBelongsToSubnet` and `addrDenotesSubnet`, which the address object's prefix says;
- `ipBelongsToSubnet` of an address configured on no interface (a next hop, a gateway, a
  reservation); on an interface it is the prefix length;
- `mlagBelongsToDomain`, the domain being the device's `mlag.domain`.

Two fallbacks keep a fact from being lost silently, for instance one the pipeline adds later:
- a node no object takes in becomes an object of its own type, with the graph's own key names. On
  campus_small that is the network group GUESTS, which no rule uses;
- a predicate the rewriting does not know, on a node it takes in, is written on that object under
  its graph name.

On the three graphs at hand, no fact left the message outside `DROPPED`:

| graph | nodes → objects | message, KG_full_context → here |
|---|---|---|
| campus_small, healthy ([example](examples/campus_small_healthy.json)) | 367 → 92 | 94,057 → 26,796 characters (28 %) |
| SR Linux leaf/spine (reports/manual, 2026-11-19) | 339 → 122 | 86,595 → 26,623 (31 %) |
| campus_large (reports/manual, 2026-11-19) | 675 → 205 | 180,098 → 53,672 (30 %) |

[examples/campus_small_healthy.json](examples/campus_small_healthy.json) is KG_full_context's
example rewritten, indented here, while the model reads it on one line, as KG_full_context's.

Each node's device is the one KG_full_context's grouping gives it (`graph.DeviceGraph`): an
Interface, a Route or a Ruleset belongs to the device KG_full_context's message names for its
nodes. Since KG_full_context 1.6.0, the two switches of an MLAG pair each keep their own port
channels and VLAN interfaces (KG_full_context's README).

[ontology/ontologySimple.ttl](ontology/ontologySimple.ttl) says this ontology in OWL: the `simple` variant of NetworkManagementOntology (`data/ontology/simple/ontologySimple.ttl`), copied on 2026-11-24, in a namespace of its own, each term naming the pipeline terms it is written from (`:writtenFrom`). Nothing reads it: `simple.py` writes the objects and the prompt's `# Ontology` says them to the model. A change to either is made in NetworkManagementOntology too, then copied here.

`sut/kg_simple_constraint_v2` and `sut/kg_simple_direct_read` (removed on 2026-11-30) wrote this
ontology too: they read the objects `simple.rewrite` writes, with the nodes each one stands for, and
lowered each write back into the pipeline's graph.

## The message

As KG_full_context's:
1. one line saying what it is and when it was built;
2. the device names the tools take (the Devices' ids);
3. the lines on the nodes the graph does not describe;
4. the objects, on one line, each device followed by its objects (Interfaces, Zones, Rulesets,
   Routes, NAT rules, DHCP pools, QoS rules), then the objects of no device.

After a change, the rebuilt graph is written the same way and replaces the one before
(KG_full_context's `GraphMessages`).

## The record

KG_full_context's, with an `ontology` entry in `execution.knowledge_graph_before_first_turn` and in
each entry of `execution.knowledge_graph_after_changes`:
- `objects` and `objects_by_type`;
- `kept_as_is`, the node_ids that became objects of their own type;
- `left_out`, the triples no object shows, by predicate.

The graph and its evidence are kept in `<artifact_directory>/kg_simple_context/<scenario>-<time>/`,
the Turtle the pipeline wrote (the pipeline's ontology, not this one).

## Running it

```bash
./sut/KG_simple_context/a2a_server.py \
  --model openai/gpt-4o-mini \
  --scenario-topology scenarios/topologies/campus_small.yaml \
  --healthy-state benchmarks/testbeds/containerlab/campus_small/states/healthy.json
```

It listens on port 8020. Settings come from the command line, then `KG_SIMPLE_CONTEXT_*`, then
`IBN_SUT_*` and `LLM_*`. The web UI offers it as "Step-back: KG simple context".
