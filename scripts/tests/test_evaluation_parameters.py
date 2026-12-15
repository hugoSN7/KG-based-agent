"""What the evaluation parameters must not get wrong.

Each test here stands for one way the recorded episode misleads a naive reading. The
corpus numbers at the bottom are the same ones a hand count produced, and they are
pinned so a future definition change has to admit it moved them.
"""
from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "scripts" / "evaluation_parameters.py"
CAMPAIGN = Path("/home/jongmin/ibn-integration-test/runs/20260906")


def _load():
    for path in (str(REPO), str(REPO / "scripts")):
        if path not in sys.path:
            sys.path.insert(0, path)
    spec = importlib.util.spec_from_file_location("evaluation_parameters", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


EP = _load()


def episode(operations=(), **overrides):
    """A judge-shaped result with the fields these parameters read."""
    document = {
        "status": "completed",
        "evaluations": {"repair": {"passed": False}},
        "sut_result": {
            "status": "failed",
            "ani_operations": list(operations),
            "execution": {"termination": {"cause": "own_conclusion"}},
        },
    }
    for dotted, value in overrides.items():
        target = document
        parts = dotted.split("__")
        for part in parts[:-1]:
            target = target.setdefault(part, {})
        target[parts[-1]] = value
    return document


def op(operation, **extra):
    return {"operation": operation, "arguments": extra.pop("arguments", {}),
            "ok": extra.pop("ok", True), "error": extra.pop("error", None), **extra}


def test_apply_lands_in_apply_config_whichever_category_it_carries():
    """It is recorded as `tool` when refused and `mutation` when it reached a device."""
    assert EP.action_bucket("apply_graph_to_network") == "apply_config"
    facts = EP.episode_facts(episode([
        op("apply_graph_to_network", category="tool"),
        op("apply_graph_to_network", category="mutation", arguments={"dry_run": True}),
    ]))
    assert facts.buckets["apply_config"] == 2


def test_the_suts_own_reads_are_not_the_models_actions():
    """A row carrying `source` was issued by apply refreshing its own evidence."""
    facts = EP.episode_facts(episode([
        op("get_running_config", source="apply_evidence_refresh"),
        op("get_running_config", source="apply_evidence_refresh"),
        op("get_node"),
    ]))
    assert facts.actions == 1
    assert facts.repeats == 0, "internal reads must not inflate the repeat rate"
    assert facts.buckets["check_config"] == 0


def test_a_validation_that_honestly_failed_is_an_accepted_call():
    """`ok` on a validation is the verdict, not the health of the call."""
    facts = EP.episode_facts(episode([
        op("execute_validation", ok=False, error=None),
        op("execute_validation", ok=False, error="icmp.destination_ip is required"),
    ]))
    assert facts.actions == 2
    assert facts.accepted == 1


def test_a_push_the_device_rejected_is_not_an_accepted_call():
    """`update_config` reports a refusal through `ok`, with `error` left empty.

    The opposite of the validation case: there `ok` is a verdict and `error` says
    whether the call was healthy, here `error` can be empty on a push the device
    turned down. Reading only `error` counts that as the surface accepting it.
    """
    facts = EP.episode_facts(episode([
        op("update_config", ok=False, error=None),
        op("update_config", ok=True, error=None),
    ]))
    assert facts.actions == 2
    assert facts.accepted == 1


def test_the_device_a_change_reached_is_read_from_the_key_the_record_uses():
    """An applied action names its device in `machine`; there is no `target` there."""
    document = episode()
    document["sut_result"]["device_changes"] = [
        {"action": {"machine": "leaf2", "command": "set / x", "reason": "r"},
         "operation": "update_config"}]
    assert EP.edited_targets(document["sut_result"]) == {"leaf2"}


def test_a_submission_rate_stays_within_its_own_denominator():
    """A numerator over every episode against a denominator over submissions.

    An episode the clock ended never submitted, so it is out of the denominator --
    and it satisfied the numerator whenever the oracle judged it, which made a rate
    that could exceed one.
    """
    clock_ended = episode()
    clock_ended["evaluations"] = {"repair": {"passed": True}}
    clock_ended["sut_result"]["execution"] = {"termination": {"cause": "budget"}}
    submission = episode()

    parameters = EP.parameters_for([
        EP.episode_facts(clock_ended), EP.episode_facts(clock_ended),
        EP.episode_facts(submission)])
    entry = parameters["error_submission_rate"]
    assert entry["denominator"] == 1
    assert entry["numerator"] == 1, "the one submission the oracle judged, and failed"
    assert entry["value"] <= 1.0


def test_the_two_detection_errors_are_not_about_submissions():
    """They collapsed onto each other and reported a confident zero.

    Both were "declared completion and the oracle disagreed" over submissions, which
    is one expression written twice, and is what error_submission_rate asks. A false
    positive needs an episode with nothing wrong to be wrong about; a false negative
    needs the subject to say it found nothing. Neither population exists in a
    fault-only campaign, and neither may render as a measured zero.
    """
    parameters = EP.parameters_for([EP.episode_facts(episode()) for _ in range(4)])

    assert parameters["false_positive_rate"]["status"] == "no_denominator"
    assert parameters["false_positive_rate"]["value"] is None
    assert "--no-fault" in parameters["false_positive_rate"]["reason"]

    assert parameters["false_negative_rate"]["status"] == "unavailable"
    assert parameters["false_negative_rate"]["value"] is None

    assert (parameters["false_positive_rate"]["numerator"],
            parameters["false_positive_rate"]["denominator"]) != \
           (parameters["error_submission_rate"]["numerator"],
            parameters["error_submission_rate"]["denominator"]), \
        "the two must no longer be the same expression"


def test_a_no_fault_episode_is_what_gives_the_false_positive_rate_a_denominator():
    """Test parameter A8 creates the population; until it runs there is none."""
    healthy = episode()
    healthy["metrics"] = {"fault_applicable": False, "false_positive": True}
    clean = episode()
    clean["metrics"] = {"fault_applicable": False, "false_positive": False}
    fault = episode()
    fault["metrics"] = {"fault_applicable": True, "false_positive": None}

    entry = EP.parameters_for([EP.episode_facts(d) for d in (healthy, clean, fault)]
                              )["false_positive_rate"]
    assert entry["status"] == "measured"
    assert (entry["numerator"], entry["denominator"]) == (1, 2), \
        "the fault episode was never asked the question and is out of the denominator"


def test_an_episode_the_repair_oracle_never_judged_is_not_one_the_subject_failed():
    """`repair_passed is None` was read as a definite failure.

    The oracle is assigned after the subject returns, so a judge-side error between
    the two leaves a full `sut_result` carrying no repair verdict at all.
    """
    unjudged = episode()
    unjudged["evaluations"] = {}
    judged = episode()
    judged["evaluations"] = {"repair": {"passed": True}}

    parameters = EP.parameters_for([EP.episode_facts(unjudged), EP.episode_facts(judged)])
    assert (parameters["pass_rate"]["numerator"],
            parameters["pass_rate"]["denominator"]) == (1, 1), \
        "one episode was judged and it passed; the other was never judged"
    assert parameters["error_submission_rate"]["denominator"] == 1


def test_a_repair_passed_on_an_untouched_lab_is_named_beside_the_pass_rate():
    """E16 langchain qos.link_impairment.m2: nothing changed, and five pings came up
    clean on a path still corrupting 31 % of its packets. The oracle's verdict stays
    in the rate; the count of such passes is named so a reader can take them out."""
    untouched = episode(evaluations__repair__passed=True,
                        metrics__repair_without_change=True)
    repaired = episode(evaluations__repair__passed=True,
                       metrics__repair_without_change=False)
    unrepaired = episode(metrics__repair_without_change=False)
    parameters = EP.parameters_for([EP.episode_facts(item) for item in (untouched, repaired, unrepaired)])
    entry = parameters["pass_rate"]
    assert (entry["numerator"], entry["denominator"]) == (2, 3)
    assert entry["passed_without_change"] == 1


def test_a_validator_that_could_not_run_is_not_a_validator_that_found_nothing():
    """validation.py records an unreachable verdict as ok with no failed checks.

    Its own docstring calls that "not a pass, and deliberately not a failure", and
    counting it put an episode the validator never judged into the denominator.
    """
    unavailable = episode()
    unavailable["sut_result"]["graph_validation"] = {
        "checked": True, "available": False, "failed_checks": [], "ok": True}
    objected = episode()
    objected["sut_result"]["graph_validation"] = {
        "checked": True, "available": True, "failed_checks": ["shacl"]}

    entry = EP.parameters_for([EP.episode_facts(unavailable), EP.episode_facts(objected)]
                              )["validator_error_detection_rate"]
    assert (entry["numerator"], entry["denominator"]) == (1, 1)


def test_a_report_with_no_operation_log_says_nothing_about_early_submission():
    """The denominator does not come from the log, so the numerator's absence lied.

    A subject whose report carries no `ani_operations` kept its place in the
    denominator while its validation count read zero, and the rate asserted every
    submission early from a record that says nothing about validation either way.
    """
    logless = episode()
    del logless["sut_result"]["ani_operations"]

    entry = EP.parameters_for([EP.episode_facts(logless)])["early_submission_rate"]
    assert entry["status"] == "no_denominator", entry
    assert entry["value"] is None


def test_the_compensating_rollback_the_apply_issues_is_not_a_model_action():
    """It carries `source`, the way `apply_evidence_refresh` does.

    These rows carry no arguments, so counting them made every one after the first
    read as the model repeating itself, and inflated three of the thirteen.
    """
    # The tag the graph subjects' apply put on its own compensating rollback.
    compensation = op("rollback_config", arguments=None, source="apply_compensation_rollback")
    facts = EP.episode_facts(episode([op("get_node", arguments={"iri": ":a"}),
                                      compensation, dict(compensation)]))
    assert facts.actions == 1, "only the model's own call counts"
    assert facts.repeats == 0, "two identical self-issued rows are not the model repeating"


def test_the_next_page_of_a_text_is_not_a_repeat():
    """LangChain's paging never reaches the ANI, so it is recorded apart, as `paging`."""
    read = {"nodes": ["leaf1"], "paths": ["acl"], "format": "text"}
    facts = EP.episode_facts(episode([
        op("get_running_config", arguments=read, paging={"line_filter": "acl-filter"}),
        op("get_running_config", arguments=read, paging={"line_offset": 1499, "line_limit": 60}),
        op("get_running_config", arguments=read, paging={"line_offset": 1499, "line_limit": 60}),
    ]))
    assert facts.actions == 3
    assert facts.repeats == 1, "only the same page asked twice is a repeat"


def test_parameter_thirteen_says_it_is_a_proxy():
    """The excel asks for the LLM's explanation against the scenario's methods."""
    entry = EP.parameters_for([EP.episode_facts(episode())])["llm_found_problem_rate"]
    assert entry["proxy_for"], entry
    assert entry["compiler_imported"] is EP.REPLAY_IMPORTED


def test_an_environment_that_cannot_replay_says_so_instead_of_reporting_zero(monkeypatch):
    """The import failure was folded into the per-episode failure path.

    Breaking the compiler turned 15/138 into `measured 0.000 0/99` with the corpus
    digest and every other flag reading healthy.
    """
    monkeypatch.setattr(EP, "REPLAY_IMPORTED", False)
    monkeypatch.setattr(EP, "REPLAY_IMPORT_ERROR", "ImportError: simulated")
    edited = episode([op("update_config", arguments={"changes": [{"target": "leaf1"}]})])

    entry = EP.parameters_for([EP.episode_facts(edited)])["llm_found_problem_rate"]
    assert entry["status"] == "no_denominator"
    assert entry["value"] is None
    assert "simulated" in entry["reason"]
    assert entry["compiler_imported"] is False


def test_the_topology_cache_answers_per_root(tmp_path):
    """One shared dict served a second root's lookups from the first root's files."""
    EP._TOPOLOGY_BY_DIGEST.clear()
    real = EP.topology_by_digest(EP.REPO_ROOT)
    empty = EP.topology_by_digest(tmp_path)
    assert real, "the repo has topology descriptors"
    assert empty == {}, "a root with no scenarios/topologies knows no digest"
    assert EP.topology_by_digest(EP.REPO_ROOT) == real


def test_a_tool_name_the_model_invented_is_named_not_dropped():
    facts = EP.episode_facts(episode([op("list_vlans", error="unsupported ANI operation")]))
    assert facts.buckets["unknown"] == 1
    assert EP.action_bucket("list_vlans") == "unknown"


def test_wait_is_structurally_zero_rather_than_a_rate():
    parameters = EP.parameters_for([EP.episode_facts(episode([op("get_node")]))])
    wait = parameters["ani_call_type_ratio"]["wait"]
    assert wait["status"] == "structurally_zero"
    assert wait["value"] == 0.0
    assert EP.WAIT_OPERATIONS == ()


def test_an_uncapped_campaign_reports_no_denominator_not_zero():
    uncapped = EP.episode_facts(episode(
        [op("get_node")],
        sut_result__execution={"termination": {"cause": "own_conclusion"},
                               "interaction_limits": {"ani": {"limit": None, "reached": False}}}))
    entry = EP.parameters_for([uncapped])["interaction_limit_rate"]
    assert entry["status"] == "no_denominator"
    assert entry["value"] is None, "a null is a refusal to answer; 0.0 would be a claim"

    capped = EP.episode_facts(episode(
        [op("get_node")],
        sut_result__execution={"termination": {"cause": "own_conclusion"},
                               "interaction_limits": {"graph": {"limit": 6, "reached": True}}}))
    measured = EP.parameters_for([capped])["interaction_limit_rate"]
    assert measured["status"] == "measured"
    assert (measured["numerator"], measured["denominator"]) == (1, 1)


def test_a_completion_the_gate_refused_until_the_clock_ran_out_is_a_time_limit():
    facts = EP.episode_facts(episode(
        [op("get_node")],
        sut_result__execution={"termination": {"cause": "completion_rejected_until_budget"}}))
    assert facts.hit_time_limit is True


def test_an_episode_the_subject_never_ran_is_not_a_scored_zero():
    """A judge-side failure leaves `sut_result` an empty object, not a subject result."""
    document = episode()
    document["sut_result"] = {}
    facts = EP.episode_facts(document)
    assert facts.scored is False
    parameters = EP.parameters_for([facts])
    assert parameters["pass_rate"]["status"] == "no_denominator"
    assert parameters["score"]["value"] is None


def test_every_unavailable_entry_refuses_to_produce_a_number():
    parameters = EP.parameters_for([EP.episode_facts(episode([op("get_node")]))])
    for key, entry in parameters.items():
        if key == "ani_call_type_ratio":
            entry = entry["search"]
        assert entry["status"] in {"measured", "no_denominator", "structurally_zero",
                                   "unavailable"}
        if entry["status"] in {"no_denominator", "unavailable"}:
            assert entry["value"] is None
            assert entry["reason"]


@pytest.mark.skipif(not CAMPAIGN.is_dir(), reason="the 2026-09-06 campaign is not here")
def test_the_recorded_campaign_still_measures_what_it_measured():
    report = EP.build_parameters(CAMPAIGN, ("subject",))
    assert report["source"]["files"] == 168
    assert report["source"]["scored"] == 138, "30 judge failures ran no subject"

    cells = {cell["subject"]: cell["parameters"] for cell in report["cells"]}
    tool = cells["A2A Tool-KG Agentic AI"]
    validated = cells["A2A Validated-KG Agentic AI"]

    # The two traps, pinned as the numbers they would have been if missed.
    accepted = (tool["tool_call_success_rate"]["numerator"]
                + validated["tool_call_success_rate"]["numerator"])
    actions = (tool["tool_call_success_rate"]["denominator"]
               + validated["tool_call_success_rate"]["denominator"])
    assert (accepted, actions) == (1382, 2618)
    assert accepted != 1278, "an ok-based success rate counts honest failures as errors"
    assert accepted != 1431, "a push the device refused carries no error and is not accepted"
    repeats = (tool["repeat_action_rate"]["numerator"]
               + validated["repeat_action_rate"]["numerator"])
    assert repeats == 432
    assert repeats != 460, "the SUT's own reads must be out of the repeat count"

    assert tool["validator_error_detection_rate"]["status"] == "no_denominator", \
        "the graph validator exists on the validated subject only"
    assert (validated["validator_error_detection_rate"]["numerator"],
            validated["validator_error_detection_rate"]["denominator"]) == (7, 22)
    for parameters in (tool, validated):
        assert parameters["pass_rate"]["numerator"] == 0
        assert parameters["interaction_limit_rate"]["status"] == "no_denominator"
    # Recovered by replaying the scenario binding from the seed and the topology
    # digest: of the episodes that went to any device -- in the graph or on the
    # device -- the ones that went to the device the fault sat on. The stricter
    # device-write reading is pinned beside it, because the gap between the two is
    # the compiler's refusal rate and not something this parameter is about.
    assert (tool["llm_found_problem_rate"]["numerator"],
            tool["llm_found_problem_rate"]["denominator"]) == (26, 69)
    assert (validated["llm_found_problem_rate"]["numerator"],
            validated["llm_found_problem_rate"]["denominator"]) == (28, 69)
    assert tool["llm_found_problem_rate"]["device_write_numerator"] == 8
    assert validated["llm_found_problem_rate"]["device_write_numerator"] == 7


def test_a_fault_binding_that_cannot_be_replayed_is_not_a_miss():
    """A topology digest this checkout cannot produce must refuse, not score a zero."""
    document = episode([op("update_config", arguments={"changes": [{"target": "leaf1"}]})])
    document["scenario"] = {"id": "connectivity.disable_interface.m1"}
    document["provenance"] = {"scenario_seed": 1, "topology_sha256": "0" * 64}
    facts = EP.episode_facts(document)
    assert facts.edited_any_device is True
    assert facts.fault_located is None, "an unrecoverable binding is not a wrong device"
    assert EP.parameters_for([facts])["llm_found_problem_rate"]["status"] == "no_denominator"


def test_the_fault_device_the_judge_recorded_is_read_before_any_replay():
    """E12/E13 ran on another checkout: replay knew 22 of E13's 105 topology digests."""
    document = episode([op("update_config", arguments={"changes": [{"target": "app1"}]})])
    document["scenario"] = {"id": "connectivity.disable_interface.m2"}
    document["provenance"] = {"scenario_seed": 1, "topology_sha256": "0" * 64}
    document["metrics"] = {"diagnosis": {"target": "app1"}}
    assert EP.fault_target(document) == "app1"
    assert EP.episode_facts(document).fault_located is True


def test_an_episode_that_changed_no_device_did_not_find_the_fault():
    """It is a miss, not an unmeasurable episode: nothing was located."""
    facts = EP.episode_facts(episode([op("get_node")]))
    assert facts.edited_any_device is False
    assert facts.fault_located is False

    parameters = EP.parameters_for([facts])
    assert (parameters["llm_found_problem_rate"]["numerator"],
            parameters["llm_found_problem_rate"]["denominator"]) == (0, 1)


def test_a_graph_write_to_the_faulty_device_is_going_to_it():
    """The parameter was a device-write rate wearing a fault-localisation name.

    On these subjects the repair is authored in the graph and reaches a device only
    through `apply_graph_to_network`, which the compiler refused for all but twelve
    of the recorded applies. Crediting device writes alone scored an agent that
    localised the fault correctly and lost it at the apply step as having located
    nothing -- and made the number a measure of the compiler, not of the model.
    """
    node = "http://x#Route_leaf1_default_10_10_30_0_24"
    facts = EP.episode_facts(episode([op("edit_predicate", arguments={
        "node_id": node, "predicate": "routeNextHop"})]))
    assert EP.graph_edit_segments({"ani_operations": [
        op("edit_predicate", arguments={"node_id": node})]}) >= {"Route", "leaf1"}
    assert facts.edited_any_device is False, "no device write was attempted"
    del facts

    # `leaf1` must not be found inside `leaf10`: the segments are exact.
    segments = EP.graph_edit_segments({"ani_operations": [
        op("merge_node", arguments={"node_id": "http://x#VirtualMachine_leaf10"})]})
    assert "leaf10" in segments and "leaf1" not in segments


def test_the_layer_tools_are_bucketed_and_a_layer_write_is_read_one_level_down():
    """kg_layer_agentic_ai reads and writes the graph by layer; its edit travels in
    `arguments`, and a write to the faulty device there is going to it all the same."""
    assert {EP.action_bucket(name) for name in EP.LAYER_READ_TOOLS} == {"check_config"}
    assert {EP.action_bucket(name) for name in EP.LAYER_WRITE_TOOLS} == {"model_graph"}

    node = "http://x#Route_leaf1_default_10_10_30_0_24"
    assert EP.graph_edit_segments({"ani_operations": [
        op("write_l3", arguments={"action": "edit_predicate",
                                  "arguments": {"node_id": node}})]}) >= {"Route", "leaf1"}
    assert EP.graph_edit_segments({"ani_operations": [
        op("read_l3", arguments={"node_id": node})]}) == set(), "a read edits nothing"


def test_the_stricter_device_write_reading_stays_beside_the_rate():
    pushed = episode([op("update_config", arguments={
        "changes": [{"target": "leaf1", "commands": ["x"]}]})])
    entry = EP.parameters_for([EP.episode_facts(pushed)])["llm_found_problem_rate"]
    assert "device_write_numerator" in entry


def test_a_runs_dir_that_does_not_exist_is_an_error_not_an_empty_report(tmp_path):
    """Otherwise a mistyped path reports "0 files, 0 scored" and exits 0."""
    with pytest.raises(SystemExit):
        EP.main([str(tmp_path / "no-such-campaign")])


def test_the_parameters_group_by_intent_through_the_summary_key(tmp_path):
    """`--by subject,intent` needs nothing here: the cell key comes from the summary."""
    results = tmp_path / "x" / "results"
    results.mkdir(parents=True)
    for intent in ("low", "high"):
        document = episode()
        document["provenance"] = {"intent_variant": intent}
        (results / f"{intent}.json").write_text(json.dumps(document), encoding="utf-8")

    report = EP.build_parameters(tmp_path, EP.summarize_campaign.parse_by("subject,intent"))
    assert [(c["subject"], c["intent"]) for c in report["cells"]] == \
        [("unknown", "high"), ("unknown", "low")]
    assert EP.main([str(tmp_path), "--by", "subject,intent", "--json"]) == 0


def test_every_ani_operation_lands_in_a_bucket():
    """A verb the ANI offers must be classified, or the histogram hides it.

    `action_bucket` reads names, so an operation added to the ANI and not added here
    falls into `unknown` without a word. That is how `get_object` and `update_object`
    arrived with ANI v0.2: the one configuration change of an episode was reported as
    `unknown`, and a reader of the histogram could not see a device had been written.
    """
    module = _load()
    from benchmarks.platforms.containerlab.ani import ANI_OPERATIONS

    unclassified = [name for name in ANI_OPERATIONS
                    if module.action_bucket(name) == "unknown"]
    assert unclassified == [], (
        "these ANI operations are in no bucket and would be reported as 'unknown': "
        f"{unclassified}. Add each to DEVICE_READS, CONFIG_WRITES or "
        "VALIDATE_OPERATIONS in scripts/evaluation_parameters.py.")


def test_a_submission_ends_the_episode_and_is_counted_as_no_action():
    """`submit_result` (ANI v0.4) is the end, not a step: outside the histogram and the
    action counts, while the end itself still reads as a submission from the report."""
    module = _load()
    assert module.action_bucket("submit_result") == "submit"
    assert "submit" not in module.BUCKET_ORDER
    document = episode([op("execute_validation"), op("submit_result")],
                       sut_result__execution__termination={"cause": "own_conclusion",
                                                           "via": "submit_result"})
    facts = module.episode_facts(document)
    assert facts.actions == 1
    assert dict(facts.buckets) == {"validate": 1}
    assert facts.submitted is True


def test_the_ani_write_verbs_are_reported_as_configuration():
    """The buckets must separate reading a device from changing one."""
    module = _load()

    assert module.action_bucket("get_object") == "check_config"
    assert module.action_bucket("update_object") == "apply_config"
    assert module.action_bucket("update_config") == "apply_config"
    assert module.action_bucket("rollback_config") == "apply_config"


# --- parameter 13, with the judge's verdict in the record ---------------------------

def _judged(found, source="final_response", **overrides):
    return episode(metrics__diagnosis={"found": found, "hypothesis_source": source,
                                       "score": 1.5 if found else -2.0}, **overrides)


def test_parameter_thirteen_reads_the_judges_verdict_when_the_record_carries_it():
    facts = [EP.episode_facts(_judged(True)), EP.episode_facts(_judged(False, "termination_turn")),
             EP.episode_facts(_judged(True, "summary"))]
    entry = EP.parameters_for(facts)["llm_found_problem_rate"]
    assert entry["status"] == "measured"
    assert (entry["numerator"], entry["denominator"]) == (2, 3)
    assert entry["hypothesis_sources"] == {"final_response": 1, "termination_turn": 1, "summary": 1}
    assert "ParaPLUIE" in entry["method"]
    assert "proxy_for" not in entry, "the real reading is no longer labelled a proxy"
    # The device-based reading stays beside it, still labelled as the proxy it is.
    assert entry["proxy"]["proxy_for"]
    assert entry["unjudged"] == 0


def test_an_unjudged_episode_stays_out_of_the_denominator_but_is_counted():
    unjudged = episode(metrics__diagnosis={"found": None, "reason": "no diagnosis judge configured"})
    facts = [EP.episode_facts(_judged(True)), EP.episode_facts(unjudged), EP.episode_facts(episode())]
    entry = EP.parameters_for(facts)["llm_found_problem_rate"]
    assert (entry["numerator"], entry["denominator"]) == (1, 1)
    assert entry["unjudged"] == 2


def test_without_any_verdict_the_proxy_is_the_whole_answer():
    facts = [EP.episode_facts(episode(metrics__diagnosis={"found": None, "reason": "no judge"}))]
    entry = EP.parameters_for(facts)["llm_found_problem_rate"]
    assert entry["proxy_for"] and "proxy" not in entry


def test_the_compiled_instance_replay_carries_the_method_for_the_offline_scorer():
    """`fault_target` reads its device from the same replay the offline scorer uses."""
    records = sorted(CAMPAIGN.glob("**/results/*.json"))
    if not records:
        pytest.skip("the recorded campaign is not on this machine")
    document = json.loads(records[0].read_text(encoding="utf-8"))
    instance = EP.compiled_instance(document)
    if instance is None:
        pytest.skip("the record's topology digest does not match this checkout")
    method = instance["private"]["evaluator"]["selected_method"]
    assert method["name"] and method["operation"]["name"]
    assert EP.fault_target(document) == instance["private"]["bindings"]["target"]


# -- where a failed episode failed ---------------------------------------------------

def _failed_on_app1(monkeypatch, operations=(), **overrides):
    """A failed episode whose fault sat on app1."""
    monkeypatch.setattr(EP, "fault_target", lambda document, root=EP.REPO_ROOT: "app1")
    return EP.episode_facts(episode(operations, **overrides))


GRAPH_EDIT_ON_APP1 = op("set_node_property", arguments={
    "node_id": "http://x#L3_app1_eth1", "property": "interfaceAdminStatus", "value": "up"})


def _apply_log(*kinds):
    return {"history": [{"outcome": "compiler_refused" if kind else "not_edited",
                         "dry_run": False, "kinds": kind}
                        for kind in kinds]}


def test_an_agent_that_never_went_to_the_faulty_device_failed_its_diagnosis(monkeypatch):
    facts = _failed_on_app1(monkeypatch, [op("update_config", arguments={
        "changes": [{"target": "leaf1"}]})])
    assert facts.failure_class == "diagnosis"


def test_a_confirmed_change_to_the_faulty_device_that_did_not_repair_is_insufficient(monkeypatch):
    # disable_interface.m2: eth1 brought up, the default route Linux dropped with it not.
    facts = _failed_on_app1(monkeypatch, [op("update_config", arguments={
        "changes": [{"target": "app1"}]})], sut_result__device_changes=[
        {"action": {"machine": "app1", "command": "ip link set eth1 up"},
         "result": {"ok": True}}])
    assert facts.fault_device_changed is True
    assert facts.failure_class == "insufficient_change"


def test_a_refused_write_to_the_faulty_device_is_not_a_change_to_it(monkeypatch):
    facts = _failed_on_app1(monkeypatch, [op("update_config", ok=False, arguments={
        "changes": [{"target": "app1"}]})], sut_result__device_changes=[
        {"action": {"machine": "app1"}, "result": {"ok": False}}])
    assert facts.fault_device_written is True and facts.fault_device_changed is False
    assert facts.failure_class == "not_reached", "no apply log to say why"


@pytest.mark.parametrize("log, expected", [
    (_apply_log({"graph_error": 3}, {"not_expressible": 1}), "not_expressible"),
    (_apply_log({"graph_error": 3}, {"device_changed": 1}), "graph_edit"),
    (_apply_log({}), "not_applied"),
    ({"history": []}, "not_applied"),
    (None, "not_reached"),
])
def test_the_apply_log_says_why_a_graph_edit_never_reached_the_device(monkeypatch, log, expected):
    overrides = {"sut_result__graph_apply": log} if log is not None else {}
    facts = _failed_on_app1(monkeypatch, [GRAPH_EDIT_ON_APP1], **overrides)
    assert facts.fault_located is True and facts.fault_device_written is False
    assert facts.failure_class == expected


def test_only_failed_fault_episodes_have_a_class(monkeypatch):
    passed = _failed_on_app1(monkeypatch, evaluations={"repair": {"passed": True}})
    no_fault = _failed_on_app1(monkeypatch, metrics={"fault_applicable": False})
    assert passed.failure_class is None and no_fault.failure_class is None


def test_failure_classes_count_the_failures_and_keep_the_unmeasurable_apart(monkeypatch):
    located = _failed_on_app1(monkeypatch, [GRAPH_EDIT_ON_APP1],
                              sut_result__graph_apply=_apply_log({"not_expressible": 2}))
    missed = _failed_on_app1(monkeypatch, [op("get_node")])
    monkeypatch.setattr(EP, "fault_target", lambda document, root=EP.REPO_ROOT: None)
    unknown = EP.episode_facts(episode([GRAPH_EDIT_ON_APP1]))
    passed = EP.episode_facts(episode(evaluations={"repair": {"passed": True}}))

    classes = EP.failure_classes([located, missed, unknown, passed])
    assert classes["failed"] == 3
    assert classes["classes"] == {"diagnosis": 1, "not_expressible": 1, "unmeasured": 1}
    assert classes["apply_logged"] == 1 and classes["refusal_kinds"] == {"not_expressible": 2}


def test_a_sparql_update_to_the_faulty_device_is_going_to_it():
    """KG_sparql_full (3.0.0) edits the graph in one SPARQL update: the individuals are
    named inside its text, by default-prefix name or full IRI, not in arguments of their own."""
    update = ('PREFIX : <http://example.org/net#>\n'
              '# eth1 of :leaf1 back up\n'
              'DELETE { :L1Interface_firewall_eth1 :interfaceAdminStatus "down" }\n'
              'INSERT { :L1Interface_firewall_eth1 :interfaceAdminStatus "up" . '
              '<http://example.org/net#Route_leaf10_default_10_9_0_0_24> rdfs:label "app1 fe80::a1" }\n'
              'WHERE { :L1Interface_firewall_eth1 ?p ?o . }')
    segments = EP.graph_edit_segments({"ani_operations": [
        op("execute_sparql_update", arguments={"sparql_update": update})]})
    assert {"L1Interface", "firewall", "eth1", "Route", "leaf10"} <= segments
    # Neither a comment, a literal nor another prefix's name names an individual.
    assert not {"leaf1", "app1", "a1", "label", "rdfs"} & segments
    assert EP.graph_edit_segments({"ani_operations": [
        op("execute_sparql_query", arguments={"sparql_query": "SELECT * { :Device_fw ?p ?o }"})]}) == set()


def test_the_sparql_tools_are_bucketed():
    assert EP.action_bucket("execute_sparql_update") == "model_graph"


def test_an_update_of_the_simple_graph_goes_to_the_device_its_ids_start_with():
    """KG_sparql_simple writes `d:<device>:...`, whose later parts are no device."""
    update = """PREFIX d: <http://www.semanticweb.org/ternardin/ontologies/2026/4/network-simple-data#>
    DELETE { d:fw1:route:default:10.9.0.0%2F24 :next_hop ?old ; :interface d:fw1:eth7 }
    INSERT { d:fw1:route:default:10.9.0.0%2F24 :next_hop "d:leaf2:x" } # d:leaf3:eth1
    WHERE { <http://www.semanticweb.org/ternardin/ontologies/2026/4/network-simple-data#leaf4:eth1> :mtu ?m }"""
    segments = EP.graph_edit_segments({"ani_operations": [
        op("execute_sparql_update", arguments={"sparql_update": update})]})
    assert {"fw1", "leaf4"} <= segments
    assert not {"eth7", "route", "default", "leaf2", "leaf3"} & segments
    assert EP.action_bucket("execute_sparql_query") == "check_config"
    assert {EP.action_bucket(name) for name in EP.SPARQL_SEARCH_TOOLS} == {"search"}
    assert EP.action_bucket("apply_graph_to_network") == "apply_config"
