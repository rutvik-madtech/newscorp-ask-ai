# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""anthropic-kb-agent: the AgentCore Runtime entrypoint (agent.py)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from kb_agent_helpers import load_pattern

SESSION = "0b4c7c1e-6f2a-4a53-9a43-7f1f9d6f1a20"


class FakeAgent:
    def __init__(self, registry):
        self.registry = registry
        self.chats: list = []

    async def chat(self, user_id, session_id, question):
        self.chats.append((user_id, session_id, question))
        yield {"type": "text", "text": "Hello"}
        yield {"type": "done", "status": "complete"}


@pytest.fixture
def agent_module(monkeypatch):
    modules = load_pattern(monkeypatch)
    module = modules["agent"]
    monkeypatch.setattr(module, "extract_user_id_from_context", lambda _: "user-1")
    fake = FakeAgent(modules["conversation"].RunRegistry())
    monkeypatch.setattr(module, "get_agent", lambda: fake)
    module.fake = fake
    return module


def invoke(module, payload, context=None):
    context = context or SimpleNamespace(session_id=None, request_headers={})

    async def collect():
        return [event async for event in module.invocations(payload, context)]

    return asyncio.run(collect())


def test_question_is_streamed_back(agent_module):
    events = invoke(agent_module, {"prompt": "  Hi  ", "runtimeSessionId": SESSION})
    assert events == [
        {"type": "text", "text": "Hello"},
        {"type": "done", "status": "complete"},
    ]
    assert agent_module.fake.chats == [("user-1", SESSION, "Hi")]


def test_runtime_session_header_wins_over_the_body(agent_module):
    context = SimpleNamespace(session_id="runtime-session-1", request_headers={})
    invoke(agent_module, {"prompt": "Hi", "runtimeSessionId": SESSION}, context)
    assert agent_module.fake.chats == [("user-1", "runtime-session-1", "Hi")]


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        ("not a dict", "The request body must be a JSON object."),
        ({"prompt": "Hi"}, "A valid runtimeSessionId is required."),
        ({"prompt": "Hi", "runtimeSessionId": "../x"}, "A valid runtimeSessionId"),
        ({"runtimeSessionId": SESSION}, "The prompt is empty."),
        ({"prompt": "   ", "runtimeSessionId": SESSION}, "The prompt is empty."),
        ({"prompt": "x" * 20001, "runtimeSessionId": SESSION}, "too long"),
        ({"action": "mcp_proxy", "runtimeSessionId": SESSION}, "Unsupported action"),
    ],
)
def test_bad_requests_get_an_error_event(agent_module, payload, message):
    [event] = invoke(agent_module, payload)
    assert event["type"] == "error"
    assert message in event["message"]
    assert agent_module.fake.chats == []


def test_requests_without_identity_are_refused(agent_module, monkeypatch):
    def no_identity(_):
        raise ValueError("No Authorization header")

    monkeypatch.setattr(agent_module, "extract_user_id_from_context", no_identity)
    events = invoke(agent_module, {"prompt": "Hi", "runtimeSessionId": SESSION})
    assert events == [{"type": "error", "message": "You are not signed in."}]


def test_cancel_reaches_only_the_callers_own_run(agent_module):
    registry = agent_module.fake.registry
    mine = registry.start(("user-1", SESSION))
    theirs = registry.start(("user-2", SESSION))
    events = invoke(
        agent_module,
        {"action": "cancel", "runtimeSessionId": SESSION, "message": "Shown text"},
    )
    assert events == [{"type": "cancelled", "cancelled": True}]
    assert mine.cancelled.is_set() and mine.shown_text == "Shown text"
    assert not theirs.cancelled.is_set()
    registry.finish(("user-1", SESSION), mine)
    events = invoke(agent_module, {"action": "cancel", "runtimeSessionId": SESSION})
    assert events == [{"type": "cancelled", "cancelled": False}]


def test_configuration_errors_are_reported(monkeypatch):
    modules = load_pattern(monkeypatch)
    module = modules["agent"]
    monkeypatch.setattr(module, "extract_user_id_from_context", lambda _: "user-1")
    monkeypatch.setattr(module, "_agent", None)
    monkeypatch.delenv("KB_ID", raising=False)
    events = invoke(module, {"prompt": "Hi", "runtimeSessionId": SESSION})
    assert events == [
        {
            "type": "error",
            "message": "The assistant is not configured correctly. Check the agent logs.",
        }
    ]
