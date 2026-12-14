"""Claude on Amazon Bedrock: client setup and the small title-generation call.

The agent talks to Claude in Amazon Bedrock (the Claude Messages API served by
Bedrock) with the Anthropic SDK. Requests are signed with SigV4 using the
runtime's IAM role, through the standard AWS credential chain.

Refusal fallback: Bedrock has no server-side ``fallbacks`` parameter, so the
SDK's client-side ``BetaRefusalFallbackMiddleware`` retries a refused request
on ``FALLBACK_MODEL_ID``. It applies to ``client.beta.messages`` calls only.
Set ``FALLBACK_MODEL_ID`` to an empty string to turn it off.
"""

from __future__ import annotations

import logging

from anthropic import (
    AsyncAnthropicBedrockMantle,
    BetaFallbackState,
    BetaRefusalFallbackMiddleware,
)
from prompts import TITLE_PROMPT
from session_store import clean_title
from settings import Settings

logger = logging.getLogger(__name__)


def create_client(settings: Settings) -> AsyncAnthropicBedrockMantle:
    middleware = []
    if settings.fallback_model_id and settings.fallback_model_id != settings.model_id:
        middleware.append(
            BetaRefusalFallbackMiddleware([{"model": settings.fallback_model_id}])
        )
    return AsyncAnthropicBedrockMantle(
        aws_region=settings.region,
        max_retries=3,
        middleware=middleware or None,
    )


async def generate_title(
    client: AsyncAnthropicBedrockMantle, settings: Settings, question: str
) -> str | None:
    """A short chat title for the sidebar, or None when the model gives none."""
    with BetaFallbackState():
        message = await client.beta.messages.create(
            model=settings.model_id,
            max_tokens=1024,
            output_config={"effort": "low"},
            messages=[
                {
                    "role": "user",
                    "content": TITLE_PROMPT.format(question=question[:2000]),
                }
            ],
        )
    if message.stop_reason == "refusal":
        return None
    text = "".join(block.text for block in message.content if block.type == "text")
    title = clean_title(text)
    return title or None
