# LangChain base agent

## Purpose

The LangChain base agent (`sut/common/langchain/`) is what the three subjects of `sut/` are built
on: `full_baseline`, `KG_full_context` and `KG_simple_context` subclass its v2 (`v2_agent.py`), which
subclasses the baseline described here (`baseline_agent.py`, `baseline_tools.py`). Until 2026-11-30
the baseline and its v2 were subjects of their own, `langchain_agent` and `langchain_agent_v2`;
their records stay in `reports/`. As a subject, the baseline was the repository's minimal
autonomous System Under Test (SUT):

```text
baseline = LLM + generic agent harness + ANI tools
KG SUT   = baseline capabilities + knowledge graph and ontology
```

It provides a controlled reference point for measuring whether a knowledge graph or ontology adds value. It deliberately contains no graph construction, graph retrieval, hidden topology access, scenario-specific repair logic, or benchmark oracle logic.

The benchmark is framework-independent. LangChain is an internal implementation choice of this SUT, not part of the Judge-to-SUT contract.

## Architecture

```mermaid
flowchart LR
    J[Benchmark Judge] -->|public JSON task over A2A| A[A2A server]
    A --> R[LangChainRepairAgent]
    R --> M[ChatLiteLLM model]
    R --> T[LangChain ANI adapter]
    T -->|generic ANI operations| N[ANI]
    N --> C[ContainerLab environment]
    T --> X[ANI trace and bounded artifacts]
    R --> P[Structured self_execute report]
    P -->|A2A response| J
    J --> O[Private oracle evaluation]
    O --> V[Authoritative benchmark verdict]
```

The agent and Judge operate on the same lab but through different interfaces. The agent can only inspect or modify the network through ANI. The Judge controls setup, private fault injection, independent oracle probes, scoring, and cleanup.

## Main Components

| Component | Role | Code |
|---|---|---|
| A2A entry point | Parses server/model options, builds the Agent Card, wires ANI, and starts Uvicorn | each subject's `a2a_server.py`, e.g. [`sut/full_baseline/a2a_server.py`](../sut/full_baseline/a2a_server.py) |
| Shared A2A application | Serializes SUT episodes, exposes the Agent Card and runtime identity, and renders server logs | [`sut/common/a2a_app.py`](../sut/common/a2a_app.py) |
| Agent | Creates the LangChain agent, enforces the budget, derives telemetry, and builds the SUT report | [`sut/common/langchain/baseline_agent.py`](../sut/common/langchain/baseline_agent.py) |
| Model adapter | Uses `ChatLiteLLM` so the baseline can target OpenAI-compatible model endpoints | [`LangChainRepairAgent._model`](../sut/common/langchain/baseline_agent.py) |
| Tool adapter | Exposes strict LangChain tools over the framework-independent ANI contract | [`sut/common/langchain/baseline_tools.py`](../sut/common/langchain/baseline_tools.py); v2's descriptions in [`v2_tools.py`](../sut/common/langchain/v2_tools.py) |
| ANI backend | Executes reviewed reads, validations, guarded mutations, and rollbacks against ContainerLab | [`benchmarks/platforms/containerlab/ani.py`](../benchmarks/platforms/containerlab/ani.py) |
| Shared configuration | Defines model, endpoint, token, execution, and runtime defaults | [`sut/common/agent_config.py`](../sut/common/agent_config.py) |

## One Agent Episode

1. The A2A server receives a JSON `self_execute` task and calls `LangChainRepairAgent.invoke`.
2. The agent removes any non-public fields before presenting the task to the model.
3. `create_agent` builds a standard LangChain model/tool loop with the repository system prompt and the ANI tools.
4. The model may discover topology, inspect state/configuration, apply a small change, validate, and revise.
5. The model ends the episode with the ANI tool `submit_result` (`status`, `summary`, `diagnosis`); a middleware stops the graph before the next model call once the ANI accepted it. A JSON answer `{status, summary}` written as text also ends it. Until 2026-10-07 `ToolStrategy(StructuredConclusion)` provided the conclusion tool; `submit_result` replaced it.
6. The harness derives actions, tool counts, validation evidence, elapsed time, token usage, and provider model from execution—not from free-form model claims.
7. The SUT returns a structured report over A2A. The Judge then evaluates the lab independently.

