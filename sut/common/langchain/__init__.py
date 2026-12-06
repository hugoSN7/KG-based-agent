"""The LangChain agent the subjects of `sut/` are built on.

- `baseline_agent`, `baseline_tools`: the `create_agent` loop over the ANI, its model
  binding, budget, record and tools (formerly the subject `sut/langchain_agent`).
- `v2_agent`, `v2_tools`: the same without what coaches the model or corrects it
  (formerly `sut/langchain_agent_v2`). `full_baseline`, `KG_full_context` and
  `KG_simple_context` subclass these.
- `own_reads`: the reads a subject makes on its own behalf (formerly in `sut/dumb_baseline`).
"""
