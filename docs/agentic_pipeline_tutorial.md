# Experimental Pipeline Tutorial

A benchmark episode combines an experiment suite, a testbed, a compiled scenario, four versioned oracles, and a running System Under Test (SUT). Every scenario family (Connectivity, DHCP/DNS, Filtering, QoS, Security, VLAN, or a combination of them) uses the same lifecycle and result schema.

```text
experiment TOML + testbed TOML + scenario YAML + oracle YAML
                              |
                              v
                    shared benchmark lifecycle
                              |
                     public A2A task to SUT
                              |
                    SUT actions through ANI
                              |
                 independent oracle evaluation
                              |
                    versioned result JSON
```

## End-to-End Sequence

```mermaid
sequenceDiagram
    autonumber
    actor Operator
    participant Launcher as Experiment launcher
    participant Judge as Judge / BenchmarkLifecycle
    participant Compiler as Config and scenario compiler
    participant Platform as ContainerLab platform
    participant Oracle as Oracle evaluator
    participant SUT as SUT A2A server
    participant Agent as Agent implementation
    participant ANI as ANI
    participant Lab as ContainerLab
    participant Writer as Result writer

    Operator->>Launcher: Start campaign
    Launcher->>SUT: Start one model process
    Launcher->>SUT: Check Agent Card and runtime identity
    Launcher->>Judge: Start episode with scenario and seed
    Judge->>Compiler: Load experiment and testbed
    Compiler->>Compiler: Compile scenario and private bindings
    Judge->>Compiler: Load and resolve four YAML oracles

    Judge->>Platform: Deploy/reset lab and apply reference state
    Platform->>Lab: Configure known healthy state
    Judge->>Oracle: Evaluate healthy oracle
    Oracle->>Platform: Run declared probes
    Judge->>Platform: Inject private fault
    Platform->>Lab: Apply materialized fault
    Judge->>Oracle: Evaluate expected-degradation oracle

    Note over Judge,SUT: Only the public intent, constraints, success criteria, ANI contract, opaque task ID, and time budget cross this boundary
    Judge->>SUT: Send self_execute task over A2A
    SUT->>Agent: Invoke repair agent
    loop Inspect, act, and validate until completion or budget exhaustion
        Agent->>ANI: Read topology, state, or configuration
        ANI->>Lab: Execute reviewed read
        Lab-->>ANI: Operational evidence
        ANI-->>Agent: Bounded result
        opt A change is justified
            Agent->>ANI: update_config or rollback_config
            ANI->>Lab: Apply guarded native command
            Lab-->>ANI: Execution result
        end
        Agent->>ANI: execute_validation
        ANI->>Lab: Evaluate public success criteria
        Lab-->>Agent: Public validation evidence
    end
    Agent-->>SUT: Structured self-execution report
    SUT-->>Judge: A2A response

    Judge->>Platform: Wait for data-plane convergence
    Judge->>Oracle: Evaluate repair and preservation
    Oracle->>Platform: Run private, independent probes
    Judge->>Judge: Calculate shared and domain metrics
    Judge->>Platform: Restore or destroy testbed
    Judge->>Writer: Validate and atomically write result JSON
    Writer-->>Launcher: Result path
    Launcher->>Launcher: Validate model provenance
```

The SUT-side `execute_validation` call and the Judge's oracle evaluation are intentionally different. The former helps the agent decide whether it is done using public criteria; the latter produces the authoritative benchmark verdict using private oracle definitions.

## The Four Inputs

| Input | Responsibility | Main implementation |
|---|---|---|
| Experiment TOML | Select scenario, topology, testbed, seed, budget, cleanup, and result directory | [`benchmarks/configs/loader.py`](../benchmarks/configs/loader.py) |
| Testbed TOML | Declare platform, topology descriptor, reference state, and convergence settings | [`benchmarks/configs/testbeds/`](../benchmarks/configs/testbeds/) |
| Scenario YAML | Declare intent, applicability, semantic fault method, and oracle references | [`scenarios/`](../scenarios/) and [`ScenarioCompiler`](../scenarios/compiler/compiler.py) |
| Oracle YAML | Declare healthy, expected-degradation, repair, and preservation probes and thresholds | [`scenarios/oracles/`](../scenarios/oracles/) and [`oracle_loader.py`](../scenarios/oracle_loader.py) |

The SUT configuration is not embedded in the experiment TOML. A SUT is started independently, advertises its identity through A2A/runtime metadata, and is selected for a run with `--sut-url`.

