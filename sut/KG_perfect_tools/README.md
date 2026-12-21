# KG_perfect_tools

[KG_sparql_simple_multiagent](../KG_sparql_simple_multiagent/) with its **reader always on a Qwen3.8-27B**:

- the **orchestrator** and the **writer** run on the model the subject is started with (`--model`);
- the **reader**, the agent behind the orchestrator's `read_knowledge_graph`, runs on a Qwen3.8-27B whatever that
  model is: `qwen/qwen3.8-27b` on OpenRouter by default, with the repository's OpenRouter key (`OPENROUTER_KEY` in
  `.env`), every request served in fp8 by DeepInfra, else CoreWeave, else Reka, and by no other provider. It is never
  reached at the run's
  endpoint.

That is the only change. The graph (simpleV2), the three agents, their prompts, their tools, a request's bounds and the
record are KG_sparql_simple_multiagent's. The prompts under [prompts/](prompts/) are copies of its prompts, and a test
holds them equal.

The question it answers: how much of the multi-agent KG subjects' gap comes from the reader? In sparql03 the reader
wrote 77–78 % of the KG subjects' output tokens. Some faults it had seen in its rows were left out of its summary
(`wrong_routing_table.m2`) or called normal (`disable_interface+disable_routing.m1`). With a stronger reader and the
rest held fixed, a change in success is the reader's share.

## How the reader's model is chosen

`KGPerfectTools` ([agent.py](agent.py)) is `KGSparqlSimpleMultiAgent` with `_delegate_model` overridden for the
reader. Each reader request builds its model (`_reader_model`) as `LangChainAgent._model` builds the run's, with:

| From the reader's settings | From the run's |
|---|---|
| the model (`reader_model`) | the output limit (`--max-tokens`) |
| the endpoint and key (`reader_api_base`, `reader_api_key`) | the temperature |
| the thinking plan (`reader_thinking`) | the tool choice |
| the providers' routing on OpenRouter (`reader_providers`) | |

A model supplied for the run (`model=`, a test's scripted model) is never used for the reader.

Through OpenRouter the model id is `openrouter/qwen/qwen3.8-27b`, LiteLLM's OpenRouter provider, as the web interface
stores an OpenRouter model.

### Three fp8 providers, in order

OpenRouter would pick the upstream provider of each request among the 23 that served `qwen/qwen3.8-27b` on
2026-12-21, in fp4, fp8, bf16 or an unknown precision. Every reader request goes instead to one of three providers
that serve it in fp8, tried in this order (`reader_providers`):

1. `deepinfra/fp8`, the provider the bench's Qwen3.8-27B runs through OpenRouter were pinned to (`z3sizes27b`);
2. `coreweave/fp8`;
3. `reka/fp8`.

DeepInfra is not alone because it answered 429 `engine_overloaded` four times running on 2026-12-21 (60 % uptime over
5 minutes), and a reader request that fails is not retried: the orchestrator gets an error for an answer. CoreWeave
answered the request DeepInfra refused. Reka was at 100 % uptime over that day. All three take up to 235 929 output
tokens.

The request carries OpenRouter's routing `{"order": ["deepinfra/fp8", "coreweave/fp8", "reka/fp8"],
"allow_fallbacks": false, "require_parameters": true}`. OpenRouter tries the next provider when one fails or is
overloaded, and no provider outside the three. It passes over a provider that cannot take every parameter of the
request. When none of the three can serve it, the request fails by name rather than landing elsewhere. Which of the
three served a request is not recorded: LiteLLM does not pass on OpenRouter's `provider` field.

`KG_PERFECT_TOOLS_READER_PROVIDERS` names other providers, separated by commas and in order, by OpenRouter's tag
(`crusoe/bf16`) or name (`DeepInfra`), or `none` to leave the choice to OpenRouter. Providers named for an endpoint
that is not OpenRouter are refused. None are routed to by default there.

### Thinking

The reader thinks if the run thinks (`--enable-thinking`), by the mechanism of the reader's endpoint:
- **On OpenRouter**, OpenRouter's own `reasoning` field (`openrouter_reasoning`): `{"effort": "medium"}`, or the
  run's `thinking_effort`, and `{"effort": "none"}` when the run turns thinking off. LiteLLM 1.96's OpenRouter
  provider refuses `reasoning_effort` for a Qwen model it does not list (`UnsupportedParamsError`, for
  `qwen/qwen3.8-27b` and `qwen/qwen3.5-9b` alike on 2026-12-21). It sends `extra_body`'s fields as fields of the
  request, and a test holds the request on the wire to that.
- **On vLLM**, the chat template's flag.
- **When the run says nothing**, nothing is sent.

The run's `thinking_style` names its own model's mechanism and is not carried over. The reader's prompt gets the
thinking directive its own plan calls for.

## "Always": what is checked

- **At construction** (`reader_setting_problem`). `reader_model` must name a Qwen3.8-27B (`READER_FAMILY`:
  `qwen38-27b-think`, `qwen/qwen3.8-27b`, `Qwen3.8-27B-FP8`...): `qwen35-27b-think`, `qwen35-9b-think` and
  `qwen3.8-127b` are refused. Providers are routed to on OpenRouter only. Otherwise the agent raises.
- **Before serving** ([a2a_server.py](a2a_server.py), `reader_endpoint_problem`):
  - the reader must have a key;
  - its endpoint must answer `/v1/models` and list the reader's model (OpenRouter lists `qwen/qwen3.8-27b`);
  - when the endpoint names the checkpoint behind that model (vLLM's `root`), the checkpoint must be a Qwen3.8-27B
    too, since a served name is only a name;
  - each provider routed to must be among those OpenRouter lists for the model (`/models/qwen/qwen3.8-27b/endpoints`,
    public), since OpenRouter would pass over a missing one without a word. Each must take every parameter the
    reader sends: `tools`, `tool_choice`, `reasoning` when the reader thinks, and `max_tokens` and `temperature` when
    the run sets them. They must all serve the model in one known precision, so that the checkpoint does not change
    from one request to the next.

  Otherwise the server stops with `KG_perfect_tools cannot start: ...`. `--dry-run` skips this check.
- **In the record.**
  - `execution.model_parameters.reader` gives the reader's model, how it was asked to think, the provider's routing
    (`provider_routing`) and its endpoint's serving block.
  - `execution.agents.reader.configured_model` gives the model the reader was configured with.
  - `execution.agents.reader.provider_model` gives the model the provider answered with.

## Running it

```bash
docker compose -f deploy/graphdb/compose.yml up -d
.venv/bin/python scripts/graphdb_setup.py      # creates the five repositories, network-kg-perfect-tools among them

