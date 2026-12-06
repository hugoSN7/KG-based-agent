# Archived scenarios

Scenarios kept in the repository but out of the active set. The compiler only reads
`scenarios/<domain>/`, so nothing here is compiled, listed by the web interface or
offered to a campaign. An archived scenario still runs when an experiment points its
`scenarios_root` here, with the oracles it names under `scenarios/oracles/`:

```bash
.venv/bin/python benchmarks/run.py --validate-only -c benchmarks/configs/experiments/archive/qos-smoke.toml
```

`topology_applicability.json` here holds the entries of the archived scenarios, in the
same format as `scenarios/topology_applicability.json`.

## `qos/link_impairment` (archived 2026-10-21)

Both methods put a netem impairment (m1 delay, m2 corruption) on the egress of an
endpoint the graph does not hold: finance1 on sme01-small and sme01-fw, guest1 on
sme01-dns, and external1 in the gpt-5.4 campaigns. The graph subjects cannot see it or
repair it:

- desks and external1 are not graph nodes (`is_graphable` keeps routers, firewalls, the WAN
  edge and the servers);
- the Linux `tc` parser only reads an HTB root qdisc, so a netem would not show either;
- the graph compiler has no netem command.

In `--graph-only` both methods were 4 failures by construction in E15 and E16 (two
scenarios, two graph subjects); see B3 in the
[E16 feedback](../../reports/campaigns/qwen35-9b-think/e16_kg_constraint_kg_layer_graph_only_langchain_3600s_kg_guidance_recent_reads/pistes_e17.md).
Archived for every subject, so the active set is the same for all of them.

Its oracles stay in `scenarios/oracles/qos/` (`healthy-v1`, `expected-degradation-v1`
1.1.0, `repair-v1` 1.1.0, `preservation-v1`), and so does the platform support for
`set_link_netem` and `observed_icmp_service`.

## `qos/assured_bandwidth` (archived 2026-10-27)

The fault is a 24 Mbit/s UDP flood from guest1 across the 10 Mbit/s WAN uplink of the
shaped edge. A repair has to keep 8 Mbit/s for user1 while the flood runs, and keep the
competing flow connected. Both the public criterion (`lab_connectivity`, every pair) and
the preservation oracle check that connectivity by pinging, under the flood, pairs that
include guest1 ↔ external1. The graph subjects cannot pass it:

- the graph compiler classifies on an IPv4 source prefix only, and never creates a
  qdisc (`qos_reconcile.py`: "the Linux backend models only an IPv4 source prefix",
  "qdisc creation or replacement is outside graph ownership");
- guest1's pings carry the flood's source address, so every class the graph can make
  puts them in the flood's own class, a FIFO behind 24 Mbit/s, and they are lost.

user1's class can be repaired: in E18 kg_constraint measured 7.65 Mbit/s for user1 under
the flood, and its validation still failed on web1 and guest1 ↔ external1. In E17 the
same failing pairs sent both graph subjects after a routing fault that did not exist.
No subject has repaired the scenario since the circuit cap of `3035ec7a` (E13 to E18,
every graph subject and LangChain). Before it, tool_kg's two successes, in E10 and E12,
raised the root class instead, and LangChain and its RAG variant on GPT-5.4 failed it. See B6 in [pistes_e19](../../reports/campaigns/qwen38-27b-think/e18_kg_constraint_kg_layer_graph_only_langchain_3600s_e16_feedback_reasoning/pistes_e19.md).
That the pair cannot pass is read from the compiler and the oracles; it was not tried by
hand on the lab. LangChain, which writes `tc` itself, could in principle pass it, with a
protocol match or a fair-queueing leaf. Archived for every subject, so the active set is
the same for all of them: 32 fault scenarios.

The scenario is archived at version 1.4.0, with B5 of the same document in it: a flood of
4500 s, and degradation and repair oracles that look for the flood
(`expected-degradation-v1` 1.1.0, `repair-v1` 1.2.0, `fault_flood`). Its oracles stay in
`scenarios/oracles/qos/assured-bandwidth/`, its four experiments are under
`benchmarks/configs/experiments/archive/`, and the greenfield testbeds and their
`healthy_greenfield.json` states stay where they are:

```bash
.venv/bin/python benchmarks/run.py --validate-only -c benchmarks/configs/experiments/archive/qos-assured-bandwidth.toml
```

`wan_shaping_policy_repair`, its brownfield counterpart, stays active, so the qos domain
keeps the shaping family, and loses its only scenario where the policy is designed from
nothing.

## `vlan/vlan_port_settings` (archived 2026-11-12)

Three VLAN faults of an Arista access switch, split out of `vlan/vlan_misconfiguration`
before any campaign ran them (they were its m2, m3 and m5): an access port put in trunk
mode, its VLAN deleted from the switch, the VLAN made native on the uplink. The graph
subjects cannot see them or repair them:

- the graph holds a port's VLAN membership (`:VLANid :taggedWith`) and nothing else of
  its switchport: the parser reads the mode but `generate_rml_L2.py` does not map it,
  and it does not read the native VLAN at all;
- `:VLANid` individuals are global, by number, so a VLAN deleted from one switch is
  still in the graph; EOS presumably keeps naming it on the port and on the trunk's
  explicit allowed list (not checked on the lab);
- the graph compiler takes a port's mode from the device, never from the graph, and
  refuses to create or delete a VLAN (`vlan_reconcile.py`).

What does show is indirect at best: in trunk mode the port appears tagged with every
VLAN of the switch, and the desk's MAC is learnt in VLAN 1. The desks themselves are not
graph nodes. LangChain, which reads `show interfaces switchport` and writes EOS lines,
could repair all three. Archived for every subject, so the active set is the same for
all of them; `vlan_misconfiguration` keeps the two membership faults, which the graph
reads and writes.

Its oracles are the active family's, in `scenarios/oracles/vlan/`, and the platform
support for `set_switchport_mode`, `set_vlan_presence` and `set_trunk_native_vlan` stays
in the compiler and the materializer:

```bash
.venv/bin/python benchmarks/run.py --validate-only -c benchmarks/configs/experiments/archive/campus_small-vlan-port-settings.toml
```
