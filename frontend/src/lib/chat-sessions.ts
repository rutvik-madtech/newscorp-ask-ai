import type { Message } from "@/components/chat/types"
import { toSources } from "@/lib/agentcore-client/parsers/anthropic"
import type { SessionSummary, SessionTurn } from "@/services/sessionsService"

const PROVISIONAL_TITLE_CHARS = 60

/** The title the agent gives a new chat until Claude writes one (mirrors session_store.py). */
export function provisionalTitle(question: string): string {
  const firstLine = question.split(/\r?\n/).find(line => line.trim()) ?? question
  const text = firstLine.split(/\s+/).filter(Boolean).join(" ")
  if (text.length <= PROVISIONAL_TITLE_CHARS) return text || "New chat"
  const head = text.slice(0, PROVISIONAL_TITLE_CHARS)
  const space = head.lastIndexOf(" ")
  const cut = space > 0 ? head.slice(0, space) : head
  return cut.replace(/[ ,.;:]+$/, "") + "…"
}

export interface SessionGroup {
  label: string
  sessions: SessionSummary[]
}

/** Group chats, newest first, under Today, Yesterday, Previous 7 days, Previous 30 days, Older. */
export function groupSessionsByDate(sessions: SessionSummary[], now = new Date()): SessionGroup[] {
  const dayStart = (daysAgo: number) =>
    new Date(now.getFullYear(), now.getMonth(), now.getDate() - daysAgo).getTime()
  const buckets = [
    { label: "Today", from: dayStart(0) },
    { label: "Yesterday", from: dayStart(1) },
    { label: "Previous 7 days", from: dayStart(7) },
    { label: "Previous 30 days", from: dayStart(30) },
    { label: "Older", from: -Infinity },
  ]
  const groups: SessionGroup[] = buckets.map(({ label }) => ({ label, sessions: [] }))
  for (const session of sessions) {
    const time = Date.parse(session.updatedAt ?? session.createdAt ?? "")
    const index = Number.isNaN(time)
      ? buckets.length - 1
      : buckets.findIndex(bucket => time >= bucket.from)
    groups[index].sessions.push(session)
  }
  return groups.filter(group => group.sessions.length > 0)
}

/** "anthropic.claude-sonnet-5-5" -> "Claude Sonnet 5.5"; unknown ids are returned as they are. */
export function modelDisplayName(modelId: string): string {
  const name = modelId.replace(/^(.*\.)?anthropic\./, "")
  const match = /^claude-([a-z]+)-(\d+)(?:-(\d))?(?:[-@:].*)?$/.exec(name)
  if (!match) return modelId
  const [, family, major, minor] = match
  return `Claude ${family[0].toUpperCase()}${family.slice(1)} ${major}${minor ? `.${minor}` : ""}`
}

export const FAILED_TURN_TEXT = "This answer did not finish because of an error."

/** Turn a saved chat back into the messages the chat view shows. */
export function turnsToMessages(turns: SessionTurn[]): Message[] {
  const messages: Message[] = []
  for (const turn of turns) {
    const timestamp = turn.createdAt ?? new Date().toISOString()
    if (turn.question) messages.push({ role: "user", content: turn.question, timestamp })
    const sources = toSources(turn.sources)
    messages.push({
      role: "assistant",
      content: turn.answer ?? "",
      timestamp,
      sources: sources.length ? sources : undefined,
      stopped: turn.status === "cancelled" ? true : undefined,
      errorText: turn.status === "error" ? FAILED_TURN_TEXT : undefined,
    })
  }
  return messages
}
