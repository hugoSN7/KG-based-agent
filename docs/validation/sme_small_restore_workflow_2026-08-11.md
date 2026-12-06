# SME01-small restore workflow: archived validation record

Date: 2026-08-11

Status: manually validated on the live `sme01-small` Containerlab topology before the unified lifecycle migration. This file preserves experimental evidence; its former commands and paths were removed because they targeted the deleted per-domain runners and batch result schema.

## Recorded outcomes

- Disable-interface `connectivity.disable_interface.m1` and disable-routing `connectivity.disable_routing.m2` produced their expected connectivity failures with no collateral failures; their reference corrections restored all ten checked paths.
- Five remove-IP variants and five wrong-routing-table variants produced the expected affected/preserved splits. The duplicate-IP binding was corrected after exposing an oracle false positive.
- Four subnet ACL variants broke only the two intended guest/web paths and preserved eight other paths.
- QoS delay injection raised RTT from 0.517 ms to 1567.725 ms; corruption injection produced 15% loss over 20 probes while collateral connectivity remained preserved.
- Explicit reference-state restores were applied without redeployment for representative SR Linux and Linux cases and returned the lab to healthy connectivity.

These historical observations do not show that the current integration suite passes. Current reproduction uses versioned scenarios and oracles through:

```bash
./benchmarks/run.py -c benchmarks/configs/experiments/connectivity-smoke.toml
./benchmarks/run.py -c benchmarks/configs/experiments/archive/qos-smoke.toml
```

Run them only with Docker, Containerlab images, SUT server, model credentials, and optional GraphDB dependencies prepared. Reference-state commands remain evaluator-private and are never sent to the SUT.
