"""The endpoint store: what it keeps, what it never hands out."""
import json
import stat

import httpx
import pytest

from fastapi.testclient import TestClient

from webui import endpoints
from webui.app import app
from webui.endpoints import (
    OPENAI_API_BASE, OPENROUTER_API_BASE, Endpoint, ModelListUnavailable, ModelNotServed, credentials,
    delete, identifier, load, openai_endpoint, openai_models, openrouter_endpoint, openrouter_models, probe_model,
    put, save, served_name,
)

PROXY = Endpoint(id="proxy", name="Internal proxy", api_base="http://127.0.0.1:4000/v1",
                 models=("openai/gpt-5.4", "openai/gpt-4o-mini"), api_key="secret-key")


def test_an_endpoint_survives_a_round_trip(tmp_path):
    store = tmp_path / "models.json"
    save([PROXY], store)
    assert load(store) == [PROXY]


def test_the_file_is_readable_by_its_owner_alone(tmp_path):
    store = tmp_path / "models.json"
    save([PROXY], store)
    assert stat.S_IMODE(store.stat().st_mode) == 0o600
    # The key is on disk, which is the point of the file; nothing else may read it.
    assert "secret-key" in store.read_text(encoding="utf-8")


def test_what_the_browser_receives_says_a_key_is_set_but_never_which():
    public = PROXY.public()
    assert public["has_key"] is True
    assert "secret-key" not in json.dumps(public)
    assert "api_key" not in public


def test_editing_an_endpoint_keeps_the_key_it_did_not_resend(tmp_path):
    store = tmp_path / "models.json"
    put(PROXY, store)
    put(Endpoint(id="proxy", name="Renamed", api_base=PROXY.api_base,
                 models=PROXY.models, api_key=None), store)
    stored = load(store)[0]
    assert stored.name == "Renamed"
    assert stored.api_key == "secret-key"


def test_an_empty_key_clears_the_stored_one(tmp_path):
    store = tmp_path / "models.json"
    put(PROXY, store)
    put(Endpoint(id="proxy", name=PROXY.name, api_base=PROXY.api_base,
                 models=PROXY.models, api_key=""), store)
    assert load(store)[0].api_key is None


def test_a_model_finds_the_endpoint_that_serves_it(tmp_path):
    store = tmp_path / "models.json"
    put(PROXY, store)
    assert credentials("openai/gpt-5.4", store).id == "proxy"
    assert credentials("openai/gpt-4o-mini", store).api_key == "secret-key"
    assert credentials("something/unregistered", store) is None


def test_deleting_says_whether_there_was_anything_to_delete(tmp_path):
    store = tmp_path / "models.json"
    put(PROXY, store)
    assert delete("proxy", store)
    assert not delete("proxy", store)
    assert load(store) == []


def test_a_name_becomes_a_usable_identifier():
    assert identifier("Internal LiteLLM proxy") == "internal-litellm-proxy"
    assert identifier("  !!  ") == "endpoint"


def _answering(status=200, error=None):
    def handler(request):
        assert request.url.path == "/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer secret-key"
        model = json.loads(request.content)["model"]
        if status != 200:
            return httpx.Response(status, json={"error": {"message": error}})
        return httpx.Response(200, json={"model": model, "choices": []})
    return httpx.MockTransport(handler)


def test_a_model_that_answers_is_named_as_the_endpoint_receives_it():
    line = probe_model("openai/gpt-5.4", PROXY, transport=_answering())
    assert line == "model openai/gpt-5.4: Internal proxy answers as 'gpt-5.4'"


def test_a_refused_model_stops_the_run_with_the_endpoints_reason():
    denied = "key not allowed to access model. This key can only access models=['fr-gpt-5.4']"
    with pytest.raises(ModelNotServed) as caught:
        probe_model("openai/gpt-5.4", PROXY, transport=_answering(403, denied))
    assert "'gpt-5.4'" in str(caught.value)
    assert denied in str(caught.value)


@pytest.mark.parametrize("status", [429, 500, 503])
def test_an_endpoint_that_cannot_answer_now_proves_nothing_and_does_not_stop_the_run(status):
    line = probe_model("openai/gpt-5.4", PROXY, transport=_answering(status, "busy"))
    assert line.startswith("model openai/gpt-5.4: not checked")


# --- OpenAI's own API: no URL to type, models chosen from those the key can use ---

def test_an_openai_endpoint_has_openais_url_and_litellms_prefix():
    entry = openai_endpoint("openai", "OpenAI", ("gpt-5.4", "openai/gpt-4o-mini", "gpt-5.4"), "sk-test")
    assert entry.provider == "openai"
    assert entry.api_base == OPENAI_API_BASE
    # Typed with or without the prefix, a model is stored once, as the launcher offers it.
    assert entry.models == ("openai/gpt-5.4", "openai/gpt-4o-mini")
    assert entry.public()["provider"] == "openai"


