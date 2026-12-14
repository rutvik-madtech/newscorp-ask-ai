import { beforeEach, describe, it, expect, vi } from "vitest"
import { act, renderHook, waitFor } from "@testing-library/react"
import { useSessions } from "@/hooks/useSessions"
import * as service from "@/services/sessionsService"
import type { SessionSummary } from "@/services/sessionsService"

vi.mock("@/services/sessionsService", () => ({
  listSessions: vi.fn(),
  renameSession: vi.fn(),
  deleteSession: vi.fn(),
}))

const summary = (sessionId: string, title = sessionId): SessionSummary => ({
  sessionId,
  title,
  createdAt: "2026-12-01T00:00:00Z",
  updatedAt: "2026-12-01T00:00:00Z",
  turnCount: 1,
})

describe("useSessions", () => {
  beforeEach(() => vi.resetAllMocks())

  it("loads once a token is available, and pages", async () => {
    vi.mocked(service.listSessions)
      .mockResolvedValueOnce({ sessions: [summary("a")], nextToken: "next" })
      .mockResolvedValueOnce({ sessions: [summary("a"), summary("b")], nextToken: null })

    const { result, rerender } = renderHook(({ token }) => useSessions(token, true), {
      initialProps: { token: undefined as string | undefined },
    })
    expect(service.listSessions).not.toHaveBeenCalled()

    rerender({ token: "id-token" })
    await waitFor(() => expect(result.current.status).toBe("ready"))
    expect(service.listSessions).toHaveBeenCalledWith("id-token", { limit: 50 })
    expect(result.current.hasMore).toBe(true)

    // A renewed token does not reload the list
    rerender({ token: "renewed-token" })
    await act(() => result.current.loadMore())
    expect(service.listSessions).toHaveBeenLastCalledWith("renewed-token", {
      limit: 50,
      nextToken: "next",
    })
    expect(service.listSessions).toHaveBeenCalledTimes(2)
    expect(result.current.sessions.map(s => s.sessionId)).toEqual(["a", "b"])
    expect(result.current.hasMore).toBe(false)
  })

  it("keeps the list current as the user chats, renames and deletes", async () => {
    vi.mocked(service.listSessions).mockResolvedValue({
      sessions: [summary("a"), summary("b")],
      nextToken: null,
    })
    vi.mocked(service.renameSession).mockResolvedValue(summary("b", "Saved title"))
    vi.mocked(service.deleteSession).mockResolvedValue(undefined)

    const { result } = renderHook(() => useSessions("t", true))
    await waitFor(() => expect(result.current.status).toBe("ready"))

    act(() => result.current.noteQuestion("new", "What is the travel policy?\nDetails"))
    expect(result.current.sessions[0]).toMatchObject({
      sessionId: "new",
      title: "What is the travel policy?",
      turnCount: 1,
    })
    act(() => result.current.noteQuestion("b", "Again"))
    expect(result.current.sessions.map(s => s.sessionId)).toEqual(["b", "new", "a"])
    expect(result.current.sessions[0].turnCount).toBe(2)

    act(() => result.current.applyTitle("new", "Travel policy"))
    expect(result.current.sessions[1].title).toBe("Travel policy")

    await act(() => result.current.rename("b", "  Saved title  "))
    expect(service.renameSession).toHaveBeenCalledWith("t", "b", "  Saved title  ")
    expect(result.current.sessions[0].title).toBe("Saved title")

    await act(() => result.current.remove("a"))
    expect(service.deleteSession).toHaveBeenCalledWith("t", "a")
    expect(result.current.sessions.map(s => s.sessionId)).toEqual(["b", "new"])
  })

  it("reports a failed load and stays off when disabled", async () => {
    vi.mocked(service.listSessions).mockRejectedValue(new Error("Network error"))
    const { result } = renderHook(() => useSessions("t", true))
    await waitFor(() => expect(result.current.status).toBe("error"))
    expect(result.current.error).toBe("Network error")

    vi.mocked(service.listSessions).mockClear()
    const disabled = renderHook(() => useSessions("t", false))
    expect(disabled.result.current.status).toBe("idle")
    expect(service.listSessions).not.toHaveBeenCalled()
  })
})
