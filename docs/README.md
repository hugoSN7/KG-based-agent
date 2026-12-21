# Documentation

[Running the test bench](../RUNNING.md) gives every command, from one episode to a campaign and the formal verification.

## Guides

- [Experimental pipeline tutorial](agentic_pipeline_tutorial.md): lifecycle, scenario compilation, public/private boundary, plugging in an external SUT
- [Reading experiment outputs](experiment_outputs.md): one result record, then a campaign's evaluation parameters
- [Adding a topology](adding_a_topology.md): new lab, new forwarding model, new node kind

## Reference

- [SUT contracts](sut_contracts.md): the A2A request and the `self_execute` report
- [ANI](ani.md): the Agent-Network Interface operations, safety rules and version history (v0.1 to v0.11)
- [LangChain base agent](langchain_baseline.md): the agent the three SUTs are built on
- [Diagnosis judge](diagnosis_judge.md): evaluation parameter 13, "LLM found the problem rate"

## Plans

- [Domain specialists for the multi-agent SPARQL subjects](multiagent_specialists_plan.md): five read specialists in
  place of one reader (stage 1, KG_sparql_full_specialists and KG_sparql_simple_specialists), then graph-path tools,
  domain writers and parallel requests (stages 2 to 4, planned)

## Validation records

- [SME-small restore workflow, 2026-08-11](validation/sme_small_restore_workflow_2026-08-11.md)

Dated validation records are historical evidence, not claims about the latest integration status.
