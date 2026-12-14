# Ask AI knowledge-base agent (Anthropic SDK)

A chat agent for Amazon Bedrock AgentCore Runtime. It answers questions from an
existing **Amazon Bedrock Knowledge Base** with **Claude Sonnet 5.5** (Claude in
Amazon Bedrock), cites its sources, and remembers conversations with
**AgentCore Memory**. The system design is in
[docs/ARCHITECTURE.md](../../docs/ARCHITECTURE.md).

## What it does

- **Answers from the knowledge base.** Claude calls one tool,
  `search_knowledge_base`. Each call runs a Bedrock Knowledge Base `Retrieve` and
  returns the passages as `search_result` blocks, so Claude's answer carries
  citations. The agent numbers cited documents `[1]`, `[2]`, … in order of first
  use and sends the source list at the end of the answer.
- **Streams everything.** Text, reasoning summaries (adaptive thinking with
  `display: "summarized"`), searches and their results arrive in the browser as
  they happen.
- **Keeps chat history.** Each turn is saved as one AgentCore Memory event. The
  last `HISTORY_TURNS` turns are replayed to Claude, so follow-up questions work.
- **Learns about the user.** Long-term memory (facts, preferences, summaries of
  earlier chats) is looked up once per chat and added to the system prompt. It
  stays unchanged for the rest of the chat so the prompt cache keeps working.
- **Manages chats.** The first question creates a chat in the DynamoDB sessions
  table. Claude then writes a short title for it. The sidebar's list, rename and
  delete actions go through the sessions API, not this agent.
- **Stops on request.** The UI's Stop button sends a cancel request for the
  chat. The agent stops generating and saves the text that was on screen.
- **Handles refusals.** If Claude Sonnet 5.5 declines a request, the SDK's
  `BetaRefusalFallbackMiddleware` retries it on Claude Sonnet 5. Bedrock has no
  server-side `fallbacks` parameter, so the retry happens in the client. Set
  `FALLBACK_MODEL_ID` to an empty string to turn this off.

## Files

```
patterns/anthropic-kb-agent/
├── agent.py            # Runtime entrypoint: identity, validation, cancel, streaming
├── conversation.py     # One chat turn: prompt, tool loop, citations, saving
├── llm.py              # Claude client (SigV4, refusal fallback) and title generation
├── knowledge_base.py   # Knowledge Base Retrieve -> search_result blocks
├── memory_store.py     # AgentCore Memory: turn events, history, long-term records
├── session_store.py    # DynamoDB chat list: created/updated times, titles
├── prompts.py          # System prompt, memory block, title prompt
├── settings.py         # Environment configuration
├── requirements.txt    # Pinned dependencies
└── Dockerfile          # Container build (deployment_type: docker)
```

Only `agent.py` has "agent" in its name: the zip deployment uses that to find the
entrypoint. Tests live in `tests/unit/test_kb_agent_*.py`, outside this folder,
so they are not packaged.

## Request and response

The frontend (`frontend/src/lib/agentcore-client/client.ts`) posts:

```json
{"prompt": "How much annual leave do I get?", "runtimeSessionId": "<uuid>"}
{"action": "cancel", "runtimeSessionId": "<uuid>", "message": "<text shown so far>"}
```

The user comes from the validated JWT's `sub` claim, never from the body. The
response is a Server-Sent Events stream of JSON objects:

| `type` | Fields | Meaning |
|---|---|---|
| `thinking` | `text` | Reasoning summary text |
| `text` | `text` | Answer text, including `[n]` citation markers |
| `tool_use` | `id`, `name`, `input.query` | A knowledge-base search is starting |
| `tool_result` | `id`, `isError`, `resultCount`, `documents[]` | The search finished |
| `fallback` | `fromModel`, `toModel` | A refusal moved the turn to the fallback model |
| `sources` | `sources[]` (`n`, `title`, `uri`, `snippet`) | The cited documents |
| `session_title` | `sessionId`, `title` | Claude wrote a title for a new chat |
| `done` | `status`, `stopReason`, `model`, `usage` | End of the turn |
| `error` | `message` | The turn failed; the message is safe to show |
| `cancelled` | `cancelled` | Reply to a cancel request |

## Configuration

The CDK stack sets these on the runtime from `infra-cdk/config.yaml`.

| Variable | Default | Purpose |
|---|---|---|
| `KB_ID` | (required) | Knowledge base ID |
| `KB_REGION` | runtime region | Region of the knowledge base |
| `KB_NUMBER_OF_RESULTS` | `6` | Passages per search (1-25) |
| `KB_SEARCH_TYPE` | empty | `HYBRID`, `SEMANTIC`, or empty for the KB default |
| `KB_DESCRIPTION` | empty | One line on what the KB holds, for the system prompt |
| `MODEL_ID` | `anthropic.claude-sonnet-5-5` | Claude model |
| `FALLBACK_MODEL_ID` | `anthropic.claude-sonnet-5` | Refusal fallback; `none` or empty turns it off |
| `MODEL_EFFORT` | `medium` | `low`, `medium`, `high`, `xhigh` or `max` |
| `MODEL_MAX_TOKENS` | `16000` | Output limit per model call |
| `SHOW_THINKING` | `true` | Stream reasoning summaries to the UI |
| `EAGER_INPUT_STREAMING` | `true` | Stream tool input; turned off automatically if rejected |
| `MAX_TOOL_ROUNDS` | `6` | Model calls per turn; the last one cannot search |
| `GENERATE_SESSION_TITLES` | `true` | Ask Claude for a title on a chat's first turn |
| `ASSISTANT_NAME` | `Ask AI` | Name used in the system prompt |
| `MEMORY_ID` | empty | AgentCore Memory ID; empty turns history off |
| `HISTORY_TURNS` | `20` | Earlier turns replayed to Claude |
| `USE_LONG_TERM_MEMORY` | `true` | Look up facts, preferences and summaries |
| `LTM_TOP_K` / `LTM_RELEVANCE_SCORE` | `5` / `0.3` | Long-term memory lookup size and cut-off |
| `SESSIONS_TABLE_NAME` | empty | DynamoDB chat list; empty turns it off |
| `SESSION_TTL_DAYS` | `30` | Chat expiry, matching the memory event expiry |

## IAM permissions

The runtime role needs:

- `bedrock-mantle:CreateInference` to call Claude in Amazon Bedrock.
- `bedrock:Retrieve` on the knowledge base.
- On the memory: `bedrock-agentcore:CreateEvent`, `ListEvents` and
  `RetrieveMemoryRecords`.
- On the sessions table: `dynamodb:UpdateItem`.

The CDK stack grants all of these.

## Running the tests

```bash
pip install -r patterns/anthropic-kb-agent/requirements.txt pytest
python -m pytest tests/unit/test_kb_agent_units.py tests/unit/test_kb_agent_conversation.py tests/unit/test_kb_agent_entrypoint.py
```

The tests make no AWS calls. Claude responses come from a scripted HTTP
transport, and AWS calls go through botocore's `Stubber`, which also checks each
request against the service's API model.
