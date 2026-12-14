"""Chat session metadata in DynamoDB, for the sidebar.

Table keys: ``userId`` (partition, the Cognito ``sub``) and ``sessionId`` (sort).
The sessions Lambda (infra-cdk/lambdas/sessions) lists, renames and deletes
these items; the agent creates them and keeps ``updatedAt`` current.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from typing import Any

import boto3
from botocore.exceptions import ClientError

logger = logging.getLogger(__name__)

MAX_TITLE_CHARS = 80
PROVISIONAL_TITLE_CHARS = 60


def provisional_title(question: str) -> str:
    """A title from the first question: its first line, cut at a word boundary."""
    first_line = next(
        (line for line in question.splitlines() if line.strip()), question
    )
    text = " ".join(first_line.split())
    if len(text) <= PROVISIONAL_TITLE_CHARS:
        return text or "New chat"
    cut = text[:PROVISIONAL_TITLE_CHARS].rsplit(" ", 1)[0]
    return (cut or text[:PROVISIONAL_TITLE_CHARS]).rstrip(" ,.;:") + "…"


def clean_title(raw: str) -> str:
    text = " ".join(raw.split()).strip().strip("\"'“”‘’`*#").strip()
    text = text.rstrip(".!?;:,")
    return text[:MAX_TITLE_CHARS].strip()


def _now_iso() -> str:
    return (
        datetime.now(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )


class SessionStore:
    """DynamoDB calls for session metadata. All methods block; call them in a thread."""

    def __init__(
        self, table_name: str, region: str, ttl_days: int, table: Any | None = None
    ) -> None:
        self.ttl_seconds = ttl_days * 24 * 3600
        self._table = table or boto3.resource("dynamodb", region_name=region).Table(
            table_name
        )

    def record_turn(self, user_id: str, session_id: str, question: str) -> bool:
        """Create or touch the session item. Returns True when the session is new."""
        now = _now_iso()
        response = self._table.update_item(
            Key={"userId": user_id, "sessionId": session_id},
            UpdateExpression=(
                "SET createdAt = if_not_exists(createdAt, :now), updatedAt = :now, "
                "title = if_not_exists(title, :title), expiresAt = :expires "
                "ADD turnCount :one"
            ),
            ExpressionAttributeValues={
                ":now": now,
                ":title": provisional_title(question),
                ":expires": int(time.time()) + self.ttl_seconds,
                ":one": 1,
            },
            ReturnValues="ALL_OLD",
        )
        # No previous item means this turn created the session.
        return not response.get("Attributes")

    def set_generated_title(self, user_id: str, session_id: str, title: str) -> bool:
        """Store a generated title unless the user has renamed the chat."""
        try:
            self._table.update_item(
                Key={"userId": user_id, "sessionId": session_id},
                UpdateExpression="SET title = :title, titleSource = :generated",
                ConditionExpression=(
                    "attribute_exists(userId) AND "
                    "(attribute_not_exists(titleSource) OR titleSource <> :user)"
                ),
                ExpressionAttributeValues={
                    ":title": title,
                    ":generated": "generated",
                    ":user": "user",
                },
            )
            return True
        except ClientError as error:
            if (
                error.response.get("Error", {}).get("Code")
                == "ConditionalCheckFailedException"
            ):
                return False
            raise
