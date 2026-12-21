# KG_sparql_simple_specialists_qwen27b

[KG_sparql_simple_specialists](../KG_sparql_simple_specialists/) with its **five specialists always on a
Qwen3.8-27B**: the change [KG_sparql_full_specialists_qwen27b](../KG_sparql_full_specialists_qwen27b/) makes to
KG_sparql_full_specialists, made to the simple subject.

- the **orchestrator** and the **writer** run on the model the subject is started with (`--model`);
- the **five specialists** run on a Qwen3.8-27B whatever that model is: `qwen/qwen3.8-27b` on OpenRouter by default,
  with the repository's OpenRouter key (`OPENROUTER_KEY` in `.env`), served in fp8 by DeepInfra, else CoreWeave, else
  Reka, and by no other provider.

That is the only change. The simple graph, its split into five domains (simpleV2), the prompts, the tools, the writer
and the record are KG_sparql_simple_specialists'. The prompts under [prompts/](prompts/) are copies of its prompts, and
a test holds them equal.

`KGSparqlSimpleSpecialistsQwen27b` ([agent.py](agent.py)) is `KGSparqlSimpleSpecialists` with
KG_sparql_full_specialists_qwen27b's `SpecialistsOnQwenMixin` before it. Its configuration is
KG_sparql_simple_specialists' with that subject's `ReaderSettings`, read by `with_reader_settings`. How the model is
chosen, what is checked and what the record keeps (`model_parameters.specialists`, `agents.<domain>.configured_model`)
are as in [KG_sparql_full_specialists_qwen27b's README](../KG_sparql_full_specialists_qwen27b/README.md).

## Running it

```bash
docker compose -f deploy/graphdb/compose.yml up -d
.venv/bin/python scripts/graphdb_setup.py      # creates network-kg-sparql-simple-specialists-qwen27b among the others

.venv/bin/python -m sut.KG_sparql_simple_specialists_qwen27b.a2a_server \
  --port 8036 \
  --model openai/<the orchestrator's and the writer's model> \
  --scenario-topology scenarios/topologies/campus_small.yaml \
  --healthy-state benchmarks/testbeds/containerlab/campus_small/states/healthy.json
```

| Variable | Default |
|---|---|
| `KG_SPARQL_SIMPLE_SPECIALISTS_QWEN27B_READER_MODEL` | `openrouter/qwen/qwen3.8-27b` |
| `KG_SPARQL_SIMPLE_SPECIALISTS_QWEN27B_READER_API_BASE` | `https://openrouter.ai/api/v1` |
| `KG_SPARQL_SIMPLE_SPECIALISTS_QWEN27B_READER_API_KEY` | for OpenRouter, `OPENROUTER_KEY`, then `OPENROUTER_API_KEY`; for another endpoint, none |
| `KG_SPARQL_SIMPLE_SPECIALISTS_QWEN27B_READER_PROVIDERS` | `deepinfra/fp8,coreweave/fp8,reka/fp8` on OpenRouter (`none` lets OpenRouter choose); none elsewhere |

| Flag | Variable | Default |
|---|---|---|
| `--delegate-max-turns` | `KG_SPARQL_SIMPLE_SPECIALISTS_QWEN27B_DELEGATE_MAX_TURNS` | 20 |
| `--graphdb-url` | `KG_SPARQL_SIMPLE_SPECIALISTS_QWEN27B_GRAPHDB_URL` | `http://localhost:7200` |
| `--graphdb-repository` | `KG_SPARQL_SIMPLE_SPECIALISTS_QWEN27B_GRAPHDB_REPOSITORY` | `network-kg-sparql-simple-specialists-qwen27b` |
| — | `KG_SPARQL_SIMPLE_SPECIALISTS_QWEN27B_INDEX_DIRECTORY` | `sut/KG_sparql_simple_specialists_qwen27b/data/index` |

The other settings are KG_sparql_simple_specialists', under `KG_SPARQL_SIMPLE_SPECIALISTS_QWEN27B_`. The web interface
offers the subject as "KG SPARQL simple specialists (5 domain readers on Qwen3.8-27B)".

## Tests

```bash
.venv/bin/python -m pytest -q sut/KG_sparql_simple_specialists_qwen27b
```

[tests/test_simple_specialists_qwen27b.py](tests/test_simple_specialists_qwen27b.py) uses KG_sparql_simple_specialists'
harness. It checks that the change holds on the simple subject:
- the prompts equal KG_sparql_simple_specialists';
- each specialist runs on the Qwen3.8-27B and the writer on the run's model;
- an episode repairs on the simple graph, and the record names the specialists' model;
- the subject reads its settings under its own prefix and serves on its own port.

KG_sparql_full_specialists_qwen27b's tests cover the rest in full.

## Versions

- 1.0.0 (2026-12-21, Hugo): KG_sparql_simple_specialists 1.0.0 with its five specialists on a Qwen3.8-27B, as
  KG_sparql_full_specialists_qwen27b 1.0.0.
