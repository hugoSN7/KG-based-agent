# Network AI agent test bench

Local pages over the same machinery, each named in the header under the title:

- **Episode** — one episode by hand: pick a subject, a model, a topology, a
  scenario and its method, a seed and a time budget, then watch the subject
  start, the judge run and the verdict arrive.
- **Campaigns** — a matrix of them: several subjects, several models, several
  scenarios (some as false positives) and several seeds, run in the order that
  restarts a subject as rarely as it can.
- **Models** — the endpoints the models are served from, and their keys
  (see [Models and their keys](#models-and-their-keys)).

It automates nothing the command line cannot do. It runs the same two commands as
RUNNING.md §4, in the same order. One episode
gets a folder of its own, `reports/manual/<scenario instance>-seed<seed>/<run>/`
(e.g. `connectivity-disable_interface-m1-seed926318096/20261002T095358Z-7d18/`),
holding everything it wrote: the judge's record and its report, the device
snapshots, the subject's artifacts, the two process logs, the subject's trace
(`traces/trace-<model>-<scenario>-<n>.jsonl`, named by the record's `trace_ref`)
and the run's `run.json`. The run id keeps a seed run twice from overwriting itself. A campaign
writes a campaign directory
under `reports/campaigns/runs/`, where the shell script already writes
its own.

## Install and run

```bash
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m webui.main          # http://127.0.0.1:8080
```

`IBN_WEBUI_HOST`, `IBN_WEBUI_PORT` and `IBN_WEBUI_PYTHON` override where it
listens and which interpreter it starts the subject and the judge with. It binds
to the loopback address because it starts processes and drives a lab: it is a
local tool, not a service to publish.

## What one launch does

1. **Validates** the configuration, the scenario and its oracles by calling
   `benchmarks/run.py`'s own `validate_bundle()`. Nothing is started, so a bad
   combination costs a second rather than a lab deployment. The **Validate** button
   stops here and shows what would run.
2. **Frees the subject's port**, naming in the log any process it had to stop.
3. **Starts the subject** (`python -m sut.<subject>.a2a_server ...`).
4. **Proves it**: polls `/.well-known/sut-runtime.json` until the process id,
   the subject identity and the configured model are the ones just started. A
   listener left over from an earlier run answers too, and the episode would
   then be attributed to a model that never ran.
5. **Runs the judge** (`benchmarks/run.py`), streaming its output to the page.
6. **Stops the subject**, whether the episode succeeded, failed or raised.
7. **Reads the result** it wrote and shows the verdict, with links to the result
   and to the episode's report. Beside the judge's checks, the verdict says what
   the episode cost the subject: `invoke_sut_seconds` (the judge's own clock on
   the `invoke_sut` phase) and the tokens the provider counted
   (`total_tokens`, `input_tokens`, `output_tokens`). The interface serves `reports/` read-only at
   `/reports/`, and nothing outside it, so what the judge wrote opens in the
   browser.

The run page follows three streams. The judge and the subject each get a column
of their own, side by side, because they run at the same time and the question
being watched is usually what one did while the other was doing something. Above
them sits what the launcher itself did between the two: the port it freed, the
subject it proved, the result it collected. Each pane scrolls on its own and
sticks to the bottom only while it is already there, so reading back through the
subject's output does not fight the judge's next line.

The subject's pane colours who is speaking, with a legend above it
(`static/sut_log.js`): each prompt sent to the model, each response of the model
with the first words it wrote, each tool call it asked for, and under each call
what the tool sent back to the model, shortened to 20 lines of 200 characters --
a SPARQL query's rows as a table, any other JSON one line per field
(`sut/common/ani_report.py`, `answer_lines`). The whole prompts and responses
stay in the trace file the run's folder keeps (`traces/`).

A subject with several agents (full_baseline_multiagent, KG_sparql_full_multiagent,
KG_sparql_simple_multiagent, KG_perfect_tools, KG_sparql_full_specialists, KG_sparql_simple_specialists and their
`_qwen27b` versions, which have a frame per specialist) also shows its lines in one frame per agent, under the
two columns (`templates/_agent_panes.html`, `AgentPanes` in `static/sut_log.js`). The
lines come from the subject's log. A reader's or a writer's model line carries the
agent's name (`SUT model response [reader]`), and the orchestrator's carry none. An
action line names its agent (`action 4. reader [read] ...`). The lines under a line (a
tool's answer, the model's words) go with it. Each frame's title counts that agent's
model turns and actions. The frames stay hidden until a task names an agent, so a
subject with one agent never shows them. The orchestrator's first turns, which name
nobody, are held back until its first action names it. In a campaign, each new task is
marked in the frames. Lines no agent made (the server's, the task, the summary at the
end of the episode) stay in the subject's pane only.

One run at a time, counting both pages: a launch while an episode or an
campaign is in flight is refused, not queued, because both would deploy and
mutate the same containerlab lab. The interlock is one registry rather than one
per page, so a campaign cannot start on top of a running episode.

## Campaigns

The **Campaigns** page runs a matrix instead of one episode: subjects ×
models × selected scenarios × seeds. Each scenario is a row, and a row ticked
**false positive** is the no-fault episode of that same scenario, so a scenario
can appear twice — once repaired, once on a healthy lab.

Every cell is an ordinary `EpisodeRequest`. Nothing about running an episode is
reimplemented for matrices: the same argv is built, the same flag a subject does
not accept is refused, the same judge writes the same record.

Each scenario is added as a row, or a whole experiment at once: **Add all N
scenarios and methods** fills the table with every scenario and method that
experiment offers — twenty-one rows for connectivity — skipping the ones already
there rather than repeating them. Because one click can turn into a hundred
episodes, the chip beside the launch button carries the cell count and the
episode budgets added up, and goes amber past four hours.

A campaign writes where the campaign script already writes:

```
reports/campaigns/runs/<name>-<date>/            the records
reports/campaigns/runs/<name>-<date>/reports/    the reports, the campaign's page among them
reports/campaigns/runs/<name>-<date>/server-logs/    one per subject started
reports/campaigns/runs/<name>-<date>/traces/<first cell>/    the traces of one subject started, one per cell
reports/campaigns/runs/<name>-<date>/judge-logs/     one per cell
reports/campaigns/runs/<name>-<date>/launcher.log    what this tool did between the cells
reports/campaigns/runs/<name>-<date>/campaign.json   the matrix and its outcomes
```

`campaign.json` is rewritten after every cell. The page's own state lives in
this process; a starting server reads every `campaign.json` back, so "Recent
campaigns" and each campaign's page (at the same address, its logs read back
from `launcher.log`, `judge-logs/` and `server-logs/` on first view) survive a
restart as the episodes do. A campaign the server stopped mid-matrix reads back
as failed, its running cell as interrupted and the cells after it as skipped.

**Resuming.** A finished campaign whose cells did not all end `done` shows
**Resume** on its page (`POST /api/campaigns/<id>/resume`). It runs again, in
place, every cell that ended `skipped` (never attempted) or `failed` (the judge
could not finish it: a lab that would not deploy, no record written, a campaign
stopped under it, a provider out of credits), with the same campaign seed and the same row seeds, into the
same directory. Every subject of the matrix therefore still faces the fault the
others faced, and the campaign's page, report and exported records read as one
campaign rather than as a first run and its restarts. Launching a new campaign
instead draws new seeds, and its subjects would no longer be compared on the
same faults as the first one's.

Cells that ended `done` are kept, including those whose subject did not repair:
running them again until they pass would be choosing the result. The earlier
attempt's record stays in the directory, but the cell now names the new one; its
judge log keeps both attempts. A campaign read back after a restart is planned
again from its request, and refused if its experiments have changed so that it
no longer plans the cells it recorded; a seed whose fault has moved is refused by
the seed register, as for any replay.

When the last cell ends, the campaign writes its own page,
`reports/campaign.report.html` (and `.json`) in that directory, and links it at the
top of the campaign's page here; each scenario in the cells table links its
episode's report. The page compares the subjects with the tables the campaign
records already use (the per-cell summary of `scripts/summarize_campaign.py`, the
evaluation parameters of `scripts/evaluation_parameters.py`, repairs by scenario
family, how the episodes ended), adds the one a matrix is for — the same plate for
every subject, and who repaired what the other did not — and then shows every
episode's interactions, rendered as its own report renders them. A page that cannot
be built is said in the launcher log and fails nothing; for a campaign the server
never finished, build it by hand:

```bash
./scripts/generate_campaign_report.py reports/campaigns/runs/<name>-<date>
```

Once that page is written, the campaign's page here draws a **Results** section
below the judge's and the subject's logs: each subject's evaluation parameters
(`scripts/evaluation_parameters.py`) as bars side by side, one colour per subject —
pass rate (the repair oracle's), tool call success, interaction limit, time limit,
repeat action, early submission and error submission rates with their 95%
interval, then the ratio of each type of action (searching counted with checking
the configuration; the report keeps the two apart). The numbers are read from the
campaign page's JSON (`/api/campaigns/<id>/parameters`), so the charts and the
page cannot disagree; a rate no episode could measure says why instead of
drawing a zero, and each chart has a table view.

Then it lays each subject's records out the way campaign records are shared
(`scripts/export_results.py`), one folder per model, campaign, subject and intent:

```
reports/campaigns/<model>/<name>-<date>/<subject>/<intent>/
  index.md                 plate -> task report, record, judge log, repair, termination
  records/                 one judge record per episode, named by plate
  logs/judge/  logs/devices/<plate>/  logs/traces/<plate>/
  reports/tasks/<plate>/   the per-task report; reports/summary.*, evaluation_parameters.json, cell.json
```

The model is named without its provider (`openai/qwen35-9b-think` ->
`qwen35-9b-think`), the subject without `_agent` (`langchain_rag_agent` ->
`langchain_rag`), and the intent is the wording the record names. The campaign's
page here links each folder's `index.md` once written. A record naming another model
than its cell is not filed. As with the page, a layout that cannot be written is said
and fails nothing; to write it by hand, or under a chosen experiment name:

```bash
./scripts/export_results.py --out reports/campaigns --campaign reports/campaigns/runs/<name>-<date> [--experiment e6_rag]
```

Four rules the runner holds to:

- **A subject is started once per subject, model and topology**, and every cell
  sharing those three runs against it. The topology is in the key
  because a subject is started with its experiment's `--scenario-topology` and
  `--healthy-state`; two experiments over one topology still share a server.
- **A failed episode is counted and the matrix carries on.** A containerlab
  deployment that flaked on cell nine must not throw away cells ten to forty.
- **A record whose model provenance contradicts its cell stops everything.**
  Every cell after it would be attributed to a model that did not run. Cells
  never reached are recorded as `skipped`, never as failures: a cell that was
  not attempted has measured nothing, and putting it in the same column as a
  subject that ran and did not repair is what a campaign must not do.
- **An episode the provider cut short for want of credits stops everything too.**
  The subject's error says so (OpenRouter's 402 "requires more credits" or
  "would exceed your available credits", `insufficient_quota`, "credit balance").
  Every cell after it would deploy a lab only to be refused sooner, as nine
  KG_sparql_full cells of `campagne_raisonement-20261214T132953Z` were. That
  cell ends `failed`, not `done`, since it measured the account and not the
  subject: once credits are added, **Resume** runs it again with the rest.

**Changing topology.** The runner never calls containerlab itself: every cell is
one `benchmarks/run.py`, and its `deploy_reset_testbed` phase runs
`containerlab destroy` then `containerlab deploy` on the `.clab.yml` of that
cell's own testbed. A campaign moves from one topology to the next when the next
cell deploys a different file; each cell starts on a freshly deployed lab even
when the topology does not change. At the end of a cell the experiment's
`cleanup` decides: `destroy` removes the lab, `restore` puts the reference state
back and leaves it up. That destroy targets the cell's own file, not the previous
one, so a `restore` lab (the `*-false-positive` experiments) stays deployed when
the campaign moves on, and after it ends. The labs can coexist — each has its own
name and management subnet — but they share the host's memory and CPU;
`containerlab inspect --all` lists what is still up.

Only settings every subject accepts are offered here. A matrix that refused its
third subject over a flag the first two took would have wasted the two runs
before it. The whole matrix is compiled before anything starts, so an impossible
combination costs a second rather than the twenty minutes it takes to reach it.

An experiment file that pins `fault_applicable = false` **is** the
false-positive episode, so such a row is recorded as one whatever the box says:
the lifecycle skips injection either way, and a cell named after a fault that
was never injected is a mislabelled record.

## The seed register

A seed is not a context on its own. The compiler draws from one stream per
compilation, so the same number lands on a different fault under another
topology or after a scenario is added to the catalogue. What makes a seed
sufficient is writing down, once, what it stood for.

`reports/seed-registry.json` is that record. It is tracked by git, unlike the
run directories beside it: a seed quoted in a report is only resolvable if
whoever reads the report has the register. It holds two kinds of entry.

- An **episode** seed is the scenario seed itself. Its entry names the
  experiment, the scenario, the method and the topology, and carries the
  resolved instance — which device, which interface, the exact fault commands —
  plus a fingerprint of it.
- An **campaign** seed recalls a whole matrix: its subjects, its models, its
  scenario rows and the episode seed of every cell. Every record a campaign
  writes carries it as `provenance.seed_campaign`, so any single record leads
  back to the campaign it belonged to. One episode run on its own records
  `null` there and is identified by its scenario seed alone.

**Choosing one.** Each page has exactly one control for its seed, and they work
the same way. On the Episode page the first entry is *generate a new seed* and
the rest are the seeds the register already holds, each labelled with the fault
it stands for:

```
generate a new seed
229433172 — qos.link_impairment.m1 · external1 eth1 web1
450958128 — connectivity.disable_interface.m2 · leaf2 ethernet-1/50
```

The Campaigns page has the same control, for campaign seeds: *generate a new
campaign seed*, then each campaign the register holds.

Inside a campaign the seed belongs to the **scenario row**, not to the campaign,
and the table shows each row's in its own column — `new` for a row still to be
drawn for. It has to: a seed stands for one scenario, so two rows sharing one
would be two different faults recorded under one number, and the register
refuses the second after the first has already run. Every cell of a row shares
its seed, because subjects are compared on one fault or they are not compared at
all; and a scenario to be measured on several faults is **several rows**, each
drawn its own seed.

A new seed is drawn at launch, from a range wide enough that a collision is a
surprise, and is unique across both kinds — a seed is quoted on its own and must
not need saying which it is.

Because the menu is the register, a seed the register does not hold cannot be
picked here — including the defaults the experiment files pin (9 for
connectivity, 3 for the QoS files, 1 for filtering). Running one of those is
still what `benchmarks/run.py --seed 9` does, and the first run of any seed from
this page puts it in the menu for good.

**Replaying one.** Picking a recorded seed fills in the experiment, the scenario
and the method it was recorded with. Changing any of those three by hand
afterwards drops the choice back to *generate a new seed*: a recorded seed
stands for one scenario on one experiment, and the launcher would refuse it
against another one anyway.

Picking a recorded campaign seed does the same for a whole matrix: its name,
subjects, models, scenario rows with the seed each ran on, budget and every
advanced setting. A model no endpoint serves any more comes back as free text rather than
being dropped, because it still ran. Editing any axis afterwards drops the choice
back to a new campaign seed, for the same reason an edited episode does: a
campaign seed stands for one matrix, and the register would otherwise hold an
entry describing a matrix nobody ran. Replaying a campaign unchanged runs it
again under its own seed, and the entry gains a second campaign directory in
`runs` rather than being rewritten.

The restored seeds are the recorded ones, never fresh: a campaign replayed with
new seeds would run a different set of faults under its name. The episode is then
recompiled and compared against what was written down, before anything is
deployed. If the instance has moved, the episode is **refused** and the log
names the gap:

```
seed 749328874 was recorded as connectivity.disable_interface.m1 on
connectivity-smoke and no longer resolves to it:
interface: recorded 'ethernet-1/20', now 'ethernet-1/58'
```

A register that let that through would not be a register.

**Validating writes nothing.** The same check runs when a matrix is only
previewed, so a drifted seed is caught before anything is deployed, but nothing
is recorded: a seed written down for a campaign somebody only validated would
name a fault that was never run.

**What a seed does not fix.** It fixes the problem, not the solver: it never
reaches the subject, and nothing here seeds the model's sampling. Two cells that
differ only by subject or model deliberately share one seed and one entry —
that is what makes them comparable, and giving them different faults is exactly
what would make the comparison meaningless.

## What the form offers

The choices are read from the repository on every page load, not listed here:
subjects and their flags from `webui/catalog/architectures.py` (held to each
server's real argparse by `webui/catalog/tests/`), topologies and testbeds from
`benchmarks/configs/experiments/*.toml`, scenarios and methods from the scenario
YAMLs filtered through `scenarios/topology_applicability.json`, and prompt
variants from each subject's `prompts/` directory.

The subjects offered are the thirteen of `sut/`: `full_baseline` (port 8017),
`KG_full_context` (8018), `KG_simple_context` (8020), `KG_sparql_full` (8021),
`KG_sparql_simple` (8022), `KG_sparql_full_multiagent` (8023), `KG_sparql_simple_multiagent` (8024),
`full_baseline_multiagent` (8025), `KG_perfect_tools` (8026), `KG_sparql_full_specialists` (8027),
`KG_sparql_simple_specialists` (8028), `KG_sparql_full_specialists_qwen27b` (8035) and
`KG_sparql_simple_specialists_qwen27b` (8036). Each takes the LangChain v2 base's settings (`sut/common/langchain/`)
and is started as `python -m sut.<subject>.a2a_server`. `KG_full_context` and `KG_simple_context`
keep their graph in their own process. The nine SPARQL subjects load it into GraphDB, each in its own
repository (`network-kg-sparql`, `network-kg-sparql-simple`, `network-kg-sparql-multiagent`,
`network-kg-sparql-simple-multiagent`, `network-kg-perfect-tools`, `network-kg-sparql-specialists`,
`network-kg-sparql-simple-specialists`, `network-kg-sparql-specialists-qwen27b`,
`network-kg-sparql-simple-specialists-qwen27b`): each is
started with the GraphDB of its catalog entry (`--graphdb-url`, `--graphdb-repository`), and that
repository is asked about before an episode is validated or run and before a campaign starts
(`webui/graph_store.py`, from ibn-agentic-ai-eval), so that a missing repository is refused by
name rather than failing every load. The GraphDB settings and the **Graph only** box of the graph subjects removed on 2026-11-30
are not back; a campaign recorded before keeps them in its request.

Every topology in `scenarios/topologies/` can be chosen, in every domain that has a
scenario applicable to it: the three campus sizes in all six domains, and the SME and
clos01 labs in connectivity, combined, and the domain each was built for
(`webui/catalog/tests/test_experiments.py` holds it). clos01 (`clos01_mvp`) and
sme01-vlan (`sme_leaf_spine_dmz_vlan`) got their testbed configs on 2026-11-17; their
four experiment files were run on the lab up to the subject (deployment, reference
state, healthy oracle, fault, degradation, restore, repair oracle). The combined
scenarios, grouped one directory down by their number of components, are read there
too; their medium and high wordings are their components' own, as the compiler
composes them. Parsed files are kept between page loads and read again only when
they change.

A scenario whose default an experiment file is written for keeps that file alone
**on that topology** — the reference state it was written for there. Its other
topologies stay offered: `combined.disable_interface__disable_routing` is the
default of the SME and clos01 files and still runs on the campus labs. On the
Campaign page, the topology beside **Add all methods of this domain** puts every
added row on that topology, leaving out the scenarios it cannot run; with none
chosen, each scenario goes on `campus_small` when it runs there, else on the first
topology it runs on. `campus_small` is also the topology the Episode and Campaign forms
choose for a scenario when nothing else does (`DEFAULT_TOPOLOGY` in
`webui/catalog/experiments.py`; it was campus_large, the first in file order, until
2026-12-07). A recorded seed replayed keeps its own topology.

## The diagnosis judge

Evaluation parameter 13, "LLM found the problem rate", needs a second model: a judge
scores whether the subject's statement of the fault (its `diagnosis`, or its final
summary when its prompt asks for no diagnosis, as the prompts on this branch do)
names the fault the scenario injected (the ParaPLUIE score, see
`docs/diagnosis_judge.md`). The **Diagnosis judge** menu on the episode and campaign
forms offers three choices: none, **vLLM** or the **OpenAI API**. The kind decides how the
judge's log-probabilities are read, and is sent as the reading: vLLM gives the prompt's
own log-probabilities of Yes and No, the exact reading (`prompt_logprobs`); the OpenAI API
only lists the candidates of one generated token (`top_logprobs`; gpt-4.1, gpt-4o,
gpt-4o-mini). **Judge model** then offers the models registered on the Models page for
that kind -- an endpoint is OpenAI's when it was registered as such or when its URL is
`api.openai.com`, any other is taken for vLLM -- or a model id typed by hand, which runs
on the subject's endpoint with the subject's key, so a judge on the same provider as the
generator needs no second secret (`webui/static/judge_picker.js`). A recorded campaign's
judge comes back under the kind its reading names. A chosen judge is named to `benchmarks/run.py` with its endpoint's
base URL; its key reaches the judge through the environment, and the model under the name
the endpoint knows it by (`gpt-4o-mini`, not `openai/gpt-4o-mini`, which OpenAI refuses).
**Check the judge before the run**, checked by default, makes the judge score one test pair
with exactly those settings at Validate, before an episode's subject starts and before a
campaign's first cell: a judge its endpoint refuses (an unknown model id, a rejected key, a
reading it cannot serve) stops the run there, instead of leaving every episode unjudged
(`webui/judge_check.py`). It costs one request. Every judge call is also
appended, with its raw candidates, to `diagnosis-audit.jsonl` beside the reports. The verdict table then shows `root_cause_identified`,
`diagnosis_score`, `sut_diagnosis` and `diagnosis_judge` (the model that judged) under
the model rows, and a campaign cell carries `root cause` beside its other letters. With no judge, the diagnosis is still recorded and the
rows say it was not judged.

## Models and their keys

The **Models** page registers endpoints of three types:

- **OpenAI** — OpenAI's own API. No URL is asked for: it is
  `https://api.openai.com/v1`. Type the key, then **List the models of this key**:
  the server asks OpenAI (`GET /v1/models`) with that key, or with the stored one when
  an endpoint is edited, and offers the chat models it can use as boxes to tick
  (embedding, audio, image, moderation and search models are left out). Ticked or
  typed, a model is stored as litellm takes it, `openai/<id>`. An OpenAI endpoint is
  refused without a key.
- **OpenRouter** — one model on openrouter.ai, given by its id and its key alone (since
  2026-12-07). The model is chosen in a drop-down list of the models OpenRouter lists
  today (`GET /api/v1/models`, which takes no key) in the families
  `sut/common/serving_info.py` keeps of that list (`OPENROUTER_FAMILIES`: for now Qwen
  alone), each with its context window, and "no tool calls" beside a model that takes
  none (a subject cannot run on it). When OpenRouter cannot be listed, the id is typed
  instead. The URL is `https://openrouter.ai/api/v1` and the name `OpenRouter`. The model is stored under LiteLLM's OpenRouter provider,
  `openrouter/<id>`, which accepts an effort level for any model OpenRouter serves; the
  model probe and the diagnosis judge are sent `<id>` without that prefix. Each model is
  its own entry with its own key: registering the same id again replaces its entry. An
  OpenRouter model is refused without a key, and the diagnosis judge reads it as an
  OpenAI API model (`top_logprobs`).
- **OpenAI-compatible endpoint** — a LiteLLM or vLLM proxy, or another provider, at
  the base URL given, with the model ids it serves typed — one entry covers every
  model behind a proxy. Entries stored before the type existed are of this type.

The launcher's model field then lists those models, and keeps an "other model id…"
entry for anything not registered, which runs on whatever `.env` already defines.

**Thinking is declared with the model, and nowhere else** (since 2026-11-18; the
Advanced sections of the Episode and Campaign pages no longer offer it). Each model of
an endpoint gets a row under *Thinking*: on, off or the model's default, an effort level
and a style. The declaration is stored with the endpoint in `models.json` (`thinking`, by
model id), and checked when the endpoint is saved by the rule the subjects apply at
startup (`sut/common/thinking.py`): a model that does not reason (gpt-4o, gpt-4o-mini,
gpt-4.1) cannot be turned on, and each family takes its own effort levels — gpt-5,
gpt-5-mini and gpt-5-nano `minimal` to `high` (off sends `minimal`), gpt-5.2 and gpt-5.4
`none` to `xhigh` (off sends `none`), the o-series and the other gpt-5.x `low` to `high`
with no off. The launch pages show each model's declaration next to it. A launch writes
it into the request it records: an episode's `enable_thinking`, `thinking_effort` and
`thinking_style`, a campaign's `model_thinking`, as the declaration stood at launch, so a
resumed or replayed campaign runs what it ran even if the declaration changed since. An
unregistered model runs with its subject's default.

Three rules the code holds to:

- **The key is never put on a command line.** The run log prints the subject's
  argv and `ps` shows it to every local user. Credentials reach the subject
  through its environment instead, under its own prefix
  (`LANGCHAIN_AGENT_API_*`, `TOOL_KG_AGENT_API_*`, `VALIDATED_KG_AGENT_API_*`),
  which its `from_env()` reads before the repository-wide `LLM_API_*` — so the
  endpoint chosen here wins over what `.env` names.
- **The key is never sent back to the browser.** A listing says whether one is
  stored, never what it is, and editing an endpoint without retyping the key
  keeps the stored one. Listing an OpenAI key's models answers with the model ids
  alone.
- **The store is `webui/models.json`**, written `0600` and listed in
  `.gitignore`. It is the only file this tool writes a secret to. Nothing stops
  you from using `.env` as before instead: an unregistered model behaves exactly
  as it did.

The SUT time budget is sent to the judge as `--execution-budget-seconds` and to
the subject as `--max-execution-seconds`: one number, so the two cannot disagree
about when an episode is over. A setting the chosen subject has no flag for is
refused rather than dropped, because a dropped setting would be recorded as one
that was applied.

**Not offered yet:** the `security` domain. No experiment file pins it to a
topology and a testbed, and its scenarios carry a task mode
(`exploit|detect|correct|prevent`) where every other domain carries a method.
Adding a `security-*.toml` and a task-mode selector is what it would take.
