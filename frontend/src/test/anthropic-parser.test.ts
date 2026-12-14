import { afterEach, describe, it, expect, vi } from "vitest"
import { AgentCoreClient } from "@/lib/agentcore-client"
import type { StreamEvent } from "@/lib/agentcore-client"
import {
  GENERIC_STREAM_ERROR,
  parseAnthropicChunk,
  toSources,
} from "@/lib/agentcore-client/parsers/anthropic"

const parse = (...payloads: unknown[]): StreamEvent[] => {
  const events: StreamEvent[] = []
  for (const payload of payloads) {
    const line = typeof payload === "string" ? payload : `data: ${JSON.stringify(payload)}`
    parseAnthropicChunk(line, event => events.push(event))
  }
  return events
}

describe("parseAnthropicChunk", () => {
  it("emits answer text and reasoning", () => {
    expect(parse({ type: "thinking", text: "Look up" }, { type: "text", text: "Hi[1]" })).toEqual([
      { type: "thinking", content: "Look up" },
      { type: "text", content: "Hi[1]" },
    ])
  })

  it("turns a search into a tool call with its query as input", () => {
    const events = parse({
      type: "tool_use",
      id: "toolu_1",
      name: "search_knowledge_base",
      input: { query: "leave policy" },
    })
    expect(events).toEqual([
      { type: "tool_use_start", toolUseId: "toolu_1", name: "search_knowledge_base" },
      { type: "tool_use_delta", toolUseId: "toolu_1", input: '{"query":"leave policy"}' },
    ])
  })

  it("passes the search outcome as the tool result", () => {
    const [event] = parse({
      type: "tool_result",
      id: "toolu_1",
      isError: false,
      resultCount: 2,
      documents: [{ title: "a.pdf", uri: "s3://kb/a.pdf" }],
    })
    expect(event).toMatchObject({ type: "tool_result", toolUseId: "toolu_1" })
    const result = JSON.parse((event as { result: string }).result)
    expect(result).toEqual({
      isError: false,
      resultCount: 2,
      documents: [{ title: "a.pdf", uri: "s3://kb/a.pdf" }],
    })
  })

  it("keeps well-formed sources in citation order", () => {
    const [event] = parse({
      type: "sources",
      sources: [
        { n: 2, title: "b.pdf", uri: "s3://kb/b.pdf", snippet: "B" },
        { n: 1, uri: "https://example.com/a" },
        { n: 1, title: "duplicate" },
        { n: 0, title: "zero" },
        { title: "no number" },
        "junk",
      ],
    })
    expect(event).toEqual({
      type: "sources",
      sources: [
        { n: 1, title: "https://example.com/a", uri: "https://example.com/a", snippet: undefined },
        { n: 2, title: "b.pdf", uri: "s3://kb/b.pdf", snippet: "B" },
      ],
    })
  })

  it("reports the fallback model, the chat title and the end of the turn", () => {
    expect(
      parse(
        {
          type: "fallback",
          fromModel: "anthropic.claude-sonnet-5-5",
          toModel: "anthropic.claude-sonnet-5",
        },
        { type: "session_title", sessionId: "s1", title: " Leave policy " },
        { type: "done", status: "complete", stopReason: "end_turn", model: "m", usage: {} }
      )
    ).toEqual([
      {
        type: "fallback",
        fromModel: "anthropic.claude-sonnet-5-5",
        toModel: "anthropic.claude-sonnet-5",
      },
      { type: "session_title", sessionId: "s1", title: "Leave policy" },
      { type: "result", stopReason: "end_turn", status: "complete" },
    ])
  })

  it("shows the agent's error message, but not the runtime's internal one", () => {
    expect(
      parse(
        { type: "error", message: "The knowledge base is unavailable." },
        { type: "error" },
        { error: "Traceback: secret detail", error_type: "ValueError", message: "An error" }
      )
    ).toEqual([
      { type: "error", message: "The knowledge base is unavailable." },
      { type: "error", message: GENERIC_STREAM_ERROR },
      { type: "error", message: GENERIC_STREAM_ERROR },
    ])
  })

  it("ignores cancel replies, other lines and malformed JSON", () => {
    expect(
      parse(
        { type: "cancelled", cancelled: true },
        { type: "text", text: "" },
        { type: "unknown" },
        ": keep-alive",
        "data: {not json",
        "data: "
      )
    ).toEqual([])
  })
})

describe("toSources", () => {
  it("returns an empty list for anything but an array", () => {
    expect(toSources(undefined)).toEqual([])
    expect(toSources({ n: 1 })).toEqual([])
  })
})

describe("AgentCoreClient with an anthropic- pattern", () => {
  afterEach(() => vi.unstubAllGlobals())

  it("sends the prompt with the session id and parses the stream", async () => {
    const sse = [
      { type: "tool_use", id: "t1", name: "search_knowledge_base", input: { query: "q" } },
      { type: "text", text: "Answer" },
      { type: "done", status: "complete", stopReason: "end_turn" },
    ]
      .map(event => `data: ${JSON.stringify(event)}\n\n`)
      .join("")
    const fetchMock = vi.fn().mockResolvedValue(new Response(sse, { status: 200 }))
    vi.stubGlobal("fetch", fetchMock)

    const client = new AgentCoreClient({
      runtimeArn: "arn:aws:bedrock-agentcore:us-east-1:111122223333:runtime/ask-ai",
      region: "us-east-1",
      pattern: "anthropic-kb-agent",
    })
    const events: StreamEvent[] = []
    await client.invoke("Hello?", "session-1", "token", undefined, event => events.push(event))

    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toContain("https://bedrock-agentcore.us-east-1.amazonaws.com/runtimes/")
    expect(JSON.parse(init.body)).toEqual({ prompt: "Hello?", runtimeSessionId: "session-1" })
    expect(init.headers["X-Amzn-Bedrock-AgentCore-Runtime-Session-Id"]).toBe("session-1")
    expect(events.map(event => event.type)).toEqual([
      "tool_use_start",
      "tool_use_delta",
      "text",
      "result",
    ])
  })
})
