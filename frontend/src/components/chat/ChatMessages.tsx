import { RefObject } from "react"
import { Message } from "./types"
import { ChatMessage } from "./ChatMessage"

interface ChatMessagesProps {
  messages: Message[]
  messagesEndRef: RefObject<HTMLDivElement | null>
  sessionId: string
  /** True while the last message is being streamed */
  isLoading?: boolean
  onScroll: (el: HTMLDivElement) => void
  onFeedbackSubmit: (
    messageContent: string,
    feedbackType: "positive" | "negative",
    comment: string
  ) => Promise<void>
}

export function ChatMessages({
  messages,
  messagesEndRef,
  sessionId,
  isLoading = false,
  onScroll,
  onFeedbackSubmit,
}: ChatMessagesProps) {
  return (
    <div
      onScroll={e => onScroll(e.currentTarget)}
      className={`h-full p-4 space-y-4 w-full ${
        messages.length > 0 ? "overflow-y-auto" : "overflow-hidden"
      }`}
    >
      {messages.length === 0 ? (
        <div className="flex items-center justify-center h-full text-gray-400">
          Start a new conversation
        </div>
      ) : (
        messages.map((message, index) => (
          <ChatMessage
            // Keyed by chat too, so per-message state does not carry over to another chat
            key={`${sessionId}-${index}`}
            messageKey={`m${index}`}
            message={message}
            sessionId={sessionId}
            isStreaming={isLoading && index === messages.length - 1 && message.role === "assistant"}
            onFeedbackSubmit={async (feedbackType, comment) => {
              await onFeedbackSubmit(message.content, feedbackType, comment)
            }}
          />
        ))
      )}
      <div ref={messagesEndRef} />
    </div>
  )
}
