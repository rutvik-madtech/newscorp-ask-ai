# Ask AI: architecture and implementation plan

Ask AI is a chat assistant that answers questions from an **existing Amazon Bedrock
Knowledge Base**, with persistent chat sessions, conversation memory and long-term
memory. It is built on the [Fullstack AgentCore Solution Template (FAST)](https://github.com/awslabs/fullstack-solution-template-for-agentcore)
and uses **Claude Sonnet 5.5** through Claude in Amazon Bedrock.

This document covers the whole path: the CDK infrastructure, the agent running in
AgentCore Runtime, and the React UI. Section 10 tracks implementation progress.

---

## 1. What the user gets

| Capability | How it works |
|---|---|
| Sign in | Cognito managed login (OAuth 2.0 authorization code + PKCE) |
| Ask questions over the knowledge base | The agent searches the KB with a tool, as many times as it needs, then answers with numbered citations |
| See sources | Each answer lists the documents it cited (title, link or URI, snippet) |
| Multi-turn conversation | Follow-up questions use the earlier turns of the same chat (AgentCore Memory short-term events) |
| Chat history sidebar | List past chats (newest first), reopen one and continue it, rename, delete |
| Memory across chats | Facts, preferences and chat summaries are extracted in the background (AgentCore Memory long-term strategies) and given to the model in new chats |
| Live streaming | Answer text, "Searching the knowledge base for ..." status and optional reasoning summaries stream as they happen; Stop cancels a running answer |
| Feedback | Thumbs up/down per answer (from FAST) |

## 2. System architecture

```mermaid
flowchart LR
  user(["User"])

  subgraph Browser["Browser"]
    spa["React SPA<br/>(served by Amplify Hosting)"]
  end

  subgraph Identity["Identity"]
    cognito["Amazon Cognito<br/>user pool + managed login"]
  end

  subgraph Api["Sessions and feedback API"]
    apigw["API Gateway REST API<br/>Cognito authorizer"]
    sessionsFn["Sessions Lambda<br/>list, history, rename, delete"]
    feedbackFn["Feedback Lambda"]
  end

  subgraph Runtime["AgentCore Runtime, JWT inbound auth"]
    agent["Ask AI agent container<br/>Python + Anthropic SDK"]
  end

  subgraph Data["State"]
    memory["AgentCore Memory<br/>short-term: chat events<br/>long-term: facts, preferences, summaries"]
    sessions[("DynamoDB<br/>sessions table")]
    feedback[("DynamoDB<br/>feedback table")]
  end

  subgraph Bedrock["Amazon Bedrock"]
    claude["Claude Sonnet 5.5<br/>Claude in Amazon Bedrock<br/>Messages API"]
    kb["Your existing<br/>Knowledge Base"]
  end

  user --> spa
  spa -- "1. sign in" --> cognito
  spa -- "2. chat: POST /invocations (SSE)<br/>Bearer access token" --> agent
  spa -- "3. sidebar: REST<br/>ID token" --> apigw
  apigw --> sessionsFn
  apigw --> feedbackFn
  agent -- "stream messages<br/>SigV4, runtime role" --> claude
  agent -- "Retrieve" --> kb
  agent -- "events + long-term records" --> memory
  agent -- "session metadata" --> sessions
  sessionsFn --> sessions
  sessionsFn -- "read and delete events" --> memory
  feedbackFn --> feedback
```

The browser talks to two back ends:

1. **AgentCore Runtime** for chat. The SPA posts to
   `https://bedrock-agentcore.<region>.amazonaws.com/runtimes/<runtime-arn>/invocations`
   with the user's Cognito access token. The runtime's JWT authorizer validates it
   before the agent sees the request, and the agent streams Server-Sent Events back.
2. **API Gateway** for everything that is not a live answer: the session list, a
   chat's history, rename, delete and feedback. Calls carry the Cognito ID token.

Nothing in the browser holds AWS credentials. The agent reaches Bedrock, the
Knowledge Base, AgentCore Memory and DynamoDB with its runtime IAM role.

### Why these choices

| Decision | Choice | Reason |
|---|---|---|
| Model access | Anthropic Python SDK, `AsyncAnthropicBedrockMantle` client, model `anthropic.claude-sonnet-5-5` | Claude Sonnet 5.5 is served on Bedrock through the Claude Messages API. The SDK gives native citations, `search_result` blocks, adaptive thinking, effort and the refusal-fallback middleware. FAST's Strands patterns use the Converse API, which this agent does not need. |
| Agent loop | Small hand-written streaming tool loop (one tool) | Full control over what streams to the UI (text, citations, search status), cancellation and persistence; no agent framework to keep in step with the model |
| Retrieval | `search_knowledge_base` tool calling the Bedrock `Retrieve` API | The model rewrites follow-up questions into standalone queries and can search more than once. Results go back as `search_result` content blocks, so Claude produces grounded citations. |
| Conversation memory | AgentCore Memory events, one event per turn, replayed as plain text (last 20 turns by default) | Readable history for the UI and for long-term extraction. Replaying text rather than tool calls keeps requests small and the prompt-cache prefix stable from turn to turn. |
| Long-term memory | AgentCore Memory strategies: semantic facts, user preferences, chat summaries | Extracted in the background by AgentCore. Retrieved once per chat session and placed in the system prompt, so it never changes mid-chat and does not break prompt caching. |
| Session list | DynamoDB table written by the agent, read by a Lambda | Fast, sortable listing with titles; AgentCore Memory alone cannot store titles or sort by last activity |
| Refusal handling | `BetaRefusalFallbackMiddleware`: if Sonnet 5.5 declines, retry on `anthropic.claude-sonnet-5` | Bedrock has no server-side fallback. Configurable; set the fallback model to an empty string to turn it off. |

## 3. One chat turn, end to end

```mermaid
sequenceDiagram
  autonumber
  actor U as User
  participant UI as React UI
  participant RT as Agent<br/>(AgentCore Runtime)
  participant MEM as AgentCore Memory
  participant DDB as Sessions table
  participant LLM as Claude Sonnet 5.5
  participant KB as Knowledge Base

  U->>UI: Type a question
  UI->>RT: POST /invocations {prompt, runtimeSessionId}
  Note over RT: Runtime validated the JWT.<br/>actorId = token "sub", never taken from the body
  par Conversation history
    RT->>MEM: ListEvents(actorId, sessionId), last 20 turns
  and Long-term memory (first turn in this session's VM)
    RT->>MEM: RetrieveMemoryRecords on facts, preferences, summaries
  and Session metadata
    RT->>DDB: Upsert session (title on first turn, updatedAt)
  end
  loop Until Claude answers, at most 6 model calls
    RT->>LLM: messages.stream(system, history, question, tools)
    LLM-->>RT: tool_use search_knowledge_base(query)
    RT-->>UI: SSE tool_use: "Searching the knowledge base for ..."
    RT->>KB: Retrieve(query, numberOfResults)
    KB-->>RT: chunks, source URIs, metadata
    RT->>LLM: tool_result made of search_result blocks (citations on)
  end
  LLM-->>RT: answer text + citations, streamed
  RT-->>UI: SSE text deltas with [n] markers
  RT-->>UI: SSE sources, session_title (first turn), done
  RT->>MEM: CreateEvent: question, answer, sources
  MEM-)MEM: background extraction: facts, preferences, chat summary
```

Details:

- **Identity.** The user id (`actorId`) is the `sub` claim of the JWT that the runtime
  already validated. A request body cannot choose whose memory it reads.
- **Session id.** The browser creates a UUID per new chat. The same value is the
  AgentCore runtime session id, the AgentCore Memory session id and the DynamoDB
  sort key. Reopening a chat from the sidebar reuses its id, so the next question
  continues that conversation (the runtime may start a fresh microVM; memory carries
  the context).
- **Prompt layout** (stable prefix first, for prompt caching):
  1. tool definition (`search_knowledge_base`)
  2. system block 1: instructions, cached
  3. system block 2: long-term memory for this chat session (fixed for the session)
  4. earlier turns as plain user/assistant text
  5. the new question
- **Tool loop.** Claude decides when to search. Parallel searches in one response run
  concurrently. The last allowed call sets `tool_choice: none`, so Claude answers
  with what it has instead of looping. Tool inputs stream eagerly and are validated
  before the search runs.
- **Citations.** Each KB chunk is sent as a `search_result` block whose `source` is
  the document URI. When Claude cites, the agent numbers sources in order of first
  use, appends `[n]` to the cited text and sends the source list at the end of the
  answer. The stored answer keeps the markers, so a reopened chat shows the same
  citations.
- **Thinking.** Adaptive thinking at effort `medium` (configurable). With
  `show_thinking: true` the model's reasoning summary streams to a collapsible
  section. Thinking blocks are passed back unchanged within a turn and are not
  replayed in later turns.
- **Refusals.** If Sonnet 5.5 refuses, the middleware retries on Sonnet 5 and the UI
  shows a small notice. If every model refuses, the user gets a short explanation.
- **Stop.** The UI sends `{"action": "cancel", "runtimeSessionId": ...}`. The agent
  stops streaming, keeps the partial answer and saves the turn as `cancelled`.
- **Persistence.** After the answer, one memory event holds the question, the answer
  and a small JSON blob with the sources and status. Failed turns are saved with
  status `error` so the user sees the question when reopening the chat, and they are
  left out of the model's history.

## 4. Sessions: list, reopen, rename, delete

```mermaid
sequenceDiagram
  autonumber
  participant UI as React UI sidebar
  participant API as API Gateway + Sessions Lambda
  participant DDB as Sessions table
  participant MEM as AgentCore Memory

  UI->>API: GET /sessions
  API->>DDB: Query userId = sub on the updatedAt index, newest first
  API-->>UI: sessions with id, title, createdAt, updatedAt, turnCount
  UI->>API: GET /sessions/{sessionId}
  API->>DDB: GetItem(userId, sessionId), ownership check
  API->>MEM: ListEvents(actorId = sub, sessionId)
  API-->>UI: messages with sources and status
  Note over UI: The next question reuses the same runtimeSessionId
  UI->>API: PATCH /sessions/{sessionId} with a new title
  API->>DDB: UpdateItem title
  UI->>API: DELETE /sessions/{sessionId}
  API->>MEM: DeleteEvent for each event, delete this chat's summary records
  API->>DDB: DeleteItem
```

Every handler takes the user id from the Cognito claims, never from the path or
body. Deleting a chat removes its events and its summary; facts and preferences
already extracted from it stay in the user's long-term memory (they belong to the
user, not to one chat).

