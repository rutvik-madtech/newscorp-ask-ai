# Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
# SPDX-License-Identifier: Apache-2.0

"""Sessions API Lambda: the signed-in user's chats for the sidebar.

Routes (all behind the Cognito authorizer; the user is the token's ``sub``):

    GET    /sessions                 list chats, most recently active first
    GET    /sessions/{sessionId}     one chat with its turns, for reopening it
    PATCH  /sessions/{sessionId}     rename: {"title": "..."}
    DELETE /sessions/{sessionId}     delete the chat, its history and its summary

Chat metadata lives in DynamoDB (written by the agent); the turns live in
AgentCore Memory as one event per turn. ``events_to_turns`` below reads the
format that patterns/anthropic-kb-agent/memory_store.py writes; keep the two
in step (tests/unit/test_sessions_lambda.py checks that they agree).
"""

from __future__ import annotations

import base64
import binascii
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from decimal import Decimal
from typing import Any

import boto3
from aws_lambda_powertools import Logger
from aws_lambda_powertools.event_handler import (
    APIGatewayRestResolver,
    CORSConfig,
    Response,
    content_types,
)
from aws_lambda_powertools.event_handler.exceptions import (
    BadRequestError,
    NotFoundError,
    UnauthorizedError,
)
from aws_lambda_powertools.logging.correlation_paths import API_GATEWAY_REST
from aws_lambda_powertools.utilities.typing import LambdaContext
from boto3.dynamodb.conditions import Key
from botocore.config import Config
from botocore.exceptions import ClientError

TABLE_NAME = os.environ["SESSIONS_TABLE_NAME"]
INDEX_NAME = os.environ.get("SESSIONS_INDEX_NAME", "byUpdatedAt")
MEMORY_ID = os.environ["MEMORY_ID"]
CORS_ALLOWED_ORIGINS = os.environ.get("CORS_ALLOWED_ORIGINS", "")

SESSION_ID_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,99}$")
MAX_TITLE_CHARS = 80
DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 100
MAX_EVENTS = 1000
TURN_BLOB_TYPE = "ask_ai_turn"
STATUSES = ("complete", "cancelled", "error")

cors_origins = [o.strip() for o in CORS_ALLOWED_ORIGINS.split(",") if o.strip()]
cors_config = CORSConfig(
    allow_origin=cors_origins[0] if cors_origins else "*",
    extra_origins=cors_origins[1:] or None,
    allow_headers=["Content-Type", "Authorization"],
    allow_credentials=bool(cors_origins),
)

logger = Logger()
app = APIGatewayRestResolver(cors=cors_config)

_retry = Config(retries={"max_attempts": 4, "mode": "adaptive"})
table = boto3.resource("dynamodb", config=_retry).Table(TABLE_NAME)
memory = boto3.client("bedrock-agentcore", config=_retry)


# --------------------------------------------------------------------- helpers


def _user_id() -> str:
    authorizer = app.current_event.request_context.authorizer
    claims = (authorizer.get("claims") if authorizer else None) or {}
    user_id = claims.get("sub")
    if not user_id:
        raise UnauthorizedError("Unauthorized")
    return user_id


def _check_session_id(session_id: str) -> str:
    if not SESSION_ID_PATTERN.match(session_id or ""):
        raise BadRequestError("Invalid sessionId")
    return session_id


def _plain(value: Any) -> Any:
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    return value


def _session_json(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "sessionId": item["sessionId"],
        "title": item.get("title") or "New chat",
        "createdAt": item.get("createdAt"),
        "updatedAt": item.get("updatedAt"),
        "turnCount": _plain(item.get("turnCount", 0)),
    }


def _encode_token(key: dict[str, Any] | None) -> str | None:
    if not key:
        return None
    raw = json.dumps({k: _plain(v) for k, v in key.items()}, sort_keys=True)
    return base64.urlsafe_b64encode(raw.encode()).decode()


def _decode_token(token: str, user_id: str) -> dict[str, Any]:
    try:
        key = json.loads(base64.urlsafe_b64decode(token.encode()))
    except (ValueError, binascii.Error) as error:
        raise BadRequestError("Invalid nextToken") from error
    if not isinstance(key, dict) or key.get("userId") != user_id:
        raise BadRequestError("Invalid nextToken")
    return key


