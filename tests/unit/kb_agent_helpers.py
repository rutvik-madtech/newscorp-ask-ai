# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""Shared helpers for the anthropic-kb-agent tests.

The agent modules live in patterns/anthropic-kb-agent and import one another by
bare name (agent, settings, llm, ...), as they do inside the runtime container.
``load_pattern`` puts that folder on sys.path and drops cached modules with the
same names, which other patterns' tests may have imported.
"""

from __future__ import annotations

import importlib
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
PATTERN_DIR = ROOT / "patterns" / "anthropic-kb-agent"
MODULES = (
    "agent",
    "conversation",
    "knowledge_base",
    "llm",
    "memory_store",
    "prompts",
    "session_store",
    "settings",
)
PRIMARY_MODEL = "anthropic.claude-sonnet-5-5"
FALLBACK_MODEL = "anthropic.claude-sonnet-5"


def load_pattern(monkeypatch) -> dict[str, Any]:
    for path in (str(PATTERN_DIR.parent), str(PATTERN_DIR)):
        monkeypatch.syspath_prepend(path)
    for name in list(sys.modules):
        if name in MODULES or name == "utils" or name.startswith("utils."):
            monkeypatch.delitem(sys.modules, name)
    return {name: importlib.import_module(name) for name in MODULES}


# --------------------------------------------------------------- SSE scripts


def sse(events: list[dict[str, Any]]) -> bytes:
    return "".join(
        f"event: {event['type']}\ndata: {json.dumps(event)}\n\n" for event in events
    ).encode()


def message_start(model: str = PRIMARY_MODEL, input_tokens: int = 100) -> dict:
    return {
        "type": "message_start",
        "message": {
            "id": "msg_test",
            "type": "message",
            "role": "assistant",
            "model": model,
            "content": [],
            "stop_reason": None,
            "stop_sequence": None,
            "usage": {
                "input_tokens": input_tokens,
                "output_tokens": 1,
                "cache_read_input_tokens": 40,
                "cache_creation_input_tokens": 0,
            },
        },
    }


def message_end(stop_reason: str, output_tokens: int = 20, **delta: Any) -> list:
    return [
        {
            "type": "message_delta",
            "delta": {"stop_reason": stop_reason, "stop_sequence": None, **delta},
            "usage": {"output_tokens": output_tokens},
        },
        {"type": "message_stop"},
    ]


def thinking_block(index: int, text: str, signature: str = "sig-1") -> list:
    return [
        {
            "type": "content_block_start",
            "index": index,
            "content_block": {"type": "thinking", "thinking": "", "signature": ""},
        },
        {
            "type": "content_block_delta",
            "index": index,
            "delta": {"type": "thinking_delta", "thinking": text},
        },
        {
            "type": "content_block_delta",
            "index": index,
            "delta": {"type": "signature_delta", "signature": signature},
        },
        {"type": "content_block_stop", "index": index},
    ]


def tool_use_block(index: int, tool_id: str, json_parts: list[str]) -> list:
    events: list[dict] = [
        {
            "type": "content_block_start",
            "index": index,
            "content_block": {
                "type": "tool_use",
                "id": tool_id,
                "name": "search_knowledge_base",
                "input": {},
            },
        }
    ]
    for part in json_parts:
        events.append(
            {
                "type": "content_block_delta",
                "index": index,
                "delta": {"type": "input_json_delta", "partial_json": part},
            }
        )
    events.append({"type": "content_block_stop", "index": index})
    return events


def text_block(
    index: int, parts: list[str], citations: list[dict] | None = None
) -> list:
    events: list[dict] = [
        {
            "type": "content_block_start",
            "index": index,
            "content_block": {"type": "text", "text": ""},
        }
    ]
    for part in parts:
        events.append(
            {
                "type": "content_block_delta",
                "index": index,
                "delta": {"type": "text_delta", "text": part},
            }
        )
    for citation in citations or []:
        events.append(
            {
                "type": "content_block_delta",
                "index": index,
                "delta": {"type": "citations_delta", "citation": citation},
            }
        )
    events.append({"type": "content_block_stop", "index": index})
    return events


def search_citation(source: str, title: str, cited_text: str) -> dict:
    return {
        "type": "search_result_location",
        "source": source,
        "title": title,
        "cited_text": cited_text,
        "search_result_index": 0,
        "start_block_index": 0,
        "end_block_index": 0,
    }


def refusal_end(category: str = "cyber") -> list:
    return message_end(
        "refusal",
        output_tokens=0,
        stop_details={
            "type": "refusal",
            "category": category,
            "explanation": "declined",
            "fallback_credit_token": "credit-token",
            "fallback_has_prefill_claim": False,
        },
    )