## 5. Data model

**Identifiers**

| Name | Value | Used as |
|---|---|---|
| `userId` / `actorId` | Cognito `sub` | Memory actor id, DynamoDB partition key |
| `sessionId` | UUID v4 from the browser | Runtime session id, memory session id, DynamoDB sort key |

**AgentCore Memory, short-term:** one event per turn.

```json
{
  "payload": [
    {"conversational": {"role": "USER", "content": {"text": "What changed in the 2024 policy?"}}},
    {"conversational": {"role": "ASSISTANT", "content": {"text": "Two things changed[1] ..."}}},
    {"blob": {"v": 1, "status": "complete", "sources": [{"n": 1, "title": "policy-2024.pdf", "uri": "s3://...", "snippet": "..."}]}}
  ],
  "metadata": {"turnId": {"stringValue": "<uuid>"}, "status": {"stringValue": "complete"}}
}
```

Events expire after 30 days by default (`backend.memory_expiry_days`).

**AgentCore Memory, long-term**

| Strategy | Namespace | What it holds |
|---|---|---|
| Semantic | `/facts/{actorId}` | Facts about the user and their work |
| User preference | `/preferences/{actorId}` | Stated preferences (format, tone, topics) |
| Summary | `/summaries/{actorId}/{sessionId}` | A running summary of each chat |

