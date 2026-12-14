"""AgentCore Memory: chat history (short-term events) and long-term memory records.

Each chat turn is stored as one event::

    payload = [
        {"conversational": {"role": "USER", "content": {"text": question}}},
        {"conversational": {"role": "ASSISTANT", "content": {"text": answer}}},
        {"blob": {"type": "ask_ai_turn", "v": 1, "status": ..., "sources": [...]}},
    ]

The conversational payloads feed AgentCore's long-term extraction (facts,
preferences, summaries); the blob carries what the UI needs to redraw the turn.
The sessions Lambda (infra-cdk/lambdas/sessions) reads the same format.
"""

from __future__ import annotations

import json
import logging
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from prompts import MemoryContext

logger = logging.getLogger(__name__)

TURN_BLOB_TYPE = "ask_ai_turn"
MAX_EVENT_TEXT = 100_000  # CreateEvent limit for one conversational text
MAX_EVENTS_READ = 1000  # one event per turn, so this is far beyond a normal chat
MAX_SOURCES_STORED = 30
MAX_SUMMARY_CHARS = 1500
STATUSES = ("complete", "cancelled", "error")


@dataclass
class Turn:
    question: str
    answer: str = ""
    sources: list[dict[str, Any]] = field(default_factory=list)
    status: str = "complete"
    timestamp: datetime | None = None
    turn_id: str | None = None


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


def _event_sort_key(event: dict[str, Any]) -> tuple[Any, str]:
    timestamp = event.get("eventTimestamp")
    if isinstance(timestamp, datetime):
        stamp = timestamp.timestamp()
    else:
        stamp = 0.0
    return (stamp, str(event.get("eventId", "")))


def events_to_turns(events: list[dict[str, Any]]) -> list[Turn]:
    """Group memory events into chat turns, oldest first.

    Works with this agent's one-event-per-turn format and with events that hold
    a single message each (the format other FAST patterns write).
    """
    turns: list[Turn] = []
    current: Turn | None = None
    for event in sorted(events, key=_event_sort_key):
        timestamp = event.get("eventTimestamp")
        for item in event.get("payload") or []:
            conversational = item.get("conversational")
            if conversational:
                role = conversational.get("role")
                text = ((conversational.get("content") or {}).get("text")) or ""
                if role == "USER":
                    current = Turn(
                        question=text,
                        timestamp=timestamp
                        if isinstance(timestamp, datetime)
                        else None,
                        turn_id=_metadata_value(event, "turnId"),
                        status=_metadata_value(event, "status") or "complete",
                    )
                    turns.append(current)
                elif role == "ASSISTANT":
                    if current is None:
                        current = Turn(question="", timestamp=timestamp)
                        turns.append(current)
                    current.answer = (
                        f"{current.answer}\n\n{text}" if current.answer else text
                    )
                continue
            blob = _blob_dict(item.get("blob"))
            if blob and blob.get("type") == TURN_BLOB_TYPE and current is not None:
                sources = blob.get("sources")
                if isinstance(sources, list):
                    current.sources = [s for s in sources if isinstance(s, dict)]
                status = blob.get("status")
                if status in STATUSES:
                    current.status = status
    for turn in turns:
        if turn.status not in STATUSES:
            turn.status = "complete"
    return turns


CANCELLED_NOTE = "[The user stopped this answer here.]"

_MARKER_RUN = re.compile(r"(?:\[\d{1,3}\])+")


def strip_citation_markers(text: str, source_count: int) -> str:
    """Remove the [n] markers the agent added for the UI.

    Earlier answers go back to the model as plain text; markers there would only
    invite it to write its own. Runs naming a number above ``source_count`` are
    not ours and stay.
    """
    if source_count <= 0 or "[" not in text:
        return text

    def replace(match: re.Match[str]) -> str:
        numbers = [int(n) for n in re.findall(r"\d+", match.group(0))]
        return "" if all(1 <= n <= source_count for n in numbers) else match.group(0)

    return _MARKER_RUN.sub(replace, text)


