# KG_sparql_full_specialists_qwen27b

[KG_sparql_full_specialists](../KG_sparql_full_specialists/) with its **five specialists always on a Qwen3.8-27B**, as
[KG_perfect_tools](../KG_perfect_tools/) puts KG_sparql_simple_multiagent's one reader on it:

- the **orchestrator** and the **writer** run on the model the subject is started with (`--model`);
- the **five specialists**, the agents behind `read_interfaces`, `read_routing`, `read_filtering`, `read_services`
  and `read_qos`, run on a Qwen3.8-27B whatever that model is: `qwen/qwen3.8-27b` on OpenRouter by default, with the
  repository's OpenRouter key (`OPENROUTER_KEY` in `.env`), every request served in fp8 by DeepInfra, else CoreWeave,
  else Reka, and by no other provider. They are never reached at the run's endpoint.

That is the only change. The domains, the prompts, the tools, the retrieval kept to a domain, the writer and the record
are KG_sparql_full_specialists'. The prompts under [prompts/](prompts/) are copies of its prompts, and a test holds
them equal. [KG_sparql_simple_specialists_qwen27b](../KG_sparql_simple_specialists_qwen27b/) makes the same change to
KG_sparql_simple_specialists.

The question it answers is KG_perfect_tools' question, asked of the specialists: with stronger readers and the rest held
fixed, how much does success change?

## How the specialists' model is chosen

`KGSparqlFullSpecialistsQwen27b` ([agent.py](agent.py)) is `KGSparqlFullSpecialists` with one mixin before it,
`SpecialistsOnQwenMixin`. It does to each of the five roles what KG_perfect_tools does to its reader:

- `_delegate_model` builds a specialist's model on the Qwen3.8-27B, unless a test gives that role a scripted model.
  The writer's role goes on to the run's model;
- the model is built by `KGPerfectTools._reader_model`. It takes the model, the endpoint, the key, the thinking and
  the providers' routing from the specialists' settings. It takes the output limit, the temperature and the tool
  choice from the run;
- each specialist's prompt carries the thinking directive its own plan calls for. With OpenRouter's `reasoning` field
  that is none, even when the run's model is asked to think through its prompt.

The settings are KG_perfect_tools' four, under the same names (`ReaderSettings`), read under this subject's prefix
(`with_reader_settings`, as `KGPerfectToolsConfig.from_env`). The routing, the thinking and the checks are
KG_perfect_tools' functions, called as they are. Its README explains the choice of the three fp8 providers and how
thinking is asked for on OpenRouter.

## "Always": what is checked

- **At construction** (`reader_setting_problem`): the model must name a Qwen3.8-27B, and providers are routed to on
  OpenRouter only. Otherwise the agent raises.
- **Before serving** ([a2a_server.py](a2a_server.py), `reader_endpoint_problem`): the specialists must have a key, and
  their endpoint must list the model on `/v1/models`, with a Qwen3.8-27B checkpoint behind it when it names one. Each
  provider must be listed by OpenRouter for the model, take every parameter sent, and serve it in the same known
  precision as the others. Otherwise the server stops with `KG_sparql_full_specialists_qwen27b cannot start: ...`.
  `--dry-run` skips this check.
- **In the record**:
  - `execution.model_parameters.specialists` gives the roles, the model, how it was asked to think, the providers'
    routing (`provider_routing`) and the endpoint's serving block;
  - `execution.agents.<domain>.configured_model` gives the model each specialist was configured with;
  - `execution.agents.<domain>.provider_model` gives the model the provider answered with.

## Running it

