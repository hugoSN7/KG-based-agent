# Network AI agent test bench
This repository evaluates autonomous networking systems against declarative Connectivity, DHCP/DNS, Filtering, QoS, and Security scenarios on Containerlab. The subjects under test are:
- `sut/full_baseline` — reads the devices through their whole views only (`get_topology_simple`, `get_state`, `get_running_config`), no `get_object`
- `sut/KG_full_context` — the lab's whole knowledge graph handed as JSON before the first turn and after each change, built in the subject's own process, and no read tool
- `sut/KG_simple_context` — `sut/KG_full_context` with its graph written in a smaller ontology (8 types of object)
- `sut/KG_sparql_full` — `sut/KG_full_context` with the graph built by its own pipeline in the baseV2 ontology,
  loaded into GraphDB at each build and read in SPARQL, with sparql-llm's tools and its retrieval of query examples and
  class schemas before the first turn
- `sut/KG_sparql_simple` — `sut/KG_sparql_full` with the graph rewritten in the simple ontology (simpleV2, 8 types of
  object) before it is loaded: the model reads, changes and applies that graph
- `sut/KG_sparql_full_multiagent` — `sut/KG_sparql_full` with three agents: an orchestrator that receives the task,
  validates, applies the graph and submits, a reader that queries the graph and a writer that changes it, each asked
  in natural language and answering in natural language; the tokens of the three agents are counted
- `sut/KG_sparql_simple_multiagent` — `sut/KG_sparql_simple` with the same three agents
- `sut/KG_perfect_tools` — `sut/KG_sparql_simple_multiagent` with its reader always on a Qwen3.8-27B
  (`qwen/qwen3.8-27b` on OpenRouter, in fp8 by `deepinfra/fp8`, else `coreweave/fp8`, else `reka/fp8`), the
  orchestrator and the writer on the run's model
- `sut/full_baseline_multiagent` — `sut/full_baseline` with the same three agents and no graph: the reader reads the
  devices, the writer stages their changes in a batch, and the orchestrator sends the batch as one transaction, up to
  three times an episode, as the SPARQL subjects apply their graph
- `sut/KG_sparql_full_specialists` — `sut/KG_sparql_full_multiagent` with its one reader replaced by five specialists,
  one per domain of the ontology (interfaces, routing, filtering, services, QoS), each with its domain's part of the
  ontology and of the retrieval; the orchestrator chooses which to ask (`docs/multiagent_specialists_plan.md`)
- `sut/KG_sparql_simple_specialists` — `sut/KG_sparql_simple_multiagent` with the same five specialists, on simpleV2
- `sut/KG_sparql_full_specialists_qwen27b`, `sut/KG_sparql_simple_specialists_qwen27b` — the two specialists
  subjects with their five specialists always on a Qwen3.8-27B, as `sut/KG_perfect_tools` puts its reader on it; the
  orchestrator and the writer on the run's model

All thirteen are built on the LangChain agent of `sut/common/langchain/` (formerly the subjects `langchain_agent` and
`langchain_agent_v2`). Only the nine SPARQL subjects need GraphDB (`deploy/graphdb/`, see `RUNNING.md`
§1), each in a repository of its own. The other subjects
were removed on 2026-11-30; their records stay in `reports/`.

The Judge, platform, scenarios, and SUTs are separate. SUTs communicate through the official A2A SDK and operate on the lab through framework-neutral ANI.
## Architecture
```text
benchmarks/core/                    shared lifecycle, A2A, metrics, tracing, results
benchmarks/domains/                 connectivity, dhcp_dns, filtering, qos, security probes and metrics
benchmarks/platforms/containerlab/  environment, safety, execution, observation, ANI
benchmarks/testbeds/containerlab/   physical labs and reference states
benchmarks/configs/                 benchmark-owned experiments and testbeds
reports/manual/                     ignored runs launched by hand: one folder per web-interface test
                                    (<scenario instance>-seed<seed>/<run>/); command-line runs under results/
reports/campaigns/                  campaign records per model, subject and intent; raw runs under runs/
formal-verification/                kgfv, the formal verifier of the knowledge graphs analysis/post_repair_kg checks,
                                    copied from kg-network-validation-containerlab with the ontology it reads
scenarios/                          scenarios, oracles, schemas, topologies, compiler
sut/                                the five SUTs, and their shared code (sut/common/: A2A, ANI report, LangChain base)
deploy/graphdb/                     the GraphDB the SPARQL subjects load their graphs into: compose file, repository config
webui/                              the test bench's web interface: local pages for one episode, or a campaign of them
```
Every run follows one twenty-phase lifecycle from configuration loading through testbed cleanup and result writing.
## Install
```bash
python -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```
`requirements.txt` is the only requirements file: the benchmark, the subjects, the web interface, the analyses,
`formal-verification/` and the tests. Docker and Containerlab are required only for real integration runs.
## Validate without infrastructure
```bash
.venv/bin/python benchmarks/run.py --validate-only -c benchmarks/configs/experiments/connectivity-smoke.toml
.venv/bin/python benchmarks/run.py --validate-only -c benchmarks/configs/experiments/qos-shaping-repair.toml
```
SUT identity and runtime parameters are discovered from its Agent Card and execution report; they are not benchmark configuration.
## Run
```bash
./sut/full_baseline/a2a_server.py --scenario-topology scenarios/topologies/sme_leaf_spine_dmz_small.yaml --healthy-state benchmarks/testbeds/containerlab/sme01-small/states/healthy.json
.venv/bin/python benchmarks/run.py -c benchmarks/configs/experiments/connectivity-smoke.toml --sut-url http://127.0.0.1:8017
```
Each run writes its result under `reports/manual/results/` and the report derived from it in `reports/manual/`;
`result_dir` and `report_dir` in the experiment TOML, or `--result-dir` and `--report-dir`, send them elsewhere.
`KG_full_context`, `KG_simple_context`, `KG_sparql_full`, `KG_sparql_simple`, `KG_sparql_full_multiagent`,
`KG_sparql_simple_multiagent`, `full_baseline_multiagent`, `KG_perfect_tools`, `KG_sparql_full_specialists`,
`KG_sparql_simple_specialists`, `KG_sparql_full_specialists_qwen27b` and `KG_sparql_simple_specialists_qwen27b` start
the same way from their own `a2a_server.py` and listen on ports 8018, 8020, 8021, 8022, 8023, 8024, 8025, 8026, 8027,
8028, 8035 and 8036; the nine SPARQL subjects need GraphDB first, and `KG_perfect_tools` and the two `_qwen27b`
subjects an OpenRouter key for their readers (`OPENROUTER_KEY` in `.env`). See their READMEs.
## Run from the web interface
```bash
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m webui.main
```
`webui/` serves the test bench's web interface on http://127.0.0.1:8080, a local front end for the two commands above. The **Episode** page runs one episode: it starts the subject, proves the process and model answering are the ones it started, runs the judge against it, and stops the subject whatever the outcome. The **Campaign** page runs a matrix of subjects × models × scenarios × seeds, starting each subject once per model and topology, then writes the campaign's comparison page and lays its records out under `reports/campaigns/`. The **Models** page registers the endpoints the models are served from. Same results and reports, same directories. See `webui/README.md`.
## Tests
```bash
.venv/bin/python -m pytest -q
```
Validation-only and golden tests do not claim Containerlab integration. A real integration pass needs Docker, images, credentials and a model endpoint.
## Research attribution
Some scenario families retain academic inspiration from NetArena, but this repository has no runtime, source, submodule, or client dependency on that project.