**DynamoDB sessions table**

| Attribute | Type | Notes |
|---|---|---|
| `userId` | S | Partition key |
| `sessionId` | S | Sort key |
| `title` | S | First question, then a short generated title; renameable |
| `createdAt`, `updatedAt` | S | ISO-8601 UTC |
| `turnCount` | N | Incremented per turn |
| `expiresAt` | N | TTL, aligned with memory event expiry so the list never shows chats whose history is gone |

The local secondary index `byUpdatedAt` (partition `userId`, sort `updatedAt`) serves
the sidebar, newest first.

## 6. Interfaces

**Agent request** (same body the FAST client already sends)

| Action | Body |
|---|---|
| Ask | `{"prompt": "...", "runtimeSessionId": "<uuid>"}` |
| Stop | `{"action": "cancel", "runtimeSessionId": "<uuid>"}` |

**Agent SSE events** (`data: {json}` lines)

| `type` | Fields | UI behaviour |
|---|---|---|
| `text` | `text` | Append to the answer (includes `[n]` markers) |
| `thinking` | `text` | Reasoning summary, collapsible |
| `tool_use` | `id`, `name`, `input.query` | Status chip "Searching the knowledge base for ..." |
| `tool_result` | `id`, `resultCount`, `isError` | Mark the search as done |
| `sources` | `sources[]` (`n`, `title`, `uri`, `snippet`) | Source list under the answer; markers link to it |
| `fallback` | `fromModel`, `toModel` | Small notice that another model finished the answer |
| `session_title` | `sessionId`, `title` | Update the sidebar entry |
| `done` | `status`, `stopReason`, `model`, `usage` | End of turn |
| `error` | `message` | Error bubble |
| `cancelled` | `cancelled` | Reply to a Stop request |