```bash
docker compose -f deploy/graphdb/compose.yml up -d
.venv/bin/python scripts/graphdb_setup.py      # creates network-kg-sparql-specialists-qwen27b among the others

# The specialists: OPENROUTER_KEY in .env is enough. To reach them on a vLLM server instead:
#   KG_SPARQL_FULL_SPECIALISTS_QWEN27B_READER_API_BASE=http://<host>:<port>/v1
#   KG_SPARQL_FULL_SPECIALISTS_QWEN27B_READER_API_KEY=<its key>
#   KG_SPARQL_FULL_SPECIALISTS_QWEN27B_READER_MODEL=openai/qwen38-27b-think
#   KG_SPARQL_FULL_SPECIALISTS_QWEN27B_READER_PROVIDERS=none

.venv/bin/python -m sut.KG_sparql_full_specialists_qwen27b.a2a_server \
  --port 8035 \
  --model openai/<the orchestrator's and the writer's model> \
  --scenario-topology scenarios/topologies/campus_small.yaml \
  --healthy-state benchmarks/testbeds/containerlab/campus_small/states/healthy.json
```

The specialists' settings are read from the environment only (or from `.env` at the repository root), because a key on
the command line would show in the run log and in `ps`. The web interface offers the subject as "KG SPARQL full
specialists (5 domain readers on Qwen3.8-27B)".

| Variable | Default |
|---|---|
| `KG_SPARQL_FULL_SPECIALISTS_QWEN27B_READER_MODEL` | `openrouter/qwen/qwen3.8-27b` |
| `KG_SPARQL_FULL_SPECIALISTS_QWEN27B_READER_API_BASE` | `https://openrouter.ai/api/v1` |
| `KG_SPARQL_FULL_SPECIALISTS_QWEN27B_READER_API_KEY` | for OpenRouter, `OPENROUTER_KEY`, then `OPENROUTER_API_KEY`; for another endpoint, none. The run's key is never the specialists' |
| `KG_SPARQL_FULL_SPECIALISTS_QWEN27B_READER_PROVIDERS` | `deepinfra/fp8,coreweave/fp8,reka/fp8` on OpenRouter (`none` lets OpenRouter choose); none elsewhere |

| Flag | Variable | Default |
|---|---|---|
| `--delegate-max-turns` | `KG_SPARQL_FULL_SPECIALISTS_QWEN27B_DELEGATE_MAX_TURNS` | 20 |
| `--graphdb-url` | `KG_SPARQL_FULL_SPECIALISTS_QWEN27B_GRAPHDB_URL` | `http://localhost:7200` |
| `--graphdb-repository` | `KG_SPARQL_FULL_SPECIALISTS_QWEN27B_GRAPHDB_REPOSITORY` | `network-kg-sparql-specialists-qwen27b` |
| — | `KG_SPARQL_FULL_SPECIALISTS_QWEN27B_INDEX_DIRECTORY` | `sut/KG_sparql_full_specialists_qwen27b/data/index` |

The other settings are KG_sparql_full_specialists', under `KG_SPARQL_FULL_SPECIALISTS_QWEN27B_`.

## Tests

```bash
.venv/bin/python -m pytest -q sut/KG_sparql_full_specialists_qwen27b
```

[tests/test_full_specialists_qwen27b.py](tests/test_full_specialists_qwen27b.py) uses KG_sparql_full_specialists'
harness. It covers:
- the prompts, equal to KG_sparql_full_specialists' files and to its agents' prompts;
- each specialist's thinking directive, its own and not the run's;
- each specialist's model built on OpenRouter's Qwen3.8-27B (or a vLLM server's) with its key, thinking and routing,
  while the orchestrator and the writer stay on the run's model;
- the refusals, which name this subject's settings;
- an episode with a specialist on its own model, and the record that names it;
- the settings read under this subject's prefix, the OpenRouter key never sent to another endpoint, the port, and the
  server's refusal to start.

KG_perfect_tools' tests cover the functions both subjects share: the request on the wire, the providers' checks.

## Versions

- 1.0.0 (2026-12-21, Hugo): KG_sparql_full_specialists 1.0.0 with its five specialists on a Qwen3.8-27B, with
  KG_perfect_tools 1.1.0's reader settings, checks and model.
