# KG_full_context

[`LangChainAgentV2`](../common/langchain/v2_agent.py) (the subject `langchain_agent_v2` until its removal, 2026-11-30)
handed the lab's whole knowledge graph as JSON
before its first turn, with no read tool. `KGFullContextAgent` ([agent.py](agent.py)) is a subclass
of `LangChainAgentV2`, so a defect fixed there is fixed here.

| v2 | here |
|---|---|
| the first user message is the task | the task, then a second user message with every node of the knowledge graph as JSON |
| the model reads a device again after a write | after each write, the graph is built again and handed over in place of the one before ([below](#the-graph-after-a-change)) |
| 9 tools, four of them reads | 5 tools: `update_config`, `update_object`, `execute_validation`, `rollback_config`, `submit_result`, each with v2's text and schema, but for one argument description (below) |
| v2's prompt | the same prompt, `# Configuration compliance` included, with the graph's ontology (below) |

## The graph

Before the model's first call, the `BeforeFirstTurn` middleware builds the graph that
`kg_constraint_agentic_ai` and its v2 built with `build_knowledge_graph` (both removed on
2026-11-30), from the same evidence with the same pipeline and ontology ([graph.py](graph.py)). The
pipeline is this subject's own copy since then:
[graph_management/generation/](graph_management/generation/), its `parse` and `kg` stages only.

1. **Evidence.** The learned tables are primed (`prime_learned_tables`, since 1.5.0, below), then one
   `get_running_config` in JSON format reads every node the graph describes
   (`collect.graphable_nodes`). Both are filed with `source: knowledge_graph_before_first_turn`, which
   the judge does not count.
2. **Turtle.** The pipeline's `parse` and `kg` stages run in that subject's copy, under its staging
   lock. `populate` does not run: this subject reads the Turtle itself, and needs no GraphDB.
   The graph and the evidence it came from are kept in
   `<artifact_directory>/kg_full_context/<scenario>-<time>/`.
3. **JSON.** Each node of the Turtle becomes one object (`graph_nodes`). The objects are sorted by
   local name, except that each firewall ruleset is followed by its rules, in fw_order
   (`reading_order`, since 1.3.0). A configuration lists a ruleset's rules the same way: under the
   ruleset, in the order the firewall applies them. Sorted by name alone, every rule of the lab came
   before every ruleset: on campus_small the rules were at positions 48 to 85 and their rulesets from
   86 on. Their order was also fw_order only while the numbers had as many digits (`_100` sorted
   before `_20`). Hugo asked for it on 2026-11-19, after KG_full_context missed a deny rule at
   fw_order 1 in both episodes of campaign-20261119T190941Z that had one. The model reads it as
   `presented` writes it:
   - `id`, its local name (the graph's `node_id`);
   - `device`, the name of the device it belongs to, which is the name the tools take: the label of
     the PhysicalChassis its walk starts from (`DeviceGraph`, below). A value such as an address, a
     subnet or a VLAN id has none;
   - `type`, the ontology's class, or a list when it has several;
   - `label`;
   - `values`, its literals by predicate;
   - `relations`, the `id` of each node it points at, by predicate.

   Since 1.4.0 (2026-11-20, Hugo), each switching port has `interfaceMode` among its values:
   "access" (untagged, bridged into one VLAN) or "trunk" (802.1Q-tagged). A port that bridges
   nothing (a routed port, an IRB) states none. `taggedWith` names a port's VLANs the same way
   for both modes. In vlan_isolation_provisioning (campaign-20261119T190941Z) the model read
   VLAN 30 `taggedWith` finance1's access port on leaf2 and set `vlan encap single-tagged
   vlan-id` on SR Linux access ports, which the device refused: on SR Linux a VLAN id is
   configurable only under `vlan-tagging`. The mode comes from the pipeline, so every graph
   subject's graph holds it; the prompt's `# Ontology` names it.

   Since 1.9.0 (2026-11-22, Hugo), a Routing_Table has `vrfType` among its values: the
   network-instance `type` SR Linux states, `mac-vrf` (a bridged VLAN, which holds no route),
   `ip-vrf` or `default`. A subinterface points at its instance through `interfaceInVrf`
   (`set / network-instance vlan30 interface ethernet-1/30.0`). Before, a mac-vrf read as a
   routing table, and nothing said which subinterface it bridged. In vlan_isolation_provisioning
   (complete_simple_kg-20261121T141622Z), KG_simple_context never created the mac-vrf a new VLAN
   needs and ran out of budget, while dumb_baseline read `type mac-vrf` in the configuration
   and passed. VyOS and Linux nodes state neither, and carry neither. Both come from the
   pipeline (parser `routing_instance`, generate_rml_L3) in its four copies, so every graph
   subject's graph holds them; the prompt's `# Ontology` names them. The graph-to-network
   compiler of the graph-writing subjects does not write either: an edit to them is refused
   by name.

   A device's nodes are those reached from its PhysicalChassis and its VirtualMachine through any
   relation, either way, without walking through a value devices share, a cable (`isWiredTo`) or
   another device's chassis or virtual machine. On campus_small's healthy graph 254 of the 367 nodes
   have a device, and every other is such a value.

   Since 1.6.0 (2026-11-20, Hugo), an MLAG domain and its ids are such values, as a VLAN is: they
   join the two switches of a pair. Until then the walk went through them, from each switch to the
   other's port channels and the nodes under them. On a campus_large graph (reports/manual,
   2026-11-19):
   - 50 interface nodes of switch-aggregate-1 and switch-aggregate-2 (18 L1, 16 L2, 16 L3) were
     reached from both switches, so they named no `device`;
   - each switch's nodes held 25 of the other's, which KG_subgraph_context's cut kept with it.

   Now 481 of that graph's 675 nodes have a device, 50 more, and every other is a value devices share.
   campus_small and sme01 have no MLAG and are unchanged. In reports/campaigns, two episodes of
   campaign-20261119T190941Z (gpt-5.4-mini) ran on campus_large before the fix.

   Since 1.8.0 (2026-11-22, Hugo), a node no walk from a device reaches is the device whose name is
   one of its name's `_`-separated segments, when only one device is (`DeviceGraph.adopted`), with
   what is reached from it. The ontology ties a ruleset to its firewall only through the zone pair
   or hook that applies it, so a ruleset detached from its zone pair (zone_policy_enforcement) and
   its rules reached no device. In complete_simple_kg-20261121T141622Z, KG_simple_context read
   `ruleset:TRUST-SITE` with no device, and KG_subgraph_context's cut left it out of the firewall's
   nodes. kg_constraint and kg_layer already find such a node by its name (`device_entry.py`). The
   ruleset still has no `applied`. Healthy graphs are unchanged: no node is left unreached there.

   The header each Turtle file carries, an `owl:Ontology` importing the schema, describes the
   file and not the network, so it is left out.

The message has one line saying what it is, then the device names the tools take (the label of
each PhysicalChassis, "an id is not a device name"), then that JSON. The names come from the graph
itself. The key is `id` and every node names its `device` because in three episodes of 2026-11-17
(reports/manual seed822799516, seed113755981, seed897331404) gpt-4o-mini put the graph's `node_id`
in a tool's `node` argument (`OS_VyOS_firewall`, `L3_firewall_eth2_140`), which the ANI refuses as an
unknown lab node; the description of `node` and the list of names before the graph had not stopped
it. Both cost 4 % of the message (93 818 characters on campus_small instead of 89 986). After the device names come
the lab's nodes the graph does not describe (`graph.nodes_outside_graph`: every node `get_topology`
lists that `build.is_graphable` refuses, the user endpoints), each with the ports it shares a
segment with: the links `get_topology_simple` gives for it, word for word, its own port first
(`outside_attachments`). The subjects with that tool read which switch port and which gateway
interface every desk sits beside, while the graph shows a desk only as an unnamed ARP or MAC entry
and this model has no topology tool (2026-11-18, Hugo). It is the declared topology, the lab as
designed, as it is for them; the topology is read once, before the first turn and filed as the
subject's own read, and only when such a node exists. On campus_small:

```
- external1 eth1 | firewall eth6
- host-access-1 eth1 | firewall eth1.100 | switch-access-1 Ethernet3
...
```

It is a user message, so the rule on older reads never turns it into a stub. If the graph could not be built, the message says why and
the episode goes on.

On campus_small, the graph describes 10 of the 15 nodes: the desks and `external1` are not graphable,
as for the graph subjects. It holds 367 nodes from 2,554 triples, and the message is about 90,000
characters, twice dumb_baseline's. The read and the two stages take about 30 s (checked on a live lab
on 2026-11-17).

