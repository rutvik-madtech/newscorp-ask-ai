"""Ask AI: a knowledge-base chat agent for Amazon Bedrock AgentCore Runtime.

Claude Sonnet 5.5 (Claude in Amazon Bedrock) answers questions with a
search tool over an existing Bedrock Knowledge Base. AgentCore Memory keeps
chat history and long-term memory; DynamoDB keeps the chat list.

Request bodies (from frontend/src/lib/agentcore-client/client.ts):
    {"prompt": "...", "runtimeSessionId": "<uuid>"}             ask a question
    {"action": "cancel", "runtimeSessionId": "<uuid>", "message": "..."}  stop

See docs/ARCHITECTURE.md for the event stream returned to the browser.
"""

from __future__ import annotations

import contextlib
import logging
import re
import threading

from bedrock_agentcore.runtime import BedrockAgentCoreApp, RequestContext
from conversation import ChatAgent
from settings import Settings
from utils.auth import extract_user_id_from_context

logger = logging.getLogger(__name__)

app = BedrockAgentCoreApp()

# AgentCore Memory session ids: letters, digits, "-" and "_", at most 100 characters.
SESSION_ID_PATTERN = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,99}$")
MAX_PROMPT_CHARS = 20_000
MAX_SHOWN_TEXT_CHARS = 100_000

_agent: ChatAgent | None = None
_agent_lock = threading.Lock()


def get_agent() -> ChatAgent:
    """Build the agent on first use, so configuration errors reach the user as events."""
    global _agent
    with _agent_lock:
        if _agent is None:
            _agent = ChatAgent(Settings.from_env())
        return _agent


def _error(message: str) -> dict:
    return {"type": "error", "message": message}


@app.entrypoint
async def invocations(payload, context: RequestContext):
    if not isinstance(payload, dict):
        yield _error("The request body must be a JSON object.")
        return

    try:
        # The runtime validated the JWT; the user id comes from it, never the body.
        user_id = extract_user_id_from_context(context)
    except Exception:  # noqa: BLE001
        logger.warning("Request without a usable identity token")
        yield _error("You are not signed in.")
        return

    # The runtime session header routes the request; the body copy covers local runs.
    session_id = getattr(context, "session_id", None) or payload.get("runtimeSessionId")
    if not isinstance(session_id, str) or not SESSION_ID_PATTERN.match(session_id):
        yield _error("A valid runtimeSessionId is required.")
        return

    try:
        agent = get_agent()
    except Exception:  # noqa: BLE001
        logger.exception("Agent configuration error")
        yield _error("The assistant is not configured correctly. Check the agent logs.")
        return

    action = payload.get("action")
    if action == "cancel":
        shown = payload.get("message")
        shown_text = shown[:MAX_SHOWN_TEXT_CHARS] if isinstance(shown, str) else None
        cancelled = agent.registry.cancel((user_id, session_id), shown_text)
        yield {"type": "cancelled", "cancelled": cancelled}
        return
    if action is not None:
        yield _error(f"Unsupported action: {action}")
        return

    prompt = payload.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        yield _error("The prompt is empty.")
        return
    if len(prompt) > MAX_PROMPT_CHARS:
        yield _error(
            f"The question is too long (limit {MAX_PROMPT_CHARS:,} characters)."
        )
        return

    async with contextlib.aclosing(
        agent.chat(user_id, session_id, prompt.strip())
    ) as events:
        async for event in events:
            yield event


if __name__ == "__main__":
    app.run()