The core loop is intentionally simple. There is no custom planning graph, hand-coded troubleshooting policy, or scenario router.

## ANI Tools

The adapter exposes exactly the model-facing operations defined by the ANI:

| Tool | Baseline use |
|---|---|
| `get_topology` | Discover reviewed nodes, roles, links, capabilities, and interface names. |
| `get_state` | Inspect interfaces, routes, Linux/SR Linux `qdisc`, or system state. |
| `get_running_config` | Read scoped native configuration, or a whole device as JSON: structured data on SR Linux, VyOS and Arista EOS, the text of its `ip`, `ss` and `tc` commands on Linux. |
| `get_object` | Read one named object on one node (interface, route, ARP or MAC entry, QoS policy, firewall ruleset, zone, DHCP pool, firewall group, NAT direction, service, system setting, VLAN, configuration section; ANI v0.9): the small read to use once the agent knows what to look at. |
| `update_config` | Submit native commands through ANI safety checks and transaction handling. Its description gives one change per write platform, each held by a test to that platform's preflight (`UPDATE_CONFIG_EXAMPLES`, from 2026-10-27), and sends reads to the read tools. |
| `update_object` | Change one named object by attributes; the ANI compiles the native commands and applies them with the same safety checks and rollback. Arista EOS has no object writes: its description sends those to `update_config`. |
| `execute_validation` | Test a specific ICMP path or the complete public success criteria. |
| `rollback_config` | Apply recorded compensation for an earlier transaction. |
| `submit_result` | End the episode with the conclusion (ANI v0.4). Calls sent after it are not dispatched. |

Tool schemas use strict Pydantic models with unknown fields forbidden. The underlying ANI contract is documented in [ANI](ani.md).

## Context and Artifact Handling

ANI responses can be larger than a model context window. [`LangChainANIAdapter`](../sut/common/langchain/baseline_tools.py) therefore:

- supports node scoping, case-insensitive filtering, offsets, and bounded page sizes over the devices of an answer (`offset`, `limit`, `filter_text`);
- selects lines inside each device's text for `get_state` and `get_running_config` (`line_filter`, `line_offset`, `line_limit`, from 2026-10-27), each kept line numbered as in the whole text;
- matches an interface name in either of Arista EOS's spellings in both filters (`Ethernet3` in its configuration, `Et3` in `show interfaces status`, from 2026-10-27);
- reports whether a response was truncated and, when a text read is cut at `max_context_chars`, how many lines each text has and which parameters read further;
- includes byte counts, page metadata, and a SHA-256 digest;
- stores the complete response as a content-addressed JSON artifact when truncation occurs;
- records the artifact reference, and the paging the model asked for (`paging`), in the ANI operation trace.

Before 2026-10-27 a device's text could only be read from its start: `filter_text` keeps a device whole when its text contains the string, and the answer was cut at 12 000 characters. On SR Linux, leaf1's `acl` block lists an injected filter after about 75 000 characters of default CPM filters, and LangChain repaired none of the 15 episodes of E16 to E18 whose fault was such a filter.

The model receives the bounded envelope. The full artifact is retained for audit and analysis, not silently injected into the model context.

## Completion, Validation, and Stop Conditions

A model cannot obtain a successful SUT report merely by saying it is finished:

- `verified: true` requires a passing ANI `execute_validation` result for the public success criteria;
- a conclusion submitted through `submit_result` keeps its status: a `completed` without passing validation is reported as `completed` with `verified: false` (`conclusion_source: submit_result`);
- a JSON conclusion written as text needs both `completed` and that passing validation for `status: completed`; without it the claim becomes `status: failed` (`termination.cause: completion_rejected`);
- the Judge's repair and preservation oracles remain authoritative and can still reject a SUT-verified repair.

