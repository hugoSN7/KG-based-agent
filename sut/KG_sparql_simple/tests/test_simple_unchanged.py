"""KG_sparql_simple is not changed by KG_sparql_full's writes to the graph (KG_sparql_full 3.0.0): the same tools, their
descriptions and arguments, the same prompt, the same documents in its index, no write to its graph. The digests are
those of commit 280fa4f, before KG_sparql_full changed the graph; a change meant for KG_sparql_simple updates them."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from sut.common.messages import REASONING_TURNS_SENT_BACK
from sut.KG_sparql_full import index as index_module
from sut.KG_sparql_full.tests.conftest import WordsEmbedding
from sut.KG_sparql_full.tests.test_kg_sparql_full import TASK, FakeANI
from sut.KG_sparql_simple import agent as agent_module
from sut.KG_sparql_simple.vocabulary import SIMPLE

PROMPT = Path(agent_module.__file__).resolve().parent / "prompts" / "default.txt"

TOOLS = ["search_sparql_examples", "search_sparql_classes", "execute_sparql_query", "update_config", "update_object",
         "execute_validation", "rollback_config", "submit_result"]
DESCRIPTIONS = "0b4275637e12d4110221895672f5d0d20aeceb356ea6d463acb67f0b6560ae61"
ARGUMENTS = "0b8f70c70bbc332a90cba14e7173685f598ddb99f899f0b848e81ca9863ace0a"
PROMPT_DIGEST = "36df2644c00549c0013414af99442db60566efd145d17520d63f776e9c0e0726"
#: The index's fingerprint with the tests' bag-of-words embedding: its 84 documents, as 280fa4f made them.
INDEX = "712bd60218fa6e4dff99e4b6830c6e1e7ae9e5f291e380208848f8a88d717beb"


def digest(value) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def test_the_tools_their_descriptions_and_arguments_are_those_before_the_graph_writes(tmp_path):
    adapter = agent_module.KGSparqlSimpleANIAdapter(FakeANI(), task=TASK, artifact_directory=tmp_path)
    tools = adapter.tools()
    assert [item.name for item in tools] == TOOLS
    assert digest({item.name: item.description for item in tools}) == DESCRIPTIONS
    assert digest({item.name: item.args_schema.model_json_schema() for item in tools}) == ARGUMENTS
    assert adapter.graph_writes is False and adapter.gate.enabled is False


def test_the_retrieval_before_the_first_turn_searches_every_form_as_before(tmp_path):
    """KG_sparql_full 3.1.0 keeps the SELECT examples only."""
    index = index_module.Index(tmp_path / "index", "kg-sparql-words", embedder=WordsEmbedding(), vocabulary=SIMPLE)
    adapter = agent_module.KGSparqlSimpleANIAdapter(
        FakeANI(), task={**TASK, "intent": "Yes or no: is one device cabled to another?"}, artifact_directory=tmp_path)
    adapter.index = index
    adapter.retrieved_message()
    assert adapter.retrieval["ok"] is True
    assert "example:ask_devices_cabled" in [doc["id"] for doc in adapter.retrieval["documents"]]


def test_the_reasoning_sent_back_is_the_last_turns_as_before():
    """KG_sparql_full 3.2.0 sends every turn's."""
    assert agent_module.KGSparqlSimpleAgent.reasoning_turns_sent_back == REASONING_TURNS_SENT_BACK == 3


def test_the_prompt_is_the_one_before_the_graph_writes():
    assert hashlib.sha256(PROMPT.read_bytes()).hexdigest() == PROMPT_DIGEST


def test_the_index_holds_the_documents_it_held_before_the_graph_writes(tmp_path):
    index = index_module.Index(tmp_path, "kg-sparql-words", embedder=WordsEmbedding(), vocabulary=SIMPLE)
    docs = index.documents()
    assert len(docs) == 84 and index.fingerprint(docs) == INDEX
