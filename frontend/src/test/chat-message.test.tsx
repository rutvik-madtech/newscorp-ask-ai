import { beforeEach, describe, it, expect, vi } from "vitest"
import { render, screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { ChatMessage } from "@/components/chat/ChatMessage"
import { KnowledgeBaseSearch, KNOWLEDGE_BASE_TOOL } from "@/components/chat/KnowledgeBaseSearch"
import type { Message, ToolCall } from "@/components/chat/types"
import { useToolRenderer } from "@/hooks/useToolRenderer"
import { installDomStubs } from "./dom-stubs"

const search = (overrides: Partial<ToolCall> = {}): ToolCall => ({
  toolUseId: "t1",
  name: KNOWLEDGE_BASE_TOOL,
  input: JSON.stringify({ query: "leave policy" }),
  status: "complete",
  result: JSON.stringify({
    isError: false,
    resultCount: 3,
    documents: [
      { title: "policy.pdf", uri: "s3://kb/policy.pdf" },
      { title: "Benefits page", uri: "https://intranet.example.com/benefits" },
    ],
  }),
  ...overrides,
})

function Message({ message, streaming = false }: { message: Message; streaming?: boolean }) {
  useToolRenderer(KNOWLEDGE_BASE_TOOL, props => <KnowledgeBaseSearch {...props} />)
  return (
    <ChatMessage
      message={message}
      sessionId="s1"
      messageKey="m1"
      isStreaming={streaming}
      onFeedbackSubmit={vi.fn()}
    />
  )
}

describe("KnowledgeBaseSearch", () => {
  it("shows a running search, then what it found", async () => {
    const { rerender } = render(
      <KnowledgeBaseSearch name={KNOWLEDGE_BASE_TOOL} args={search().input} status="streaming" />
    )
    expect(screen.getByText("Searching the knowledge base for “leave policy”")).toBeInTheDocument()

    rerender(
      <KnowledgeBaseSearch
        name={KNOWLEDGE_BASE_TOOL}
        args={search().input}
        status="complete"
        result={search().result}
      />
    )
    const toggle = screen.getByRole("button", {
      name: "Searched the knowledge base for “leave policy”: 3 passages",
    })
    await userEvent.click(toggle)
    expect(screen.getByText("policy.pdf")).toBeInTheDocument()
    expect(screen.getByRole("link", { name: "Benefits page" })).toHaveAttribute(
      "href",
      "https://intranet.example.com/benefits"
    )
  })

  it("reports failed, empty and stopped searches", () => {
    const failed = JSON.stringify({ isError: true, resultCount: 0 })
    const empty = JSON.stringify({ isError: false, resultCount: 0 })
    render(
      <>
        <KnowledgeBaseSearch name="s" args='{"query":"a"}' status="complete" result={failed} />
        <KnowledgeBaseSearch name="s" args='{"query":"b"}' status="complete" result={empty} />
        <KnowledgeBaseSearch name="s" args='{"query":"c"}' status="stopped" />
      </>
    )
    expect(screen.getByText("The search for “a” failed")).toBeInTheDocument()
    expect(screen.getByText("Searched the knowledge base for “b”: no matches")).toBeInTheDocument()
    expect(screen.getByText("Search stopped for “c”")).toBeInTheDocument()
  })
})

describe("ChatMessage for the knowledge base agent", () => {
  beforeEach(() => installDomStubs())

  const answer: Message = {
    role: "assistant",
    content: "Employees get 25 days.[1]",
    timestamp: "2026-12-14T10:00:00Z",
    segments: [
      { type: "thinking", content: "Search **first**." },
      { type: "tool", toolCall: search() },
      { type: "text", content: "Employees get 25 days.[1]" },
    ],
    sources: [{ n: 1, title: "policy.pdf", uri: "s3://kb/policy.pdf", snippet: "25 days a year" }],
    fallbackModel: "anthropic.claude-sonnet-5",
  }

  it("shows reasoning, the search, the answer, its sources and the fallback model", async () => {
    render(<Message message={answer} />)

    const reasoning = screen.getByRole("button", { name: "Reasoning" })
    expect(screen.queryByText("first")).toBeNull()
    await userEvent.click(reasoning)
    expect(screen.getByText("first").tagName).toBe("STRONG")

    expect(
      screen.getByText("Searched the knowledge base for “leave policy”: 3 passages")
    ).toBeInTheDocument()
    expect(screen.getByText("s3://kb/policy.pdf")).toBeInTheDocument()
    expect(screen.getByText("25 days a year")).toBeInTheDocument()
    expect(screen.getByText("Answered by Claude Sonnet 5, the fallback model")).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Positive feedback" })).toBeInTheDocument()

    // A citation highlights its source
    await userEvent.click(screen.getByRole("button", { name: "Source 1: policy.pdf" }))
    expect(document.getElementById("m1-source-1")).toHaveClass("bg-amber-100")
  })

  it("shows live reasoning and hides feedback while streaming", () => {
    const streaming: Message = {
      ...answer,
      sources: undefined,
      fallbackModel: undefined,
      segments: [{ type: "thinking", content: "Working" }],
    }
    render(<Message message={streaming} streaming />)
    expect(screen.getByRole("button", { name: "Thinking…" })).toBeInTheDocument()
    expect(screen.queryByRole("button", { name: "Positive feedback" })).toBeNull()
  })

  it("shows why an answer did not finish", () => {
    render(
      <Message
        message={{
          ...answer,
          segments: undefined,
          sources: undefined,
          errorText: "Search is down.",
        }}
      />
    )
    expect(screen.getByText("Search is down.")).toBeInTheDocument()
  })
})
