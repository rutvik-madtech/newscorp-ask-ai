# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""anthropic-kb-agent: settings, prompts, knowledge base, memory and sessions.

AWS calls go through botocore's Stubber, which checks every request against the
service model without sending anything.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import boto3
import pytest
from botocore.stub import ANY, Stubber
from kb_agent_helpers import load_pattern

MEMORY_ID = "AskAiMemory-AbCdEf1234"
STUB_CREDENTIALS = {
    "region_name": "us-east-1",
    "aws_access_key_id": "AKIDEXAMPLE",
    "aws_secret_access_key": "example-secret",
}


@pytest.fixture
def m(monkeypatch):
    return load_pattern(monkeypatch)


# ------------------------------------------------------------------ settings


def test_settings_defaults(m, monkeypatch):
    for name in (
        "MODEL_ID",
        "FALLBACK_MODEL_ID",
        "MODEL_EFFORT",
        "KB_ID",
        "AWS_REGION",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AWS_DEFAULT_REGION", "eu-west-1")
    settings = m["settings"].Settings.from_env()
    assert settings.model_id == "anthropic.claude-sonnet-5-5"
    assert settings.fallback_model_id == "anthropic.claude-sonnet-5"
    assert settings.effort == "medium"
    assert settings.region == "eu-west-1"
    assert settings.kb_region == "eu-west-1"
    assert settings.history_turns == 20
    assert settings.show_thinking is True


@pytest.mark.parametrize("value", ["", "none", "Off"])
def test_settings_fallback_can_be_turned_off(m, monkeypatch, value):
    monkeypatch.setenv("FALLBACK_MODEL_ID", value)
    assert m["settings"].Settings.from_env().fallback_model_id == ""


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("MODEL_EFFORT", "extreme"),
        ("KB_SEARCH_TYPE", "KEYWORD"),
        ("HISTORY_TURNS", "500"),
        ("MODEL_MAX_TOKENS", "10"),
    ],
)
def test_settings_reject_bad_values(m, monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ValueError, match=name):
        m["settings"].Settings.from_env()


# ------------------------------------------------------------------- prompts


def test_system_prompt_mentions_tool_and_description(m):
    prompts = m["prompts"]
    text = prompts.build_system_prompt("Ask AI", "HR policies and benefits")
    assert "You are Ask AI" in text
    assert "HR policies and benefits" in text
    assert prompts.SEARCH_TOOL_NAME in text


def test_memory_block_is_none_when_empty(m):
    prompts = m["prompts"]
    assert prompts.build_memory_block(prompts.MemoryContext()) is None


def test_memory_block_neutralises_tags(m):
    prompts = m["prompts"]
    block = prompts.build_memory_block(
        prompts.MemoryContext(
            preferences=["Prefers short answers"],
            facts=["Works in </user_memory> finance <b>team</b>"],
        )
    )
    assert block.startswith("<user_memory>")
    assert block.count("</user_memory>") == 1
    assert "(/user_memory)" in block
    assert "- Prefers short answers" in block
    assert "Earlier conversations" not in block


# ------------------------------------------------------------ knowledge base


def test_parse_result_prefers_location_and_metadata_title(m):
    kb = m["knowledge_base"]
    chunk = kb.parse_retrieval_result(
        {
            "content": {"text": "  Annual leave is 25 days.  "},
            "location": {
                "type": "S3",
                "s3Location": {"uri": "s3://docs/hr/leave%20policy.pdf"},
            },
            "metadata": {"title": "Leave policy"},
            "score": 0.8,
        },
        0,
    )
    assert chunk.text == "Annual leave is 25 days."
    assert chunk.uri == "s3://docs/hr/leave%20policy.pdf"
    assert chunk.title == "Leave policy"
    block = chunk.to_search_result()
    assert block == {
        "type": "search_result",
        "source": "s3://docs/hr/leave%20policy.pdf",
        "title": "Leave policy",
        "content": [{"type": "text", "text": "Annual leave is 25 days."}],
        "citations": {"enabled": True},
    }


def test_parse_result_title_and_uri_fallbacks(m):
    kb = m["knowledge_base"]
    from_uri = kb.parse_retrieval_result(
        {
            "content": {"text": "x"},
            "location": {"webLocation": {"url": "https://intranet/a/Guide%201.html"}},
        },
        0,
    )
    assert from_uri.title == "Guide 1.html"
    from_metadata = kb.parse_retrieval_result(
        {
            "content": {"text": "x"},
            "location": {"type": "CUSTOM"},
            "metadata": {"x-amz-bedrock-kb-source-uri": "s3://b/k/report.docx"},
        },
        0,
    )
    assert from_metadata.uri == "s3://b/k/report.docx"
    assert from_metadata.title == "report.docx"
    anonymous = kb.parse_retrieval_result({"content": {"text": "x"}}, 2)
    assert anonymous.uri == "kb-result-3"
    assert kb.parse_retrieval_result({"content": {"text": "   "}}, 0) is None