[examples/campus_small_healthy.json](examples/campus_small_healthy.json) is that graph, built on a live
campus_small at its healthy state, its learned tables primed as the judge primes them before an
episode, so all 8 cables are in it. It is indented here, while the model reads it on one line.
That build predates `interfaceMode`. The modes of its nine switching ports (the firewall's
eth1 and eth2 and the two switches' Ethernet1 trunks, the five access ports) were added on
2026-11-20, as the new pipeline gives them for a campus_small evidence set rebuilt offline.
These nine ports are exactly the ports a VLAN is `taggedWith` in it.

## The graph after a change

Since 1.1.0 (2026-11-19, Hugo), the graph is built again after each change the model makes to the
network, and the model reads that graph instead of the one before (the `GraphMessages` middleware).

Why: on a network with several faults, a graph built once still shows every fault after the model
has repaired one, for the whole episode. This model has no read tool to see what its write did. The
step-back subjects that have read tools can read a device again.

- **When.** Before the next model call after a write (`update_config`, `update_object`,
  `rollback_config`) that changed the network or may have:
  - a write that applied at least one change, even if a later change of the same write failed;
  - a write whose outcome is indeterminate (a transport failure after the device may have
    committed).
  It is not rebuilt after a write whose answer says nothing was applied (since 1.2.0, the adapter's
  `_invoke`):
  - the ANI refused the request before any device saw it (a safety preflight, two Linux commands in
    one change, an object the platform does not have);
  - the change failed on the device: a change is committed whole or not at all on SR Linux, VyOS and
    Arista EOS, and holds one command on Linux;
  - there was nothing to do (a no-op, a rollback with nothing left to undo).
  Nor after a call refused before any tool ran (`dispatched: false`). Several writes before one model
  call give one build. A write sent in the same turn as an accepted `submit_result` gives none, since
  the episode is over. In 1.1.0 every write a tool received gave a rebuild. In
  campaign-test-3-20261119T101006Z, 3 of the 11 rebuilds followed a write that applied nothing
  (about 90 s).
- **How.** The same priming, reads and stages as before the first turn, with nothing cached: the
  learned tables primed (since 1.5.0, below), one `get_running_config` in JSON format, then `parse`
  and `kg`. It takes about 30 s, against the episode's budget. The lines on the nodes the graph does not describe come from the declared
  topology, which no write changes, so they are kept from the first turn and not read again.
- **What the model reads.**
  - The rebuilt graph is a new user message, placed right after the write's answer. It is written
    like the first one, except for when it was built: "rebuilt after your change to the network
    (update_object)".
  - The message of the graph before is replaced in place by one line: "Here was the knowledge graph
    built before your first turn. It described the network before your change (update_object): the
    graph rebuilt after that change, further down, replaces it." So the model reads one graph, the
    latest, and the context does not grow by 90,000 characters with each write.
  - If the graph could not be rebuilt, the message says why, and the graph before stays whole.
- **What it shows.** The devices as they are when the graph is read. A cable to a Linux node comes
  from its neighbour's ARP or MAC entry. On a host with more than 128 ARP entries, that entry ages out
  about a minute after the last packet. The judge primes these tables before the episode, and the graph
  before the first turn is read from them.
- **The priming before every build** (1.5.0, 2026-11-20, Hugo), the first one included, as for every
  graph subject (the pipeline's `collect.prime_learned_tables`). Until then nothing primed the tables
  again after the judge, and a graph rebuilt minutes later lost the cables of the Linux nodes, without
  any write having touched them:
  - in main06 (Qwen3.8-27B, 1.3.0), 96 of the 113 rebuilt graphs held 3 or 4 of campus_small's 8
    cables, and in 8 episodes the model reasoned about the missing ones;
  - a server whose port a fault had shut stayed uncabled after the model brought the port up, since
    no frame taught its neighbour its address.

  Now each build first calls the ANI's `prime_learned_tables` (ANI v0.11), the judge's own priming:
  - each Linux node forgets each data-plane next hop and pings it once;
  - each leased client asks its resolver once.

  It is traffic, and no configuration. It is offered to no model. If it fails, the record says so and
  the graph is rebuilt anyway, from the tables as they are. Each build records its `cables` so this can
  still be checked.
- **Where.** Each rebuilt graph is kept beside the first one, in
  `<artifact_directory>/kg_full_context/<scenario>-<time>.after_change_<n>/`.

## What the model reads

- **The prompt** is the step-back prompt (full_baseline's before its 1.3.0, 2026-12-16, which added
  `# Repairing the network`; `langchain_agent_v2`'s word for word), with three
  changes. Until 1.7.0 (2026-11-21, Hugo) the step-back prompt left out `# Configuration compliance`,
  which every graph subject had; it is now in every repair prompt, and episodes before 1.7.0 do not
  compare with later ones. The three changes:
  - the `# Ontology` section of `kg_constraint_agentic_ai_v2`'s prompt (removed 2026-11-30), word for word, which names
    the classes and relations the JSON uses;
  - the out-of-band management port, which the step-back prompt says `get_topology_simple` does not
    declare, is here what the graph leaves out;
  - a paragraph on what else it leaves out (2026-11-18, Hugo): the graph holds the network
    devices and the servers (`build.is_graphable`), no user endpoint. A task or a success
    criterion names desks the graph does not describe, which only its ARP and MAC tables show,
    and this model has no topology to learn it from. The wording is `kg_constraint_agentic_ai`'s.
- **The tools** are v2's writes, validation, rollback and submission. Where v2 says a node is named
  "as get_topology_simple lists it", `update_object` says "as the graph labels its PhysicalChassis",
  since the graph gives a device's own name there (its VirtualMachine is `firewall_VyOS`).
  `execute_validation`'s icmp `source`, which v2 calls "the node", is named the same way, or as
  the public validation names the ends of its pings: in reports/manual seed822799516
  (2026-11-17) the model sent node_ids (`OS_VyOS_firewall`, `L3_firewall_eth2`), and the ANI
  refused 13 of its 17 validations as unknown lab nodes.
- **No read:** no tool's text and no line of the prompt names a read tool, and a test holds this. A
  read the model writes anyway is refused before any tool runs and filed as not dispatched
  (`FileRefusedCalls`).

## The record

- `execution.knowledge_graph_before_first_turn` holds:
  - `ok`, and the `error` when the build failed;
  - the nodes expected and collected, and `nodes_outside_graph`, the lines the message gives on the
    lab's nodes the graph does not describe and their declared ports;
  - `graph_nodes`, `triples` and `cables` (pairs of interfaces joined by `isWiredTo`);
  - the stages' seconds and the total `seconds`;
  - `priming` (since 1.5.0): `ok`, `gateway_pings` and `resolver_queries` as the ANI answered, the
    `error` of a priming that failed, and its `seconds`;
  - the message's `chars`;
  - the graph's `directory`.
- `execution.knowledge_graph_after_changes` has one entry per rebuild. Each entry holds:
  - `after`, the writes that triggered it: their `operation`, and their `index` in `ani_operations`;
  - the same keys as the build before the first turn, but `nodes_outside_graph`.
- `execution.knowledge_graph_writes_not_applied` names the model's writes whose answer said nothing
  was applied, after which no graph was rebuilt: their `operation` and their `index` in `ani_operations`.
- The calls of a rebuild are rows of `ani_operations` with `source: knowledge_graph_after_change`:
  the priming (`prime_learned_tables`, category `priming`), then the read. The judge does not count
  them. The HTML report shows them inside the call just before them, usually the write. The ANI's
  call cap does count them: two calls per rebuild since 1.5.0, one before.
- `execution`'s counts (`tool_call_count`, `reads`) are the model's calls only.

Episodes before 1.1.0 handed the graph once. They do not compare with later ones on multi-fault
scenarios, and on any episode with a write followed by more turns.

## The ontology file

[ontology/ontologyMultiLayers.ttl](ontology/ontologyMultiLayers.ttl) is the ontology of this subject's graph: the `base` variant of NetworkManagementOntology (`data/ontology/base/ontologyMultiLayers.ttl`), copied on 2026-11-24. Nothing reads this copy: the pipeline writes its Turtle without reading the ontology, and the graph subjects' GraphDB client read `kg_constraint_agentic_ai`'s copy (`ontology_catalog`) until those subjects were removed on 2026-11-30. A change to the ontology is made in NetworkManagementOntology, then copied here.

## Running it

Start the server as `python -m sut.KG_full_context.a2a_server`.

```bash
./sut/KG_full_context/a2a_server.py \
  --model openai/gpt-4o-mini \
  --scenario-topology scenarios/topologies/campus_small.yaml \
  --healthy-state benchmarks/testbeds/containerlab/campus_small/states/healthy.json
```

It listens on port 8018. Settings come from the command line, then `KG_FULL_CONTEXT_*`, then
`IBN_SUT_*` and `LLM_*`.