**Sessions API** (`Authorization: <Cognito ID token>`)

| Method and path | Response |
|---|---|
| `GET /sessions?limit=&nextToken=` | `{"sessions": [{"sessionId", "title", "createdAt", "updatedAt", "turnCount"}], "nextToken": ...}` |
| `GET /sessions/{sessionId}` | `{"session": {...}, "turns": [{"turnId", "question", "answer", "sources", "status", "createdAt"}]}` |
| `PATCH /sessions/{sessionId}` | Body `{"title": "..."}`, returns the session |
| `DELETE /sessions/{sessionId}` | `{"deleted": true, "sessionId": "..."}` |

## 7. Infrastructure (CDK)

```mermaid
flowchart TB
  cfg["infra-cdk/config.yaml<br/>stack name, admin email,<br/>knowledge_base.id, model settings"] --> deploy["cdk deploy<br/>run by you with your AWS profile"]
  deploy --> stack["CloudFormation stack"]
  stack --> cog["Cognito user pool, app client, domain"]
  stack --> amp["Amplify app + staging bucket"]
  stack --> rt["Agent image, ARM64, in ECR<br/>AgentCore Runtime + IAM role"]
  stack --> mem["AgentCore Memory + 3 strategies"]
  stack --> api["API Gateway, sessions and feedback Lambdas,<br/>DynamoDB tables"]
  stack --> gw["AgentCore Gateway<br/>template default, not used yet"]
  deploy -- "stack outputs" --> fe["python scripts/deploy-frontend.py"]
  fe --> exp["writes aws-exports.json<br/>Cognito, runtime ARN, API URL"]
  fe --> build["npm run build, zip, S3, Amplify deployment"]
```

Changes to the FAST stack:

