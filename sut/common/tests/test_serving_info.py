"""What a subject records of its model endpoint's /models answer."""
from sut.common import serving_info

LISTING = {"data": [
    {"id": "openai/gpt-4o-mini", "context_length": 128000},
    {"id": "qwen/qwen3.8-27b", "context_length": 262144},
    {"id": "anthropic/claude-sonnet-4.5"},
    {"id": "Qwen/Qwen3-235B-A22B"},
]}


def _answering(monkeypatch, payload):
    asked = []
    monkeypatch.setattr(serving_info, "_get_json", lambda url: asked.append(url) or payload)
    return asked


def test_openrouters_catalogue_is_narrowed_to_the_qwen_models(monkeypatch):
    asked = _answering(monkeypatch, LISTING)
    assert serving_info._from_models("https://openrouter.ai/api/v1") == {
        "served_model_names": ["qwen/qwen3.8-27b", "Qwen/Qwen3-235B-A22B"]}
    assert asked == ["https://openrouter.ai/api/v1/models"]


def test_openrouter_without_a_qwen_model_records_no_names(monkeypatch):
    _answering(monkeypatch, {"data": [{"id": "openai/gpt-4o-mini"}]})
    assert serving_info._from_models("https://openrouter.ai/api/v1") == {}


def test_any_other_endpoint_keeps_every_model_it_serves(monkeypatch):
    _answering(monkeypatch, {"data": [
        {"id": "fr-gpt-5.4", "owned_by": "litellm"}, {"id": "gpt-4o-mini"}]})
    assert serving_info._from_models("http://127.0.0.1:4000/v1") == {
        "owned_by": "litellm", "served_model_names": ["fr-gpt-5.4", "gpt-4o-mini"]}


def test_only_openrouters_own_host_is_narrowed():
    assert serving_info._is_openrouter("https://openrouter.ai/api/v1")
    assert not serving_info._is_openrouter("http://proxy.local/openrouter.ai/v1")
    assert not serving_info._is_openrouter("https://notopenrouter.ai/api/v1")
