# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""anthropic-kb-agent: the chat turn against a scripted Claude in Amazon Bedrock.

The Anthropic client runs for real (request building, SigV4 signing with dummy
keys, SSE parsing, refusal fallback middleware); only the HTTP transport is
replaced, so no request leaves the process.
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import dataclasses
import json

import httpx2
import pytest
from anthropic import AsyncAnthropicBedrockMantle, BetaRefusalFallbackMiddleware
from kb_agent_helpers import (
    FALLBACK_MODEL,
    PRIMARY_MODEL,
    load_pattern,
    message_end,
    message_start,
    refusal_end,
    search_citation,
    sse,
    text_block,
    thinking_block,
    tool_use_block,
)

USER = "user-1"
SESSION = "session-1"
LEAVE = "s3://docs/hr/leave.pdf"
CARRY = "s3://docs/hr/carry-over.pdf"


@pytest.fixture
def m(monkeypatch):
    for name in (
        "MEMORY_ID",
        "SESSIONS_TABLE_NAME",
        "FALLBACK_MODEL_ID",
        "MODEL_ID",
        "MODEL_EFFORT",
        "MAX_TOOL_ROUNDS",
        "SHOW_THINKING",
        "EAGER_INPUT_STREAMING",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("KB_ID", "KB12345678")
    return load_pattern(monkeypatch)


class FakeBedrock:
    """Scripted responses: one entry per streamed request, in order."""

    def __init__(self, streams, title="Leave Policy Overview"):
        self.streams = list(streams)
        self.title = title
        self.requests: list[dict] = []
        self.title_requests: list[dict] = []

    def handler(self, request: httpx2.Request) -> httpx2.Response:
        body = json.loads(request.content)
        if not body.get("stream"):
            self.title_requests.append(body)
            return httpx2.Response(
                200,
                json={
                    "id": "msg_title",
                    "type": "message",
                    "role": "assistant",
                    "model": body["model"],
                    "content": [{"type": "text", "text": self.title}],
                    "stop_reason": "end_turn",
                    "stop_sequence": None,
                    "usage": {"input_tokens": 20, "output_tokens": 5},
                },
            )
        self.requests.append(
            {"body": body, "headers": dict(request.headers), "url": str(request.url)}
        )
        response = self.streams.pop(0)
        if isinstance(response, httpx2.Response):
            return response
        return httpx2.Response(
            200, headers={"content-type": "text/event-stream"}, content=sse(response)
        )


class FakeKb:
    def __init__(self, m, chunks=None, error=None):
        chunk = m["knowledge_base"].KbChunk
        self.chunks = (
            chunks
            if chunks is not None
            else [
                chunk(text="Employees get 25 days.", uri=LEAVE, title="Leave policy"),
                chunk(text="Up to 5 days carry over.", uri=CARRY, title="Carry-over"),
                chunk(text="Leave is booked in Workday.", uri=LEAVE, title="Leave"),
            ]
        )
        self.error = error
        self.queries: list[str] = []

    def retrieve(self, query):
        self.queries.append(query)
        if self.error:
            raise self.error
        return self.chunks


class FakeMemory:
    def __init__(self, m, turns=(), context=None, load_error=None):
        self.turns = list(turns)
        self.context = context or m["prompts"].MemoryContext()
        self.load_error = load_error
        self.saved: list = []
        self.long_term_calls = 0

    def load_turns(self, actor_id, session_id):
        if self.load_error:
            raise self.load_error
        return list(self.turns)

    def retrieve_long_term(self, actor_id, query, top_k, min_score):
        self.long_term_calls += 1
        return self.context

    def save_turn(self, actor_id, session_id, turn):
        self.saved.append((actor_id, session_id, copy.deepcopy(turn)))


class FakeSessions:
    def __init__(self, new=True, store_title=True):
        self.new = new
        self.store_title = store_title
        self.recorded: list = []
        self.titles: list = []

    def record_turn(self, user_id, session_id, question):
        self.recorded.append((user_id, session_id, question))
        return self.new

    def set_generated_title(self, user_id, session_id, title):
        self.titles.append(title)
        return self.store_title


def make_agent(m, fake, *, fallback=True, kb=None, memory=None, sessions=None, **kw):
    middleware = (
        [BetaRefusalFallbackMiddleware([{"model": FALLBACK_MODEL}])]
        if fallback
        else None
    )
    client = AsyncAnthropicBedrockMantle(
        aws_region="us-east-1",
        aws_access_key="AKIDEXAMPLE",
        aws_secret_key="example-secret",
        http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(fake.handler)),
        max_retries=0,
        middleware=middleware,
    )
    settings = dataclasses.replace(m["settings"].Settings.from_env(), **kw)
    return m["conversation"].ChatAgent(
        settings,
        client=client,
        knowledge_base=kb or FakeKb(m),
        memory=memory,
        sessions=sessions,
    )