| Area | Change |
|---|---|
| `config.yaml` / `ConfigManager` | New `knowledge_base` and `model` sections; pattern `anthropic-kb-agent`; long-term memory on by default; validation of KB id, region, effort and limits. `cdk synth` and `cdk deploy` stop with a clear error until `knowledge_base.id` is set |
| AgentCore Memory | Add user-preference and summary strategies next to the semantic one (when `use_long_term_memory` is true); event expiry from `memory_expiry_days` |
| Runtime environment | `KB_ID`, `KB_REGION`, `KB_NUMBER_OF_RESULTS`, `KB_SEARCH_TYPE`, `KB_DESCRIPTION`, `MODEL_ID`, `FALLBACK_MODEL_ID`, `MODEL_EFFORT`, `MODEL_MAX_TOKENS`, `SHOW_THINKING`, `HISTORY_TURNS`, `MAX_TOOL_ROUNDS`, `SESSIONS_TABLE_NAME`, `SESSION_TTL_DAYS`, memory settings. A turned-off fallback is passed as `FALLBACK_MODEL_ID=none` |
| Runtime role | `bedrock-mantle:CreateInference`; `bedrock:Retrieve` on the KB ARN only; memory `RetrieveMemoryRecords`; DynamoDB `UpdateItem` on the sessions table |
| Sessions | DynamoDB table with TTL, point-in-time recovery and the `byUpdatedAt` local index; sessions Lambda (Python 3.13, ARM64, Powertools); `/sessions` routes on the existing REST API with the Cognito authorizer |
| API Gateway | FAST turns on stage caching for 5 minutes. The cache key does not include the caller, so cached `GET /sessions` responses could be served to another user. Caching is turned off for the session routes. CORS allows GET, PATCH and DELETE, and 4xx/5xx gateway responses (for example an expired token) carry CORS headers so the browser can read them. |
| Outputs | `SessionsTableName`; the frontend uses the existing API URL output |

IAM summary:

| Principal | Permissions |
|---|---|
| Agent runtime role | `bedrock-mantle:CreateInference` (resource `*` until the Bedrock resource ARN format is confirmed), `bedrock:Retrieve` on `knowledge-base/<id>`, memory `CreateEvent`, `ListEvents`, `GetEvent`, `RetrieveMemoryRecords` on the memory ARN, DynamoDB `UpdateItem` on the sessions table, plus the FAST defaults (ECR, logs, X-Ray, metrics, workload identity) |
| Sessions Lambda role | DynamoDB `Query`, `GetItem`, `UpdateItem`, `DeleteItem` on the table and index; memory `ListEvents`, `DeleteEvent`, `ListMemoryRecords`, `BatchDeleteMemoryRecords` on the memory ARN |

### Configuration you will set

```yaml
stack_name_base: ask-ai            # up to 35 characters
admin_user_email: you@example.com  # gets a temporary password by email

knowledge_base:
  id: ""                 # required: your Knowledge Base id (10 characters)
  region: ""             # optional: defaults to the stack region
  description: ""        # one line telling the model what the KB contains
  number_of_results: 6
  search_type: ""        # HYBRID, SEMANTIC or empty for the KB default

model:
  id: anthropic.claude-sonnet-5-5
  refusal_fallback_id: anthropic.claude-sonnet-5   # "" turns the fallback off
  effort: medium         # low, medium, high, xhigh, max
  max_tokens: 16000
  show_thinking: true

backend:
  pattern: anthropic-kb-agent
  use_long_term_memory: true
  history_turns: 20
  max_tool_rounds: 6
  memory_expiry_days: 30   # chat history and the chat list expire together
```

## 8. UI (React)

Changes to the FAST frontend:

- **Stream parser** `anthropic` for the event table in section 6, registered for the
  `anthropic-` pattern prefix; the Stop button works for this pattern.
- **Sidebar.** New chat, chats grouped by date (Today, Yesterday, Previous 7 days,
  Previous 30 days, Older), rename and delete from each item's menu, more chats on
  request, a slide-out panel on phones. FAST's unused `ChatSidebar` component is
  rewritten for this.
- **Chat links.** The open chat is named in the URL (`?chat=<id>`), so a reload,
  Back and Forward, or a bookmark reopen it. Other users get "That chat no longer
  exists", because the sessions API only serves the owner's chats.
- **Reopening a chat.** Loads `GET /sessions/{id}`, renders the messages with their
  sources and continues with the same session id.
- **Answers.** Markdown, `[n]` markers rendered as superscript links to a numbered
  source list (title, link for http(s) sources, URI and snippet for S3 sources).
- **Status.** A "Searching the knowledge base for ..." line for each search, which
  expands to the documents found; an optional collapsible reasoning summary; a
  notice when the fallback model answered.
