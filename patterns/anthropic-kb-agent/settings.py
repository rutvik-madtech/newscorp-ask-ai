"""Configuration for the Ask AI knowledge-base agent.

Every value comes from an environment variable that the CDK stack sets on the
AgentCore Runtime (see infra-cdk/lib/backend-construct.ts). Defaults suit local
development; required values are checked when the first request arrives.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

EFFORT_LEVELS = ("low", "medium", "high", "xhigh", "max")
SEARCH_TYPES = ("", "HYBRID", "SEMANTIC")

DEFAULT_MODEL_ID = "anthropic.claude-sonnet-5-5"
DEFAULT_FALLBACK_MODEL_ID = "anthropic.claude-sonnet-5"


def _str(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _int(name: str, default: int, minimum: int, maximum: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    value = int(raw)
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}, got {value}")
    return value


def _float(name: str, default: float, minimum: float, maximum: float) -> float:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    value = float(raw)
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}, got {value}")
    return value


def _fallback_model_id() -> str:
    """The refusal fallback model; empty when turned off ("", "none" or "off")."""
    value = os.environ.get("FALLBACK_MODEL_ID", DEFAULT_FALLBACK_MODEL_ID).strip()
    return "" if value.lower() in ("", "none", "off", "disabled") else value


@dataclass(frozen=True)
class Settings:
    region: str
    # Model
    model_id: str
    fallback_model_id: str
    effort: str
    max_tokens: int
    show_thinking: bool
    eager_input_streaming: bool
    max_tool_rounds: int
    generate_titles: bool
    assistant_name: str
    # Knowledge base
    kb_id: str
    kb_region: str
    kb_number_of_results: int
    kb_search_type: str
    kb_description: str
    # Memory
    memory_id: str
    history_turns: int
    use_long_term_memory: bool
    ltm_top_k: int
    ltm_relevance_score: float
    # Session metadata
    sessions_table_name: str
    session_ttl_days: int

    @classmethod
    def from_env(cls) -> Settings:
        region = _str("AWS_REGION") or _str("AWS_DEFAULT_REGION") or "us-east-1"
        effort = _str("MODEL_EFFORT", "medium").lower()
        if effort not in EFFORT_LEVELS:
            raise ValueError(
                f"MODEL_EFFORT must be one of {EFFORT_LEVELS}, got {effort!r}"
            )
        search_type = _str("KB_SEARCH_TYPE").upper()
        if search_type not in SEARCH_TYPES:
            raise ValueError(
                f"KB_SEARCH_TYPE must be HYBRID, SEMANTIC or empty, got {search_type!r}"
            )
        return cls(
            region=region,
            model_id=_str("MODEL_ID", DEFAULT_MODEL_ID) or DEFAULT_MODEL_ID,
            fallback_model_id=_fallback_model_id(),
            effort=effort,
            max_tokens=_int("MODEL_MAX_TOKENS", 16000, 1024, 128000),
            show_thinking=_bool("SHOW_THINKING", True),
            eager_input_streaming=_bool("EAGER_INPUT_STREAMING", True),
            max_tool_rounds=_int("MAX_TOOL_ROUNDS", 6, 1, 20),
            generate_titles=_bool("GENERATE_SESSION_TITLES", True),
            assistant_name=_str("ASSISTANT_NAME", "Ask AI") or "Ask AI",
            kb_id=_str("KB_ID"),
            kb_region=_str("KB_REGION") or region,
            kb_number_of_results=_int("KB_NUMBER_OF_RESULTS", 6, 1, 25),
            kb_search_type=search_type,
            kb_description=_str("KB_DESCRIPTION"),
            memory_id=_str("MEMORY_ID"),
            history_turns=_int("HISTORY_TURNS", 20, 0, 100),
            use_long_term_memory=_bool("USE_LONG_TERM_MEMORY", True),
            ltm_top_k=_int("LTM_TOP_K", 5, 1, 50),
            ltm_relevance_score=_float("LTM_RELEVANCE_SCORE", 0.3, 0.0, 1.0),
            sessions_table_name=_str("SESSIONS_TABLE_NAME"),
            session_ttl_days=_int("SESSION_TTL_DAYS", 30, 1, 3650),
        )
