"""One chat turn: the streaming tool loop between Claude and the knowledge base.

``ChatAgent.chat`` yields plain dict events that the AgentCore app sends to the
browser as Server-Sent Events. Event types are listed in docs/ARCHITECTURE.md
(section 6) and parsed by frontend/src/lib/agentcore-client/parsers/anthropic.ts.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import threading
import time
import uuid
from collections import OrderedDict
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import anthropic
import llm
from anthropic import BetaFallbackState
from knowledge_base import KbChunk, KnowledgeBase
from memory_store import MemoryStore, Turn, history_messages
from prompts import SEARCH_TOOL_NAME, build_memory_block, build_system_prompt
from session_store import SessionStore
from settings import Settings

logger = logging.getLogger(__name__)

MAX_JSON_RETRIES = 2
MAX_QUERY_CHARS = 1000
SNIPPET_CHARS = 300
TITLE_TIMEOUT_SECONDS = 15

REFUSAL_TEXT = "I'm not able to help with that request."
TRUNCATED_TEXT = "_(The answer was cut off because it reached the length limit.)_"
EMPTY_ANSWER_TEXT = (
    "I couldn't put together an answer to that. Please try rephrasing the question."
)


def search_tool(eager: bool) -> dict[str, Any]:
    tool: dict[str, Any] = {
        "name": SEARCH_TOOL_NAME,
        "description": (
            "Search the knowledge base. Returns the most relevant passages, each with "
            "its source document. Call it before answering questions the knowledge "
            "base may cover; call it again with different wording if the results "
            "miss part of the question."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": (
                        "A standalone search query. Include names, dates and topics "
                        "from the conversation that the query depends on."
                    ),
                }
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    }
    if eager:
        # Inputs stream as they are generated; validate_search_input checks them.
        tool["eager_input_streaming"] = True
    return tool


def validate_search_input(raw: Any) -> str | None:
    """The query from a tool call, or None when the input does not match the schema."""
    if not isinstance(raw, dict) or set(raw) - {"query"}:
        return None
    query = raw.get("query")
    if not isinstance(query, str) or not query.strip():
        return None
    return query.strip()[:MAX_QUERY_CHARS]


def _snippet(text: str) -> str:
    text = " ".join(text.split())
    return text if len(text) <= SNIPPET_CHARS else text[: SNIPPET_CHARS - 1] + "…"


def citation_markers(numbers: list[int]) -> str:
    return "".join(f"[{n}]" for n in numbers)


class CitationTracker:
    """Numbers cited documents in order of first citation."""

    def __init__(self) -> None:
        self._numbers: dict[str, int] = {}
        self.sources: list[dict[str, Any]] = []

    def number(self, citation: Any) -> int | None:
        source = getattr(citation, "source", None)
        if not source:
            return None
        number = self._numbers.get(source)
        if number is None:
            number = len(self.sources) + 1
            self._numbers[source] = number
            self.sources.append(
                {
                    "n": number,
                    "title": getattr(citation, "title", None) or source,
                    "uri": source,
                    "snippet": _snippet(getattr(citation, "cited_text", "") or ""),
                }
            )
        return number


@dataclass
class RunHandle:
    cancelled: threading.Event = field(default_factory=threading.Event)
    shown_text: str | None = None


class RunRegistry:
    """Turns in flight, keyed by (user, session), so a cancel request can stop one."""

    def __init__(self) -> None:
        self._runs: dict[tuple[str, str], RunHandle] = {}
        self._lock = threading.Lock()

    def start(self, key: tuple[str, str]) -> RunHandle:
        handle = RunHandle()
        with self._lock:
            previous = self._runs.get(key)
            self._runs[key] = handle
        if previous is not None:
            # A new question in the same chat supersedes the one still running.
            previous.cancelled.set()
        return handle

    def cancel(self, key: tuple[str, str], shown_text: str | None = None) -> bool:
        with self._lock:
            handle = self._runs.get(key)
        if handle is None:
            return False
        if shown_text is not None:
            handle.shown_text = shown_text
        handle.cancelled.set()
        return True

    def finish(self, key: tuple[str, str], handle: RunHandle) -> None:
        with self._lock:
            if self._runs.get(key) is handle:
                del self._runs[key]


class MemoryBlockCache:
    """The long-term memory block of each chat session, fixed for the session.

    Keeping it unchanged for the whole session keeps the prompt prefix stable,
    so earlier turns stay in the prompt cache.
    """

    def __init__(self, max_entries: int = 256) -> None:
        self._entries: OrderedDict[tuple[str, str], str | None] = OrderedDict()
        self._max = max_entries
        self._lock = threading.Lock()

    def get(self, key: tuple[str, str]) -> tuple[bool, str | None]:
        with self._lock:
            if key in self._entries:
                self._entries.move_to_end(key)
                return True, self._entries[key]
        return False, None

    def put(self, key: tuple[str, str], value: str | None) -> None:
        with self._lock:
            self._entries[key] = value
            self._entries.move_to_end(key)
            while len(self._entries) > self._max:
                self._entries.popitem(last=False)


@dataclass
class _RoundEnd:
    message: Any


@dataclass
class _Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0

    def add(self, usage: Any) -> None:
        for name in (
            "input_tokens",
            "output_tokens",
            "cache_read_input_tokens",
            "cache_creation_input_tokens",
        ):
            setattr(self, name, getattr(self, name) + (getattr(usage, name, 0) or 0))

    def as_dict(self) -> dict[str, int]:
        return {
            "inputTokens": self.input_tokens,
            "outputTokens": self.output_tokens,
            "cacheReadInputTokens": self.cache_read_input_tokens,
            "cacheCreationInputTokens": self.cache_creation_input_tokens,
        }


def user_facing_error(error: BaseException) -> str:
    if isinstance(error, anthropic.APIStatusError):
        status = error.status_code
        if status in (401, 403):
            return (
                "The assistant is not allowed to call the model. Check that the model is "
                "enabled in Amazon Bedrock and that the runtime role can use it."
            )
        if status == 404:
            return "The configured model was not found in this region."
        if status == 429:
            return "The model is busy right now. Please try again in a moment."
        if status >= 500:
            return "The model service is temporarily unavailable. Please try again."
        return f"The model rejected the request: {error.message}"
    if isinstance(error, anthropic.APIConnectionError):
        return "Could not reach the model service. Please try again."
    return "Something went wrong while answering. Please try again."


class ChatAgent:
    def __init__(
        self,
        settings: Settings,
        client: Any | None = None,
        knowledge_base: KnowledgeBase | None = None,
        memory: MemoryStore | None = None,
        sessions: SessionStore | None = None,
    ) -> None:
        if not settings.kb_id and knowledge_base is None:
            raise ValueError(
                "KB_ID is not set: configure knowledge_base.id in infra-cdk/config.yaml"
            )
        self.settings = settings
        self.client = client or llm.create_client(settings)
        self.kb = knowledge_base or KnowledgeBase(
            settings.kb_id,
            settings.kb_region,
            settings.kb_number_of_results,
            settings.kb_search_type,
        )
        if memory is None and settings.memory_id:
            memory = MemoryStore(settings.memory_id, settings.region)
        if memory is None:
            logger.warning(
                "MEMORY_ID is not set: chat history and long-term memory are off"
            )
        self.memory = memory
        if sessions is None and settings.sessions_table_name:
            sessions = SessionStore(
                settings.sessions_table_name, settings.region, settings.session_ttl_days
            )
        self.sessions = sessions
        self.registry = RunRegistry()
        self.memory_blocks = MemoryBlockCache()
        self.system_prompt = build_system_prompt(
            settings.assistant_name, settings.kb_description
        )
        self._eager = settings.eager_input_streaming

    # ------------------------------------------------------------------ turn

    async def chat(
        self, user_id: str, session_id: str, question: str
    ) -> AsyncIterator[dict]:
        key = (user_id, session_id)
        handle = self.registry.start(key)
        try:
            # aclosing: when the caller stops early, the turn's cleanup (saving
            # what streamed) runs now rather than whenever the generator is collected.
            async with contextlib.aclosing(
                self._run_turn(user_id, session_id, question, handle)
            ) as events:
                async for event in events:
                    yield event
        finally:
            self.registry.finish(key, handle)

    async def _run_turn(
        self, user_id: str, session_id: str, question: str, handle: RunHandle
    ) -> AsyncIterator[dict]:
        started = time.monotonic()
        turn = Turn(
            question=question,
            timestamp=datetime.now(timezone.utc),
            turn_id=str(uuid.uuid4()),
        )
        tracker = CitationTracker()
        usage = _Usage()
        answer_parts: list[str] = []
        stop_reason: str | None = None
        served_model: str | None = None
        rounds = 0
        searches = 0
        title_task: asyncio.Task | None = None
        saved = False

        def text_event(text: str) -> dict:
            answer_parts.append(text)
            return {"type": "text", "text": text}

        try:
            history, memory_block, is_new = await self._prepare(
                user_id, session_id, question
            )
            if is_new and self.settings.generate_titles:
                title_task = asyncio.create_task(self._generate_title(question))

            system: list[dict[str, Any]] = [
                {
                    "type": "text",
                    "text": self.system_prompt,
                    "cache_control": {"type": "ephemeral"},
                }
            ]
            if memory_block:
                system.append({"type": "text", "text": memory_block})
            messages: list[dict[str, Any]] = [
                *history,
                {"role": "user", "content": question},
            ]
            # One fallback pin per turn: each new question tries the primary model first.
            fallback_state = BetaFallbackState()

            for round_index in range(self.settings.max_tool_rounds):
                if handle.cancelled.is_set():
                    turn.status = "cancelled"
                    stop_reason = "cancelled"
                    break
                rounds += 1
                last_round = round_index == self.settings.max_tool_rounds - 1
                round_text_started = False
                final = None
                async with contextlib.aclosing(
                    self._stream_round(
                        system, messages, last_round, fallback_state, tracker, handle
                    )
                ) as round_events:
                    async for item in round_events:
                        if isinstance(item, _RoundEnd):
                            final = item.message
                            continue
                        if item["type"] == "text":
                            if not round_text_started and answer_parts:
                                joined = "".join(answer_parts)
                                if joined and not joined.endswith("\n"):
                                    yield text_event("\n\n")
                            round_text_started = True
                            yield text_event(item["text"])
                        else:
                            yield item

                if handle.cancelled.is_set() or final is None:
                    turn.status = "cancelled"
                    stop_reason = "cancelled"
                    break

                served_model = getattr(final, "model", served_model)
                usage.add(getattr(final, "usage", None))
                stop_reason = final.stop_reason
                tool_uses = [b for b in final.content if b.type == "tool_use"]

                if stop_reason == "refusal":
                    details = getattr(final, "stop_details", None)
                    logger.info(
                        "Model refused: session=%s category=%s",
                        session_id,
                        getattr(details, "category", None),
                    )
                    prefix = "\n\n" if answer_parts else ""
                    yield text_event(prefix + REFUSAL_TEXT)
                    break
                if stop_reason in ("max_tokens", "model_context_window_exceeded"):
                    # A truncated tool input must not run; end the turn with a note.
                    yield text_event(("\n\n" if answer_parts else "") + TRUNCATED_TEXT)
                    break
                if stop_reason != "tool_use" or not tool_uses:
                    break

                for block in tool_uses:
                    # Announced only for calls that run, so each gets a tool_result.
                    searches += 1
                    raw = block.input if isinstance(block.input, dict) else {}
                    yield {
                        "type": "tool_use",
                        "id": block.id,
                        "name": block.name,
                        "input": {"query": str(raw.get("query", ""))[:MAX_QUERY_CHARS]},
                    }
                tool_results, result_events = await self._run_searches(tool_uses)
                for event in result_events:
                    yield event
                if handle.cancelled.is_set():
                    turn.status = "cancelled"
                    stop_reason = "cancelled"
                    break
                messages.append(
                    {
                        "role": "assistant",
                        "content": [
                            b.to_dict() for b in final.content if b.type != "fallback"
                        ],
                    }
                )
                messages.append({"role": "user", "content": tool_results})

            if turn.status == "complete" and not "".join(answer_parts).strip():
                yield text_event(EMPTY_ANSWER_TEXT)
            turn.answer = "".join(answer_parts)
            if turn.status == "cancelled" and handle.shown_text is not None:
                # Keep what the user saw on screen when they pressed Stop.
                turn.answer = handle.shown_text
            turn.sources = tracker.sources
            if tracker.sources and turn.status != "cancelled":
                yield {"type": "sources", "sources": tracker.sources}
            await self._save(user_id, session_id, turn)
            saved = True

            if title_task is not None and turn.status == "complete":
                title = await self._finish_title(title_task, user_id, session_id)
                title_task = None
                if title:
                    yield {
                        "type": "session_title",
                        "sessionId": session_id,
                        "title": title,
                    }

            yield {
                "type": "done",
                "status": turn.status,
                "stopReason": stop_reason,
                "model": served_model,
                "usage": usage.as_dict(),
            }
        except asyncio.CancelledError:
            turn.status = "cancelled"
            raise
        except Exception as error:  # noqa: BLE001 - every failure becomes an error event
            logger.exception("Turn failed: session=%s", session_id)
            turn.status = "error"
            turn.answer = "".join(answer_parts)
            turn.sources = tracker.sources
            yield {"type": "error", "message": user_facing_error(error)}
        finally:
            if title_task is not None and not title_task.done():
                title_task.cancel()
            if not saved:
                if turn.status == "complete":
                    # Closed early by the caller (client went away): keep what streamed.
                    turn.status = "cancelled"
                    turn.answer = turn.answer or "".join(answer_parts)
                    turn.sources = turn.sources or tracker.sources
                await self._save(user_id, session_id, turn)
            logger.info(
                "Turn finished: session=%s status=%s stop=%s model=%s rounds=%d searches=%d "
                "input=%d output=%d cache_read=%d cache_write=%d ms=%d",
                session_id,
                turn.status,
                stop_reason,
                served_model,
                rounds,
                searches,
                usage.input_tokens,
                usage.output_tokens,
                usage.cache_read_input_tokens,
                usage.cache_creation_input_tokens,
                int((time.monotonic() - started) * 1000),
            )

    # ------------------------------------------------------------ one round

    def _request_params(
        self, system: list[dict], messages: list[dict], last_round: bool
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "model": self.settings.model_id,
            "max_tokens": self.settings.max_tokens,
            "system": system,
            "messages": messages,
            "tools": [search_tool(self._eager)],
            "output_config": {"effort": self.settings.effort},
            # Automatic caching for the growing conversation; the system block
            # above carries the explicit breakpoint for the shared prefix.
            "cache_control": {"type": "ephemeral"},
        }
        if self.settings.show_thinking:
            params["thinking"] = {"type": "adaptive", "display": "summarized"}
        if last_round:
            # Out of search rounds: answer with what has been found so far.
            params["tool_choice"] = {"type": "none"}
        return params

    async def _stream_round(
        self,
        system: list[dict],
        messages: list[dict],
        last_round: bool,
        fallback_state: BetaFallbackState,
        tracker: CitationTracker,
        handle: RunHandle,
    ) -> AsyncIterator[Any]:
        json_failures = 0
        while True:
            params = self._request_params(system, messages, last_round)
            emitted = False
            try:
                with fallback_state:
                    async with self.client.beta.messages.stream(**params) as stream:
                        block_type: str | None = None
                        block_citations: list[int] = []
                        async for event in stream:
                            if handle.cancelled.is_set():
                                return
                            kind = event.type
                            if kind == "content_block_start":
                                block = event.content_block
                                block_type = block.type
                                block_citations = []
                                if block_type == "fallback":
                                    # The refusal middleware switched models mid-turn.
                                    yield {
                                        "type": "fallback",
                                        "fromModel": getattr(
                                            getattr(block, "from_", None), "model", None
                                        ),
                                        "toModel": getattr(
                                            getattr(block, "to", None), "model", None
                                        ),
                                    }
                            elif kind == "text":
                                if event.text:
                                    emitted = True
                                    yield {"type": "text", "text": event.text}
                            elif kind == "citation":
                                number = tracker.number(event.citation)
                                if number is not None and number not in block_citations:
                                    block_citations.append(number)
                            elif kind == "thinking":
                                if event.thinking:
                                    emitted = True
                                    yield {"type": "thinking", "text": event.thinking}
                            elif kind == "content_block_stop":
                                if block_type == "text" and block_citations:
                                    yield {
                                        "type": "text",
                                        "text": citation_markers(block_citations),
                                    }
                                block_type = None
                                block_citations = []
                        final = await stream.get_final_message()
                yield _RoundEnd(final)
                return
            except ValueError:
                # Eager input streaming: tool input the SDK could not parse at all.
                # The tool_use block never completed, so re-issue the request.
                json_failures += 1
                logger.warning(
                    "Unparseable tool input from the model (attempt %d)", json_failures
                )
                if json_failures > MAX_JSON_RETRIES:
                    raise
            except anthropic.BadRequestError as error:
                if (
                    self._eager
                    and not emitted
                    and "eager_input_streaming" in str(error)
                ):
                    logger.warning(
                        "The model endpoint rejected eager_input_streaming; turning it off"
                    )
                    self._eager = False
                    continue
                raise

    # ---------------------------------------------------------------- tools

    async def _run_searches(
        self, tool_uses: list[Any]
    ) -> tuple[list[dict], list[dict]]:
        results: dict[str, dict[str, Any]] = {}
        events: list[dict[str, Any]] = []
        pending: list[tuple[Any, str]] = []
        for block in tool_uses:
            query = (
                validate_search_input(block.input)
                if block.name == SEARCH_TOOL_NAME
                else None
            )
            if block.name != SEARCH_TOOL_NAME:
                results[block.id] = {
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "is_error": True,
                    "content": f"Unknown tool: {block.name}",
                }
                events.append(
                    {
                        "type": "tool_result",
                        "id": block.id,
                        "isError": True,
                        "resultCount": 0,
                    }
                )
            elif query is None:
                results[block.id] = {
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "is_error": True,
                    "content": json.dumps(
                        {"INVALID_JSON": json.dumps(block.input, default=str)}
                    ),
                }
                events.append(
                    {
                        "type": "tool_result",
                        "id": block.id,
                        "isError": True,
                        "resultCount": 0,
                    }
                )
            else:
                pending.append((block, query))

        outcomes = await asyncio.gather(
            *(asyncio.to_thread(self.kb.retrieve, query) for _, query in pending),
            return_exceptions=True,
        )
        for (block, _query), outcome in zip(pending, outcomes, strict=True):
            if isinstance(outcome, BaseException):
                logger.error("Knowledge base search failed: %r", outcome)
                results[block.id] = {
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "is_error": True,
                    "content": "The knowledge base search failed. Tell the user search is unavailable right now.",
                }
                events.append(
                    {
                        "type": "tool_result",
                        "id": block.id,
                        "isError": True,
                        "resultCount": 0,
                    }
                )
                continue
            chunks: list[KbChunk] = outcome
            if chunks:
                content: list[dict[str, Any]] = [
                    chunk.to_search_result() for chunk in chunks
                ]
            else:
                content = [
                    {
                        "type": "text",
                        "text": "No matching passages were found in the knowledge base for this query.",
                    }
                ]
            results[block.id] = {
                "type": "tool_result",
                "tool_use_id": block.id,
                "content": content,
            }
            documents: list[dict[str, str]] = []
            for chunk in chunks:
                if all(doc["uri"] != chunk.uri for doc in documents):
                    documents.append({"title": chunk.title, "uri": chunk.uri})
            events.append(
                {
                    "type": "tool_result",
                    "id": block.id,
                    "isError": False,
                    "resultCount": len(chunks),
                    "documents": documents,
                }
            )
        return [results[block.id] for block in tool_uses], events

    # ------------------------------------------------------- memory, titles

    async def _prepare(
        self, user_id: str, session_id: str, question: str
    ) -> tuple[list[dict], str | None, bool]:
        key = (user_id, session_id)

        async def load_turns() -> list[Turn]:
            if self.memory is None:
                return []
            return await asyncio.to_thread(self.memory.load_turns, user_id, session_id)

        async def load_memory_block() -> str | None:
            hit, block = self.memory_blocks.get(key)
            if hit:
                return block
            block = None
            if self.memory is not None and self.settings.use_long_term_memory:
                context = await asyncio.to_thread(
                    self.memory.retrieve_long_term,
                    user_id,
                    question,
                    self.settings.ltm_top_k,
                    self.settings.ltm_relevance_score,
                )
                block = build_memory_block(context)
            self.memory_blocks.put(key, block)
            return block

        async def record_session() -> bool | None:
            if self.sessions is None:
                return None
            return await asyncio.to_thread(
                self.sessions.record_turn, user_id, session_id, question
            )

        turns, memory_block, session_is_new = await asyncio.gather(
            load_turns(), load_memory_block(), record_session(), return_exceptions=True
        )
        if isinstance(turns, BaseException):
            logger.error("Could not load chat history: %r", turns)
            turns = []
        if isinstance(memory_block, BaseException):
            logger.error("Could not load long-term memory: %r", memory_block)
            memory_block = None
        if isinstance(session_is_new, BaseException):
            logger.error("Could not record session metadata: %r", session_is_new)
            session_is_new = None
        is_new = session_is_new if isinstance(session_is_new, bool) else not turns
        return (
            history_messages(turns, self.settings.history_turns),
            memory_block,
            is_new,
        )

    async def _save(self, user_id: str, session_id: str, turn: Turn) -> None:
        if self.memory is None:
            return
        try:
            await asyncio.to_thread(self.memory.save_turn, user_id, session_id, turn)
        except Exception:  # noqa: BLE001 - losing one turn must not break the reply
            logger.exception(
                "Could not save the turn to memory: session=%s", session_id
            )

    async def _generate_title(self, question: str) -> str | None:
        try:
            return await llm.generate_title(self.client, self.settings, question)
        except Exception as error:  # noqa: BLE001 - the provisional title stays
            logger.warning("Title generation failed: %r", error)
            return None

    async def _finish_title(
        self, task: asyncio.Task, user_id: str, session_id: str
    ) -> str | None:
        try:
            title = await asyncio.wait_for(task, timeout=TITLE_TIMEOUT_SECONDS)
        except Exception:  # noqa: BLE001 - includes the timeout; the provisional title stays
            return None
        if not title:
            return None
        if self.sessions is not None:
            try:
                stored = await asyncio.to_thread(
                    self.sessions.set_generated_title, user_id, session_id, title
                )
            except Exception:  # noqa: BLE001
                logger.exception("Could not store the generated title")
                return None
            if not stored:
                return None
        return title
