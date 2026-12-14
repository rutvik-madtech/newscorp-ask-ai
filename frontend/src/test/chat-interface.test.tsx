import { afterEach, beforeEach, describe, it, expect, vi } from "vitest"
import { render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MemoryRouter, useLocation } from "react-router-dom"
import ChatInterface from "@/components/chat/ChatInterface"
import { GlobalContextProvider } from "@/app/context/GlobalContext"
import { resetAppConfig } from "@/lib/app-config"
import { installDomStubs } from "./dom-stubs"

vi.mock("react-oidc-context", () => ({
  useAuth: () => ({
    isAuthenticated: true,
    isLoading: false,
    user: { access_token: "access-token", id_token: "id-token" },
    signinRedirect: vi.fn(),
    signoutRedirect: vi.fn(),
  }),
}))

const API = "https://abc123.execute-api.us-east-1.amazonaws.com/prod/"
const SAVED_ID = "0b9f4c1e-5d7a-4c2e-9a39-1f2e3d4c5b6a"
const MISSING_ID = "7d1e2f3a-4b5c-4d6e-8f70-81920a1b2c3d"
const savedSession = {
  sessionId: SAVED_ID,
  title: "Expense rules",
  createdAt: "2026-01-05T10:00:00Z",
  updatedAt: "2026-01-05T10:05:00Z",
  turnCount: 1,
}

const sse = (...events: unknown[]) =>
  events.map(event => `data: ${JSON.stringify(event)}\n\n`).join("")

const answerStream = sse(
  { type: "thinking", text: "I should search the policy." },
  { type: "tool_use", id: "t1", name: "search_knowledge_base", input: { query: "leave policy" } },
  {
    type: "tool_result",
    id: "t1",
    isError: false,
    resultCount: 2,
    documents: [{ title: "policy.pdf", uri: "s3://kb/policy.pdf" }],
  },
  { type: "text", text: "Employees get 25 days of leave." },
  { type: "text", text: "[1]" },
  {
    type: "sources",
    sources: [{ n: 1, title: "policy.pdf", uri: "s3://kb/policy.pdf", snippet: "25 days" }],
  },
  { type: "session_title", sessionId: "__SESSION__", title: "Annual leave" },
  { type: "done", status: "complete", stopReason: "end_turn" }
)

let agentBodies: Record<string, unknown>[] = []

function installFetch() {
  agentBodies = []
  const fetchMock = vi.fn(async (input: string, init?: RequestInit) => {
    const url = String(input)
    if (url === "/aws-exports.json") {
      return new Response(
        JSON.stringify({
          agentRuntimeArn: "arn:aws:bedrock-agentcore:us-east-1:111122223333:runtime/ask-ai",
          awsRegion: "us-east-1",
          agentPattern: "anthropic-kb-agent",
          feedbackApiUrl: API,
        })
      )
    }
    if (url === `${API}sessions?limit=50`) {
      return new Response(JSON.stringify({ sessions: [savedSession], nextToken: null }))
    }
    if (url === `${API}sessions/${SAVED_ID}`) {
      return new Response(
        JSON.stringify({
          session: savedSession,
          turns: [
            {
              turnId: "turn-1",
              question: "Can I expense taxis?",
              answer: "Yes, for late travel.[1]",
              sources: [{ n: 1, title: "expenses.pdf", uri: "s3://kb/expenses.pdf" }],
              status: "complete",
              createdAt: "2026-01-05T10:05:00Z",
            },
          ],
        })
      )
    }
    if (url === `${API}sessions/${MISSING_ID}`) {
      return new Response(JSON.stringify({ message: "Chat not found" }), { status: 404 })
    }
    if (url.startsWith("https://bedrock-agentcore.us-east-1.amazonaws.com/runtimes/")) {
      const body = JSON.parse(String(init?.body))
      agentBodies.push(body)
      if (body.action === "cancel") return new Response(sse({ type: "cancelled", cancelled: true }))
      return new Response(answerStream.replace("__SESSION__", body.runtimeSessionId))
    }
    return new Response("Not found", { status: 404 })
  })
  vi.stubGlobal("fetch", fetchMock)
  return fetchMock
}