def test_an_entry_stored_before_the_type_existed_is_a_compatible_endpoint(tmp_path):
    store = tmp_path / "models.json"
    store.write_text(json.dumps({"endpoints": [
        {"id": "proxy", "name": "Proxy", "api_base": "http://127.0.0.1:4000/v1", "models": ["m"]}]}))
    assert load(store)[0].provider == "custom"


def test_the_type_survives_a_round_trip(tmp_path):
    store = tmp_path / "models.json"
    entry = openai_endpoint("openai", "OpenAI", ("gpt-5.4",), "sk-test")
    save([entry, PROXY], store)
    assert load(store) == [entry, PROXY]


def _listing(status=200, ids=()):
    def handler(request):
        assert str(request.url) == f"{OPENAI_API_BASE}/models"
        assert request.headers["authorization"] == "Bearer sk-test"
        if status != 200:
            return httpx.Response(status, json={"error": {"message": "Incorrect API key provided"}})
        return httpx.Response(200, json={"object": "list", "data": [{"id": name} for name in ids]})
    return httpx.MockTransport(handler)


def test_the_models_of_a_key_are_its_chat_models_sorted():
    listed = ["text-embedding-3-small", "gpt-4o-mini", "whisper-1", "o3-mini", "gpt-5.4", "dall-e-3",
              "gpt-4o-mini-tts", "gpt-4o-realtime-preview", "omni-moderation-latest", "gpt-image-1",
              "babbage-002", "gpt-3.5-turbo-instruct", "chatgpt-4o-latest", "tts-1"]
    assert openai_models("sk-test", transport=_listing(ids=listed)) == [
        "chatgpt-4o-latest", "gpt-4o-mini", "gpt-5.4", "o3-mini"]


def test_a_refused_key_says_so_with_openais_reason():
    with pytest.raises(ModelListUnavailable) as caught:
        openai_models("sk-test", transport=_listing(status=401))
    assert "HTTP 401" in str(caught.value)
    assert "Incorrect API key provided" in str(caught.value)


@pytest.fixture
def store(tmp_path, monkeypatch):
    path = tmp_path / "models.json"
    monkeypatch.setattr(endpoints, "STORE", path)
    return path


def test_the_page_saves_an_openai_endpoint_without_a_url(store):
    client = TestClient(app)
    answer = client.put("/api/endpoints", json={
        "provider": "openai", "name": "", "models": ["gpt-5.4"], "api_key": "sk-test"})
    assert answer.status_code == 200, answer.text
    public = answer.json()
    assert public == {"id": "openai", "name": "OpenAI", "provider": "openai", "api_base": OPENAI_API_BASE,
                      "models": ["openai/gpt-5.4"], "thinking": {}, "has_key": True}
    assert "sk-test" not in answer.text
    assert credentials("openai/gpt-5.4", store).api_key == "sk-test"


def test_an_openai_endpoint_without_a_key_is_refused(store):
    client = TestClient(app)
    answer = client.put("/api/endpoints", json={"provider": "openai", "models": ["gpt-5.4"]})
    assert answer.status_code == 400
    assert "API key" in answer.json()["detail"]
    assert not store.exists()


def test_editing_an_openai_endpoint_keeps_its_key_and_its_url(store):
    client = TestClient(app)
    client.put("/api/endpoints", json={"provider": "openai", "models": ["gpt-5.4"], "api_key": "sk-test"})
    answer = client.put("/api/endpoints", json={
        "id": "openai", "provider": "openai", "name": "OpenAI", "api_base": "http://elsewhere/v1",
        "models": ["gpt-5.4", "gpt-4o-mini"]})
    assert answer.status_code == 200, answer.text
    stored = load(store)[0]
    assert stored.api_key == "sk-test"
    assert stored.api_base == OPENAI_API_BASE
    assert stored.models == ("openai/gpt-5.4", "openai/gpt-4o-mini")


def test_a_compatible_endpoint_still_needs_its_url(store):
    client = TestClient(app)
    answer = client.put("/api/endpoints", json={"name": "Proxy", "models": ["m"]})
    assert answer.status_code == 400
    assert "base URL" in answer.json()["detail"]


def test_the_page_lists_a_stored_keys_models_without_receiving_the_key(store, monkeypatch):
    seen = []
    monkeypatch.setattr(endpoints, "openai_models", lambda key: seen.append(key) or ["gpt-5.4"])
    save([openai_endpoint("openai", "OpenAI", (), "sk-test")], store)
    client = TestClient(app)
    answer = client.post("/api/openai/models", json={"id": "openai"})
    assert answer.status_code == 200, answer.text
    assert answer.json() == {"models": ["gpt-5.4"]}
    assert seen == ["sk-test"]
    assert "sk-test" not in answer.text