def _error_code(error: ClientError) -> str:
    return error.response.get("Error", {}).get("Code", "")


# ---------------------------------------------------------- memory: chat turns


def _event_sort_key(event: dict[str, Any]) -> tuple[float, str]:
    stamp = event.get("eventTimestamp")
    return (
        stamp.timestamp() if isinstance(stamp, datetime) else 0.0,
        str(event.get("eventId", "")),
    )


def _blob_dict(blob: Any) -> dict[str, Any] | None:
    if isinstance(blob, str):
        try:
            blob = json.loads(blob)
        except ValueError:
            return None
    return blob if isinstance(blob, dict) else None


def _metadata_value(event: dict[str, Any], key: str) -> str | None:
    value = (event.get("metadata") or {}).get(key) or {}
    return value.get("stringValue") if isinstance(value, dict) else None


def events_to_turns(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Group memory events into turns, oldest first (mirrors the agent's reader)."""
    turns: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for event in sorted(events, key=_event_sort_key):
        stamp = event.get("eventTimestamp")
        created = stamp.isoformat() if isinstance(stamp, datetime) else None
        for item in event.get("payload") or []:
            conversational = item.get("conversational")
            if conversational:
                role = conversational.get("role")
                text = (conversational.get("content") or {}).get("text") or ""
                if role == "USER":
                    current = {
                        "turnId": _metadata_value(event, "turnId"),
                        "question": text,
                        "answer": "",
                        "sources": [],
                        "status": _metadata_value(event, "status") or "complete",
                        "createdAt": created,
                    }
                    turns.append(current)
                elif role == "ASSISTANT":
                    if current is None:
                        current = {
                            "turnId": None,
                            "question": "",
                            "answer": "",
                            "sources": [],
                            "status": "complete",
                            "createdAt": created,
                        }
                        turns.append(current)
                    answer = current["answer"]
                    current["answer"] = f"{answer}\n\n{text}" if answer else text
                continue
            blob = _blob_dict(item.get("blob"))
            if blob and blob.get("type") == TURN_BLOB_TYPE and current is not None:
                sources = blob.get("sources")
                if isinstance(sources, list):
                    current["sources"] = [s for s in sources if isinstance(s, dict)]
                if blob.get("status") in STATUSES:
                    current["status"] = blob["status"]
    for turn in turns:
        if turn["status"] not in STATUSES:
            turn["status"] = "complete"
    return turns


def _list_events(user_id: str, session_id: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    params: dict[str, Any] = {
        "memoryId": MEMORY_ID,
        "actorId": user_id,
        "sessionId": session_id,
        "includePayloads": True,
        "maxResults": 100,
    }
    while len(events) < MAX_EVENTS:
        try:
            response = memory.list_events(**params)
        except ClientError as error:
            if _error_code(error) == "ResourceNotFoundException":
                break
            raise
        events.extend(response.get("events", []))
        if not response.get("nextToken"):
            break
        params["nextToken"] = response["nextToken"]
    return events


def _delete_events(user_id: str, session_id: str, events: list[dict]) -> None:
    def delete(event: dict[str, Any]) -> None:
        try:
            memory.delete_event(
                memoryId=MEMORY_ID,
                actorId=user_id,
                sessionId=session_id,
                eventId=event["eventId"],
            )
        except ClientError as error:
            if _error_code(error) != "ResourceNotFoundException":
                raise

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(delete, events))


def _delete_session_summaries(user_id: str, session_id: str) -> int:
    """Remove the long-term summary of this chat (facts and preferences stay)."""
    namespace = f"/summaries/{user_id}/{session_id}"
    record_ids: list[str] = []
    params: dict[str, Any] = {
        "memoryId": MEMORY_ID,
        "namespace": namespace,
        "maxResults": 100,
    }
    try:
        while True:
            response = memory.list_memory_records(**params)
            record_ids.extend(
                r["memoryRecordId"] for r in response.get("memoryRecordSummaries", [])
            )
            if not response.get("nextToken"):
                break
            params["nextToken"] = response["nextToken"]
        for start in range(0, len(record_ids), 100):
            memory.batch_delete_memory_records(
                memoryId=MEMORY_ID,
                records=[
                    {"memoryRecordId": record_id, "namespace": namespace}
                    for record_id in record_ids[start : start + 100]
                ],
            )
    except ClientError as error:
        # No summary strategy, or nothing extracted yet: nothing to remove.
        logger.warning("Could not remove chat summaries: %s", _error_code(error))
    return len(record_ids)


# ---------------------------------------------------------------------- routes


@app.get("/sessions")
def list_sessions() -> dict[str, Any]:
    user_id = _user_id()
    raw_limit = app.current_event.get_query_string_value("limit") or ""
    try:
        limit = int(raw_limit) if raw_limit else DEFAULT_PAGE_SIZE
    except ValueError as error:
        raise BadRequestError("limit must be a number") from error
    params: dict[str, Any] = {
        "IndexName": INDEX_NAME,
        "KeyConditionExpression": Key("userId").eq(user_id),
        "ScanIndexForward": False,
        "Limit": max(1, min(limit, MAX_PAGE_SIZE)),
    }
    token = app.current_event.get_query_string_value("nextToken")
    if token:
        params["ExclusiveStartKey"] = _decode_token(token, user_id)
    response = table.query(**params)
    return {
        "sessions": [_session_json(item) for item in response.get("Items", [])],
        "nextToken": _encode_token(response.get("LastEvaluatedKey")),
    }


@app.get("/sessions/<session_id>")
def get_session(session_id: str) -> dict[str, Any]:
    user_id = _user_id()
    _check_session_id(session_id)
    item = table.get_item(
        Key={"userId": user_id, "sessionId": session_id}, ConsistentRead=True
    ).get("Item")
    events = _list_events(user_id, session_id)
    if item is None and not events:
        raise NotFoundError("Chat not found")
    turns = events_to_turns(events)
    session = _session_json(item or {"sessionId": session_id})
    if item is None:
        session["turnCount"] = len(turns)
    return {"session": session, "turns": turns}


@app.patch("/sessions/<session_id>")
def rename_session(session_id: str) -> dict[str, Any]:
    user_id = _user_id()
    _check_session_id(session_id)
    raw = app.current_event.decoded_body
    try:
        body = json.loads(raw) if raw else {}
    except ValueError as error:
        raise BadRequestError("The body must be JSON") from error
    title = body.get("title") if isinstance(body, dict) else None
    if not isinstance(title, str) or not title.strip():
        raise BadRequestError("title is required")
    title = " ".join(title.split())[:MAX_TITLE_CHARS]
    try:
        response = table.update_item(
            Key={"userId": user_id, "sessionId": session_id},
            UpdateExpression="SET title = :title, titleSource = :user",
            ConditionExpression="attribute_exists(userId)",
            ExpressionAttributeValues={":title": title, ":user": "user"},
            ReturnValues="ALL_NEW",
        )
    except ClientError as error:
        if _error_code(error) == "ConditionalCheckFailedException":
            raise NotFoundError("Chat not found") from error
        raise
    return {"session": _session_json(response["Attributes"])}


@app.delete("/sessions/<session_id>")
def delete_session(session_id: str) -> dict[str, Any]:
    user_id = _user_id()
    _check_session_id(session_id)
    events = _list_events(user_id, session_id)
    _delete_events(user_id, session_id, events)
    summaries = _delete_session_summaries(user_id, session_id)
    table.delete_item(Key={"userId": user_id, "sessionId": session_id})
    logger.info("Deleted chat", extra={"events": len(events), "summaries": summaries})
    return {"deleted": True, "sessionId": session_id}


@app.exception_handler(ClientError)
def aws_error(error: ClientError) -> Response:
    logger.error("AWS call failed: %s", _error_code(error))
    return Response(
        status_code=500,
        content_type=content_types.APPLICATION_JSON,
        body=json.dumps({"message": "Internal server error"}),
    )


@logger.inject_lambda_context(correlation_id_path=API_GATEWAY_REST)
def handler(event: dict, context: LambdaContext) -> dict:
    return app.resolve(event, context)
