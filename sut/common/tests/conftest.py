"""The LangChain base classes (`sut.common.langchain`) ship no prompt: each subject ships its
own. Their tests build the base classes directly, under `full_baseline`'s prompt."""
from pathlib import Path

import pytest

from sut.common.langchain.baseline_agent import LangChainRepairAgent
from sut.common.langchain.v2_agent import LangChainAgentV2

SUBJECT_DIR = Path(__file__).resolve().parents[2] / "full_baseline"


@pytest.fixture(autouse=True)
def _a_subjects_prompt(monkeypatch):
    for base in (LangChainRepairAgent, LangChainAgentV2):
        monkeypatch.setattr(base, "subject_dir", SUBJECT_DIR)