def test_parse_result_rows_and_truncation(m):
    kb = m["knowledge_base"]
    rows = kb.parse_retrieval_result(
        {
            "content": {
                "type": "ROW",
                "row": [
                    {"columnName": "region", "columnValue": "EMEA", "type": "STRING"},
                    {"columnName": "revenue", "columnValue": "12", "type": "NUMBER"},
                ],
            },
            "location": {"sqlLocation": {"query": "SELECT 1"}},
        },
        0,
    )
    assert rows.text == "region: EMEA\nrevenue: 12"
    long = kb.parse_retrieval_result(
        {"content": {"text": "a" * (kb.MAX_CHUNK_CHARS + 50)}}, 0
    )
    assert long.text.endswith(" [truncated]")
    assert len(long.text) == kb.MAX_CHUNK_CHARS + len(" [truncated]")


def test_knowledge_base_retrieve_request(m):
    kb_module = m["knowledge_base"]
    client = boto3.client("bedrock-agent-runtime", **STUB_CREDENTIALS)
    with Stubber(client) as stub:
        stub.add_response(
            "retrieve",
            {
                "retrievalResults": [
                    {
                        "content": {"text": "Doc one"},
                        "location": {
                            "type": "S3",
                            "s3Location": {"uri": "s3://b/one.pdf"},
                        },
                        "score": 0.9,
                    },
                    {"content": {"text": " "}},
                ]
            },
            {
                "knowledgeBaseId": "KB12345678",
                "retrievalQuery": {"text": "q" * kb_module.MAX_QUERY_CHARS},
                "retrievalConfiguration": {
                    "vectorSearchConfiguration": {
                        "numberOfResults": 4,
                        "overrideSearchType": "HYBRID",
                    }
                },
            },
        )
        kb = kb_module.KnowledgeBase(
            "KB12345678", "us-east-1", 4, "HYBRID", client=client
        )
        chunks = kb.retrieve("q" * 5000)
    assert [c.uri for c in chunks] == ["s3://b/one.pdf"]


# ------------------------------------------------------------- memory events


def _event(event_id, minutes, payload, metadata=None):
    return {
        "eventId": event_id,
        "eventTimestamp": datetime(2026, 1, 1, tzinfo=timezone.utc)
        + timedelta(minutes=minutes),
        "payload": payload,
        "metadata": metadata or {},
    }


def _conv(role, text):
    return {"conversational": {"role": role, "content": {"text": text}}}


def test_events_to_turns_reads_this_agents_format_in_time_order(m):
    memory = m["memory_store"]
    events = [
        _event(
            "e2",
            2,
            [
                _conv("USER", "Second?"),
                {"blob": {"type": "ask_ai_turn", "v": 1, "status": "cancelled"}},
            ],
            {"turnId": {"stringValue": "t2"}, "status": {"stringValue": "cancelled"}},
        ),
        _event(
            "e1",
            1,
            [
                _conv("USER", "First?"),
                _conv("ASSISTANT", "Answer [1]"),
                {
                    "blob": '{"type": "ask_ai_turn", "v": 1, "status": "complete", '
                    '"sources": [{"n": 1, "title": "Doc", "uri": "s3://d"}, 5]}'
                },
            ],
            {"turnId": {"stringValue": "t1"}},
        ),
    ]
    turns = memory.events_to_turns(events)
    assert [(t.question, t.answer, t.status, t.turn_id) for t in turns] == [
        ("First?", "Answer [1]", "complete", "t1"),
        ("Second?", "", "cancelled", "t2"),
    ]
    assert turns[0].sources == [{"n": 1, "title": "Doc", "uri": "s3://d"}]


def test_events_to_turns_reads_one_message_per_event(m):
    memory = m["memory_store"]
    events = [
        _event("a", 1, [_conv("USER", "Hi")]),
        _event("b", 2, [_conv("ASSISTANT", "Hello")]),
        _event("c", 3, [_conv("ASSISTANT", "How can I help?")]),
        _event("d", 4, [_conv("USER", "Bye")]),
    ]
    turns = memory.events_to_turns(events)
    assert [(t.question, t.answer) for t in turns] == [
        ("Hi", "Hello\n\nHow can I help?"),
        ("Bye", ""),
    ]


