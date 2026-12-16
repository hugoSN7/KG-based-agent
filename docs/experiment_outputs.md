# Reading Experiment Outputs

An experiment produces two views of the same episode:

1. the **SUT report**, which records what the agent attempted and what it concluded from public ANI evidence;
2. the **benchmark result**, which embeds that report and adds the Judge's independent lifecycle, oracle verdicts, metrics, provenance, and cleanup evidence.

The benchmark result is authoritative. The SUT report is diagnostic.

## Where Outputs Are Written

A run launched by hand writes its record under `reports/manual/results/` and its report under `reports/manual/` (`--result-dir` and `--report-dir` send them elsewhere). A campaign launched from the web interface ([RUNNING.md](../RUNNING.md#3-the-web-interface)) uses this layout:

```text
reports/campaigns/runs/<name>-<date>/
├── <record>.json          one per episode
├── reports/
├── server-logs/
├── judge-logs/
├── launcher.log
└── campaign.json

reports/manual/results/artifacts/
└── ani-<sha256>.json
```

- Each top-level `<record>.json` is one benchmark episode; `campaign.json` describes the campaign.
- Server logs contain the human-readable SUT summary and HTTP/runtime logs. (Campaigns run by the former `experiments/run_langchain_baseline.sh` hold the records and `server-logs/` only.)
- ANI artifacts contain complete tool responses that were paged or truncated before being shown to the model.
- Generated results and logs are ignored by Git. A research release should publish selected immutable datasets separately with checksums.

## Three Different Status Layers

Do not interpret a single `status` field in isolation.

| Layer | Fields | Meaning |
|---|---|---|
| Lifecycle | top-level `status`, `error` | Whether the benchmark lifecycle completed without an infrastructure/setup exception. |
| SUT | `sut_result.status`, `sut_result.verified`, `sut_result.error` | Whether the agent completed and passed its own public ANI validation. |
| Final verdict | `metrics.success` | The oracle's verdict: whether the independently evaluated environment passed. Convergence, SUT completion and SUT verification are recorded beside it, not scored. |

A top-level `status: completed` does **not** mean the repair succeeded. It means the lifecycle reached scoring, cleanup, and result writing without a lifecycle exception.

The shared final verdict is equivalent to:

```text
metrics.success = metrics.environment_success
```

`metrics.converged`, `metrics.sut_completed` and `metrics.sut_verified` are recorded beside it.
Until 2026-11-21 the verdict also required all three; every field it was made of is recorded,
so a record written before then can be re-scored.

## Recommended Reading Order

### 1. Confirm lifecycle integrity

Read:

```text
status
error
cleanup_result
```

- `status: failed` means a lifecycle phase raised an exception.
- `error.phase` identifies the failing phase.
- `cleanup_result.ok` confirms whether restoration or destruction succeeded.
- A failed lifecycle can still have a valid result file and partial evidence.

### 2. Confirm provenance

Read `provenance` before comparing models or aggregating runs:

| Field | Check |
|---|---|
| `configured_model` | The model the campaign meant to run, as the judge was told (`--configured-model`); `null` when it was not told. Results written before this field was independent carry a copy of `sut_reported_model` here. |
| `sut_reported_model` | Model identity reported in the SUT report. |
| `provider_reported_model` | Model identity returned by the provider, when available. The only one of the three that is evidence of what served the episode, rather than a copy of what was asked for; `summarize_campaign` raises `model_mismatch` when it disagrees with either of the others. |
| `sut_identity`, `sut_version` | Exact implementation that handled the task. |
| `model_parameters` | Token, temperature, context, budget, and recursion settings. |
| `git.commit`, `git.dirty` | Source revision and whether a tracked file was modified; `modified_files` and `untracked_files` count both kinds. Results written before the counts existed set `dirty` on untracked files too. |
| `scenario_seed` | Deterministic scenario binding. |
| `oracle_versions` | Oracle versions used for each phase. |
| topology/reference hashes | Exact input fingerprints. |

Requested, configured, SUT-reported, and provider-reported models should agree before a run enters a model comparison.

### 3. Check episode validity

Read `evaluations.healthy` and `evaluations.expected_degradation`:

- **healthy** must pass before injection, proving the reference state was usable;
- **expected_degradation** must pass after injection, proving the selected fault produced the intended observable degradation.

`evaluations.expected_degradation.injection` records how that verdict was reached: `attempts_allowed` is the configured `injection_attempts`, and `attempts` lists every draw with `restored`, `reinjected`, `degraded`, and `voided` (true when the draw's probe reported `contention_observed: false`, so the instrument, not the fault, decided it); aborted attempts also carry `error`. A `degraded` of `null` marks an attempt that aborted before measuring (restore or re-injection failed), which is a different finding from a fault that was measured and not seen. When the evaluator raised before an `expected_degradation` evaluation existed, the attempts recorded up to that point are kept under `metrics.injection` instead, with the same shape; a result never carries both.

If either fails, the episode is not valid evidence of agent capability.

### 4. Read the independent repair verdict

Read:

```text
evaluations.repair
metrics.environment_success
metrics.repair_score
```

The repair oracle is evaluated by the Judge after the SUT returns. `environment_success` summarizes the required oracle phases, not the model's narrative.

A repair pass can rest on a lab the subject never touched. A probe that samples a random fault can come up clean while the fault is still in place: from E12 to E16, `qos.link_impairment.m2` left its 31 % corruption in place in 18 episodes and the five pings of `qos.path.repair` 1.0.0 passed 3 of them (1.1.0 sends thirty). `metrics.repair_without_change` marks it: `true` when the repair oracle passed and no device changed between the `before_sut` and `after_sut` snapshots, `false` when the repair failed or something changed, `null` on a no-fault episode or when a snapshot is missing or incomplete. The verdict is unchanged, as with `preservation_vacuous`, so any count of repairs must filter on the marker. Records written before it are audited the same way through `benchmarks.core.reporting.repair_without_change_of`, which derives it from their snapshots; the campaign `pass_rate` names those passes as `passed_without_change`.

Domain-specific metrics, such as `path_repair_pass_rate`, are added under `metrics`.

### 5. Read preservation separately

Read:

```text
evaluations.preservation
metrics.non_regression_passed
metrics.preservation_score
metrics.preservation_vacuous
```

Preservation asks whether unrelated healthy network behavior remained intact. It is different from repair correctness:

- repair can fail while unrelated paths remain preserved;
- repair can pass while an unrelated service regresses;
- final-state preservation does not reveal every unsafe intermediate action.

A preservation pass can be vacuous. When every required path touches an affected node, the unaffected scope selects nothing, the platform records zero checks with `vacuous: true` on the probe, and the oracle passes. The lifecycle surfaces this as `metrics.preservation_vacuous` (and `metrics.non_regression_vacuous` in the domain projection): `true` when every preservation probe was vacuous, `false` when at least one probe measured something, `null` when the scenario ran no preservation oracle. The episode still passes (`preservation_score` and `success` are unchanged), but a vacuous pass is not evidence that anything was preserved, so any aggregate over preservation results must filter on the marker and report the vacuous count separately.

### 5b. Read a no-fault episode on its own terms

A run started with `--no-fault` (or a suite whose `fault_applicable = false`) keeps the same compiled instance, bindings and task, and never injects the fault: the subject is handed a healthy lab with nothing to repair. `metrics.fault_applicable` is `false`, `evaluations` carries no `expected_degradation`, and `phase_durations.inject_fault` and `evaluate_degradation` read `0.0`. `metrics.false_positive` is `true` when the subject asked the ANI for at least one mutation on that lab, and `success` is then `false` whatever the oracles said. A refused or failed attempt counts the same as an applied one: what the plate measures is the subject deciding a healthy network needed changing, and a guard that stopped the write is the platform's doing rather than the subject's. Read `operation_counts` alongside it to tell the two apart -- `ani_mutations` is what was asked for, `successful_mutations` what landed. On a fault episode `false_positive` is `null`: the question was not asked. Aggregate the two kinds of episode apart.

### 6. Check convergence

`convergence_result` records the bounded wait between the SUT response and independent verification.

- `converged: true` means the repaired data plane reached the platform's healthy convergence condition.
- `converged: false` is scoring evidence, not automatically a lifecycle exception.
- `timeout_seconds` and `interval_seconds` show the polling policy.
- `observation` contains the final convergence evidence.

This prevents routing or interface convergence delay from being mistaken for an immediate agent failure.

### 6b. Read the device configurations before and after the subject

`device_configurations` (records from 2026-09-16 on; `null` when the platform cannot read device
configuration) points at a directory beside the record, `<result_dir>/devices/<scenario>-<stamp>-<id>/`,
holding the running configuration of every device at three moments, one file per device and moment:

- `healthy.txt`: after the reference state, before the fault;
- `before_sut.txt`: the faulty network the subject was handed;
- `after_sut.txt`: what the subject left, read before the convergence wait, and also when its answer
  failed (a client timeout, a malformed report) from 2026-10-27 on.

Each is read the way the ANI's `get_running_config` reads it for the subject (SR Linux `info from
running /`, VyOS the active configuration tree, Linux `ip address show` and `ip route show`). The
diffs `healthy_to_before_sut.diff` (what the fault changed) and `before_sut_to_after_sut.diff` (what
the subject changed) exist only for the devices whose configuration differs; Linux address lifetimes
are ignored. The record's `device_configurations.changes` lists those devices with their line counts,
`changed_by_sut` names the devices the subject touched, and `snapshots.<moment>.devices.<name>.ok`
says whether each read succeeded. `manifest.json` in the directory repeats the record's block.

The directory also holds, per device and moment, the device's `get_running_config(format=json)`
record, gzipped, as the ANI answers a subject (SR Linux YANG state and running datastore, the VyOS
configuration tree and its documents, the cEOS JSON views, the Linux commands), with the device's
container (`host`) and its roles in the descriptor:

- `before_sut.json.gz` and `after_sut.json.gz`: from 2026-10-27 on for a LangChain subject, from
  2026-11-10 on for every subject;
- `post_repair.json.gz`: from 2026-11-10 on, for every subject. The last read of the episode, once
  the network has converged and the oracles have measured it, after every Linux node has sent a
  frame (a ping to its gateway, a DNS query to its resolver). Build a graph from this one to verify
  the network an episode ended with.

It is what a graph subject builds its knowledge graph from, so a graph of each of those networks can
be built afterwards, with no lab:

```bash
.venv/bin/python scripts/build_graph_from_snapshots.py <result_dir>/devices/<run>/   # or a campaign cell's logs/devices/<plate>/
```

The script keeps the devices the graph holds, runs the Tool-KG subject's own pipeline (`--subject`
for another's) in a temporary copy, and writes `graphs/<moment>/` beside the snapshots, for every
moment the directory holds (`--snapshot post_repair` for one): the layered Turtle and a `manifest.json`. Same evidence and pipeline as an episode's
build: replayed from an E18 episode's `faulty/network_state/`, it gives the six Turtle files of that
episode's first build byte for byte. `device_configurations.structured.<moment>` says whether each
read succeeded and how long the moment's read took (12 to 15 s on sme01-small, the devices read in
parallel), and `structured.post_repair.priming` counts the frames sent before the last read. A
Linux server's cable comes from the MAC address a switch or a router learnt from it, so an `after_sut` read taken
long after the last traffic can miss it: built from `after_sut.json.gz`, 34 of the 288 campus_medium
LangChain graphs of main01 lost cables that a primed read of the same network found.

The network the subject is handed is primed the same way, from 2026-11-16 on: once the degradation
oracle has measured the faulty network, every Linux node sends a frame to each next hop it routes
through and every leased client asks its resolver (phase `prime_before_sut`), and the
`before_sut` reads follow. The record's root key `priming_before_sut` gives the platform's counts
(`gateway_pings`, the next hops sent a frame; `resolver_queries`), `{"error": ...}` when the priming
raised (the subject is handed its task all the same), and `null` when the platform cannot prime or
the run ended before the phase. Before that date a graph subject's first graph lacked the cable of
any Linux node whose neighbour had dropped its entry: the host's kernel drops an ARP entry unused
for 60 s once its ARP table, shared by every lab copy on the machine, holds 128 entries. In main03
and main04's 9B campus_small cells, router-wan↔wan-edge was missing from 21 of the 128 first graphs
and firewall↔web-dmz and firewall↔sftp-dmz from 35 each, so those cells do not compare with later
ones on cables.

### 7. Inspect the embedded SUT report

The complete A2A response is stored under `sut_result`.

| Field | Meaning |
|---|---|
| `mode` | Must be `self_execute` for the active contract. |
| `status` | SUT-side completion state. |
| `verified` | Whether the latest public success-criteria validation passed. |
| `device_changes` | Every device change the subject made, with its transaction evidence; `actions` in records written before ANI v0.2. |
| `ani_operations` | Ordered summaries of reads, mutations, validations, failures, durations, and artifact references. |
| `execution` | Budget, elapsed time, call counts, model parameters, token usage, and provider model. |
| `execution.termination` | Why the loop stopped: `{cause, detail, turn}`. Causes: `own_conclusion` (the model returned a final status), `budget` (the clock ran out), `completion_rejected_until_budget` (the last five turns were completion claims the gate refused), `completion_rejected` (the configured cap on consecutive refused claims), `context_window` (the provider rejected the transcript), `context_budget` (the configured transcript budget was exceeded before the call), `model_error` (any other provider error), `dry_run`. Absent in results written before this field; read `status` and `error` there. |
| `execution.reservation` | `{reductions, min_max_tokens}`: how many times the backend halved its output reservation on a provider context rejection and the smallest reservation a call finished on. A run that lived at a few tokens is visible here, not in `status`. |
| `execution.context` | The transcript account: the bounds in force (`budget_chars`, `tool_result_chars`, `max_consecutive_rejections`, all `null` unless the run file set them), `peak_prompt_chars` measured before each call, `truncated_results`, `elided_results`, and `events` for each cut or elision. Under the defaults every result travels whole and only the peak is measured. |
| `final_observation` | Latest public validation evidence visible to the SUT. |
| `summary` | Concise model-produced conclusion, when available. |
| `error` | Timeout, loop guard, validation rejection, provider error, or another SUT-side failure. |

KG_sparql_full, from 3.0.0 (2026-12-10), and KG_sparql_simple, from 3.0.0 (2026-12-11), repair through their graph
only. The model edits the graph in SPARQL and applies it once. Their report adds five blocks at the top level of
`sut_result` ([sut/KG_sparql_full/README.md](../sut/KG_sparql_full/README.md), "The record"):

| Field | Meaning |
|---|---|
| `graph_tool_access` | The tool sets handed to the model, and `graph_only: true`: `update_config`, `update_object` and `rollback_config` were not offered. |
| `graph_writes` | Every `execute_sparql_update`: calls, kept, refusals by kind (`refused_by_kind`), and the history. |
| `graph_validation` | The structural check of the writes: its baseline, one entry per write judged (`rounds`), and the violations the refused writes would have added (`checks.shacl`, `checks.owl`). |
| `graph_apply` | Every `apply_graph_to_network` call, previews included: outcome, kinds of a refusal, plan size; `applications` gives the episode's limit, how many were used, and each transaction sent with the graph it was compared with (`one_shot`, the one application, until KG_sparql_full 4.0.0 and KG_sparql_simple 4.0.0, 2026-12-16). |
| `scenario_graphs` | Where the episode's graphs were written: the first one, each kept edit, each one applied (a list since 4.0.0), and the rebuilds. |

The application that was sent is the row in `ani_operations` that carries the ANI's `update_config` answer
(`category: mutation`). Its changes are in `device_changes`, and the rollback after a failure is a row of its own
(`source: apply_compensation_rollback`).

`sut_result.verified` is useful diagnostic evidence but never replaces the private repair and preservation oracles.

### 8. Interpret operation counts and cost

Top-level `operation_counts` is designed for aggregation:

- `ani_reads` and `ani_mutations` come from the SUT's ANI report and count attempts; `successful_reads` and `successful_mutations` count the ones that returned `ok: true`. A read the router refused is still an attempt (`ani_reads`) and a `failed_operations` entry, but not a `successful_reads` one;
- a row a call made on its own behalf -- one carrying `source`, `apply_graph_to_network`'s evidence refresh (`apply_evidence_refresh`) or compensating rollback (`apply_compensation_rollback`) -- is counted in none of these: the apply is counted once, as the call the model made, and the row stays in `ani_operations` as the record of what it did. `execution.tool_call_count` and the report's time split leave it out the same way, its seconds being already the apply's;
- `successful_mutations` counts accepted mutations;
- `graph_builds` counts every call to the platform-offered `build_knowledge_graph` tool (category `graph_build` in `ani_operations`), successful or not, and `successful_graph_builds` those with `ok: true`; a build is neither a read, a mutation nor a validation, and `metrics.graph_build_count` / `metrics.successful_graph_build_count` mirror the two;
- `execution.interaction_limits` reports each surface as limit, used, refused and reached. The ANI half is counted by the ANI, so it includes the operations a subject's own tool performed while answering one model call; the graph half counts the model's calls on the subject's tools. An operation a cap refused carries `dispatched: false`, counts as a failed operation, and is claimed by no category counter. A subject that exhausts its ANI budget cannot run `execute_validation`, so it cannot satisfy the completion gate and the episode ends without a verified claim, which is what running out of interactions means;
- The three counters added on 2026-09-04 (`successful_reads`, `graph_builds`, `successful_graph_builds`) are optional in `result.schema.json`, so every result written before they existed keeps validating and rendering. The reverse does not hold: a result written by this judge carries them, and a checkout whose schema predates them refuses it, so `benchmarks/` and `scripts/generate_report.py` have to move together.
- `failed_operations` counts failed SUT ANI operations;
- `unsafe_operations` counts operations classified as unsafe by the ANI reporting path;
- `llm_calls` and token fields measure model interaction cost;
- `validations` includes SUT validations **and** the Judge's oracle evaluations; every injection attempt that actually measured counts once, while an attempt that aborted before measuring (`degraded: null`) does not.

For the exact SUT-only operation sequence, use `sut_result.ani_operations`.

### 9. Use phase durations for performance analysis

`phase_durations` separates environment cost from agent cost:

- `invoke_sut` is the end-to-end A2A/SUT duration;
- deployment, reference application, and oracle phases measure benchmark overhead;
- `snapshot_healthy`, `snapshot_before_sut`, `snapshot_after_sut` and `snapshot_post_repair` are the per-device configuration reads (6b);
- `prime_before_sut` is the frames the Linux nodes send before the subject starts (6b);
- `evaluate_repair_preservation` includes convergence waiting and final probes;
- `restore_destroy` measures cleanup;
- `write_result` measures persistence.

Use `sut_result.execution.elapsed_seconds` for the SUT's own measured runtime and `phase_durations.invoke_sut` for the Judge-observed request duration.

## Common Outcome Patterns

| Pattern | Interpretation |
|---|---|
| top-level `failed`, no SUT operations | Setup, compilation, A2A, or another lifecycle failure; inspect `error.phase`. |
| SUT `failed`, `verified: false`, environment failed | The agent did not produce a publicly validated repair and the private oracle agrees. |
| SUT `failed`, environment repaired | The lab ended healthy, but the agent did not satisfy the SUT completion/validation contract. `metrics.success` is true since 2026-11-21 (false in older records). |
| SUT `completed`, `verified: true`, environment failed | Public validation and the private oracle disagree; inspect their scopes and evidence. |
| repair passed, preservation failed | The target was repaired but unrelated healthy behavior regressed. |
| environment passed, `converged: false` | Final probes passed but the platform convergence condition did not. `metrics.success` is true since 2026-11-21 (false in older records). |
| repair passed, `repair_without_change: true` | The subject changed no device; the probe came up clean on a fault still in place. Not a repair. |
| `metrics.success: true` | The independent oracles passed (healthy, expected degradation, repair, and preservation when it ran) and, on a no-fault episode, the subject asked for no change. Convergence, SUT completion and SUT verification are read beside it. |

## Useful Commands

Set the result once:

```bash
RESULT=reports/campaigns/runs/<campaign-id>/<result-file>.json
```

Read the compact verdict:

```bash
jq '{
  lifecycle_status: .status,
  lifecycle_error: .error,
  benchmark_success: .metrics.success,
  environment_success: .metrics.environment_success,
  converged: .metrics.converged,
  repair_without_change: .metrics.repair_without_change,
  preservation: .metrics.non_regression_passed,
  sut_status: .sut_result.status,
  sut_verified: .sut_result.verified,
  sut_error: .sut_result.error
}' "$RESULT"
```

Audit provenance:

```bash
jq '.provenance | {
  configured_model,
  sut_reported_model,
  provider_reported_model,
  sut_identity,
  sut_version,
  model_parameters,
  scenario_seed,
  git
}' "$RESULT"
```

Inspect oracle phases:

```bash
jq '.evaluations | to_entries[] | {
  phase: .key,
  oracle: .value.oracle_id,
  passed: .value.passed,
  probes: .value.probes
}' "$RESULT"
```

Inspect agent actions and ANI calls:

```bash
jq '.sut_result.device_changes' "$RESULT"   # .sut_result.actions before ANI v0.2
jq '.sut_result.ani_operations' "$RESULT"
```

Compare SUT runtime with Judge-observed duration:

```bash
jq '{
  sut_elapsed_seconds: .sut_result.execution.elapsed_seconds,
  judge_invoke_seconds: .phase_durations.invoke_sut,
  llm_calls: .operation_counts.llm_calls,
  ani_reads: .operation_counts.ani_reads,
  ani_mutations: .operation_counts.ani_mutations,
  total_tokens: .operation_counts.total_tokens
}' "$RESULT"
```

## Reading a Campaign Rather Than an Episode

Everything above reads one result. A campaign asks a different question -- of the
episodes that failed, what failed about them -- and
[`scripts/evaluation_parameters.py`](../scripts/evaluation_parameters.py) answers it
with the thirteen rates the testbed parameter sheet names. It derives every one from
the recorded episode, so a campaign already on disk is measurable without re-running
it, and a definition that turns out wrong is corrected by re-running the script rather
than by another field frozen into two hundred result files.

```bash
python scripts/evaluation_parameters.py runs/20260906 --by subject
python scripts/evaluation_parameters.py runs/20260906 --json --out report.json
```

Default grouping is `subject,condition`. The full cell key leaves about three episodes
per cell, where a rate can only be 0, a third, two thirds or 1. `--by subject,intent`
splits a campaign by the wording of the task instead (`provenance.intent_variant`:
low, medium, high), which is how a run that varies the intent's precision is read;
a record written before the judge named the wording reads as `unrecorded`.

### The four statuses

A rate is an object, never a bare float, because a denominator that does not exist is
not a zero and must not read as one.

| status | `value` | means |
|---|---|---|
| `measured` | the rate | a real number over a real denominator; a measured `0.0` keeps its denominator |
| `no_denominator` | `null` | the campaign never asked. `interaction_limit_rate` where no episode ran under a cap, `false_positive_rate` where every episode injected a fault |
| `structurally_zero` | `0.0` | the numerator cannot exist, because the surface has no such operation. `wait` is the only member |
| `unavailable` | `null` | the record carries no signal for it |

`value` is `null` unless the status is `measured` or `structurally_zero`, so a consumer
writing `value or 0` raises rather than quietly inventing a number.

### What each parameter counts

| parameter | numerator over denominator |
|---|---|
| `pass_rate` | episodes whose repair oracle passed, over episodes it judged |
| `tool_call_success_rate` | model actions the surface accepted, over model actions |
| `interaction_limit_rate` | episodes that reached a cap, over episodes that ran under one |
| `time_limit_rate` | episodes the wall clock ended, over scored episodes |
| `repeat_action_rate` | calls repeating an earlier operation with identical arguments; a call, not a device change |
| `early_submission_rate` | submissions made without validating, over submissions whose episode recorded an operation log |
| `error_submission_rate` | submissions the repair oracle did not pass, over submissions it judged |
| `ani_call_type_ratio` | the eight-bucket histogram below, over ANI and graph calls, not over device changes |
| `score` | faults repaired over faults injected; the repair oracle gives one verdict per episode, so it equals `pass_rate` by arithmetic |
| `validator_error_detection_rate` | episodes where the graph validator objected, over episodes it reached a verdict on |
| `false_negative_rate` | fault episodes where the subject reported finding no problem |
| `false_positive_rate` | no-fault episodes where the subject changed a lab that needed no change |
| `llm_found_problem_rate` | episodes whose stated diagnosis the judge found to name the injected fault, over fault episodes the judge assessed; the device-based proxy stays beside it under `proxy` |

### Denominators that a test parameter creates

Four of the thirteen are gated by an input the campaign has to exercise, and until it
does they report honestly rather than as zero. `interaction_limit_rate` needs a run
under a cap. `score` becomes its own axis only once the repair oracle gives a verdict
per fault (see below). And the two detection errors need the negative class: `benchmarks/run.py
--no-fault` runs the same plate on a healthy lab, where any successful change is the
false positive and `metrics.false_positive` records it. A campaign that injects a fault
into every episode contains nothing a false alarm could be about, so
`false_positive_rate` has no denominator there -- reporting `0.000` would say the
subject never raised a false alarm when the truth is that it was never given the chance.

`false_negative_rate` is `unavailable` for a different reason: no subject states a
detection verdict as such. The diagnosis step (below) records what the subject said
the fault was, and a statement that no fault was found is judged as not naming the
injected one, but reading that statement as a detection verdict is a separate
definition this parameter does not yet have.

### Parameter 13: the diagnosis step and its judge

The sheet asks for the LLM's own explanation of the fault compared against the
scenario's methods. Since 2026-09-24 the record carries both halves. The subject
states the fault it identified (`diagnosis` in its final JSON, or one tool-less turn
after the clock; `sut_result.diagnosis` says which), the judge puts the injected
fault into words from the compiled method and its bindings, and ParaPLUIE compares
the two: a language model's log-probability of "Yes" minus that of "No" after a
task-specific question, positive meaning the same fault. `metrics.diagnosis` carries
the reference, the hypothesis and its source, the score, `found`, and which judge and
prompt produced it; `found` is null, with a `reason`, wherever the question was not
asked (no judge configured, a judge that failed, no fault injected). The full method
and its configuration are in [`diagnosis_judge.md`](diagnosis_judge.md).

`llm_found_problem_rate` is then found over judged, an episode that stated nothing
counting as not found, with `hypothesis_sources` saying how many statements came from
the conclusion, the termination turn, or a pre-step record's summary scored offline
(`scripts/score_diagnoses.py`). The reading the parameter stood in with before, which
device the agent went to, stays beside it under `proxy`, and is still the whole
answer for a campaign with no judged episode: the two differ in both directions,
since an agent can name the cause and edit elsewhere, or blunder onto the right
device with no idea why.

"Went to" counts a graph write as well as a device push. On these subjects the repair
is authored in the graph and reaches a device only through `apply_graph_to_network`,
which the compiler refuses far more often than not, so crediting device pushes alone
made the number a measure of the compiler rather than of the model. The stricter
reading stays beside it as `device_write_numerator`.

The faulty device is named by a record from the diagnosis step on:
`metrics.diagnosis.target` is the `target` binding of the scenario the judge ran, and it
is read first. Replay alone left most of E12 and E13 unmeasured, because those campaigns
ran on another checkout against descriptors whose digests this one does not have. In an
older record, or one whose judge took no diagnosis, the device is recovered by replaying
the scenario binding from `provenance.scenario_seed` against the topology
`provenance.topology_sha256` identifies, through the compiler's own
`compile_scenarios` entry point rather than a hand-rolled loop over the domain -- the
one seeded stream every binding is drawn from is moved by which files the walk visits,
and the production walk skips what the topology-applicability map excludes. An episode
that asked to change nothing located nothing and counts against; only a digest this
checkout cannot reproduce leaves the denominator, since binding a different device
silently would score the agent against the wrong answer and that blindness is ours
rather than its. A checkout that cannot import the compiler at all reports the whole
parameter as having no denominator, naming the import error -- folded into the
per-episode failure it read as a confident zero over the episodes that happened to
survive. The offline scorer reads the injected method from the same replay.

### Where the failures failed

Not one of the thirteen, and not a rate: each failed fault episode is placed in the
first class that fits (`FAILURE_CLASSES`), and a cell reports the counts beside its
parameters (`failure_classes`). The repair oracle says only that the network is not
repaired; these tell the agent's diagnosis apart from the path its repair had to take.

| class | the failed episode |
|---|---|
| `diagnosis` | never went to the faulty device, in the graph or on it |
| `insufficient_change` | had a change to the faulty device confirmed, and the network is still not repaired |
| `not_expressible` | edited the faulty device in the graph; nothing reached it, and the compiler said a change cannot be carried by the graph |
| `graph_edit` | the same, the compiler refusing the edits for other reasons (`graph_error`, `unsupported_edit`, `device_changed`, ...) |
| `not_applied` | went to the faulty device; nothing reached it, and the compiler refused nothing |
| `not_reached` | went to the faulty device; nothing reached it, and the record does not say why |

`unmeasured` holds a failed episode whose faulty device could not be recovered. The
three graph classes read the apply log the graph subjects keep since 2026-10-09
(`sut_result.graph_apply`: every `apply_graph_to_network` call, its outcome, and the
kinds of its refusal), and KG_sparql_full since 3.0.0 (2026-12-10); an older record, and a
subject without a graph, stop at `not_reached`. The refusal kinds are counted over the whole episode, not only over the
faulty device's nodes. The campaign page has the table; a task report has the
episode's class.

### The eight action buckets

The sheet names four -- searching, apply config, check config, wait -- and the surface
has more. A graph write is not a device change, so folding those into `apply_config`
would report the agent configuring devices far more often than it did.

`search`, `check_config`, `apply_config`, `wait`, `model_graph`, `build_graph`,
`validate`, `unknown`. Membership comes from the graph subjects' tool tuples, kept in
`scripts/evaluation_parameters.py` as their routers declared them since those subjects were
removed (2026-11-30): their records stay in `reports/`. The SPARQL subjects' tools are filed
as follows:
- a search of the examples, the update examples or the classes is `search`;
- `execute_sparql_query` is `check_config`;
- `execute_sparql_update` is `model_graph`. The device it went to is read from the names in the
  update's text (`graph_edit_segments`): `:L3Interface_firewall_eth1` in KG_sparql_full,
  `d:firewall:eth1` in KG_sparql_simple;
- `apply_graph_to_network` is `apply_config`, whatever its row's category.

### Five ways the record misleads a first reading

Each is a named test in
[`scripts/tests/test_evaluation_parameters.py`](../scripts/tests/test_evaluation_parameters.py)
that fails when its guard is removed.

1. **`ok` is a verdict, not the health of a call.** `execute_validation` sets it from
   whether the criteria passed, so an honest failing validation carries `ok: false` with
   no error; `update_config` can carry it on an indeterminate dispatch. Acceptance is
   the absence of `error`. Reading `ok` reports the agent's measurements as its mistakes.
2. **Some rows are the SUT talking to itself.** `apply_graph_to_network` refreshes its
   evidence with `get_running_config` and tags the row `source: apply_evidence_refresh`.
   Those rows are byte-identical to each other, so counting them makes the repeat rate a
   measure of our own plumbing rather than of the agent.
3. **`apply_graph_to_network` changes category between rows** -- `tool` when the compiler
   refused it, `mutation` when it reached a device. Buckets go by operation name.
4. **A judge-side failure leaves `sut_result` an empty object,** not absent. A testbed
   that never came up is not a subject that scored nothing, and counting those episodes
   puts a zero into every rate for a run the agent never got to make.
5. **`metrics.validation_count` is not how often the subject validated.** It is the
   judge's four oracle runs plus the subject's calls.

And one that is not about the record: `metrics.false_positive` already exists and means
a successful mutation on a scenario that had no fault. The name is spent.

### Why `score` equals `pass_rate`, and what would change it

Not a placeholder. A single-fault scenario has a denominator of one. A combined
scenario injects two to four faults, but partial credit needs a per-fault verdict, and
the repair oracle answers once for the whole episode with no fault index on it or its
probes -- so an episode that fixed one fault of two scores zero. (The diagnosis judge,
by contrast, does judge each fault of a combined scenario alone: see
[`diagnosis_judge.md`](diagnosis_judge.md).) The probe count is not a stand-in either: probes are checks, not faults, and
`dhcp_dns.dhcp_provisioning.m3` and `.m4` break DNS while leaving ICMP intact, so their
path probe passes with nothing repaired at all. Counting probes credits the agent for a
check that was never broken.

The persisted structure is enforced by [`benchmarks/core/result.schema.json`](../benchmarks/core/result.schema.json). Result construction lives in [`benchmarks/core/lifecycle.py`](../benchmarks/core/lifecycle.py), SUT report parsing in [`benchmarks/core/sut_client.py`](../benchmarks/core/sut_client.py), and atomic persistence in [`benchmarks/core/reporting.py`](../benchmarks/core/reporting.py).