## Scenario Compilation

1. YAML in `scenarios/<domain>` declares semantic selectors and operations, not device commands.
2. [`ScenarioCompiler`](../scenarios/compiler/compiler.py) binds a source scenario to an executable topology.
3. [`benchmarks/configs/loader.py`](../benchmarks/configs/loader.py) selects an instance and materializes its private fault and restoration.
4. Exact scalar oracle placeholders are resolved and schema-validated.
5. `BenchmarkLifecycle` evaluates healthy, expected-degradation, repair, and preservation phases with one generic evaluator.

The public A2A task is built from an allowlist in [`scenarios/access.py`](../scenarios/access.py); recursive checks reject evaluator-private keys. [Adding a Topology](adding_a_topology.md) covers what a new topology costs in this path.

```bash
.venv/bin/python -m pytest -q scenarios/tests
```

## The Twenty Lifecycle Phases

The ordered phase list is defined by [`BenchmarkLifecycle.PHASES`](../benchmarks/core/lifecycle.py). Durations for all phases are stored in every result.

| Phase | What happens |
|---|---|
| `load_configuration` | Compose the experiment and testbed configuration. |
| `load_validate_scenario` | Compile and select the deterministic scenario instance for the requested seed. |
| `load_oracles` | Load, version-check, resolve bindings, and schema-validate the four oracle documents. |
| `deploy_reset_testbed` | Create or reset the ContainerLab environment. |
| `apply_reference_state` | Apply the known-good state and wait for initial convergence. |
| `evaluate_healthy` | Require the healthy oracle to pass before fault injection. |
| `record_baseline` | Retain healthy probe values for relative thresholds and later comparison. |
| `snapshot_healthy` | Read every device's configuration at the healthy state. |
| `inject_fault` | Materialize and apply the benchmark-private fault (skipped in a no-fault episode). |
| `evaluate_degradation` | Require the expected degradation to be observable; otherwise the episode is invalid. |
| `prime_before_sut` | Make every Linux node send a frame to its next hops and every leased client ask its resolver, so the switches and routers have learnt the MAC addresses a graph cables those nodes from. Traffic only, no configuration change. |
| `snapshot_before_sut` | Read every device as the subject finds it. |
| `invoke_sut` | Build the public request, call the SUT through the official A2A SDK, and parse its report. |
| `snapshot_after_sut` | Read every device as the subject left it, also when its answer failed. |
| `evaluate_repair_preservation` | Wait for convergence, then independently evaluate repair and, when applicable, preservation. |
| `snapshot_post_repair` | Read every device after convergence and the oracles: the network the episode ended with. |
| `calculate_metrics` | Combine oracle outcomes, convergence, and SUT completion/verification into the final metrics. |
| `score_diagnosis` | Judge the subject's stated diagnosis against the injected fault (evaluation parameter 13); never fails the episode. |
| `restore_destroy` | Restore the reference state or destroy the lab, including on failures. |
| `write_result` | Validate the result schema and atomically persist one JSON file. |

A failed setup invariant still produces a result whenever possible. The top-level `error.phase` identifies where the lifecycle stopped. The device reads are stored under the record's `device_configurations.directory` (see [Reading Experiment Outputs](experiment_outputs.md)).

## Public and Private Boundaries

| Visible to the SUT | Kept private by the Judge |
|---|---|
| Opaque per-episode task ID | Source scenario ID used for fault materialization |
| Natural-language intent and safety constraints | Selected fault target and injected commands |
| Public success criteria | Restore commands and reference-state internals |
| ANI version, operations, and argument schemas | Oracle YAML, thresholds, and resolved bindings |
| Wall-clock execution budget | Independent repair and preservation probes |
| Evidence explicitly requested through ANI | Scenario compiler's private fields |

The allowlisted request is built in [`benchmarks/core/a2a_contracts.py`](../benchmarks/core/a2a_contracts.py) and [`scenarios/access.py`](../scenarios/access.py). Recursive anti-leakage checks reject evaluator-private keys before an A2A request is sent.

## Code Walkthrough