def history_messages(turns: list[Turn], max_turns: int) -> list[dict[str, Any]]:
    """The last ``max_turns`` usable turns as alternating user/assistant text messages."""
    if max_turns <= 0:
        return []
    usable = [t for t in turns if t.question.strip() and t.status != "error"]
    messages: list[dict[str, Any]] = []
    for turn in usable[-max_turns:]:
        answer = strip_citation_markers(turn.answer, len(turn.sources)).strip()
        if turn.status == "cancelled":
            answer = f"{answer}\n\n{CANCELLED_NOTE}" if answer else CANCELLED_NOTE
        messages.append({"role": "user", "content": turn.question})
        messages.append({"role": "assistant", "content": answer or "(no answer)"})
    return messages


def _clip(text: str, limit: int = MAX_EVENT_TEXT) -> str:
    return text if len(text) <= limit else text[: limit - 15] + " [truncated]"


class MemoryStore:
    """AgentCore Memory data-plane calls. All methods block; call them in a thread."""

    def __init__(self, memory_id: str, region: str, client: Any | None = None) -> None:
        self.memory_id = memory_id
        self._client = client or boto3.client(
            "bedrock-agentcore",
            region_name=region,
            config=Config(retries={"max_attempts": 4, "mode": "adaptive"}),
        )

    def list_events(self, actor_id: str, session_id: str) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        params: dict[str, Any] = {
            "memoryId": self.memory_id,
            "actorId": actor_id,
            "sessionId": session_id,
            "includePayloads": True,
            "maxResults": 100,
        }
        while len(events) < MAX_EVENTS_READ:
            response = self._client.list_events(**params)
            events.extend(response.get("events", []))
            token = response.get("nextToken")
            if not token:
                break
            params["nextToken"] = token
        return events

    def load_turns(self, actor_id: str, session_id: str) -> list[Turn]:
        return events_to_turns(self.list_events(actor_id, session_id))

    def save_turn(self, actor_id: str, session_id: str, turn: Turn) -> None:
        status = turn.status if turn.status in STATUSES else "complete"
        turn_id = turn.turn_id or str(uuid.uuid4())
        payload: list[dict[str, Any]] = [
            {
                "conversational": {
                    "role": "USER",
                    "content": {"text": _clip(turn.question)},
                }
            }
        ]
        if turn.answer.strip():
            payload.append(
                {
                    "conversational": {
                        "role": "ASSISTANT",
                        "content": {"text": _clip(turn.answer)},
                    }
                }
            )
        payload.append(
            {
                "blob": {
                    "type": TURN_BLOB_TYPE,
                    "v": 1,
                    "status": status,
                    "sources": turn.sources[:MAX_SOURCES_STORED],
                }
            }
        )
        self._client.create_event(
            memoryId=self.memory_id,
            actorId=actor_id,
            sessionId=session_id,
            eventTimestamp=turn.timestamp or datetime.now(timezone.utc),
            payload=payload,
            metadata={
                "turnId": {"stringValue": turn_id},
                "status": {"stringValue": status},
            },
            clientToken=turn_id,
        )

    def _retrieve(
        self,
        namespace_arg: str,
        namespace: str,
        query: str,
        top_k: int,
        min_score: float,
    ) -> list[str]:
        try:
            response = self._client.retrieve_memory_records(
                memoryId=self.memory_id,
                **{namespace_arg: namespace},
                searchCriteria={"searchQuery": query[:10000], "topK": top_k},
                maxResults=top_k,
            )
        except (ClientError, BotoCoreError) as error:
            # Missing strategy, throttling or a namespace with no records yet:
            # the turn goes on without this part of long-term memory.
            logger.warning(
                "Long-term memory lookup failed for %s: %s", namespace_arg, error
            )
            return []
        texts = []
        for record in response.get("memoryRecordSummaries", []):
            score = record.get("score")
            if score is not None and score < min_score:
                continue
            text = ((record.get("content") or {}).get("text") or "").strip()
            if text:
                texts.append(text)
        return texts

    def retrieve_long_term(
        self, actor_id: str, query: str, top_k: int, min_score: float
    ) -> MemoryContext:
        summaries = [
            s[:MAX_SUMMARY_CHARS]
            for s in self._retrieve(
                "namespacePath",
                f"/summaries/{actor_id}/",
                query,
                min(top_k, 3),
                min_score,
            )
        ]
        return MemoryContext(
            preferences=self._retrieve(
                "namespace", f"/preferences/{actor_id}", query, top_k, min_score
            ),
            facts=self._retrieve(
                "namespace", f"/facts/{actor_id}", query, top_k, min_score
            ),
            summaries=summaries,
        )
