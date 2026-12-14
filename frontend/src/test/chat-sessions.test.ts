import { describe, it, expect } from "vitest"
import {
  FAILED_TURN_TEXT,
  groupSessionsByDate,
  modelDisplayName,
  provisionalTitle,
  turnsToMessages,
} from "@/lib/chat-sessions"
import type { SessionSummary, SessionTurn } from "@/services/sessionsService"

describe("provisionalTitle", () => {
  it("matches the agent's title for a new chat", () => {
    expect(provisionalTitle("What is the leave policy?")).toBe("What is the leave policy?")
    expect(provisionalTitle("\n  Holiday   rules\nfor 2024")).toBe("Holiday rules")
    expect(provisionalTitle("   ")).toBe("New chat")
    expect(
      provisionalTitle(
        "Explain the parental leave policy changes, including eligibility, pay rates"
      )
    ).toBe("Explain the parental leave policy changes, including…")
    expect(provisionalTitle("x".repeat(70))).toBe(`${"x".repeat(60)}…`)
  })
})

describe("groupSessionsByDate", () => {
  const session = (sessionId: string, updatedAt: string | null): SessionSummary => ({
    sessionId,
    title: sessionId,
    createdAt: updatedAt,
    updatedAt,
    turnCount: 1,
  })

  it("groups chats by how recently they were used", () => {
    const now = new Date(2026, 11, 14, 15, 0)
    const at = (daysAgo: number, hour = 10) => new Date(2026, 11, 14 - daysAgo, hour).toISOString()
    const groups = groupSessionsByDate(
      [
        session("today", at(0)),
        session("yesterday", at(1, 23)),
        session("week", at(6)),
        session("month", at(29)),
        session("old", at(45)),
        session("unknown", null),
      ],
      now
    )
    expect(groups.map(group => [group.label, group.sessions.map(s => s.sessionId)])).toEqual([
      ["Today", ["today"]],
      ["Yesterday", ["yesterday"]],
      ["Previous 7 days", ["week"]],
      ["Previous 30 days", ["month"]],
      ["Older", ["old", "unknown"]],
    ])
  })
})

describe("modelDisplayName", () => {
  it("names Claude models", () => {
    expect(modelDisplayName("anthropic.claude-sonnet-5")).toBe("Claude Sonnet 5")
    expect(modelDisplayName("anthropic.claude-sonnet-5-5")).toBe("Claude Sonnet 5.5")
    expect(modelDisplayName("us.anthropic.claude-opus-4-8")).toBe("Claude Opus 4.8")
    expect(modelDisplayName("anthropic.claude-sonnet-4-5-20250929-v1:0")).toBe("Claude Sonnet 4.5")
    expect(modelDisplayName("some-other-model")).toBe("some-other-model")
  })
})

describe("turnsToMessages", () => {
  const turn = (overrides: Partial<SessionTurn>): SessionTurn => ({
    turnId: "t",
    question: "Q",
    answer: "A[1]",
    sources: [],
    status: "complete",
    createdAt: "2026-12-14T10:00:00Z",
    ...overrides,
  })

  it("rebuilds the chat with sources, stopped and failed answers", () => {
    const messages = turnsToMessages([
      turn({ sources: [{ n: 1, title: "a.pdf", uri: "s3://kb/a.pdf" }] }),
      turn({ question: "Stop", answer: "Partial", status: "cancelled" }),
      turn({ question: "Fail", answer: "", status: "error" }),
      turn({ question: "", answer: "Orphan answer" }),
    ])

    expect(messages.map(m => [m.role, m.content])).toEqual([
      ["user", "Q"],
      ["assistant", "A[1]"],
      ["user", "Stop"],
      ["assistant", "Partial"],
      ["user", "Fail"],
      ["assistant", ""],
      ["assistant", "Orphan answer"],
    ])
    expect(messages[1].sources).toEqual([
      { n: 1, title: "a.pdf", uri: "s3://kb/a.pdf", snippet: undefined },
    ])
    expect(messages[1].timestamp).toBe("2026-12-14T10:00:00Z")
    expect(messages[3].stopped).toBe(true)
    expect(messages[3].sources).toBeUndefined()
    expect(messages[5].errorText).toBe(FAILED_TURN_TEXT)
  })
})