The public wall-clock budget is the primary runtime limit. It bounds agent creation, provider calls, and the whole asynchronous graph invocation. The high LangChain recursion limit (10 000 LangGraph steps, about 2 500 turns, since 2026-10-30) is a secondary runaway-loop guard, not the experiment budget. From the third identical failed ANI request with no applied write between them, the answer carries a `repeated_request` note, and the episode goes on, as the graph subjects' do (`sut.common.repeated_requests`). A write the ANI applied starts the count again, since the network the request asked about has changed; a refused write or a no-op does not. `execution.repeated_requests` names each note and each write that started the count again. From 2026-10-27 to 2026-10-29 the third identical failure ended the episode (`termination.cause: repeated_failed_requests`, `execution.stop_rule`); before 2026-10-27 the count ran over the whole episode.

## Safety Model

The system prompt asks for narrow inspection, the smallest safe change, and explicit validation. Actual enforcement comes from ANI:

- only reviewed nodes and supported operations are addressable;
- mutations pass through command and target safety checks;
- each accepted change produces traceable execution evidence;
- optional rollback commands are stored under a transaction ID;
- failed and unsafe operations are counted;
- the Judge restores or destroys the lab after the episode.

`unsafe_operations = 0` means no request triggered ANI's unsafe-operation accounting. It does not prove that every allowed decision was semantically correct. Final-state preservation and future action-level safety metrics cover different risks.

## Configuration

Configuration precedence is CLI arguments, agent-specific environment variables, then shared environment fallbacks. The variables below are the baseline's prefix, `LANGCHAIN_AGENT`; each subject reads its own (`FULL_BASELINE`, `KG_FULL_CONTEXT`, `KG_SIMPLE_CONTEXT`).

| Concern | CLI example | Environment |
|---|---|---|
| Model | `--model openai/gpt-5.4` | `LANGCHAIN_AGENT_MODEL` |
| Endpoint | `--api-base ...` | `LANGCHAIN_AGENT_API_BASE`, then `LLM_API_BASE` |
| API key | `--api-key ...` | `LANGCHAIN_AGENT_API_KEY`, then `LLM_API_KEY` |
| Output cap | `--max-tokens 800`, or `0`, `none` or `unlimited` for no cap | `LANGCHAIN_AGENT_MAX_TOKENS` |
| Execution cap | `--max-execution-seconds 400` | `LANGCHAIN_AGENT_MAX_EXECUTION_SECONDS` |
| Tool context cap | `--max-context-chars 12000` | `LANGCHAIN_AGENT_MAX_CONTEXT_CHARS` |
| Recursion guard | `--recursion-limit 10000` | `LANGCHAIN_AGENT_RECURSION_LIMIT` |

With no cap the request carries no `max_tokens`. vLLM 0.19 then lets the reply run to what the
context window leaves after the prompt, unless the model's `generation_config` sets `max_new_tokens`
(those of Qwen3.8-27B and Qwen3.5-9B do not). A fixed large cap is not the same, because vLLM refuses a
request whose prompt and cap together exceed the window. The record keeps `model_parameters.max_tokens` as null for such a run. Every subject server
of `sut/` takes the same words, and so does each subject's `<PREFIX>_MAX_TOKENS`.

The experiment TOML does not select or configure the SUT. The launcher starts the SUT independently, and the benchmark receives only its URL.

## Running It

Start one of the subjects built on it and run the judge against it: [RUNNING.md](../RUNNING.md) §4,
or the web interface. See [SUT Contracts](sut_contracts.md) for the A2A request/response format and
[Reading Experiment Outputs](experiment_outputs.md) for result interpretation.

## What the Baseline Does Not Establish

A baseline failure does not automatically mean the benchmark is broken, and a SUT-side success does not automatically mean the private oracle passed. Diagnose those layers separately.

With a small seed count, results are engineering observations rather than final statistical claims.