function Location() {
  const location = useLocation()
  return <div data-testid="location">{location.search}</div>
}

function renderChat(url = "/") {
  return render(
    <MemoryRouter initialEntries={[url]}>
      <GlobalContextProvider>
        <ChatInterface />
        <Location />
      </GlobalContextProvider>
    </MemoryRouter>
  )
}

const chatParam = () =>
  new URLSearchParams(screen.getByTestId("location").textContent ?? "").get("chat")

describe("ChatInterface with the knowledge base agent", () => {
  beforeEach(() => {
    installDomStubs()
    resetAppConfig()
    installFetch()
  })
  afterEach(() => vi.unstubAllGlobals())

  it("streams an answer with its search, reasoning, citation and sources", async () => {
    renderChat()
    expect(await screen.findByRole("button", { name: "Expense rules" })).toBeInTheDocument()

    const box = screen.getByPlaceholderText("Ask a question… (Shift+Enter for a new line)")
    await userEvent.type(box, "How much leave do I get?{Enter}")

    expect(await screen.findByText("Employees get 25 days of leave.")).toBeInTheDocument()
    expect(
      screen.getByText("Searched the knowledge base for “leave policy”: 2 passages")
    ).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Reasoning" })).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Source 1: policy.pdf" })).toBeEnabled()
    expect(screen.getByText("Sources")).toBeInTheDocument()

    // The chat is named in the URL and listed in the sidebar under Claude's title
    const sessionId = chatParam()
    expect(sessionId).toMatch(/^[0-9a-f-]{36}$/)
    expect(agentBodies[0]).toEqual({
      prompt: "How much leave do I get?",
      runtimeSessionId: sessionId,
    })
    expect(await screen.findAllByText("Annual leave")).not.toHaveLength(0)
  })

  it("reopens a saved chat and continues it", async () => {
    renderChat()
    await userEvent.click(await screen.findByRole("button", { name: "Expense rules" }))

    expect(await screen.findByText("Can I expense taxis?")).toBeInTheDocument()
    expect(screen.getByText(/Yes, for late travel\./)).toBeInTheDocument()
    expect(screen.getByRole("button", { name: "Source 1: expenses.pdf" })).toBeInTheDocument()
    expect(chatParam()).toBe(SAVED_ID)

    const box = screen.getByPlaceholderText("Ask a question… (Shift+Enter for a new line)")
    await userEvent.type(box, "And trains?{Enter}")
    await screen.findByText("Employees get 25 days of leave.")
    expect(agentBodies[0]).toEqual({ prompt: "And trains?", runtimeSessionId: SAVED_ID })
  })

  it("opens the chat named in the URL, and New chat leaves it", async () => {
    renderChat(`/?chat=${SAVED_ID}`)
    expect(await screen.findByText("Can I expense taxis?")).toBeInTheDocument()

    const sidebar = screen.getByText("Ask AI", { selector: "div" }).closest("[data-sidebar]")
    await userEvent.click(within(sidebar as HTMLElement).getByRole("button", { name: "New chat" }))

    expect(
      await screen.findByText(
        "Ask a question about your knowledge base. Answers cite their sources."
      )
    ).toBeInTheDocument()
    expect(screen.queryByText("Can I expense taxis?")).toBeNull()
    expect(chatParam()).toBeNull()
  })

  it("explains a chat that no longer exists and starts a new one", async () => {
    renderChat(`/?chat=${MISSING_ID}`)
    expect(
      await screen.findByText("That chat no longer exists. It may have been deleted or expired.")
    ).toBeInTheDocument()
    await waitFor(() => expect(chatParam()).toBeNull())
  })
})
