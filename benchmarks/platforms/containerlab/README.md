# Containerlab platform
This package implements the shared platform contract and ANI without depending on any agent framework.
- `platform.py`: reset, reference state, injection, cleanup, and generic probes.
- `env.py`: environment facade; `reset()` runs `containerlab destroy` then `containerlab deploy` on the testbed's `.clab.yml`.
- `executor.py`, `observer.py`, `injector.py`, `safety.py`: guarded operations.
- `management.py`: each node kind's out-of-band management plane, which no ANI write may touch.
- `compiled_topology.py`: semantic fault materialization.
- `state.py`, `fault.py`, `types.py`: reference states, faults and their restore commands, shared value types.
- `dhcp_clients.py`: the topology's DHCP clients, and how to make one ask its server again.
- `throughput.py`: throughput measurement for the shaped WAN-edge QoS scenarios.
- `object_writes.py`: `update_object`, one named object on one node changed through attributes rather than commands.
- `ani.py`: framework-neutral ANI.
## Offered tools

`ani.py` declares two different things. `ANI_OPERATIONS` are the six operations the platform
implements and every SUT can rely on. `OFFERED_TOOLS` are capabilities it is willing to put
on a model's surface but cannot perform itself, because the work is the subject's own
machinery being measured.

An offer is filled, not claimed. The platform owns the name, the description the model
reads, the parameters and the record of every call; a SUT supplies a handler through
`bind_offered_tool`, and any name the ANI does not itself offer is refused — so a subject
cannot invent a capability, rename one, or run one unobserved. An offer nobody bound is
announced to nobody and stays an unsupported operation. Calls dispatched through the ANI
land in `offered_tool_calls`, a ledger kept on this side of the boundary and independent of
what the subject reports about itself, and reach the judge's `ani_operations` under the
category named in `OFFERED_TOOL_CATEGORY`.

`build_knowledge_graph` was the first offer, implemented by `tool_kg_based_agentic_ai` (removed
with the other graph subjects on 2026-11-30). It existed because the alternative — a SUT
preparing its graph in a private method before the loop, as the archived
`scripted_kg_based_agentic_ai` did — leaves the evaluation unable to see that work happen, or
fail to happen.

Security event and configuration probes require an explicit executable collector. The platform fails when one is absent instead of fabricating a measurement.
Physical assets live in `benchmarks/testbeds/containerlab`; abstract topologies live in `scenarios/topologies`.
