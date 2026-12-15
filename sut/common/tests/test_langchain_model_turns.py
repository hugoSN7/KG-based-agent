"""The baseline measures its model turns like the shared loop does."""
from __future__ import annotations

from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, LLMResult

from sut.common.langchain.baseline_agent import RunUsageCallback


def _response(names: list[str], reasoning: str = "") -> LLMResult:
    message = AIMessage(
        content="hello",
        tool_calls=[{"name": name, "args": {}, "id": f"call-{index}"} for index, name in enumerate(names)],
        additional_kwargs={"reasoning_content": reasoning} if reasoning else {},
    )
    return LLMResult(generations=[[ChatGeneration(message=message)]])


def test_turns_are_measured_and_their_operations_attributed():
    operations: list[int] = []
    callback = RunUsageCallback(None, operations=lambda: len(operations))
    callback.on_llm_start({}, ["prompt 1"])
    callback.on_llm_end(_response(["get_state", "update_config"], reasoning="think"))
    operations += [1, 2]                    # both calls ran through the ANI
    callback.on_llm_start({}, ["prompt 2"])
    callback.on_llm_end(_response([]))
    snapshot = callback.snapshot()
    turns = snapshot["model_turns"]
    assert [turn["turn"] for turn in turns] == [1, 2]
    assert turns[0]["tool_calls"] == ["get_state", "update_config"]
    assert turns[0]["operations"] == [1, 2]
    assert turns[0]["kind"] == "tool_calls" and turns[0]["reasoning_chars"] == 5 and turns[0]["content_chars"] == 5
    assert turns[1]["kind"] == "text" and turns[1]["operations"] == [] and turns[1]["tool_calls"] == []
    assert all(isinstance(turn["seconds"], float) and turn["seconds"] >= 0.0 for turn in turns)
    assert snapshot["model_seconds"] == round(sum(turn["seconds"] for turn in turns), 3)
    assert snapshot["llm_calls"] == 2


def test_turns_record_the_provider_finish_reason():
    callback = RunUsageCallback(None)
    for finish_reason in ("length", None):
        response = _response([])
        if finish_reason:
            response.generations[0][0].generation_info = {"finish_reason": finish_reason, "logprobs": None}
        callback.on_llm_start({}, ["prompt"])
        callback.on_llm_end(response)
    # A chat model that reports it on the message rather than the generation.
    message = AIMessage(content="hello", response_metadata={"finish_reason": "stop"})
    callback.on_llm_start({}, ["prompt"])
    callback.on_llm_end(LLMResult(generations=[[ChatGeneration(message=message)]]))
    assert [turn["finish_reason"] for turn in callback.snapshot()["model_turns"]] == ["length", None, "stop"]


def test_a_call_refused_before_the_ani_leaves_no_operation_on_the_turn():
    operations: list[int] = []
    callback = RunUsageCallback(None, operations=lambda: len(operations))
    callback.on_llm_start({}, ["prompt"])
    callback.on_llm_end(_response(["update_config", "update_config"]))
    operations.append(1)                    # the repeat was refused before the ANI
    snapshot = callback.snapshot()
    assert snapshot["model_turns"][0]["tool_calls"] == ["update_config", "update_config"]
    assert snapshot["model_turns"][0]["operations"] == [1]
    # A second snapshot does not attribute the same operations twice.
    assert callback.snapshot()["model_turns"][0]["operations"] == [1]


def test_without_a_counter_the_turns_are_still_measured():
    callback = RunUsageCallback(None)
    callback.on_llm_start({}, ["prompt"])
    callback.on_llm_end(_response(["get_topology"]))
    snapshot = callback.snapshot()
    assert snapshot["model_turns"][0]["operations"] == [] and snapshot["model_turns"][0]["seconds"] >= 0.0


def test_turns_record_the_providers_reasoning_token_count():
    """The count stands where the words are withheld, and no count is not a count of zero."""
    def response(reasoning_tokens: int | None) -> LLMResult:
        usage = {"input_tokens": 10, "output_tokens": 20, "total_tokens": 30}
        if reasoning_tokens is not None:
            usage["output_token_details"] = {"reasoning": reasoning_tokens}
        message = AIMessage(content="hello", usage_metadata=usage)
        return LLMResult(generations=[[ChatGeneration(message=message)]])

    callback = RunUsageCallback(None)
    for count in (296, 0, None):
        callback.on_llm_start({}, ["prompt"])
        callback.on_llm_end(response(count))
    turns = callback.snapshot()["model_turns"]
    assert [turn["reasoning_tokens"] for turn in turns] == [296, 0, None]
    assert all(turn["reasoning_chars"] == 0 for turn in turns)
