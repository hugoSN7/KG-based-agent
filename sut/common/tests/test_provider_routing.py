"""OpenRouter's provider preferences for a subject's model calls (`provider_routing`), off by default.

On 2026-12-21 OpenRouter served qwen/qwen3.5-9b from about ten endpoints in fp4, fp8 and bf16, and chose among them
by price and load: two episodes of one subject could run on two precisions without a word in their records. The setting
sends OpenRouter's `provider` object with every call (`extra_body`), so that a run can keep to one precision (bf16, as
the vLLM campaigns ran), and records what was sent. It is OpenRouter's alone: any other endpoint refuses it at startup.
"""
from __future__ import annotations

import json
import sys

import pytest

from sut.common.agent_config import ModelAgentConfig
from sut.common.langchain import baseline_agent
from sut.common.langchain.baseline_agent import LangChainAgentConfig, LangChainRepairAgent

BF16 = {"quantizations": ["bf16"], "require_parameters": True}
OPENROUTER = "https://openrouter.ai/api/v1"


@pytest.fixture(autouse=True)
def no_probe(monkeypatch):
    # The agent asks its endpoint what it serves at construction; OpenRouter is not called from a test.
    monkeypatch.setattr(baseline_agent, "probe_serving", lambda api_base: {})


def agent(tmp_path, **config) -> LangChainRepairAgent:
    return LangChainRepairAgent(LangChainAgentConfig(model="openrouter/qwen/qwen3.5-9b", api_key="k",
                                                     artifact_directory=str(tmp_path), **config), ani=object())


def test_the_environment_gives_a_json_object_the_subjects_prefix_first(monkeypatch):
    assert ModelAgentConfig.env_fields("ROUTETEST")["provider_routing"] is None
    monkeypatch.setenv("IBN_SUT_PROVIDER_ROUTING", json.dumps(BF16))
    assert ModelAgentConfig.env_fields("ROUTETEST")["provider_routing"] == BF16
    monkeypatch.setenv("ROUTETEST_PROVIDER_ROUTING", '{"order": ["deepinfra/bf16"]}')
    assert ModelAgentConfig.env_fields("ROUTETEST")["provider_routing"] == {"order": ["deepinfra/bf16"]}


@pytest.mark.parametrize("value, why", [("bf16", "no JSON"), ('["bf16"]', "must be a JSON object")])
def test_anything_but_an_object_stops_the_server_by_name(monkeypatch, value, why):
    monkeypatch.setenv("ROUTETEST_PROVIDER_ROUTING", value)
    with pytest.raises(ValueError, match=why):
        ModelAgentConfig.env_fields("ROUTETEST")


def test_every_call_carries_it_beside_the_thinking_request(tmp_path):
    model = agent(tmp_path, api_base=OPENROUTER, enable_thinking=True, provider_routing=BF16)._model()
    assert model.model_kwargs["extra_body"] == {"provider": BF16}
    assert model.model_kwargs["reasoning_effort"] == "medium"
    # Without it, nothing is added to the request.
    assert "extra_body" not in agent(tmp_path, api_base=OPENROUTER, enable_thinking=True)._model().model_kwargs


def test_it_is_refused_on_an_endpoint_that_is_not_openrouter(tmp_path):
    with pytest.raises(ValueError, match="provider_routing is OpenRouter's"):
        agent(tmp_path, api_base="http://127.0.0.1:8000/v1", provider_routing=BF16)


def test_the_record_says_what_was_sent(tmp_path):
    report = json.loads(agent(tmp_path, api_base=OPENROUTER, provider_routing=BF16, dry_run=True).invoke(
        json.dumps({"intent": "x", "execution_budget": {"wall_clock_seconds": 60}})))
    assert report["execution"]["model_parameters"]["provider_routing"] == BF16


def test_a_server_takes_it_from_the_environment(monkeypatch):
    from sut.KG_sparql_full_multiagent import serving
    from sut.KG_sparql_full_specialists import a2a_server
    from sut.KG_sparql_full_specialists.agent import KGSparqlFullSpecialistsConfig

    monkeypatch.setenv("IBN_SUT_PROVIDER_ROUTING", json.dumps(BF16))
    monkeypatch.setattr(sys, "argv", ["a2a_server.py", "--dry-run", "--api-base", OPENROUTER])
    assert serving.build_config(a2a_server.parse_args(), KGSparqlFullSpecialistsConfig).provider_routing == BF16