def run_turn(agent, question="How much annual leave do I get?"):
    async def collect():
        return [event async for event in agent.chat(USER, SESSION, question)]

    return asyncio.run(collect())


def of_type(events, kind):
    return [event for event in events if event["type"] == kind]


def answer_text(events):
    return "".join(event["text"] for event in of_type(events, "text"))


SEARCH_ROUND = [
    message_start(),
    *thinking_block(0, "I should search the knowledge base."),
    *tool_use_block(1, "toolu_1", ['{"que', 'ry": "annual leave ', 'policy"}']),
    *message_end("tool_use"),
]
ANSWER_ROUND = [
    message_start(),
    *text_block(
        0,
        ["Employees get ", "25 days."],
        [search_citation(LEAVE, "Leave policy", "Employees get 25 days.")],
    ),
    *text_block(
        1,
        [" Up to 5 days carry over."],
        [
            search_citation(LEAVE, "Leave policy", "Employees get 25 days."),
            search_citation(CARRY, "Carry-over", "Up to 5 days carry over."),
        ],
    ),
    *message_end("end_turn"),
]


def test_full_turn_searches_cites_saves_and_titles(m):
    prompts, memory_store = m["prompts"], m["memory_store"]
    fake = FakeBedrock([SEARCH_ROUND, ANSWER_ROUND])
    kb = FakeKb(m)
    memory = FakeMemory(
        m,
        turns=[
            memory_store.Turn(question="Hi", answer="Hello! [1]", sources=[{"n": 1}])
        ],
        context=prompts.MemoryContext(preferences=["Prefers bullet points"]),
    )
    sessions = FakeSessions(new=True)
    agent = make_agent(m, fake, kb=kb, memory=memory, sessions=sessions)

    events = run_turn(agent)

    assert [e["type"] for e in events] == [
        "thinking",
        "tool_use",
        "tool_result",
        "text",
        "text",
        "text",
        "text",
        "text",
        "sources",
        "session_title",
        "done",
    ]
    assert events[0]["text"] == "I should search the knowledge base."
    assert events[1] == {
        "type": "tool_use",
        "id": "toolu_1",
        "name": "search_knowledge_base",
        "input": {"query": "annual leave policy"},
    }
    assert events[2] == {
        "type": "tool_result",
        "id": "toolu_1",
        "isError": False,
        "resultCount": 3,
        "documents": [
            {"title": "Leave policy", "uri": LEAVE},
            {"title": "Carry-over", "uri": CARRY},
        ],
    }
    assert answer_text(events) == (
        "Employees get 25 days.[1] Up to 5 days carry over.[1][2]"
    )
    assert [(s["n"], s["uri"], s["title"]) for s in events[8]["sources"]] == [
        (1, LEAVE, "Leave policy"),
        (2, CARRY, "Carry-over"),
    ]
    assert events[9] == {
        "type": "session_title",
        "sessionId": SESSION,
        "title": "Leave Policy Overview",
    }
    done = events[-1]
    assert done["status"] == "complete"
    assert done["stopReason"] == "end_turn"
    assert done["model"] == PRIMARY_MODEL
    assert done["usage"]["inputTokens"] == 200
    assert done["usage"]["cacheReadInputTokens"] == 80
    assert kb.queries == ["annual leave policy"]

    # First request: cached system prompt, frozen memory block, history, question.
    first = fake.requests[0]["body"]
    assert first["model"] == PRIMARY_MODEL
    assert first["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert "Prefers bullet points" in first["system"][1]["text"]
    assert "cache_control" not in first["system"][1]
    assert first["cache_control"] == {"type": "ephemeral"}
    assert first["output_config"] == {"effort": "medium"}
    assert first["thinking"] == {"type": "adaptive", "display": "summarized"}
    assert first["tools"][0]["name"] == "search_knowledge_base"
    assert first["tools"][0]["eager_input_streaming"] is True
    assert "tool_choice" not in first
    assert "temperature" not in first
    assert first["messages"] == [
        {"role": "user", "content": "Hi"},
        {"role": "assistant", "content": "Hello!"},
        {"role": "user", "content": "How much annual leave do I get?"},
    ]
    headers = fake.requests[0]["headers"]
    assert fake.requests[0]["url"].endswith("/anthropic/v1/messages")
    assert "fallback-credit-2026-07-01" in headers.get("anthropic-beta", "")
    assert headers.get("authorization", "").startswith("AWS4-HMAC-SHA256")

    # Second request replays the thinking and tool call, then the search results.
    second = fake.requests[1]["body"]
    assistant, results = second["messages"][-2:]
    assert assistant["role"] == "assistant"
    assert [b["type"] for b in assistant["content"]] == ["thinking", "tool_use"]
    assert assistant["content"][0]["signature"] == "sig-1"
    assert assistant["content"][0]["thinking"] == "I should search the knowledge base."
    assert assistant["content"][1]["input"] == {"query": "annual leave policy"}
    assert results["role"] == "user"
    tool_result = results["content"][0]
    assert tool_result["tool_use_id"] == "toolu_1"
    assert [b["type"] for b in tool_result["content"]] == ["search_result"] * 3
    assert tool_result["content"][0]["citations"] == {"enabled": True}
    assert second["system"] == first["system"]

    # Saved as one turn, with sources, and the title stored.
    [(actor, session, turn)] = memory.saved
    assert (actor, session) == (USER, SESSION)
    assert turn.status == "complete"
    assert turn.answer == answer_text(events)
    assert [s["n"] for s in turn.sources] == [1, 2]
    assert sessions.recorded == [(USER, SESSION, "How much annual leave do I get?")]
    assert sessions.titles == ["Leave Policy Overview"]
    [title_request] = fake.title_requests
    assert title_request["output_config"] == {"effort": "low"}


def test_memory_block_is_fixed_for_the_session(m):
    prompts = m["prompts"]
    turn_reply = [message_start(), *text_block(0, ["Hello!"]), *message_end("end_turn")]
    fake = FakeBedrock([turn_reply, turn_reply])
    memory = FakeMemory(m, context=prompts.MemoryContext(facts=["Works in finance"]))
    agent = make_agent(m, fake, memory=memory, sessions=FakeSessions(new=False))
    run_turn(agent, "Hi")
    memory.context = prompts.MemoryContext(facts=["Changed"])
    run_turn(agent, "Hi again")
    assert memory.long_term_calls == 1
    assert fake.requests[0]["body"]["system"] == fake.requests[1]["body"]["system"]
    assert fake.title_requests == []


def test_last_round_turns_tools_off(m):
    fake = FakeBedrock([SEARCH_ROUND, ANSWER_ROUND])
    agent = make_agent(m, fake, max_tool_rounds=2)
    events = run_turn(agent)
    assert "tool_choice" not in fake.requests[0]["body"]
    assert fake.requests[1]["body"]["tool_choice"] == {"type": "none"}
    assert events[-1]["status"] == "complete"


def test_text_from_separate_rounds_is_separated(m):
    preamble = [
        message_start(),
        *text_block(0, ["Let me check."]),
        *tool_use_block(1, "toolu_1", ['{"query": "leave"}']),
        *message_end("tool_use"),
    ]
    answer = [
        message_start(),
        *text_block(0, ["It is 25 days."]),
        *message_end("end_turn"),
    ]
    agent = make_agent(m, FakeBedrock([preamble, answer]))
    assert answer_text(run_turn(agent)) == "Let me check.\n\nIt is 25 days."


def test_refusal_falls_back_to_the_fallback_model(m):
    fallback_reply = [
        message_start(model=FALLBACK_MODEL),
        *text_block(0, ["Here is what I can share."]),
        *message_end("end_turn"),
    ]
    fake = FakeBedrock([[message_start(), *refusal_end()], fallback_reply])
    memory = FakeMemory(m)
    events = run_turn(make_agent(m, fake, memory=memory))
    assert of_type(events, "fallback") == [
        {"type": "fallback", "fromModel": PRIMARY_MODEL, "toModel": FALLBACK_MODEL}
    ]
    assert answer_text(events) == "Here is what I can share."
    assert events[-1]["model"] == FALLBACK_MODEL
    assert [r["body"]["model"] for r in fake.requests] == [
        PRIMARY_MODEL,
        FALLBACK_MODEL,
    ]
    assert memory.saved[0][2].answer == "Here is what I can share."


def test_refusal_without_fallback_gives_a_plain_message(m):
    conversation = m["conversation"]
    fake = FakeBedrock([[message_start(), *refusal_end()]])
    events = run_turn(make_agent(m, fake, fallback=False))
    assert answer_text(events) == conversation.REFUSAL_TEXT
    assert events[-1]["stopReason"] == "refusal"
    assert len(fake.requests) == 1


def test_stop_request_keeps_the_text_the_user_saw(m):
    reply = [
        message_start(),
        *text_block(0, ["First part. ", "Second part. ", "Third part."]),
        *message_end("end_turn"),
    ]
    memory = FakeMemory(m)
    agent = make_agent(m, FakeBedrock([reply]), memory=memory)

    async def collect():
        events = []
        async for event in agent.chat(USER, SESSION, "Question"):
            events.append(event)
            if event["type"] == "text":
                assert agent.registry.cancel(("someone-else", SESSION)) is False
                assert agent.registry.cancel((USER, SESSION), "First part.") is True
        return events

    events = asyncio.run(collect())
    assert answer_text(events) == "First part. "
    assert events[-1]["type"] == "done"
    assert events[-1]["status"] == "cancelled"
    assert of_type(events, "sources") == []
    [(_, _, turn)] = memory.saved
    assert (turn.status, turn.answer) == ("cancelled", "First part.")
    assert agent.registry.cancel((USER, SESSION)) is False


def test_closing_the_stream_early_saves_a_cancelled_turn(m):
    reply = [
        message_start(),
        *text_block(0, ["Partial ", "answer"]),
        *message_end("end_turn"),
    ]
    memory = FakeMemory(m)
    agent = make_agent(m, FakeBedrock([reply]), memory=memory)

    async def first_event_then_close():
        async with contextlib.aclosing(agent.chat(USER, SESSION, "Q")) as events:
            async for event in events:
                return event

    assert asyncio.run(first_event_then_close()) == {"type": "text", "text": "Partial "}
    [(_, _, turn)] = memory.saved
    assert (turn.status, turn.answer) == ("cancelled", "Partial ")


def test_model_errors_become_a_friendly_error_event(m):
    fake = FakeBedrock(
        [
            httpx2.Response(
                500,
                json={"type": "error", "error": {"type": "api_error", "message": "x"}},
            )
        ]
    )
    memory = FakeMemory(m)
    events = run_turn(make_agent(m, fake, memory=memory))
    assert events == [
        {
            "type": "error",
            "message": "The model service is temporarily unavailable. Please try again.",
        }
    ]
    assert memory.saved[0][2].status == "error"


def test_unparseable_tool_input_is_requested_again(m):
    broken = [
        message_start(),
        *tool_use_block(0, "toolu_bad", ['{"query": ', "leave}"]),
        *message_end("tool_use"),
    ]
    good = [
        message_start(),
        *tool_use_block(0, "toolu_ok", ['{"query": "leave"}']),
        *message_end("tool_use"),
    ]
    answer = [message_start(), *text_block(0, ["25 days."]), *message_end("end_turn")]
    fake = FakeBedrock([broken, good, answer])
    events = run_turn(make_agent(m, fake))
    assert [e["id"] for e in of_type(events, "tool_use")] == ["toolu_ok"]
    assert len(fake.requests) == 3
    assert events[-1]["status"] == "complete"


def test_endpoint_without_eager_streaming_is_retried_without_it(m):
    rejected = httpx2.Response(
        400,
        json={
            "type": "error",
            "error": {
                "type": "invalid_request_error",
                "message": "tools.0.eager_input_streaming: Extra inputs are not permitted",
            },
        },
    )
    answer = [message_start(), *text_block(0, ["Hello."]), *message_end("end_turn")]
    fake = FakeBedrock([rejected, answer, answer])
    agent = make_agent(m, fake)
    assert answer_text(run_turn(agent)) == "Hello."
    assert "eager_input_streaming" in fake.requests[0]["body"]["tools"][0]
    assert "eager_input_streaming" not in fake.requests[1]["body"]["tools"][0]
    run_turn(agent)
    assert "eager_input_streaming" not in fake.requests[2]["body"]["tools"][0]


def test_truncated_reply_does_not_run_the_tool(m):
    conversation = m["conversation"]
    truncated = [
        message_start(),
        *text_block(0, ["Partial"]),
        *tool_use_block(1, "toolu_1", ['{"query": "lea']),
        *message_end("max_tokens"),
    ]
    kb = FakeKb(m)
    events = run_turn(make_agent(m, FakeBedrock([truncated]), kb=kb))
    assert kb.queries == []
    assert of_type(events, "tool_use") == []
    assert answer_text(events) == "Partial\n\n" + conversation.TRUNCATED_TEXT
    assert events[-1]["stopReason"] == "max_tokens"


def test_invalid_tool_input_and_search_failures_return_tool_errors(m):
    bad_input = [
        message_start(),
        *tool_use_block(0, "toolu_1", ['{"q": "leave"}']),
        *message_end("tool_use"),
    ]
    search = [
        message_start(),
        *tool_use_block(0, "toolu_2", ['{"query": "leave"}']),
        *message_end("tool_use"),
    ]
    answer = [message_start(), *text_block(0, ["Sorry."]), *message_end("end_turn")]
    fake = FakeBedrock([bad_input, search, answer])
    kb = FakeKb(m, error=RuntimeError("KB unavailable"))
    events = run_turn(make_agent(m, fake, kb=kb))

    results = of_type(events, "tool_result")
    assert [(r["id"], r["isError"]) for r in results] == [
        ("toolu_1", True),
        ("toolu_2", True),
    ]
    invalid = fake.requests[1]["body"]["messages"][-1]["content"][0]
    assert invalid["is_error"] is True
    assert "INVALID_JSON" in json.loads(invalid["content"])
    failed = fake.requests[2]["body"]["messages"][-1]["content"][0]
    assert failed["is_error"] is True
    assert "search failed" in failed["content"]
    assert kb.queries == ["leave"]


def test_empty_search_results_say_so(m):
    search = [
        message_start(),
        *tool_use_block(0, "toolu_1", ['{"query": "parking"}']),
        *message_end("tool_use"),
    ]
    answer = [
        message_start(),
        *text_block(0, ["Not covered."]),
        *message_end("end_turn"),
    ]
    fake = FakeBedrock([search, answer])
    events = run_turn(make_agent(m, fake, kb=FakeKb(m, chunks=[])))
    assert of_type(events, "tool_result")[0]["resultCount"] == 0
    content = fake.requests[1]["body"]["messages"][-1]["content"][0]["content"]
    assert content[0]["type"] == "text"
    assert "No matching passages" in content[0]["text"]


def test_history_failure_does_not_block_the_answer(m):
    answer = [message_start(), *text_block(0, ["Hello."]), *message_end("end_turn")]
    fake = FakeBedrock([answer])
    memory = FakeMemory(m, load_error=RuntimeError("memory down"))
    events = run_turn(make_agent(m, fake, memory=memory), "Hi")
    assert answer_text(events) == "Hello."
    assert fake.requests[0]["body"]["messages"] == [{"role": "user", "content": "Hi"}]


def test_thinking_display_can_be_turned_off(m):
    answer = [message_start(), *text_block(0, ["Hello."]), *message_end("end_turn")]
    fake = FakeBedrock([answer])
    run_turn(make_agent(m, fake, show_thinking=False, effort="low"), "Hi")
    body = fake.requests[0]["body"]
    assert "thinking" not in body
    assert body["output_config"] == {"effort": "low"}


def test_a_new_question_supersedes_the_running_one(m):
    conversation = m["conversation"]
    registry = conversation.RunRegistry()
    first = registry.start(("u", "s"))
    second = registry.start(("u", "s"))
    assert first.cancelled.is_set() and not second.cancelled.is_set()
    registry.finish(("u", "s"), first)
    assert registry.cancel(("u", "s")) is True
    assert second.cancelled.is_set()
    registry.finish(("u", "s"), second)
    assert registry.cancel(("u", "s")) is False


def test_validate_search_input(m):
    validate = m["conversation"].validate_search_input
    assert validate({"query": "  leave  "}) == "leave"
    assert validate({"query": "x" * 5000}) == "x" * 1000
    for bad in ({}, {"query": ""}, {"query": 3}, {"query": "a", "extra": 1}, "q"):
        assert validate(bad) is None
