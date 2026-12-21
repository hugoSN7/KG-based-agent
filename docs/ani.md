# Agent-Network Interface (ANI)

Current version: **v0.12** (`ibn_eval.ani.v0.12`). The version a record carries
(`execution.ani_version`) says which surface its agent had; the
[version history](#version-history) at the end says what each version changed.

The ANI is the single interface between an autonomous System Under Test (SUT)
and the ContainerLab environment. It is intentionally independent of the
benchmark domain: Connectivity, DHCP/DNS, Filtering, QoS, Security and VLAN tasks
use the same operations.

```text
Judge -- A2A task, public SLO, time budget --> SUT
SUT   -- ANI operations --> ContainerLab adapter
Judge -- independent domain oracle --> final score
```

This design follows the useful separation in the IETF NetConfBench draft between
an agent-network interface and an independent task-evaluation interface. The
local API can later be exposed as MCP tools without changing the A2A envelope or
the operation semantics. See [draft-cui-nmrg-llm-benchmark-02, section 4.2](https://www.ietf.org/archive/id/draft-cui-nmrg-llm-benchmark-02.html).

## Public A2A Context

The Judge sends an opaque scenario ID, natural-language intent, safety
constraints, a minimal public observation, public success criteria, a
wall-clock budget, and the tools the agent may call:

```json
{
  "execution_budget": {"wall_clock_seconds": 300},
  "tools": [
    "get_topology",
    "get_state",
    "get_running_config",
    "get_object",
    "update_config",
    "update_object",
    "execute_validation",
    "rollback_config",
    "submit_result"
  ]
}
```

Until 2026-10-28 the field was `ani`, an object holding the ANI version, these
operations under `operations`, and a transport note. The version is the SUT's to
report (`execution.ani_version`).

The model does not see the Judge's list as sent: the SUT replaces it with the tools
it hands the model (`sut.common.ani_report.public_task_for_model`). A graph subject
offers no device read but tools of its own (the graph tools, `build_knowledge_graph`),
the RAG subject adds `search_documents`, and a tool named to the model that it cannot
call invites the call. A platform operation the Judge did not list stays out.

`wall_clock_seconds` is the experiment budget. It replaces a fixed number of
agent steps: the SUT may inspect, act, validate, and revise as often as it can
within that time. The Judge HTTP timeout must be slightly larger than this
budget to receive the final report.

## Operations

| Operation | Purpose |
|---|---|
| `get_topology` | Discover nodes, links/segments, roles, capabilities, and interface names. |
| `get_state` | Read operational state such as interfaces, routes, qdisc state, or system information. |
| `get_running_config` | Read active configuration for selected nodes and optional paths, as CLI text (default) or as structured JSON ([structured reads](#structured-reads)). |
| `get_object` (v0.2) | Read one named object on one node, with the narrowest command the platform has ([details](#get_object)). |
| `update_config` | Apply native configuration commands to one or several nodes. The ANI selects Linux shell, SR Linux candidate CLI, a VyOS candidate session or an Arista EOS configuration session from node kind ([transactions](#writes-and-transactions)). |
| `update_object` (v0.2) | Change one named object on one node through attributes; the ANI compiles the native commands ([details](#update_object)). |
| `execute_validation` | Run explicit ICMP probes or evaluate the public task success criteria. |
| `rollback_config` | Execute compensating commands recorded when a prior write transaction was submitted ([rollback](#rollback)). |
| `submit_result` (v0.4) | End the episode with the agent's conclusion: `status` (`completed` or `failed`), `summary`, and optionally `diagnosis` (the fault as identified). Recorded as declared, in `ani.submissions` and in the operation trace; never a check. Accepted even once the ANI call limit is reached, and not counted against it. |
| `prime_learned_tables` (v0.11) | For a subject's own code only; no model is offered it ([v0.11](#v011-2026-11-20)). |

An operation is generic even when the native command is vendor-specific. For
example, the agent sends a native SR Linux command through `update_config`; it
never calls `sr_cli` itself. The adapter owns the transport and configuration
session for SR Linux, VyOS, Arista EOS, and Linux targets.

### get_object

- **Kinds:** an `interface`, a `route` (prefix), an `arp` entry (IPv4 address), a
  `mac` entry, the `qos` policy of an interface (on Linux its qdisc, classes and
  filters, since v0.6; on VyOS its binding and policies, from the configuration,
  since v0.9), a `firewall_rule` set (on VyOS also `forward`, `input`, `output`,
  `global-options`), a `zone` or a `dhcp_pool`, named as the node writes them.
  Since v0.9 also a `firewall_group`, a `nat` direction, a `service` or a `system`
  setting (VyOS), a `vlan` (Arista EOS) and a `config_section` (any other part by
  its first word, VyOS and Arista EOS), so that every line of their configurations
  belongs to some object.
- **Configuration beside the status view:** a VyOS or EOS interface or route, and an
  EOS VLAN, also carry `configuration`, their own configuration lines, read with
  `configuration_command` (v0.9).
- **Missing object:** `found: false` with the node's own words when there is no such
  object; an error only for a request the ANI cannot form.
- **Mode:** small answers where `get_state` and `get_running_config` return whole
  views. The result names the command it ran and its `mode`:
  - `scoped`: the command names the object;
  - `filter`: a listing kept to the lines that mention it;
  - `config`: the `set` lines of the object's own configuration subtree on VyOS;
  - `json`: the matching entries of an Arista EOS `| json` read, for a route, an
    ARP or a MAC entry, whose text forms print their headers whether or not
    anything matched;
  - `section`: the object's own blocks of an EOS running configuration (v0.9).

### update_object

Kinds and attributes:

| Kind | Attributes |
|---|---|
| `interface` | `admin_state`, `mtu`, `address` with `address_action` |
| `route` | `next_hop`, `next_hop_group` (SR Linux), `delete` |
| `routing` | `admin_state` of an SR Linux network-instance |
| `acl` | `delete` with `unbind_interfaces` |
| `dhcp_pool` | `subnet` with `subnet_id`, `default_router`, `name_server`, `domain_name`, `domain_search`, `lease`, `static_mapping`, `delete_option`; `delete` |
| `firewall_rule` | `rule` with `action` or `delete`, `default_action` |
| `zone` | `from_zone` with `ruleset`, `delete_from`, `add_interface`, `delete_interface` |
| `qos` (Linux) | `delete_root`, `htb`, `class` |

By platform: VyOS: interface, route, routing, dhcp_pool, firewall_rule, zone;
Linux: interface, route, qos; SR Linux: interface, route, routing, acl; Arista EOS:
none (its description sends those writes to `update_config`).

- **Compilation:** the ANI compiles the native commands for the node's platform
  (`benchmarks/platforms/containerlab/object_writes.py`) and applies them through
  `update_config`, so the safety preflight, the transaction and `rollback_config`
  are the same; the result adds `compiled` (the commands sent, the derived
  compensation and the steps skipped).
- **Next hops:** on Linux (`ip route replace`) and, since v0.10, on VyOS, a route's
  `next_hop` replaces the targets the route has (other next hops, interfaces,
  blackhole, reject).
- **HTB:** an `htb` holds only default, rate, ceil, classes and filters, and must
  carry `rate` (the circuit, root class 1:1) and create its default class; `classes`
  is a list of class objects, each `{id, rate, ceil, prio, parent}` with its id
  written `1:<minor>`. An entry without id and rate is refused with the keys it
  holds (since 2026-10-30: E20's LangChain sent classes keyed by a name, and 30
  refusals said the class needed id and rate, which it had given one level down).
  `delete_root` without `htb` is refused on an interface whose root is an HTB, after
  one `get_object` read (since 2026-10-29: E19's LangChain built HTB roots with no
  class from keys the object ignored, and removed the circuit's root alone).
- **Idempotence:** before writing, a step whose compensation is derived from the
  request alone is checked against the object as it is (one `get_object` read): a
  step the object already satisfies is skipped, so a repeated request changes
  nothing and is never "undone" into a worse state, and SR Linux never receives a
  candidate with nothing to commit.
- **Compensation from state:** a step whose compensation the request cannot give (a
  route replaced or deleted, an MTU, an ACL entry, a DHCP option, a firewall rule)
  gets one read from the node just before the write (`object_rollback.py`): SR
  Linux's running configuration, VyOS's `show configuration commands`, Linux's
  `ip -o` route or link line, replayed as the commands that restore it;
  `compiled.rollback_basis` says whether the compensation came from the request or
  from that state. A compensation that cannot be derived exactly (a Linux
  traffic-control tree, which takes more than one command, or a read that does not
  look like the node's own) or that would fail the preflight a caller's
  `rollback_commands` get is left out, and the write goes ahead without one.
- **Refusals:** a request the ANI cannot form (unknown attribute, a value that is not
  an address, a kind the platform lacks) is refused by name before any device sees
  it.

### Structured reads

`get_running_config` accepts `format`, either `text` (default, unchanged) or
`json`. In JSON form it ignores `paths` and returns whole-device data in the best
native form each supported platform exposes:

- **SR Linux** returns its parsed running datastore and interface, LLDP,
  network-instance, system, and platform state subtrees.
- **VyOS** returns the parsed running configuration plus its version document.
- **Arista EOS** returns its running configuration in EOS's own JSON (every block
  keyed by the line that opens it, its `cmds` the lines beneath) and its
  `show ... | json` views: interfaces, switchports, VLANs, port-channels, MLAG and its
  interfaces, LLDP neighbours, the MAC table, IP interfaces, spanning tree and the
  version. Its text form reads a configuration section (`interface Ethernet3`,
  `vlan 100`, `mlag configuration`; a leading `/` is ignored).
- **Linux** has no management datastore, so `running` contains named outputs from
  the kernel's `ip` and `tc` interfaces.

An unsupported node kind returns `ok: false` with an explicit reason rather than
plausible but incomplete fallback output.

This exists so that a subject that reasons over a structured world model builds
it from evidence fetched **through the ANI**. Agent-selected reads are counted in
`ani_operations` and `tool_call_count`. The scripted-KG control (removed on
2026-11-30) ran the same ANI reads as benchmark infrastructure before the model
started; those reads were uncharged but were reported separately as graph-build
provenance and coverage rather than hidden behind a side channel.

### Writes and transactions

```json
{
  "changes": [
    {
      "target": "leaf2",
      "commands": [
        "set / interface ethernet-1/40 admin-state enable"
      ],
      "rollback_commands": [
        "set / interface ethernet-1/40 admin-state disable"
      ],
      "reason": "Observed access interface is administratively down."
    }
  ]
}
```

A request may contain changes for several devices, but each `changes` entry is a
separate native commit boundary. The ANI validates the complete request, including
every compensation, before the first write and stops at the first failed entry.

- **SR Linux and VyOS** apply a whole entry through one candidate session.
- **Arista EOS** applies it through one named configuration session, whose lines are
  configuration-mode lines applied in order, each in the mode the lines before it
  entered (`interface Ethernet3`, then `shutdown`). The session is staged, its diff
  read, and it is committed only when EOS refused no line (`%`, or the note that an
  interface does not exist) and the diff is not empty; otherwise it is aborted, so a
  failed entry left the switch as it was. `configure`, `end`, `abort`, `exit`, `do`,
  and the verbs that reach beyond the configuration (`bash`, `copy`, `reload`,
  `username`, `management`...) are refused before the switch is reached.
- **Linux:** an entry is limited to one command because Linux has no equivalent
  native transaction. Linux writes are further limited to supported
  `ip link`/`address`/`route` and `tc qdisc`/`class`/`filter` mutations.

Observation commands and Cisco-style route syntax are rejected during whole-request
preflight, before any device write. Each command-list item must remain one native
command: embedded line breaks and semicolons are rejected, and the reserved session
verbs (`enter`, `commit`, `discard`, `quit`, and `exit`) are recognized across all
whitespace boundaries.

### Management plane

No write may touch a node's out-of-band management plane: the interface
containerlab wires to the management network (`eth0` on Linux and VyOS, `mgmt0`
and its subinterfaces on SR Linux, `Management0` on Arista EOS under any spelling EOS
accepts), SR Linux's `mgmt` network instance, or any address in the lab's management
network (`mgmt.ipv4-subnet` of the containerlab topology file, e.g. a next hop
through the management gateway). A command or a compensation that does is refused by
name during preflight, whether it came from `update_config` or was compiled by
`update_object` (`benchmarks/platforms/containerlab/management.py`). The in-band
management VLAN some topologies carry is data plane and is not concerned. The rule is
stated in the descriptions of both write operations, so an agent knows it before its
first write; the SUTs that describe their own write tools (the LangChain subject, the
KG subjects' `apply_graph_to_network`) carry the same text (`MANAGEMENT_PLANE_RULE`).

### Rollback

`rollback_available` is true only when every confirmed successful entry has an
explicit compensation and no executor outcome is indeterminate. Rollback replays
those entries in reverse, consumes each confirmed success from its journal, and
stops at the first failure. A lost native commit acknowledgement from either SR
Linux or VyOS is not guessed: the ANI marks it indeterminate and requires the
caller to re-read live state and reconcile.

A change the device answers with "Nothing to commit" (SR Linux: the requested state
was already in place; Arista EOS: an empty session diff) is a determinate no-op, not
a write and not indeterminate: the entry is reported with `ok: false`, `noop: true`
and the reason, the transaction stops there, nothing moves the node's transaction
head, and `rollback_config` on such a transaction answers that nothing was applied.
A `rollback_config` on any transaction that applied nothing is likewise a no-op that
succeeds with no changes.

This gives exact successful-prefix compensation, not global atomicity across several
devices. The Judge still restores a fresh lab before each benchmark scenario.

## Anti-Leakage Rules

ANI exposes only live environment evidence requested by the SUT. It must not
expose fault IDs, injected method names, selected targets, expected repair
commands, restore artifacts, evaluator-private bindings, or scenario-specific
helper tools such as `clear_linux_netem`.

Discovering a disabled port by calling `get_state` is legitimate agentic
behavior. Being told which port to enable is leakage.

## SUT Report

A self-executing SUT returns `mode: self_execute` plus executed ANI changes and
a compact operation trace. It never needs to expose private chain-of-thought.

```json
{
  "mode": "self_execute",
  "status": "completed",
  "verified": true,
  "device_changes": [],
  "ani_operations": [
    {"operation": "get_state", "ok": true, "duration_seconds": 0.2}
  ],
  "execution": {
    "ani_version": "ibn_eval.ani.v0.12",
    "budget_seconds": 300,
    "elapsed_seconds": 42.8,
    "tool_call_count": 6
  }
}
```

The SUT's `verified` field is diagnostic evidence only. The Judge independently
runs the domain oracle on the final testbed state.

An episode that ends on `submit_result` keeps the status the agent submitted:
a `completed` with no passing `public_success_criteria` validation since the last
write is reported as `status: completed`, `verified: false`, with
`execution.termination.via: "submit_result"`.

## Current Backend And MCP Path

The ANI currently runs as a local Python service in
[`benchmarks/platforms/containerlab/ani.py`](../benchmarks/platforms/containerlab/ani.py). This
keeps the MVP compact and makes the LangChain SUTs easy to read. The future
MCP server should expose the same operations, arguments, results, and safety
behavior; it must not add scenario-specific repair tools.

## Version history

### v0.1

Six operations: `get_topology`, `get_state`, `get_running_config`, `update_config`,
`execute_validation`, `rollback_config`.

### v0.2 (2026-09-17)

Adds two operations, `get_object` and `update_object`, and changes nothing else.

### v0.3 (2026-10-02)

Adds no operation: it refuses every write into a node's out-of-band management plane
and states that rule in the descriptions of `update_config` and `update_object` (see
[Management plane](#management-plane)).

### v0.4 (2026-10-07)

Adds `submit_result`, the agent's own end of the episode. It is not a check:
submitting ends the episode whatever it claims, so the agent evaluates its work first
with the tools it already has (`execute_validation`). Only a request that is not a
conclusion (a status other than `completed` or `failed`, an empty summary) is refused.
It is outside the ANI call limit and touches no device.

### v0.5 (2026-10-26)

Adds no operation: it adds the Arista EOS platform (`arista_ceos`, the campus labs'
switches), and the management-plane rule every write tool states now names its
management interface, `Management0`. Nothing else an agent reads changed; the EOS
conventions above are learnt from the platform's own answers.

### v0.6 (2026-11-15)

Adds no operation.
- The `qos` object of a Linux interface answers with its tc classes and filters after
  its qdisc (`tc qdisc`, `tc class` and `tc filter show dev <name>`, sent one by one),
  where it printed the root qdisc alone: an HTB policy's rates and classification are
  in its classes and filters, and the JSON read and the graph build already read them.
- The `format` parameter of `get_running_config` names every platform its JSON read
  serves, where it said SR Linux only. In main03 a class of wan-edge's policy was
  readable through the ANI only as JSON, under that description.
- A throughput criterion's floor in `execute_validation` is the lower of the contract
  and the rate the judge measured on the healthy network of the episode
  (`healthy_throughput_mbps`), each with the same tolerance, as the repair oracle's
  is; it was the contract alone, which 14 of the 24 healthy networks of main03's
  campus_large read below.

### v0.7 (2026-11-16)

Adds no operation. An `icmp` check of `execute_validation` sent from a node with no
ping program says that nothing was sent, where it reported a loss of 100 %. A
destination on the lab's management network is refused, and a name that ping resolves
into that network does not pass, where both passed whatever the network under repair
did. The destination reaches the shell as one word.

### v0.8 (2026-11-16)

Adds no operation. A throughput check of `execute_validation` no longer repeats the
healthy rate (`healthy_throughput_mbps`) in its `limits`; the floor that rate sets
(`enforced_floor_mbps`) is still there. The subjects stopped showing that rate to the
model the same day: the task they hand their ANI carries it, the task the model reads
does not (`public_task_for_model` in `sut/common/ani_report.py`). In main04 the model
read it as the rate under the fault in turn 1 of all 8 QoS episodes.

### v0.9 (2026-11-17)

Adds no operation. `get_object` reads every part of a VyOS or Arista EOS configuration:
- **New kinds:** `firewall_group`, `nat` (`source`, `destination`), `service` and
  `system` on VyOS; `vlan` on Arista EOS; and `config_section`, any other part by its
  first word (a VyOS top-level node such as `pki`, an EOS global keyword such as
  `hostname`), on both.
- **`firewall_rule`** also takes `input`, `output` and `global-options` on VyOS.
- **Configuration beside the status view:** a VyOS or EOS interface or route, and an
  EOS VLAN, carry their own configuration lines (`configuration`, read with
  `configuration_command`). `output` is unchanged, and `update_object`'s reads before
  a write still look at it alone.
- **VyOS `qos`** is read from the configuration: an interface's binding and the
  policies it names, or one policy. Its former read, `show qos shaper`, printed
  nothing on VyOS 1.5.

Checked on campus_small on 2026-11-17. In v0.8 the get_object answers left out 76 of
the firewall's 323 configuration leaves, 26 of router-wan's 34, and 14 and 16 lines of
the two switches. Among them were the faults of disable_routing m1 (`system ip
disable-forwarding`) and vlan m2 (a trunk's allowed VLANs). In v0.9, 192 get_object
answers hold every element of every node's configuration.

### v0.10 (2026-11-17)

Adds no operation. A VyOS route's `next_hop` in `update_object` replaces the targets
the route has (other next hops, interfaces, blackhole, reject), as `ip route replace`
does on Linux. Until v0.9 it compiled to one `set ... next-hop` that added the hop
beside the old one, and the answer did not say another hop remained. In main04 three
langchain_v2 episodes with a wrong next hop on a VyOS route ended with the fault's hop
beside the new one, and all three failed. The ANI reads `show configuration commands`
before the write. It deletes the route's other targets in the same commit, and sets
the hop unless the route already has it. A route whose only target is that hop gets
nothing to change. The compensation comes from that read and puts the deleted targets
back whole, distance included.

The same version states in the tool descriptions what the writes do:
- **`update_object`**: its kinds by platform (see [update_object](#update_object)). It
  also says:
  - what a next hop replaces;
  - that a rule its `action` creates has no match criterion and matches every packet;
  - what it cannot express and goes through `update_config`;
  - that the ANI works out the compensation where it can.
- **`update_config`**: a change's commands are committed together on SR Linux, VyOS
  and Arista EOS, and a Linux change holds one command. Changes are applied in order,
  and the first failure stops the ones after it.
- **`rollback_config`**: it needs `rollback_available`, without naming a write tool,
  since a graph subject offers it beside its own apply.

In v0.10 the `qdisc` view of `get_state` on a VyOS node is its QoS configuration:
every `set qos` line, each interface's binding and every policy. Its command until
then, `show qos shaper`, printed nothing on VyOS 1.5, so campus_small's firewall
shapers could not be read through `get_state`.

### v0.11 (2026-11-20)

Adds `prime_learned_tables`, an operation for a subject's own code that no model is
offered (`SUBJECT_OPERATIONS`: no tool schema names it). It runs the judge's priming
before the subject (`benchmarks/platforms/containerlab/priming.py`):
- each Linux node forgets each data-plane next hop, then pings it once, so the next
  hop learns the node's address from the ARP request;
- each leased client asks its resolver for its domain once.

It answers `gateway_pings` and `resolver_queries`, and counts against the call cap like
any other operation. It sends traffic and writes no configuration. Every graph build
calls it before it reads the devices (`collect.prime_learned_tables` in each copy of
the pipeline): `build_knowledge_graph` in the graph subjects, and KG_full_context's and
KG_subgraph_context's builds, before the first turn and after each change. A graph
cables a Linux node from its neighbour's ARP or MAC entry, which ages out about a
minute after the node's last frame, and in main06 96 of the 113 graphs
KG_full_context rebuilt held 3 or 4 of campus_small's 8 cables.

### v0.12 (2026-12-18)

`get_topology` leaves out the VLAN sub-interfaces of a segment the descriptor marks
`new_vlan`. Only `campus_medium_iot` has one, for `vlan.vlan_rollout`: the subject must
create that VLAN, under an ID of its choice, and the answer listed the firewall's
`bond0.170`, which no longer exists and whose name is the reference's ID. The
KG_sparql_simple_multiagent run of 2026-12-17 (seed 745301852) took 170 from it and
asked for that vif to be changed, believing it existed.

It leaves out, for the same reason, the gateway sub-interfaces of the VLANs a switch with
the `new_access_switch` role carries. Only `campus_small_expansion` has such switches, for
`vlan.switch_commissioning`: the fault takes `firewall eth8.200`, `eth8.210`, `eth9.220` and
`eth9.240` off, and the answer still listed them. The descriptor does not say which switch an episode
drew, so in `m1`, where one switch stays in service, its sub-interfaces are left out too,
though they exist: the firewall's configuration shows them.

The ports the endpoints are cabled to stay in the answer. On every other lab the answer is
unchanged.