- **Config.** The sessions routes live on the REST API whose URL `deploy-frontend.py`
  already writes to `aws-exports.json` (`feedbackApiUrl`), so the deploy script is
  unchanged; the app title defaults to "Ask AI".

## 9. Security and operations

- **Authentication.** Cognito for users; JWT validated by AgentCore Runtime for chat
  and by the API Gateway authorizer for the REST API.
- **Isolation.** Memory events are keyed by the token's `sub`; DynamoDB items by
  `userId`; the sessions API checks ownership; in-process state is keyed by user and
  session; GET caching is off for user data.
- **Prompt injection.** KB chunks and memory records are passed as data, inside
  tagged blocks, with instructions not to follow directions found in them. The agent
  has one read-only tool, so injected text cannot trigger writes.
- **No secrets.** The agent calls AWS with its IAM role; there are no API keys.
- **Logs.** The agent logs ids, timings, token usage and errors, not message text.
- **Observability.** AgentCore Runtime logs and OpenTelemetry traces in CloudWatch;
  see `docs/OBSERVABILITY.md` and `docs/BEDROCK_MODEL_INVOCATION_LOGGING.md`.
- **Cost levers.** Prompt caching (stable prefix), effort level, `history_turns`,
  `number_of_results`, and long-term memory (extraction and retrieval are billed by
  AgentCore).

### Assumptions and open items

- The Knowledge Base is in the same AWS account as the stack. Its region can differ
  (`knowledge_base.region`).
- Claude Sonnet 5.5, and Claude Sonnet 5 for the fallback, are enabled for the
  account in the deployment region.
- `bedrock-mantle:CreateInference` is granted on `*` until the resource ARN format is
  confirmed; scope it down afterwards.
- `network_mode: VPC` needs outbound access to the Bedrock endpoints; the default
  `PUBLIC` mode works as is.
- The model sees the last `history_turns` turns verbatim; older turns reach it
  through the chat summary in long-term memory.
- S3 sources show the URI and snippet; opening the original document (presigned
  links) is a possible follow-up.
- The template's AgentCore Gateway stays deployed but unused; it is where new tools
  (for example MCP servers) would be added later.

## 10. Implementation plan and status

| Phase | Work | Status |
|---|---|---|
| 0. Scaffold | Import FAST v0.4.2, CDK only (Terraform removed) | Done |
| 1. Agent | `patterns/anthropic-kb-agent/`: settings, Bedrock client with refusal fallback, KB tool, streaming tool loop with citations, memory (history, long-term, persistence), session metadata, cancel, Dockerfile; unit tests with Bedrock and AWS mocked | Done |
| 2. Infrastructure | Config and validation, memory strategies, IAM, sessions table, sessions Lambda and routes, runtime environment; `tsc`, `cdk synth`, assertion tests (synth runs without AWS credentials) | Done |
| 3. UI | Stream parser, sessions service, sidebar, history, citations and sources, status, stop; type check, lint, unit tests, production build, and a browser check with every AWS response mocked | Done |
| 4. Docs | README: what Ask AI is, configuration, deploying with your own credentials, tests, known limits | Done |
| 5. Deploy and verify (you) | Deploy in your account and run the checks below | After handoff |

Testing during development runs locally with every AWS credential removed from the
environment, so nothing touches an AWS account.

**Checks after you deploy**

1. Sign in with the admin user and ask a question the KB can answer: the answer
   streams, shows "Searching the knowledge base", has `[n]` markers and a source list.
2. Ask a follow-up that only makes sense with the previous answer: it is answered in
   context.
3. Reload the page: the chat appears in the sidebar with a title; reopening it shows
   the messages and sources, and a new question continues it.
4. Rename and delete a chat.
5. Tell it a preference ("keep answers to three bullet points"), wait a few minutes
   for extraction, start a new chat: the preference is applied.
6. Press Stop during an answer: streaming stops and the partial answer is kept.
7. Sign in as a second user: none of the first user's chats are visible.
