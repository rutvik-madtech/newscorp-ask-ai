# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0
"""Sessions API Lambda (infra-cdk/lambdas/sessions): routes, ownership, deletion.

AWS calls go through botocore's Stubber, which checks each request against the
service model and sends nothing.
"""

from __future__ import annotations

import importlib.util
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import boto3
import pytest
from botocore.stub import ANY, Stubber
from kb_agent_helpers import load_pattern

pytest.importorskip("aws_lambda_powertools")

ROOT = Path(__file__).resolve().parents[2]
MEMORY_ID = "AskAiMemory-AbCdEf1234"
TABLE = "ask-ai-sessions"
USER = "0f2c-user"
SESSION = "0b4c7c1e-6f2a-4a53-9a43-7f1f9d6f1a20"
ORIGIN = "https://main.example.amplifyapp.com"
STUB = {
    "region_name": "us-east-1",
    "aws_access_key_id": "AKIDEXAMPLE",
    "aws_secret_access_key": "example-secret",
}


@pytest.fixture
def lam(monkeypatch):
    monkeypatch.setenv("SESSIONS_TABLE_NAME", TABLE)
    monkeypatch.setenv("MEMORY_ID", MEMORY_ID)
    monkeypatch.setenv("CORS_ALLOWED_ORIGINS", f"{ORIGIN},http://localhost:3000")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.setenv("POWERTOOLS_SERVICE_NAME", "sessions-test")
    spec = importlib.util.spec_from_file_location(
        "sessions_lambda", ROOT / "infra-cdk" / "lambdas" / "sessions" / "index.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.table = boto3.resource("dynamodb", **STUB).Table(TABLE)
    module.memory = boto3.client("bedrock-agentcore", **STUB)
    module.ddb_stub = Stubber(module.table.meta.client)
    module.mem_stub = Stubber(module.memory)
    module.ddb_stub.activate()
    module.mem_stub.activate()
    yield module
    module.ddb_stub.deactivate()
    module.mem_stub.deactivate()


def call(module, method, path, *, sub=USER, query=None, body=None, resource=None):
    event = {
        "resource": resource or path,
        "path": path,
        "httpMethod": method,
        "headers": {"Origin": ORIGIN, "Content-Type": "application/json"},
        "multiValueHeaders": {
            "Origin": [ORIGIN],
            "Content-Type": ["application/json"],
        },
        "queryStringParameters": query,
        "multiValueQueryStringParameters": None,
        "pathParameters": None,
        "stageVariables": None,
        "requestContext": {
            "resourcePath": resource or path,
            "httpMethod": method,
            "requestId": "req-1",
            "stage": "prod",
            "path": f"/prod{path}",
            "authorizer": {"claims": {"sub": sub}} if sub else None,
        },
        "body": json.dumps(body) if body is not None else None,
        "isBase64Encoded": False,
    }
    context = SimpleNamespace(
        function_name="sessions",
        memory_limit_in_mb=256,
        invoked_function_arn="arn:aws:lambda:us-east-1:111111111111:function:x",
        aws_request_id="req-1",
    )
    response = module.handler(event, context)
    payload = json.loads(response["body"]) if response.get("body") else None
    headers = dict(response.get("headers") or {})
    for name, values in (response.get("multiValueHeaders") or {}).items():
        headers[name] = values[-1]
    return response["statusCode"], payload, headers


def stamp(minutes):
    return datetime(2026, 12, 1, tzinfo=timezone.utc) + timedelta(minutes=minutes)


def turn_event(event_id, minutes, question, answer, sources=(), status="complete"):
    payload = [{"conversational": {"role": "USER", "content": {"text": question}}}]
    if answer:
        payload.append(
            {"conversational": {"role": "ASSISTANT", "content": {"text": answer}}}
        )
    payload.append(
        {
            "blob": {
                "type": "ask_ai_turn",
                "v": 1,
                "status": status,
                "sources": list(sources),
            }
        }
    )
    return {
        "memoryId": MEMORY_ID,
        "actorId": USER,
        "sessionId": SESSION,
        "eventId": event_id,
        "eventTimestamp": stamp(minutes),
        "payload": payload,
        "metadata": {"turnId": {"stringValue": f"turn-{event_id}"}},
    }


LIST_EVENTS_PARAMS = {
    "memoryId": MEMORY_ID,
    "actorId": USER,
    "sessionId": SESSION,
    "includePayloads": True,
    "maxResults": 100,
}


def test_list_returns_the_callers_chats_newest_first(lam):
    lam.ddb_stub.add_response(
        "query",
        {
            "Items": [
                {
                    "userId": {"S": USER},
                    "sessionId": {"S": SESSION},
                    "title": {"S": "Leave policy"},
                    "createdAt": {"S": "2026-12-01T00:00:00.000Z"},
                    "updatedAt": {"S": "2026-12-02T00:00:00.000Z"},
                    "turnCount": {"N": "3"},
                }
            ],
            "LastEvaluatedKey": {
                "userId": {"S": USER},
                "sessionId": {"S": SESSION},
                "updatedAt": {"S": "2026-12-02T00:00:00.000Z"},
            },
        },
        {
            "TableName": TABLE,
            "IndexName": "byUpdatedAt",
            "KeyConditionExpression": ANY,
            "ScanIndexForward": False,
            "Limit": 2,
        },
    )
    status, body, headers = call(lam, "GET", "/sessions", query={"limit": "2"})
    assert status == 200
    assert body["sessions"] == [
        {
            "sessionId": SESSION,
            "title": "Leave policy",
            "createdAt": "2026-12-01T00:00:00.000Z",
            "updatedAt": "2026-12-02T00:00:00.000Z",
            "turnCount": 3,
        }
    ]
    assert headers.get("Access-Control-Allow-Origin") == ORIGIN
    token = body["nextToken"]

    # The token resumes the same user's listing and nobody else's.
    lam.ddb_stub.add_response(
        "query",
        {"Items": []},
        {
            "TableName": TABLE,
            "IndexName": "byUpdatedAt",
            "KeyConditionExpression": ANY,
            "ScanIndexForward": False,
            "Limit": 50,
            "ExclusiveStartKey": {
                "userId": USER,
                "sessionId": SESSION,
                "updatedAt": "2026-12-02T00:00:00.000Z",
            },
        },
    )
    status, body, _ = call(lam, "GET", "/sessions", query={"nextToken": token})
    assert (status, body["nextToken"]) == (200, None)
    status, _, _ = call(
        lam, "GET", "/sessions", sub="someone-else", query={"nextToken": token}
    )
    assert status == 400
    lam.ddb_stub.assert_no_pending_responses()


def test_requests_without_claims_are_unauthorized(lam):
    status, _, _ = call(lam, "GET", "/sessions", sub=None)
    assert status == 401


def test_get_returns_turns_in_order(lam):
    lam.ddb_stub.add_response(
        "get_item",
        {
            "Item": {
                "userId": {"S": USER},
                "sessionId": {"S": SESSION},
                "title": {"S": "Leave policy"},
                "turnCount": {"N": "2"},
            }
        },
        {
            "TableName": TABLE,
            "Key": {"userId": USER, "sessionId": SESSION},
            "ConsistentRead": True,
        },
    )
    lam.mem_stub.add_response(
        "list_events",
        {
            "events": [
                turn_event("2#bb", 2, "And carry-over?", "", status="cancelled"),
                turn_event(
                    "1#aa",
                    1,
                    "How much leave?",
                    "25 days.[1]",
                    sources=[{"n": 1, "title": "Leave", "uri": "s3://d/leave.pdf"}],
                ),
            ]
        },
        LIST_EVENTS_PARAMS,
    )
    status, body, _ = call(
        lam, "GET", f"/sessions/{SESSION}", resource="/sessions/{sessionId}"
    )
    assert status == 200
    assert body["session"]["title"] == "Leave policy"
    assert [
        (t["question"], t["answer"], t["status"], t["turnId"]) for t in body["turns"]
    ] == [
        ("How much leave?", "25 days.[1]", "complete", "turn-1#aa"),
        ("And carry-over?", "", "cancelled", "turn-2#bb"),
    ]
    assert body["turns"][0]["sources"][0]["uri"] == "s3://d/leave.pdf"
    assert body["turns"][0]["createdAt"].startswith("2026-12-01T00:01:00")


def test_get_unknown_chat_is_not_found(lam):
    lam.ddb_stub.add_response("get_item", {})
    lam.mem_stub.add_response("list_events", {"events": []})
    status, _, _ = call(lam, "GET", f"/sessions/{SESSION}")
    assert status == 404


def test_invalid_session_ids_are_rejected(lam):
    status, _, _ = call(lam, "GET", "/sessions/bad*id")
    assert status in (400, 404)
    status, _, _ = call(lam, "DELETE", "/sessions/_leading-underscore")
    assert status == 400


def test_rename_sets_a_user_title(lam):
    lam.ddb_stub.add_response(
        "update_item",
        {
            "Attributes": {
                "userId": {"S": USER},
                "sessionId": {"S": SESSION},
                "title": {"S": "My leave questions"},
                "titleSource": {"S": "user"},
                "turnCount": {"N": "1"},
            }
        },
        {
            "TableName": TABLE,
            "Key": {"userId": USER, "sessionId": SESSION},
            "UpdateExpression": "SET title = :title, titleSource = :user",
            "ConditionExpression": "attribute_exists(userId)",
            "ExpressionAttributeValues": {
                ":title": "My leave questions",
                ":user": "user",
            },
            "ReturnValues": "ALL_NEW",
        },
    )
    status, body, _ = call(
        lam,
        "PATCH",
        f"/sessions/{SESSION}",
        body={"title": "  My   leave questions "},
    )
    assert (status, body["session"]["title"]) == (200, "My leave questions")


def test_rename_validation_and_missing_chat(lam):
    for bad in ({}, {"title": "   "}, {"title": 5}):
        status, _, _ = call(lam, "PATCH", f"/sessions/{SESSION}", body=bad)
        assert status == 400
    lam.ddb_stub.add_client_error(
        "update_item", service_error_code="ConditionalCheckFailedException"
    )
    status, _, _ = call(lam, "PATCH", f"/sessions/{SESSION}", body={"title": "x"})
    assert status == 404


def test_delete_removes_events_summaries_and_the_item(lam):
    namespace = f"/summaries/{USER}/{SESSION}"
    lam.mem_stub.add_response(
        "list_events",
        {
            "events": [
                turn_event("1#aa", 1, "Q1", "A1"),
                turn_event("2#bb", 2, "Q2", ""),
            ]
        },
        LIST_EVENTS_PARAMS,
    )
    for event_id in ("1#aa", "2#bb"):
        lam.mem_stub.add_response(
            "delete_event",
            {"eventId": event_id},
            {
                "memoryId": MEMORY_ID,
                "actorId": USER,
                "sessionId": SESSION,
                "eventId": ANY,
            },
        )
    record_id = "mem-" + "a" * 36
    lam.mem_stub.add_response(
        "list_memory_records",
        {
            "memoryRecordSummaries": [
                {
                    "memoryRecordId": record_id,
                    "content": {"text": "Asked about leave"},
                    "memoryStrategyId": "SessionSummarizer-abc",
                    "namespaces": [namespace],
                    "createdAt": stamp(3),
                }
            ]
        },
        {"memoryId": MEMORY_ID, "namespace": namespace, "maxResults": 100},
    )
    lam.mem_stub.add_response(
        "batch_delete_memory_records",
        {"successfulRecords": [], "failedRecords": []},
        {
            "memoryId": MEMORY_ID,
            "records": [{"memoryRecordId": record_id, "namespace": namespace}],
        },
    )
    lam.ddb_stub.add_response(
        "delete_item",
        {},
        {"TableName": TABLE, "Key": {"userId": USER, "sessionId": SESSION}},
    )
    status, body, _ = call(lam, "DELETE", f"/sessions/{SESSION}")
    assert (status, body) == (200, {"deleted": True, "sessionId": SESSION})
    lam.mem_stub.assert_no_pending_responses()
    lam.ddb_stub.assert_no_pending_responses()


def test_aws_failures_return_a_json_500(lam):
    lam.ddb_stub.add_client_error("query", service_error_code="InternalServerError")
    status, body, headers = call(lam, "GET", "/sessions")
    assert (status, body) == (500, {"message": "Internal server error"})
    assert headers.get("Access-Control-Allow-Origin") == ORIGIN


def test_reader_matches_the_agents_reader(lam, monkeypatch):
    agent_memory = load_pattern(monkeypatch)["memory_store"]
    events = [
        turn_event("3#cc", 3, "Third", "", status="error"),
        turn_event("1#aa", 1, "First", "One.[1]", sources=[{"n": 1, "uri": "s3://x"}]),
        turn_event("2#bb", 2, "Second", "Two.", status="cancelled"),
        {
            "eventId": "4#dd",
            "eventTimestamp": stamp(4),
            "payload": [
                {"conversational": {"role": "USER", "content": {"text": "Hi"}}}
            ],
        },
        {
            "eventId": "5#ee",
            "eventTimestamp": stamp(5),
            "payload": [
                {"conversational": {"role": "ASSISTANT", "content": {"text": "Hey"}}}
            ],
        },
    ]
    ours = [
        (t["question"], t["answer"], t["status"], t["sources"], t["turnId"])
        for t in lam.events_to_turns(events)
    ]
    theirs = [
        (t.question, t.answer, t.status, t.sources, t.turn_id)
        for t in agent_memory.events_to_turns(events)
    ]
    assert ours == theirs