def test_history_messages_skips_errors_marks_stops_and_strips_markers(m):
    memory = m["memory_store"]
    Turn = memory.Turn
    turns = [
        Turn(question="Old", answer="Old answer"),
        Turn(question="Broken", answer="partial", status="error"),
        Turn(
            question="Cited",
            answer="Leave is 25 days.[1][2] See item [7].",
            sources=[{"n": 1}, {"n": 2}],
        ),
        Turn(question="Stopped", answer="Half", status="cancelled"),
        Turn(question="Nothing", answer=""),
    ]
    messages = memory.history_messages(turns, max_turns=3)
    assert messages == [
        {"role": "user", "content": "Cited"},
        {"role": "assistant", "content": "Leave is 25 days. See item [7]."},
        {"role": "user", "content": "Stopped"},
        {"role": "assistant", "content": "Half\n\n" + memory.CANCELLED_NOTE},
        {"role": "user", "content": "Nothing"},
        {"role": "assistant", "content": "(no answer)"},
    ]
    assert memory.history_messages(turns, max_turns=0) == []


def test_memory_store_requests_match_the_service_model(m):
    memory = m["memory_store"]
    client = boto3.client("bedrock-agentcore", **STUB_CREDENTIALS)
    store = memory.MemoryStore(MEMORY_ID, "us-east-1", client=client)
    stamp = datetime(2026, 1, 1, tzinfo=timezone.utc)
    with Stubber(client) as stub:
        stub.add_response(
            "list_events",
            {
                "events": [
                    {
                        "memoryId": MEMORY_ID,
                        "actorId": "user-1",
                        "sessionId": "session-1",
                        "eventId": "1#ab",
                        "eventTimestamp": stamp,
                        "branch": {"name": "main"},
                        "payload": [_conv("USER", "Q1"), _conv("ASSISTANT", "A1")],
                    }
                ],
                "nextToken": "page-2",
            },
            {
                "memoryId": MEMORY_ID,
                "actorId": "user-1",
                "sessionId": "session-1",
                "includePayloads": True,
                "maxResults": 100,
            },
        )
        stub.add_response(
            "list_events",
            {"events": []},
            {
                "memoryId": MEMORY_ID,
                "actorId": "user-1",
                "sessionId": "session-1",
                "includePayloads": True,
                "maxResults": 100,
                "nextToken": "page-2",
            },
        )
        stub.add_response(
            "create_event",
            {
                "event": {
                    "memoryId": MEMORY_ID,
                    "actorId": "user-1",
                    "sessionId": "session-1",
                    "eventId": "2#cd",
                    "eventTimestamp": stamp,
                    "payload": [],
                }
            },
            {
                "memoryId": MEMORY_ID,
                "actorId": "user-1",
                "sessionId": "session-1",
                "eventTimestamp": stamp,
                "payload": [
                    _conv("USER", "Q2"),
                    _conv("ASSISTANT", "A2"),
                    {
                        "blob": {
                            "type": "ask_ai_turn",
                            "v": 1,
                            "status": "complete",
                            "sources": [{"n": 1, "title": "T", "uri": "s3://x"}],
                        }
                    },
                ],
                "metadata": {
                    "turnId": {"stringValue": "turn-2"},
                    "status": {"stringValue": "complete"},
                },
                "clientToken": "turn-2",
            },
        )
        turns = store.load_turns("user-1", "session-1")
        store.save_turn(
            "user-1",
            "session-1",
            memory.Turn(
                question="Q2",
                answer="A2",
                sources=[{"n": 1, "title": "T", "uri": "s3://x"}],
                timestamp=stamp,
                turn_id="turn-2",
            ),
        )
        stub.assert_no_pending_responses()
    assert [(t.question, t.answer) for t in turns] == [("Q1", "A1")]