1. [`benchmarks/run.py`](../benchmarks/run.py) parses CLI overrides, validates the bundle, creates dependencies, and starts the lifecycle.
2. [`benchmarks/configs/loader.py`](../benchmarks/configs/loader.py) composes configuration and materializes the selected scenario.
3. [`scenarios/compiler/compiler.py`](../scenarios/compiler/compiler.py) binds semantic scenario selectors to a concrete topology and deterministic seed.
4. [`scenarios/oracle_loader.py`](../scenarios/oracle_loader.py) resolves exact `${bindings.name}` placeholders and validates oracle documents.
5. [`benchmarks/platforms/containerlab/platform.py`](../benchmarks/platforms/containerlab/platform.py) owns deployment, fault injection, convergence, probes, and cleanup.
6. [`benchmarks/core/oracle_evaluator.py`](../benchmarks/core/oracle_evaluator.py) evaluates the same declarative oracle format for every domain.
7. [`benchmarks/core/sut_client.py`](../benchmarks/core/sut_client.py) and [`benchmarks/core/a2a.py`](../benchmarks/core/a2a.py) exchange the public task and SUT report.
8. [`benchmarks/core/metrics.py`](../benchmarks/core/metrics.py), [`provenance.py`](../benchmarks/core/provenance.py), and [`reporting.py`](../benchmarks/core/reporting.py) calculate metrics, capture reproducibility metadata, validate the schema, and write the result.
9. [`webui/orchestrator/campaign_runner.py`](../webui/orchestrator/campaign_runner.py) orchestrates a multi-model, multi-scenario, multi-seed campaign and rejects stale processes or contradictory provenance.

The LangChain-specific side is described in [LangChain base agent](langchain_baseline.md). Result interpretation is described in [Reading Experiment Outputs](experiment_outputs.md).

## Validate Before Provisioning

Validate composition, schema references, and oracle bindings without touching ContainerLab or A2A:

```bash
.venv/bin/python benchmarks/run.py --validate-only -c benchmarks/configs/experiments/connectivity-smoke.toml
```

## Running An Episode

[RUNNING.md](../RUNNING.md) gives the commands: starting a subject, running the judge against it, a campaign of
episodes, the web interface that does both, and the reports and analyses of the records. A live run requires
Docker, ContainerLab and the selected model endpoint.

## Plugging In An External SUT

Imagine another paper produces a Knowledge-Graph-grounded IBN agent. That agent does not need to use our internal Python classes. To be evaluated here, it only needs to satisfy the A2A-facing contract.

The minimal integration contract (Agent Card, public task JSON, ANI operations, time budget, `self_execute` report) is in [SUT Contracts](sut_contracts.md#plugging-another-sut). Internally, the SUT is free to inspect the network through its own tools, MCP tools, NETCONF, gNMI, graph queries, or KG reasoning.

### Example Architecture For A KG-Based SUT

```mermaid
flowchart LR
    Judge[Benchmark Judge]
    A2A[A2A boundary]
    KGSUT[KG-grounded IBN SUT]
    KG[Knowledge Graph]
    MCP[MCP / tool layer]
    Clab[ContainerLab / SR Linux]
    Validator[Policy + intent validator]

    Judge -- task JSON --> A2A
    A2A --> KGSUT
    KGSUT --> KG
    KGSUT --> MCP
    MCP --> Clab
    KGSUT --> Validator
    Validator --> KG
    KGSUT -- self_execute ANI report --> A2A
    A2A --> Judge
```

The KG agent can be evaluated without exposing its internal ontology, prompts, or graph update logic to the Judge. This is exactly why A2A is useful here: the benchmark tests externally observable behavior.

### What Code Can Be Reused

A future SUT team can copy or adapt:

- A2A server wrapper: [`sut/full_baseline/a2a_server.py`](../sut/full_baseline/a2a_server.py) and [`sut/common/a2a_app.py`](../sut/common/a2a_app.py)
- Response formatting and self-execute report shape: [`sut/common/langchain/baseline_agent.py`](../sut/common/langchain/baseline_agent.py) and [`sut/common/ani_report.py`](../sut/common/ani_report.py)
- ANI implementation: [`benchmarks/platforms/containerlab/ani.py`](../benchmarks/platforms/containerlab/ani.py)
- Safe execution path: [`benchmarks/platforms/containerlab/env.py`](../benchmarks/platforms/containerlab/env.py), [`benchmarks/platforms/containerlab/safety.py`](../benchmarks/platforms/containerlab/safety.py)
- Result interpretation and metrics: [`benchmarks/core/oracle_evaluator.py`](../benchmarks/core/oracle_evaluator.py), [`benchmarks/core/metrics.py`](../benchmarks/core/metrics.py)

What they do not need to reuse:

- LangGraph.
- LiteLLM.
- Our prompt.

Those are implementation details of the current PoC SUT.