# The reader: OPENROUTER_KEY in .env is enough. To reach it on a vLLM server instead:
#   KG_PERFECT_TOOLS_READER_API_BASE=http://<host>:<port>/v1
#   KG_PERFECT_TOOLS_READER_API_KEY=<its key>
#   KG_PERFECT_TOOLS_READER_MODEL=openai/qwen38-27b-think

.venv/bin/python -m sut.KG_perfect_tools.a2a_server \
  --port 8026 \
  --model openai/<the orchestrator's and the writer's model> \
  --scenario-topology scenarios/topologies/campus_small.yaml \
  --healthy-state benchmarks/testbeds/containerlab/campus_small/states/healthy.json
```

The reader's settings are read from the environment only (or from `.env` at the repository root), because a key on
the command line would show in the run log and in `ps`. The web interface offers the subject as "KG perfect tools (reader on Qwen3.8-27B)".
It passes the chosen model's endpoint as the run's (`KG_PERFECT_TOOLS_API_BASE`), and the reader's settings reach the
subject from `.env` or from the environment the interface was started from.

| Variable | Default |
|---|---|
| `KG_PERFECT_TOOLS_READER_MODEL` | `openrouter/qwen/qwen3.8-27b` |
| `KG_PERFECT_TOOLS_READER_API_BASE` | `https://openrouter.ai/api/v1` |
| `KG_PERFECT_TOOLS_READER_API_KEY` | for OpenRouter, `OPENROUTER_KEY`, then `OPENROUTER_API_KEY`; for another endpoint, none. The run's key is never the reader's |
| `KG_PERFECT_TOOLS_READER_PROVIDERS` | `deepinfra/fp8,coreweave/fp8,reka/fp8` on OpenRouter (`none` lets OpenRouter choose); none elsewhere |

| Flag | Variable | Default |
|---|---|---|
| `--delegate-max-turns` | `KG_PERFECT_TOOLS_DELEGATE_MAX_TURNS` | 20 |
| `--graphdb-url` | `KG_PERFECT_TOOLS_GRAPHDB_URL` | `http://localhost:7200` |
| `--graphdb-repository` | `KG_PERFECT_TOOLS_GRAPHDB_REPOSITORY` | `network-kg-perfect-tools` |
| — | `KG_PERFECT_TOOLS_INDEX_DIRECTORY` | `sut/KG_perfect_tools/data/index` |

The other settings are KG_sparql_simple_multiagent's, under `KG_PERFECT_TOOLS_`.

## Tests

```bash
.venv/bin/python -m pytest -q sut/KG_perfect_tools
```

[tests/test_perfect_tools.py](tests/test_perfect_tools.py) uses KG_sparql_simple_multiagent's harness. It covers:
- the prompts, equal to KG_sparql_simple_multiagent's;
- the reader's model built on OpenRouter's Qwen3.8-27B (or a vLLM server's) with its key and thinking, while the
  orchestrator and the writer stay on the run's;
- the reader's key: OpenRouter's from `.env`, never the run's, and never sent to another endpoint;
- the providers' routing, on OpenRouter only, and the request on the wire: OpenRouter's `reasoning` and `provider`
  fields, no `reasoning_effort`;
- the refusals: a provider OpenRouter does not list for the model, one that does not take a parameter sent, or
  providers in different or unknown precisions;
- the names refused, and the endpoints refused;
- a whole episode with the reader on its own model, and the record that names it;
- the configuration and the port.
