"use client"

import { useCallback, useEffect, useRef, useState } from "react"
import { ThumbsUp, ThumbsDown, Square, CircleAlert, Info } from "lucide-react"
import { Message } from "./types"
import { FeedbackDialog } from "./FeedbackDialog"
import { getToolRenderer } from "@/hooks/useToolRenderer"
import { modelDisplayName } from "@/lib/chat-sessions"
import { MarkdownRenderer } from "./MarkdownRenderer"
import { SourceList, sourceElementId } from "./SourceList"
import { ThinkingBlock } from "./ThinkingBlock"

interface ChatMessageProps {
  message: Message
  sessionId: string
  /** Unique within the chat; used for the ids of the message's sources */
  messageKey: string
  /** True while this message is the answer being streamed */
  isStreaming?: boolean
  onFeedbackSubmit: (feedbackType: "positive" | "negative", comment: string) => Promise<void>
}

export function ChatMessage({
  message,
  sessionId: _sessionId,
  messageKey,
  isStreaming = false,
  onFeedbackSubmit,
}: ChatMessageProps) {
  const [isDialogOpen, setIsDialogOpen] = useState(false)
  const [selectedFeedbackType, setSelectedFeedbackType] = useState<"positive" | "negative">(
    "positive"
  )
  const [feedbackSubmitted, setFeedbackSubmitted] = useState(false)
  const [highlightedSource, setHighlightedSource] = useState<number | null>(null)
  const highlightTimer = useRef<number | undefined>(undefined)

  useEffect(() => () => window.clearTimeout(highlightTimer.current), [])

  // A citation scrolls its source into view and highlights it briefly
  const handleCite = useCallback(
    (n: number) => {
      document
        .getElementById(sourceElementId(messageKey, n))
        ?.scrollIntoView?.({ behavior: "smooth", block: "nearest" })
      setHighlightedSource(n)
      window.clearTimeout(highlightTimer.current)
      highlightTimer.current = window.setTimeout(() => setHighlightedSource(null), 2000)
    },
    [messageKey]
  )

  const formatTime = (timestamp: string) => {
    return new Date(timestamp).toLocaleTimeString([], {
      hour: "2-digit",
      minute: "2-digit",
    })
  }

  const handleFeedbackClick = (type: "positive" | "negative") => {
    setSelectedFeedbackType(type)
    setIsDialogOpen(true)
  }

  const handleFeedbackSubmit = async (comment: string) => {
    await onFeedbackSubmit(selectedFeedbackType, comment)
    setFeedbackSubmitted(true)
  }

  const hasSources = Boolean(message.sources?.length)
  const renderMarkdown = (content: string, key?: number) => (
    <MarkdownRenderer
      key={key}
      content={content}
      sources={message.sources}
      pendingCitations={isStreaming}
      onCite={hasSources ? handleCite : undefined}
    />
  )

  const renderAssistantContent = () => {
    // If segments exist, render them in order (interleaved text, reasoning and tools)
    if (message.segments && message.segments.length > 0) {
      const lastIndex = message.segments.length - 1
      return message.segments.map((seg, i) => {
        if (seg.type === "text") {
          return renderMarkdown(seg.content, i)
        }
        if (seg.type === "thinking") {
          return (
            <ThinkingBlock key={i} content={seg.content} active={isStreaming && i === lastIndex} />
          )
        }
        const render = getToolRenderer(seg.toolCall.name)
        if (!render) return null
        return (
          <div key={seg.toolCall.toolUseId} className="my-1">
            {render({
              name: seg.toolCall.name,
              args: seg.toolCall.input,
              status: seg.toolCall.status,
              result: seg.toolCall.result,
              ui: seg.toolCall.ui,
            })}
          </div>
        )
      })
    }
    // Fallback: just render content as markdown
    return renderMarkdown(message.content)
  }

  return (
    <div className={`flex flex-col ${message.role === "user" ? "items-end" : "items-start"}`}>
      <div
        className={`max-w-[80%] break-words ${
          message.role === "user"
            ? "p-3 rounded-lg bg-gray-800 text-white rounded-br-none whitespace-pre-wrap"
            : "text-gray-800"
        }`}
      >
        {message.role === "assistant" ? renderAssistantContent() : message.content}
        {message.role === "assistant" && message.errorText && (
          <div className="mt-1 flex items-start gap-1.5 text-sm text-red-700">
            <CircleAlert size={14} className="mt-0.5 shrink-0" />
            <span>{message.errorText}</span>
          </div>
        )}
        {message.role === "assistant" && message.sources && hasSources && (
          <SourceList
            sources={message.sources}
            idPrefix={messageKey}
            highlighted={highlightedSource}
          />
        )}
        {message.role === "assistant" && message.fallbackModel !== undefined && (
          <div className="mt-2 flex items-center gap-1.5 text-xs text-gray-500">
            <Info size={12} className="shrink-0" />
            <span>
              {message.fallbackModel
                ? `Answered by ${modelDisplayName(message.fallbackModel)}, the fallback model`
                : "Answered by the fallback model"}
            </span>
          </div>
        )}
      </div>

      {message.stopped && (
        <div className="flex items-center gap-1 mt-1 px-1 text-xs text-gray-500">
          <Square size={10} className="fill-current" />
          <span>Response stopped</span>
        </div>
      )}

      {/* Timestamp and Feedback buttons for assistant messages */}
      <div className="flex items-center gap-2 mt-1 px-1">
        <div className="text-xs text-gray-500">{formatTime(message.timestamp)}</div>

        {/* Show feedback buttons only for assistant messages with content */}
        {message.role === "assistant" && message.content && !isStreaming && (
          <div className="flex items-center gap-1 ml-2">
            <button
              onClick={() => handleFeedbackClick("positive")}
              disabled={feedbackSubmitted}
              className="p-1 text-gray-400 hover:text-green-600 hover:bg-green-50 rounded transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
              aria-label="Positive feedback"
              title="Good response"
            >
              <ThumbsUp size={14} />
            </button>
            <button
              onClick={() => handleFeedbackClick("negative")}
              disabled={feedbackSubmitted}
              className="p-1 text-gray-400 hover:text-red-600 hover:bg-red-50 rounded transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
              aria-label="Negative feedback"
              title="Bad response"
            >
              <ThumbsDown size={14} />
            </button>
            {feedbackSubmitted && (
              <span className="text-xs text-gray-500 ml-1">Thanks for your feedback!</span>
            )}
          </div>
        )}
      </div>

      {/* Feedback Dialog */}
      <FeedbackDialog
        isOpen={isDialogOpen}
        onClose={() => setIsDialogOpen(false)}
        onSubmit={handleFeedbackSubmit}
        feedbackType={selectedFeedbackType}
      />
    </div>
  )
}