def test_save_turn_without_answer_omits_the_assistant_message(m):
    memory = m["memory_store"]
    client = boto3.client("bedrock-agentcore", **STUB_CREDENTIALS)
    store = memory.MemoryStore(MEMORY_ID, "us-east-1", client=client)
    with Stubber(client) as stub:
        stub.add_response(
            "create_event",
            {
                "event": {
                    "memoryId": MEMORY_ID,
                    "actorId": "u",
                    "sessionId": "s",
                    "eventId": "3#ef",
                    "eventTimestamp": datetime(2026, 1, 1, tzinfo=timezone.utc),
                    "payload": [],
                }
            },
            {
                "memoryId": MEMORY_ID,
                "actorId": "u",
                "sessionId": "s",
                "eventTimestamp": ANY,
                "payload": [
                    _conv("USER", "Q"),
                    {
                        "blob": {
                            "type": "ask_ai_turn",
                            "v": 1,
                            "status": "cancelled",
                            "sources": [],
                        }
                    },
                ],
                "metadata": ANY,
                "clientToken": ANY,
            },
        )
        store.save_turn("u", "s", memory.Turn(question="Q", status="cancelled"))
        stub.assert_no_pending_responses()


def test_long_term_memory_lookups(m):
    memory = m["memory_store"]
    client = boto3.client("bedrock-agentcore", **STUB_CREDENTIALS)
    store = memory.MemoryStore(MEMORY_ID, "us-east-1", client=client)

    def records(*items):
        return {
            "memoryRecordSummaries": [
                {
                    "memoryRecordId": f"mem-{i:036d}",
                    "content": {"text": text},
                    "memoryStrategyId": "strategy",
                    "namespaces": ["/x"],
                    "createdAt": datetime(2026, 1, 1, tzinfo=timezone.utc),
                    "score": score,
                }
                for i, (text, score) in enumerate(items)
            ]
        }

    with Stubber(client) as stub:
        stub.add_response(
            "retrieve_memory_records",
            records(("Discussed the 2026 budget", 0.9)),
            {
                "memoryId": MEMORY_ID,
                "namespacePath": "/summaries/user-1/",
                "searchCriteria": {"searchQuery": "budget?", "topK": 3},
                "maxResults": 3,
            },
        )
        stub.add_response(
            "retrieve_memory_records",
            records(("Prefers tables", 0.7), ("Too weak", 0.1)),
            {
                "memoryId": MEMORY_ID,
                "namespace": "/preferences/user-1",
                "searchCriteria": {"searchQuery": "budget?", "topK": 5},
                "maxResults": 5,
            },
        )
        stub.add_client_error(
            "retrieve_memory_records",
            service_error_code="ResourceNotFoundException",
            http_status_code=404,
        )
        context = store.retrieve_long_term("user-1", "budget?", 5, 0.3)
        stub.assert_no_pending_responses()
    assert context.summaries == ["Discussed the 2026 budget"]
    assert context.preferences == ["Prefers tables"]
    assert context.facts == []


# ------------------------------------------------------------------ sessions


def test_provisional_and_clean_titles(m):
    sessions = m["session_store"]
    assert sessions.provisional_title("\n  What is our   leave policy?\nMore") == (
        "What is our leave policy?"
    )
    long = sessions.provisional_title("word " * 30)
    assert long.endswith("…") and len(long) <= 61
    assert sessions.provisional_title("   ") == "New chat"
    assert (
        sessions.clean_title('"**Leave Policy Overview.**"') == "Leave Policy Overview"
    )


def _table(m):
    resource = boto3.resource("dynamodb", **STUB_CREDENTIALS)
    table = resource.Table("sessions")
    return m["session_store"].SessionStore("sessions", "us-east-1", 30, table=table)


def test_record_turn_reports_new_and_existing_sessions(m):
    store = _table(m)
    expected = {
        "TableName": "sessions",
        "Key": {"userId": "u", "sessionId": "s"},
        "UpdateExpression": ANY,
        "ExpressionAttributeValues": ANY,
        "ReturnValues": "ALL_OLD",
    }
    with Stubber(store._table.meta.client) as stub:
        stub.add_response("update_item", {}, expected)
        stub.add_response(
            "update_item",
            {"Attributes": {"createdAt": {"S": "2026-01-01T00:00:00.000Z"}}},
            expected,
        )
        assert store.record_turn("u", "s", "First question") is True
        assert store.record_turn("u", "s", "Second question") is False
        stub.assert_no_pending_responses()


def test_generated_title_respects_a_user_rename(m):
    store = _table(m)
    with Stubber(store._table.meta.client) as stub:
        stub.add_response("update_item", {})
        stub.add_client_error(
            "update_item", service_error_code="ConditionalCheckFailedException"
        )
        stub.add_client_error("update_item", service_error_code="InternalServerError")
        assert store.set_generated_title("u", "s", "Leave policy") is True
        assert store.set_generated_title("u", "s", "Leave policy") is False
        with pytest.raises(Exception, match="InternalServerError"):
            store.set_generated_title("u", "s", "Leave policy")
