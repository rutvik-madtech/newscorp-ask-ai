import { useCallback, useEffect, useRef, useState } from "react"
import { provisionalTitle } from "@/lib/chat-sessions"
import {
  deleteSession,
  listSessions,
  renameSession,
  type SessionSummary,
} from "@/services/sessionsService"

export type SessionsStatus = "idle" | "loading" | "ready" | "error"

const PAGE_SIZE = 50

/**
 * The signed-in user's chats for the sidebar, newest first.
 * Loads the first page once a token is available and keeps the list current
 * as the user chats, renames and deletes.
 */
export function useSessions(idToken: string | undefined, enabled: boolean) {
  const [sessions, setSessions] = useState<SessionSummary[]>([])
  const [nextToken, setNextToken] = useState<string | null>(null)
  const [status, setStatus] = useState<SessionsStatus>("idle")
  const [error, setError] = useState<string | null>(null)
  const [loadingMore, setLoadingMore] = useState(false)

  // Read at call time, so a silent token renewal does not reload the list
  const tokenRef = useRef(idToken)
  useEffect(() => {
    tokenRef.current = idToken
  }, [idToken])
  // Answers to an older list request are dropped
  const requestRef = useRef(0)

  const refresh = useCallback(async () => {
    const request = ++requestRef.current
    setStatus("loading")
    setError(null)
    try {
      const page = await listSessions(tokenRef.current ?? "", { limit: PAGE_SIZE })
      if (request !== requestRef.current) return
      setSessions(page.sessions)
      setNextToken(page.nextToken)
      setStatus("ready")
    } catch (err) {
      if (request !== requestRef.current) return
      setError(err instanceof Error ? err.message : "Could not load your chats.")
      setStatus("error")
    }
  }, [])

  const loadMore = useCallback(async () => {
    if (!nextToken || loadingMore) return
    const request = requestRef.current
    setLoadingMore(true)
    try {
      const page = await listSessions(tokenRef.current ?? "", { limit: PAGE_SIZE, nextToken })
      if (request !== requestRef.current) return
      setSessions(prev => {
        const known = new Set(prev.map(session => session.sessionId))
        return [...prev, ...page.sessions.filter(session => !known.has(session.sessionId))]
      })
      setNextToken(page.nextToken)
    } catch (err) {
      if (request !== requestRef.current) return
      setError(err instanceof Error ? err.message : "Could not load more chats.")
    } finally {
      setLoadingMore(false)
    }
  }, [nextToken, loadingMore])

  const hasToken = Boolean(idToken)
  useEffect(() => {
    if (enabled && hasToken) refresh()
  }, [enabled, hasToken, refresh])

  /** A question was sent in this chat: move it to the top, or add it if it is new. */
  const noteQuestion = useCallback((sessionId: string, question: string) => {
    setSessions(prev => {
      const now = new Date().toISOString()
      const existing = prev.find(session => session.sessionId === sessionId)
      const updated: SessionSummary = existing
        ? { ...existing, updatedAt: now, turnCount: existing.turnCount + 1 }
        : {
            sessionId,
            title: provisionalTitle(question),
            createdAt: now,
            updatedAt: now,
            turnCount: 1,
          }
      return [updated, ...prev.filter(session => session.sessionId !== sessionId)]
    })
  }, [])

  /** Claude wrote a title for a new chat. */
  const applyTitle = useCallback((sessionId: string, title: string) => {
    setSessions(prev =>
      prev.map(session => (session.sessionId === sessionId ? { ...session, title } : session))
    )
  }, [])

  /** Fresh details from the API for a chat that is in the list. */
  const applySummary = useCallback((summary: SessionSummary) => {
    setSessions(prev =>
      prev.map(session => (session.sessionId === summary.sessionId ? summary : session))
    )
  }, [])

  /** Drop a chat that no longer exists. */
  const forget = useCallback((sessionId: string) => {
    setSessions(prev => prev.filter(session => session.sessionId !== sessionId))
  }, [])

  const rename = useCallback(async (sessionId: string, title: string) => {
    const saved = await renameSession(tokenRef.current ?? "", sessionId, title)
    setSessions(prev =>
      prev.map(session =>
        session.sessionId === sessionId ? { ...session, title: saved.title } : session
      )
    )
  }, [])

  const remove = useCallback(
    async (sessionId: string) => {
      await deleteSession(tokenRef.current ?? "", sessionId)
      forget(sessionId)
    },
    [forget]
  )

  return {
    sessions,
    status,
    error,
    hasMore: Boolean(nextToken),
    loadingMore,
    refresh,
    loadMore,
    noteQuestion,
    applyTitle,
    applySummary,
    forget,
    rename,
    remove,
  }
}