def test_listing_models_needs_a_key_and_reports_openais_refusal(store, monkeypatch):
    client = TestClient(app)
    assert client.post("/api/openai/models", json={}).status_code == 400

    def refuse(key):
        raise ModelListUnavailable("OpenAI refused the key: HTTP 401 Incorrect API key provided")
    monkeypatch.setattr(endpoints, "openai_models", refuse)
    answer = client.post("/api/openai/models", json={"api_key": "sk-wrong"})
    assert answer.status_code == 502
    assert "HTTP 401" in answer.json()["detail"]
    assert "sk-wrong" not in answer.text


# --- OpenRouter: one model, given by its id and its key alone ---

def test_an_openrouter_entry_has_openrouters_url_and_litellms_prefix():
    entry = openrouter_endpoint("openrouter-x", "anthropic/claude-sonnet-4.5", "sk-or-test",
                                {"anthropic/claude-sonnet-4.5": {"enable_thinking": True, "thinking_effort": "low"}})
    assert entry.provider == "openrouter"
    assert entry.name == "OpenRouter"
    assert entry.api_base == OPENROUTER_API_BASE
    assert entry.models == ("openrouter/anthropic/claude-sonnet-4.5",)
    # The thinking settings follow the model under the name it is stored as.
    assert entry.thinking == {"openrouter/anthropic/claude-sonnet-4.5":
                              {"enable_thinking": True, "thinking_effort": "low"}}
    # Typed with its prefix, it is not prefixed twice.
    assert openrouter_endpoint("x", "openrouter/openai/gpt-4o-mini", None).models == (
        "openrouter/openai/gpt-4o-mini",)


def test_openrouter_receives_its_own_model_id_and_an_openai_proxy_still_loses_the_prefix():
    # LiteLLM's openrouter/ provider strips its own prefix and nothing else.
    assert served_name("openrouter/openai/gpt-4o-mini") == "openai/gpt-4o-mini"
    assert served_name("openrouter/anthropic/claude-sonnet-4.5") == "anthropic/claude-sonnet-4.5"
    assert served_name("openai/gpt-5.4") == "gpt-5.4"


def test_an_openrouter_model_is_probed_under_openrouters_id():
    entry = openrouter_endpoint("x", "openai/gpt-4o-mini", "sk-or-test")

    def handler(request):
        assert str(request.url) == f"{OPENROUTER_API_BASE}/chat/completions"
        assert json.loads(request.content)["model"] == "openai/gpt-4o-mini"
        return httpx.Response(200, json={"choices": []})
    line = probe_model(entry.models[0], entry, transport=httpx.MockTransport(handler))
    assert line == "model openrouter/openai/gpt-4o-mini: OpenRouter answers as 'openai/gpt-4o-mini'"


def test_the_page_saves_an_openrouter_model_from_its_id_and_key(store):
    client = TestClient(app)
    answer = client.put("/api/endpoints", json={
        "provider": "openrouter", "models": ["anthropic/claude-sonnet-4.5"], "api_key": "sk-or-test"})
    assert answer.status_code == 200, answer.text
    assert answer.json() == {
        "id": "openrouter-anthropic-claude-sonnet-4-5", "name": "OpenRouter", "provider": "openrouter",
        "api_base": OPENROUTER_API_BASE, "models": ["openrouter/anthropic/claude-sonnet-4.5"],
        "thinking": {}, "has_key": True}
    assert "sk-or-test" not in answer.text
    assert credentials("openrouter/anthropic/claude-sonnet-4.5", store).api_key == "sk-or-test"


def test_two_openrouter_models_are_two_entries_each_with_its_key(store):
    client = TestClient(app)
    for model, key in (("openai/gpt-4o-mini", "sk-a"), ("anthropic/claude-sonnet-4.5", "sk-b")):
        assert client.put("/api/endpoints", json={
            "provider": "openrouter", "models": [model], "api_key": key}).status_code == 200
    assert credentials("openrouter/openai/gpt-4o-mini", store).api_key == "sk-a"
    assert credentials("openrouter/anthropic/claude-sonnet-4.5", store).api_key == "sk-b"


def test_an_openrouter_model_needs_its_key_and_is_one_model(store):
    client = TestClient(app)
    keyless = client.put("/api/endpoints", json={"provider": "openrouter", "models": ["openai/gpt-4o-mini"]})
    assert keyless.status_code == 400
    assert "API key" in keyless.json()["detail"]
    for models in ([], ["openai/gpt-4o-mini", "anthropic/claude-sonnet-4.5"]):
        answer = client.put("/api/endpoints", json={"provider": "openrouter", "models": models, "api_key": "k"})
        assert answer.status_code == 400
        assert "one model" in answer.json()["detail"]
    assert not store.exists()


