import type { Source, UiResource } from "@/lib/agentcore-client/types"

// Define message types
export type MessageRole = "user" | "assistant"

export type ToolCallStatus = "streaming" | "executing" | "complete" | "stopped"

export interface ToolCall {
  toolUseId: string
  name: string
  input: string
  result?: string
  ui?: UiResource
  status: ToolCallStatus
}

export type MessageSegment =
  | { type: "text"; content: string }
  | { type: "thinking"; content: string }
  | { type: "tool"; toolCall: ToolCall }

export interface Message {
  role: MessageRole
  content: string
  timestamp: string
  segments?: MessageSegment[]
  /** True when the user stopped the response before it finished. */
  stopped?: boolean
  liveViewUrl?: string
  /** Documents cited by the [n] markers in the answer */
  sources?: Source[]
  /** Model that finished the answer after the main model declined (refusal fallback) */
  fallbackModel?: string
  /** Why the answer did not finish, shown under it */
  errorText?: string
}
