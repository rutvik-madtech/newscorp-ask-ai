import type { ChunkParser, Source } from "../types"

/** Shown when the runtime reports a failure without a message meant for users. */
export const GENERIC_STREAM_ERROR = "Something went wrong while answering. Please try again."

type Json = Record<string, unknown>

const text = (value: unknown): string => (typeof value === "string" ? value : "")

/** Keep well-formed sources, numbered from 1, in citation order. */
export function toSources(value: unknown): Source[] {
  if (!Array.isArray(value)) return []
  const byNumber = new Map<number, Source>()
  for (const item of value) {
    if (!item || typeof item !== "object") continue
    const { n, title, uri, snippet } = item as Json
    if (typeof n !== "number" || !Number.isInteger(n) || n < 1 || byNumber.has(n)) continue
    byNumber.set(n, {
      n,
      title: text(title) || text(uri) || `Source ${n}`,
      uri: text(uri) || undefined,
      snippet: text(snippet) || undefined,
    })
  }
  return [...byNumber.values()].sort((a, b) => a.n - b.n)
}

/**
 * Parses SSE chunks from the anthropic- patterns (Claude in Amazon Bedrock).
 *
 * Each `data:` line holds one JSON object with a `type`:
 * - text {text}, thinking {text}: answer text with [n] citation markers, reasoning summary
 * - tool_use {id, name, input}, tool_result {id, isError, resultCount, documents}
 * - sources {sources}, fallback {fromModel, toModel}, session_title {sessionId, title}
 * - done {status, stopReason}, error {message}, cancelled {cancelled}
 */
export const parseAnthropicChunk: ChunkParser = (line, callback) => {
  if (!line.startsWith("data: ")) return
  const data = line.substring(6).trim()
  if (!data) return

  let json: Json
  try {
    json = JSON.parse(data)
  } catch {
    console.debug("Failed to parse anthropic event:", data)
    return
  }
  if (!json || typeof json !== "object") return

  switch (json.type) {
    case "text":
    case "thinking": {
      const content = text(json.text)
      if (!content) return
      callback({ type: json.type === "text" ? "text" : "thinking", content })
      return
    }
    case "tool_use": {
      const toolUseId = text(json.id)
      if (!toolUseId) return
      callback({ type: "tool_use_start", toolUseId, name: text(json.name) })
      callback({ type: "tool_use_delta", toolUseId, input: JSON.stringify(json.input ?? {}) })
      return
    }
    case "tool_result": {
      const toolUseId = text(json.id)
      if (!toolUseId) return
      const result = {
        isError: json.isError === true,
        resultCount: typeof json.resultCount === "number" ? json.resultCount : 0,
        documents: Array.isArray(json.documents) ? json.documents : [],
      }
      callback({ type: "tool_result", toolUseId, result: JSON.stringify(result) })
      return
    }
    case "sources":
      callback({ type: "sources", sources: toSources(json.sources) })
      return
    case "fallback":
      callback({
        type: "fallback",
        fromModel: text(json.fromModel) || undefined,
        toModel: text(json.toModel) || undefined,
      })
      return
    case "session_title": {
      const sessionId = text(json.sessionId)
      const title = text(json.title).trim()
      if (sessionId && title) callback({ type: "session_title", sessionId, title })
      return
    }
    case "done":
      callback({
        type: "result",
        stopReason: text(json.stopReason) || "end_turn",
        status: text(json.status) || undefined,
      })
      return
    case "error":
      callback({ type: "error", message: text(json.message) || GENERIC_STREAM_ERROR })
      return
    case "cancelled":
      // Reply to a Stop request, which is sent on its own connection
      return
    default:
      // The runtime's own error event has no type; its text is not meant for users
      if (json.type === undefined && "error" in json) {
        callback({ type: "error", message: GENERIC_STREAM_ERROR })
      }
  }
}