def test_editing_an_openrouter_model_keeps_its_key(store):
    client = TestClient(app)
    created = client.put("/api/endpoints", json={
        "provider": "openrouter", "models": ["anthropic/claude-sonnet-4.5"], "api_key": "sk-or-test"}).json()
    answer = client.put("/api/endpoints", json={
        "id": created["id"], "provider": "openrouter", "models": ["anthropic/claude-sonnet-4.5"],
        "thinking": {"anthropic/claude-sonnet-4.5": {"enable_thinking": "true", "thinking_effort": "high"}}})
    assert answer.status_code == 200, answer.text
    stored = load(store)
    assert len(stored) == 1
    assert stored[0].api_key == "sk-or-test"
    assert stored[0].thinking == {"openrouter/anthropic/claude-sonnet-4.5":
                                  {"enable_thinking": True, "thinking_effort": "high"}}


def test_an_openrouter_models_thinking_is_checked_by_its_family(store):
    client = TestClient(app)
    answer = client.put("/api/endpoints", json={
        "provider": "openrouter", "models": ["openai/gpt-4o-mini"], "api_key": "k",
        "thinking": {"openai/gpt-4o-mini": {"enable_thinking": True}}})
    assert answer.status_code == 400
    assert "openrouter/openai/gpt-4o-mini" in answer.json()["detail"]


def test_an_openrouter_entry_edited_to_another_model_follows_it_with_its_key(store):
    client = TestClient(app)
    first = client.put("/api/endpoints", json={
        "provider": "openrouter", "models": ["openai/gpt-4o-mini"], "api_key": "sk-a"}).json()
    edited = client.put("/api/endpoints", json={
        "id": first["id"], "provider": "openrouter", "models": ["anthropic/claude-sonnet-4.5"]})
    assert edited.status_code == 200, edited.text
    assert edited.json()["id"] == "openrouter-anthropic-claude-sonnet-4-5"
    # Registering the first model again adds an entry rather than replacing the edited one.
    client.put("/api/endpoints", json={"provider": "openrouter", "models": ["openai/gpt-4o-mini"], "api_key": "sk-b"})
    assert {item.models[0]: item.api_key for item in load(store)} == {
        "openrouter/anthropic/claude-sonnet-4.5": "sk-a", "openrouter/openai/gpt-4o-mini": "sk-b"}


# --- OpenRouter's list: the models the page offers in its dropdown ---

OPENROUTER_LISTING = {"data": [
    {"id": "openai/gpt-4o-mini", "context_length": 128000, "supported_parameters": ["tools"]},
    {"id": "qwen/qwen3.5-27b", "context_length": 262144, "supported_parameters": ["tools", "reasoning"]},
    {"id": "qwen/qwen-2.5-coder-32b-instruct", "context_length": 32768, "supported_parameters": ["max_tokens"]},
    {"id": "anthropic/claude-sonnet-4.5", "context_length": 1000000},
]}


def _openrouter_listing(status=200, payload=OPENROUTER_LISTING):
    def handler(request):
        assert str(request.url) == f"{OPENROUTER_API_BASE}/models"
        # OpenRouter lists its models to anyone: no key leaves this process for it.
        assert "authorization" not in request.headers
        if status != 200:
            return httpx.Response(status, json={"error": {"message": "unavailable"}})
        return httpx.Response(200, json=payload)
    return httpx.MockTransport(handler)


def test_openrouter_offers_its_qwen_models_sorted_with_their_window_and_tool_calls():
    assert openrouter_models(transport=_openrouter_listing()) == [
        {"id": "qwen/qwen-2.5-coder-32b-instruct", "context_length": 32768, "tools": False},
        {"id": "qwen/qwen3.5-27b", "context_length": 262144, "tools": True},
    ]


def test_an_openrouter_that_does_not_list_says_so():
    with pytest.raises(ModelListUnavailable) as caught:
        openrouter_models(transport=_openrouter_listing(status=503))
    assert "HTTP 503" in str(caught.value)
    with pytest.raises(ModelListUnavailable):
        openrouter_models(transport=_openrouter_listing(payload=["not", "a", "listing"]))


def test_the_page_receives_openrouters_list_or_its_refusal(monkeypatch):
    client = TestClient(app)
    listed = [{"id": "qwen/qwen3.5-27b", "context_length": 1, "tools": True}]
    monkeypatch.setattr(endpoints, "openrouter_models", lambda: listed)
    answer = client.get("/api/openrouter/models")
    assert answer.status_code == 200
    assert answer.json() == {"models": listed}

    def refuse():
        raise ModelListUnavailable("OpenRouter did not answer")
    monkeypatch.setattr(endpoints, "openrouter_models", refuse)
    answer = client.get("/api/openrouter/models")
    assert answer.status_code == 502
    assert "did not answer" in answer.json()["detail"]
