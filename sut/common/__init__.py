"""What the subjects of `sut/` share: the A2A server, the config, the record, and the
LangChain agent they are built on (`sut.common.langchain`).

Prompt text lives in each subject's own `prompts/`. The one exception is the terminal
stanza a parser has to read: `FINAL_STATUS_CONTRACT` and `ANSWER_CONTRACT` are shared,
because a subject that declares a different output shape fails silently.
"""
from .a2a_app import (
    SelfExecuteAgentExecutor,
    build_a2a_application,
    build_ani,
    format_result_for_log,
    format_self_execute_report,
)
from .agent_config import (ModelAgentConfig, optional_bool, optional_int, parse_max_tokens, request_max_tokens,
                           resolve_endpoint)
from .thinking import ThinkingUnsupported, thinking_record
from .prompt_variants import (
    DEFAULT_VARIANT,
    available_variants,
    load_prompt,
    resolve_system_prompt,
    with_prompt_section,
)
from .ani_report import ANI_VERSION, SELF_EXECUTE_MODE
from .messages import ANSWER_CONTRACT, FINAL_STATUS_CONTRACT, ModelActionError
from .self_execute import install_ani_budget, reset_ani_budget
from .trace import Tracer

__all__ = [
    "ANI_VERSION",
    "ANSWER_CONTRACT",
    "FINAL_STATUS_CONTRACT",
    "ModelActionError",
    "DEFAULT_VARIANT",
    "ModelAgentConfig",
    "available_variants",
    "load_prompt",
    "ThinkingUnsupported",
    "resolve_system_prompt",
    "with_prompt_section",
    "thinking_record",
    "SELF_EXECUTE_MODE",
    "SelfExecuteAgentExecutor",
    "Tracer",
    "build_a2a_application",
    "build_ani",
    "format_result_for_log",
    "format_self_execute_report",
    "install_ani_budget",
    "optional_bool",
    "optional_int",
    "parse_max_tokens",
    "request_max_tokens",
    "reset_ani_budget",
    "resolve_endpoint",
]
