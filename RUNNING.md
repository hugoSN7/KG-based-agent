# Running the test bench

How to start everything in this repository: the web interface, one episode or a whole campaign
without it, every script, and the formal verification of the networks the agents leave behind.
Every command runs from the repository root.

- [1. Setup](#1-setup)
- [2. What runs during an episode](#2-what-runs-during-an-episode)
- [3. The web interface](#3-the-web-interface)
- [4. One episode without the web interface](#4-one-episode-without-the-web-interface)
- [5. A campaign without the web interface](#5-a-campaign-without-the-web-interface)
- [6. Scripts](#6-scripts)
- [7. Formal verification](#7-formal-verification)
- [8. Tests](#8-tests)

## 1. Setup

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

`requirements.txt` is the only requirements file. It covers the benchmark, the subjects, the
web interface, the analyses, `formal-verification/` and the tests.

What a real run needs besides Python:

| Needed for | What |
|---|---|
| any episode on a lab | Docker and Containerlab, runnable by your user: the judge calls `containerlab deploy` and `containerlab destroy` itself. The lab images (SR Linux, VyOS, Arista cEOS, Linux) |
| any subject | an OpenAI-compatible model endpoint. Put `LLM_API_BASE` and `LLM_API_KEY` in `.env` at the repository root, or pass `--api-base` / `--api-key` to the subject's server |
| the diagnosis judge (optional) | a model endpoint for `--diagnosis-judge-model` (§4) |
| KG_sparql_full, KG_sparql_simple, their multi-agent and specialists versions and KG_perfect_tools | GraphDB, with the repository `network-kg-sparql`, `network-kg-sparql-simple`, `network-kg-sparql-multiagent`, `network-kg-sparql-simple-multiagent`, `network-kg-perfect-tools`, `network-kg-sparql-specialists`, `network-kg-sparql-simple-specialists`, `network-kg-sparql-specialists-qwen27b`, `network-kg-sparql-simple-specialists-qwen27b`: see below |
| KG_perfect_tools | an OpenRouter key for its reader (`qwen/qwen3.8-27b` on OpenRouter, served in fp8 by `deepinfra/fp8`, else `coreweave/fp8`, else `reka/fp8`): `OPENROUTER_KEY` in `.env`. Another endpoint serving a Qwen3.8-27B can be named instead (`KG_PERFECT_TOOLS_READER_*`, see its README) |
| KG_sparql_full_specialists_qwen27b, KG_sparql_simple_specialists_qwen27b | the same OpenRouter key, for their five specialists (the same model and providers as KG_perfect_tools' reader). Another endpoint serving a Qwen3.8-27B can be named instead (`KG_SPARQL_FULL_SPECIALISTS_QWEN27B_READER_*`, `KG_SPARQL_SIMPLE_SPECIALISTS_QWEN27B_READER_*`, see their READMEs) |

Nothing else is needed to validate configurations, to run the tests, to analyze records already
on disk, or to run the formal verification on a graph.

GraphDB, for the SPARQL subjects only (KG_sparql_full, KG_sparql_simple, their multi-agent and specialists versions and
KG_perfect_tools; Docker):

```bash
docker compose -f deploy/graphdb/compose.yml up -d     # ontotext/graphdb:10.6.3 on 127.0.0.1:7200
.venv/bin/python scripts/graphdb_setup.py              # waits for it, creates the seven repositories (one per SPARQL subject)
.venv/bin/python scripts/graphdb_setup.py --check      # creates nothing: exit 1 when a repository is missing
```

The repositories keep no inference (`deploy/graphdb/network-kg-sparql.ttl`), and their data lives
in the volume `kg-sparql-graphdb_graphdb-data`. Running the setup again changes nothing. Each SPARQL
subject refuses to start when its repository does not answer, and the web interface asks before an
episode or a campaign. The first start of KG_sparql_full or KG_sparql_simple downloads their embedding
model (`BAAI/bge-small-en-v1.5`, about 65 MB, into `sut/KG_sparql_full/data/`, once for both), and each
builds its index under its own `data/`.

## 2. What runs during an episode

Two processes, plus the lab:

- **The subject (SUT)** is an A2A server, `sut/<subject>/a2a_server.py`. It holds the model
  and its tools and waits for a task.
- **The judge** is `benchmarks/run.py`. It deploys the lab, applies the reference state, checks
  it is healthy, injects the scenario's fault, sends the task to the subject, then evaluates
  repair and preservation, scores the diagnosis, restores or destroys the lab, and writes the
  record. That is twenty phases, from `load_configuration` to `write_result`
  (`benchmarks/core/lifecycle.py`).
- **The lab** is a Containerlab testbed of `benchmarks/testbeds/containerlab/<testbed>/`. Its
  configuration is in `benchmarks/configs/testbeds/<testbed>.toml`.

An **experiment** file, `benchmarks/configs/experiments/<testbed>-<family>.toml`, names the
testbed, the topology descriptor, a default scenario and seed, the budget and where results go.
A **scenario seed** fixes which device and which object the fault lands on. The register
`reports/seed-registry.json` records what each seed stood for (see `webui/README.md`).

## 3. The web interface

```bash
.venv/bin/python -m webui.main          # http://127.0.0.1:8080
```

`IBN_WEBUI_HOST`, `IBN_WEBUI_PORT` and `IBN_WEBUI_PYTHON` change the address, the port and the
interpreter that runs the subjects and the judge. The interface has these pages:

- **Episode** runs one episode. It starts the subject, checks that the process and the model
  answering are the ones it started, runs the judge against it, and stops the subject whatever
  the outcome.
- **Campaign** runs a matrix of subjects × models × scenarios × seeds. It starts each subject
  once per model and topology, writes the campaign under `reports/campaigns/runs/<name>-<date>/`
  (records, `reports/`, `server-logs/`, `traces/`, `judge-logs/`, `launcher.log`, `campaign.json`), and
  writes its comparison page.
- **Models** registers the endpoints the models are served from.

Everything it does can also be done by hand, as §4 and §5 show: it runs the same two commands.
See [webui/README.md](webui/README.md) for the seed register, the false-positive episodes and
resuming a campaign.

## 4. One episode without the web interface

### 4.1 Check the configuration without a lab

```bash
.venv/bin/python benchmarks/run.py --validate-only -c benchmarks/configs/experiments/campus_small-combined.toml
.venv/bin/python benchmarks/run.py --show-config  -c benchmarks/configs/experiments/campus_small-combined.toml
.venv/bin/python benchmarks/run.py --list-benchmarks
```

`--validate-only` compiles and validates the configuration, the scenario and its oracles without
touching Containerlab or A2A. `--show-config` prints the composed configuration and the scenario
selected.

### 4.2 Start the subject

The subject's `--scenario-topology` and `--healthy-state` must be those of the experiment's
testbed: `topology_descriptor` in the experiment file, and `reference_state` in the testbed file.
For campus_small:

```bash
.venv/bin/python -m sut.full_baseline.a2a_server \
  --port 8017 \
  --model openai/<served model name> \
  --scenario-topology scenarios/topologies/campus_small.yaml \
  --healthy-state benchmarks/testbeds/containerlab/campus_small/states/healthy.json
```

Every server also takes `--max-tokens`, `--max-execution-seconds`, `--enable-thinking`,
`--debug-trace {off,summary,full}`, `--ani-call-limit` and more (`--help`).

Each tool call the subject makes is printed to its log as soon as it ends
(`HH:MM:SS action 4. [tool] execute_sparql_query {…} · ok=True · 0.1s`), so the subject's pane of the
web interface follows the episode live; the report at the end of the episode lists them again.

The debug trace is `full` by default: every prompt sent to the model and every answer, tool calls
included. It is what lets a run be analysed afterwards. With `IBN_SUT_TRACE_DIRECTORY` set, the
server writes each episode's trace whole to `trace-<model>-<scenario>-<n>.jsonl` in that folder, the
record names the file (`execution.trace_ref`), and the log keeps one line per prompt and per answer.
The web interface sets it: a run's `traces/`, a campaign's `traces/<first cell>/`;
`scripts/export_results.py` splits these files by kind. Without it, the whole trace goes to the
server log, which makes it several MB for a long run. `--debug-trace summary` (or `off`), or
`<PREFIX>_DEBUG_TRACE` in the environment, turns it down.

A subject served by OpenRouter can be held to some providers: `IBN_SUT_PROVIDER_ROUTING` (or
`<PREFIX>_PROVIDER_ROUTING`) takes OpenRouter's provider preferences as a JSON object, sent as
`extra_body.provider` on every call and recorded in `model_parameters.provider_routing`, e.g.
`'{"quantizations": ["bf16"], "require_parameters": true}'` to stay on the weights a local vLLM serves. Unset, the
call is as before; set on an endpoint other than OpenRouter, the subject refuses to start. A subject started by hand
also needs `--max-tokens none` to send no output limit: the default is 400 tokens, which a model that thinks spends
before its first call.

The subjects, with the port the web interface gives them. Only the nine SPARQL subjects
need GraphDB (§1): each loads every graph it builds into its own repository and answers the model's
SPARQL queries from it. The other two graph subjects keep their graph in their own process.

| Subject | Module | Port |
|---|---|---|
| Full baseline | `sut.full_baseline.a2a_server` | 8017 |
| KG full context | `sut.KG_full_context.a2a_server` | 8018 |
| KG simple context | `sut.KG_simple_context.a2a_server` | 8020 |
| KG SPARQL full (sparql-llm) | `sut.KG_sparql_full.a2a_server` | 8021 |
| KG SPARQL simple (sparql-llm) | `sut.KG_sparql_simple.a2a_server` | 8022 |
| KG SPARQL full multi-agent (sparql-llm) | `sut.KG_sparql_full_multiagent.a2a_server` | 8023 |
| KG SPARQL simple multi-agent (sparql-llm) | `sut.KG_sparql_simple_multiagent.a2a_server` | 8024 |
| Full baseline multi-agent | `sut.full_baseline_multiagent.a2a_server` | 8025 |
| KG perfect tools (reader on Qwen3.8-27B) | `sut.KG_perfect_tools.a2a_server` | 8026 |
| KG SPARQL full specialists (5 domain readers) | `sut.KG_sparql_full_specialists.a2a_server` | 8027 |
| KG SPARQL simple specialists (5 domain readers) | `sut.KG_sparql_simple_specialists.a2a_server` | 8028 |
| KG SPARQL full specialists (5 domain readers on Qwen3.8-27B) | `sut.KG_sparql_full_specialists_qwen27b.a2a_server` | 8035 |
| KG SPARQL simple specialists (5 domain readers on Qwen3.8-27B) | `sut.KG_sparql_simple_specialists_qwen27b.a2a_server` | 8036 |

The ports are those of `webui/catalog/architectures.py`. Each subject's README in
`sut/<subject>/` describes its own flags. The other subjects were removed on 2026-11-30; their
records stay in `reports/campaigns/`.

### 4.3 Run the judge

In another terminal, once the subject answers on its port:

```bash
.venv/bin/python benchmarks/run.py \
  -c benchmarks/configs/experiments/campus_small-combined.toml \
  --sut-url http://127.0.0.1:8017 \
  --scenario-id combined.remove_ip__vlan_misconfiguration.m1 \
  --seed 9 \
  --configured-model openai/<served model name>
```

The flags you will use most:

| Flag | Effect |
|---|---|
| `--scenario-id`, `--seed` | another scenario of the experiment's family, another fault placement |
| `--execution-budget-seconds` | the subject's wall-clock budget (the experiment's otherwise) |
| `--no-fault` | the false-positive episode: the healthy lab, where any mutation is the failure |
| `--cleanup {restore,destroy}` | what happens to the lab once the episode is judged |
| `--configured-model` | the model you meant to run, recorded and checked against what the subject reports |
| `--seed-campaign` | the campaign this episode belongs to (recorded as `provenance.seed_campaign`) |
| `--result-dir`, `--report-dir` | where the record and its report go |
| `--diagnosis-judge-model`, `--diagnosis-judge-api-base`, `--diagnosis-judge-reading` | judge the subject's stated diagnosis against the injected fault (evaluation parameter 13). Without them the diagnosis is recorded unjudged. The key comes from `IBN_DIAGNOSIS_JUDGE_API_KEY` or `LLM_API_KEY` |

The record goes to `reports/manual/results/` and the report derived from it to
`reports/manual/`, unless the experiment file or `--result-dir` / `--report-dir` say otherwise.
The judge's device reads are under `reports/manual/results/devices/<run>/`.

### 4.4 Read the episode

```bash
.venv/bin/python scripts/generate_report.py reports/manual/results/<record>.json   # JSON and HTML report
```

## 5. A campaign without the web interface

A campaign is one subject process per model, and one `benchmarks/run.py` per episode against it.
The web interface's **Campaign** page (§3) does this. By hand, for each model:

1. free the subject's port, start the subject (§4.2), and wait until
   `/.well-known/sut-runtime.json` reports the expected identity, model and process id;
2. run `benchmarks/run.py` (§4.3) for each scenario and seed, with `--result-dir`, `--report-dir`,
   `--experiment-id` and `--execution-budget-seconds`, and `--seed-campaign` and
   `--configured-model` so that every record says which campaign and which model it belongs to;
3. check that each new record names the model it meant to run;
4. stop the subject.

(`experiments/run_langchain_baseline.sh` did this for the LangChain baseline until it was
removed with that subject on 2026-11-30.)

Then lay the records out as the campaigns of `reports/campaigns/` are, and summarize them:

```bash
# a campaign run by a script: one --cell per subject, intent and runs directory
.venv/bin/python scripts/export_results.py --out reports/campaigns --model <model folder> \
  --experiment <campaign> --cell full_baseline medium reports/campaigns/runs/<campaign-id>

# a campaign run by the web interface (it holds campaign.json)
.venv/bin/python scripts/export_results.py --out reports/campaigns --campaign reports/campaigns/runs/<name>-<date>

.venv/bin/python scripts/summarize_campaign.py reports/campaigns/runs/<campaign-id>
.venv/bin/python scripts/evaluation_parameters.py reports/campaigns/runs/<campaign-id>
python3 scripts/success_by_budget.py reports/campaigns/<campaign> --minutes 15,30,45,60
.venv/bin/python scripts/generate_campaign_report.py reports/campaigns/runs/<name>-<date>   # web-interface campaigns only
```

Each published campaign has its own tables script, `reports/campaigns/<campaign>/analysis/tables.py`
(for example `python3 reports/campaigns/main09/analysis/tables.py`). It writes `tables.md` and
`episodes.json` next to itself.

## 6. Scripts

All of them take `--help`. They are grouped by what they need.

### 6.1 On records already on disk (no lab)

| Script | What it does | Example |
|---|---|---|
| `scripts/generate_report.py` | the JSON and HTML report of one record: every graph call, write and validation in order, with its arguments and errors | `scripts/generate_report.py reports/manual/results/<record>.json` |
| `scripts/generate_campaign_report.py` | one page for a web-interface campaign: the subjects compared, then every episode | `scripts/generate_campaign_report.py reports/campaigns/runs/<name>-<date>` |
| `scripts/export_results.py` | lays records out as `reports/campaigns/<model>/<experiment>/<subject>/<intent>/` (§5) | |
| `scripts/summarize_campaign.py` | one row per cell (subject, scenario, condition): repairs, outcomes, turns, tokens, seconds | `scripts/summarize_campaign.py <runs dir> [--by subject,condition] [--json]` |
| `scripts/evaluation_parameters.py` | the thirteen evaluation parameters, as rates over the episodes | `scripts/evaluation_parameters.py <runs dir> [--out FILE]` |
| `scripts/success_by_budget.py` | what a shorter budget would have left of each cell | `scripts/success_by_budget.py reports/campaigns/main09 --minutes 15,30,45,60` |
| `scripts/score_diagnoses.py` | scores the recorded diagnoses afterwards with the ParaPLUIE judge; `--write` adds them to the records | `scripts/score_diagnoses.py <runs dir> --judge-model <model> --judge-api-base <url> --write` |
| `scripts/build_graph_from_snapshots.py` | builds the knowledge graph from the judge's device reads (`before_sut`, `after_sut`, `post_repair`) | `scripts/build_graph_from_snapshots.py <campaign cell>/logs/devices/<plate> --snapshot post_repair` |
| `reports/campaigns/<campaign>/analysis/tables.py` | the tables of one published campaign | `python3 reports/campaigns/main09/analysis/tables.py` |
| `analysis/intent_translation/analyze_episodes.py` | what each agent did with its intent, episode by episode, with figures | `analysis/intent_translation/analyze_episodes.py --campaign main08` |

### 6.2 On a live lab, without a model

| Script | What it does | Example |
|---|---|---|
| `scripts/apply_healthy_state.py` | applies a testbed's reference state to a deployed lab, `--verify` checks it converged | `scripts/apply_healthy_state.py --state benchmarks/testbeds/containerlab/campus_small/states/healthy.json --topology scenarios/topologies/campus_small.yaml --verify` |
| `scripts/apply_restore_config.py` | applies a scenario's restore config, as generated by the compiler | `scripts/apply_restore_config.py <restore-config>.json --verify` |
| `scripts/inject_fault.py` | injects a fault of the clos01 catalog (clos01 lab only) | `scripts/inject_fault.py --list`, `scripts/inject_fault.py <fault_id> --verify` |
| `scripts/check_combined_on_lab.py` | checks the oracles of the combined scenarios with the reference restore as the repair | `scripts/check_combined_on_lab.py --experiment campus_small-combined --destroy` |

### 6.3 E1 campaign tooling

`scripts/e1_thinking_audit.py` checks that every record of a campaign says what held about
thinking and identity. It served the E1 lane launcher (`hakusan/local/run_campaign_v2.sh`),
which is not in this repository.

## 7. Formal verification

`formal-verification/` holds kgfv, the verifier of the network knowledge graph: about 70
structural checks, then 34 first-order rules decided by Z3, against the ontology in
`formal-verification/ontology/full/` (see [formal-verification/README.md](formal-verification/README.md)).
kgfv runs from its folder without being installed.

### 7.1 kgfv on one graph

```bash
PYTHONPATH=formal-verification .venv/bin/python -m kgfv verify \
  --kg-dir <directory of the graph's .ttl files> --out <report directory> \
  --rule-timeout 1800 [--no-explain] [--only RULE_ID,...]
```

- Its reports are in `--out`: `summary.md`, `REPORT.md`, `checks.json`, `findings.json`,
  `counterexamples.json`, `fol/`.
- `--no-explain` skips the unsat cores and runs about twice as fast. It takes 1.5 min on
  campus_small, and 5 to 10 min per graph with explanations on campus_medium.
- `--rule-timeout 1800` is what the analyses use on every topology: kgfv's default of 300 s is
  short for campus_large.
- Set `PYTHONHASHSEED=0` to have the same example in a finding from one run to the next.

A graph written in the simple ontology (KG_simple_context) is lifted to the full ontology first:

```bash
PYTHONPATH=formal-verification .venv/bin/python -m kgfv lift-simple graph.simple.ttl --out lifted_kg
PYTHONPATH=formal-verification .venv/bin/python -m kgfv verify --kg-dir lifted_kg --out <report directory>
```

`kgfv owl --kg-dir … --out …` only exports the graph with its ontology as OWL.

### 7.2 kgfv on the networks of a campaign

`analysis/post_repair_kg/` builds the graph of the network each agent left behind, verifies it
with kgfv, and compares every rule with a healthy baseline (see
[its README](analysis/post_repair_kg/README.md)).

```bash
# one cell, from the judge's post_repair reads: no lab needed
.venv/bin/python analysis/post_repair_kg/validate_post_repair_kg.py \
  --campaign main09 --model qwen38-27b-think --topology campus_small --sut KG_full_context \
  --from-snapshots [--list] [--scenario 'combined.*'] [--no-explain]

# one cell, the network rebuilt on Containerlab (destroys and redeploys the lab for each episode)
.venv/bin/python analysis/post_repair_kg/validate_post_repair_kg.py \
  --campaign main09 --model qwen35-9b-think --topology campus_small --sut KG_full_context

# every cell of some topologies, then the campaign's bilan
.venv/bin/python analysis/post_repair_kg/campaign.py run   --campaign main09 --topology campus_small --from-snapshots
.venv/bin/python analysis/post_repair_kg/campaign.py bilan --campaign main09

# the fault alone (the judge's before_sut reads), then what each agent did to what kgfv saw of it
.venv/bin/python analysis/post_repair_kg/fault_visibility.py run    --campaign main09 --topology campus_small
.venv/bin/python analysis/post_repair_kg/fault_visibility.py report --campaign main09 --topology campus_small
```

- **Where results go.** Per-episode graphs and kgfv reports go to
  `reports/manual/post_repair_kg/<campaign>/<model>/<topology>/<sut>/`. A campaign's bilan
  (`bilan_kgfv.md`, `episodes.csv`, figures) goes to `analysis/post_repair_kg/<campaign>/`.
- **Healthy baseline.** Every episode is compared with the healthy graph in the `healthy/`
  folder of its output. Without a lab, that folder must be filled by hand from a record whose
  configuration equals the healthy one (see the main09 README in `analysis/post_repair_kg/`).
- **Options.**
  - `--list` shows the episodes it would verify.
  - `--summarize-only` rewrites the summary without verifying again.
  - `--kgfv-repo` or `KGFV_REPO` points at another folder holding the `kgfv` package.
- **Cost on a lab.** With a lab, an episode takes 8 to 10 minutes for the lab work, while kgfv
  runs beside it (`--verify-workers`, 2 by default).

## 8. Tests

```bash
.venv/bin/python -m pytest -q                              # everything, kgfv's tests included
.venv/bin/python -m pytest -q formal-verification/tests    # kgfv alone (about 15 minutes)
.venv/bin/python -m pytest -q sut/KG_full_context          # one subject, one folder
```

The tests run without a lab, a model or GraphDB. kgfv's tests that read a graph this repository
does not have (the KG generated by containerlab2kg) are skipped, and so are the SPARQL subjects' tests
on a real GraphDB when none answers.
