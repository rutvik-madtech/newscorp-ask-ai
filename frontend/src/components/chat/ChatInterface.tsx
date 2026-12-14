"use client"

import { useEffect, useRef, useState } from "react"
import { useSearchParams } from "react-router-dom"
import { LoaderCircle } from "lucide-react"
import { ChatHeader } from "./ChatHeader"
import { ChatInput } from "./ChatInput"
import { ChatMessages } from "./ChatMessages"
import { ChatSidebar } from "./ChatSidebar"
import { Message, MessageSegment, ToolCall } from "./types"

import { useGlobal } from "@/app/context/GlobalContext"
import { SidebarInset, SidebarProvider } from "@/components/ui/sidebar"
import { AgentCoreClient } from "@/lib/agentcore-client"
import type { AgentPattern, McpProxyRequest, Source } from "@/lib/agentcore-client"
import { loadAppConfig } from "@/lib/app-config"
import { turnsToMessages } from "@/lib/chat-sessions"
import { submitFeedback } from "@/services/feedbackService"
import { getSession, SESSION_ID_PATTERN, SessionsApiError } from "@/services/sessionsService"
import { useAuth } from "react-oidc-context"
import { useDefaultTool, useToolRenderer } from "@/hooks/useToolRenderer"
import { useSessions } from "@/hooks/useSessions"
import { ToolCallDisplay } from "./ToolCallDisplay"
import { KnowledgeBaseSearch, KNOWLEDGE_BASE_TOOL } from "./KnowledgeBaseSearch"
import { BrowserPanel } from "./BrowserPanel"

/** Name shown in the header, sidebar and welcome screen for the anthropic- patterns */
const APP_TITLE = "Ask AI"

export default function ChatInterface() {
  const [messages, setMessages] = useState<Message[]>([])
  const [input, setInput] = useState("")
  const [error, setError] = useState<string | null>(null)
  const [client, setClient] = useState<AgentCoreClient | null>(null)
  const [pattern, setPattern] = useState<AgentPattern | null>(null)
  const [sessionId, setSessionId] = useState<string>(() => crypto.randomUUID())
  const [historyLoading, setHistoryLoading] = useState(false)

  const { isLoading, setIsLoading } = useGlobal()
  const auth = useAuth()

  // The anthropic- patterns save each chat, so it can be listed and reopened
  const sessionsEnabled = Boolean(pattern?.startsWith("anthropic-"))
  const sessions = useSessions(auth.user?.id_token, sessionsEnabled)

  // ?chat=<id> names the open chat, so a reload or Back and Forward keep it
  const [searchParams, setSearchParams] = useSearchParams()
  const chatParam = searchParams.get("chat")
  const lastChatParamRef = useRef<string | null>(null)

  // The open chat, for callbacks that outlive a render
  const sessionIdRef = useRef<string>(sessionId)
  // Answers to an older history request are dropped
  const historyRequestRef = useRef(0)

  // Ref for message container to enable auto-scrolling
  const messagesEndRef = useRef<HTMLDivElement>(null)
  const atBottomRef = useRef(true)

  // Aborts the streaming request when the user clicks Stop
  const abortControllerRef = useRef<AbortController | null>(null)
  // Reply text on screen; sent with the cancel request so the saved reply matches
  const shownTextRef = useRef("")
  // Stop stays disabled until the first stream event, when the agent has started
  const [streamStarted, setStreamStarted] = useState(false)

  // MCP Apps pages read resources and call tools through the agent, as the signed-in user.
  const proxyMcp = (request: McpProxyRequest) => {
    if (!client) return Promise.reject(new Error("The agent is not ready."))
    return client.proxyMcpRequest(request, sessionId, auth.user?.access_token ?? "")
  }

  // Register default tool renderer (wildcard "*")
  useDefaultTool(({ name, args, status, result, ui }) => (
    <ToolCallDisplay
      name={name}
      args={args}
      status={status}
      result={result}
      ui={ui}
      onAppProxy={proxyMcp}
    />
  ))
  // Knowledge base searches show what was searched and what came back
  useToolRenderer(KNOWLEDGE_BASE_TOOL, props => <KnowledgeBaseSearch {...props} />)

  // Load agent configuration and create client on mount
  useEffect(() => {
    async function loadConfig() {
      try {
        const config = await loadAppConfig()

        if (!config.agentRuntimeArn) {
          throw new Error("Agent Runtime ARN not found in configuration")
        }

        const agentPattern = (config.agentPattern || "strands-single-agent") as AgentPattern
        const agentClient = new AgentCoreClient({
          runtimeArn: config.agentRuntimeArn,
          region: config.awsRegion || "us-east-1",
          pattern: agentPattern,
        })

        setClient(agentClient)
        setPattern(agentPattern)
      } catch (err) {
        const errorMessage = err instanceof Error ? err.message : "Unknown error"
        setError(`Configuration error: ${errorMessage}`)
        console.error("Failed to load agent configuration:", err)
      }
    }

    loadConfig()
  }, [])

  // Follow the stream only while the user is at the bottom.
  useEffect(() => {
    if (atBottomRef.current) messagesEndRef.current?.scrollIntoView({ block: "end" })
  }, [messages])

  const showSession = (id: string) => {
    sessionIdRef.current = id
    setSessionId(id)
  }

  // Leaving a chat while it streams: stop the answer and ignore the rest of its stream
  const abandonActiveRequest = () => {
    const controller = abortControllerRef.current
    if (!controller) return
    const accessToken = auth.user?.access_token
    if (client && accessToken)
      client.cancel(sessionIdRef.current, accessToken, shownTextRef.current)
    abortControllerRef.current = null
    controller.abort()
    setIsLoading(false)
    setStreamStarted(false)
  }

  // A new UUID is required so the backend treats this as a distinct conversation context.
  const resetToNewChat = () => {
    abandonActiveRequest()
    historyRequestRef.current++
    showSession(crypto.randomUUID())
    setMessages([])
    setInput("")
    setError(null)
    setHistoryLoading(false)
  }

  // Reopen a saved chat: show its messages; the next question continues it
  const openSession = async (id: string) => {
    abandonActiveRequest()
    const request = ++historyRequestRef.current
    showSession(id)
    setMessages([])
    setInput("")
    setError(null)
    setHistoryLoading(true)
    try {
      const detail = await getSession(auth.user?.id_token ?? "", id)
      if (request !== historyRequestRef.current) return
      atBottomRef.current = true
      setMessages(turnsToMessages(detail.turns))
      sessions.applySummary(detail.session)
    } catch (err) {
      if (request !== historyRequestRef.current) return
      if (err instanceof SessionsApiError && err.status === 404) {
        sessions.forget(id)
        showSession(crypto.randomUUID())
        lastChatParamRef.current = null
        setSearchParams({}, { replace: true })
        setError("That chat no longer exists. It may have been deleted or expired.")
      } else {
        const errorMessage = err instanceof Error ? err.message : "Unknown error"
        setError(`Could not load this chat: ${errorMessage}`)
      }
    } finally {
      if (request === historyRequestRef.current) setHistoryLoading(false)
    }
  }

  // Follow the URL: open the chat it names, or start a new one when it names none
  useEffect(() => {
    if (!sessionsEnabled) return
    const previous = lastChatParamRef.current
    lastChatParamRef.current = chatParam
    if (chatParam === previous) return
    if (chatParam && !SESSION_ID_PATTERN.test(chatParam)) {
      lastChatParamRef.current = null
      setSearchParams({}, { replace: true })
    } else if (chatParam && chatParam !== sessionIdRef.current) {
      openSession(chatParam)
    } else if (!chatParam && previous) {
      resetToNewChat()
    }
  }, [chatParam, sessionsEnabled])

  const sendMessage = async (userMessage: string) => {
    if (!userMessage.trim() || !client || historyLoading) return

    const requestSessionId = sessionIdRef.current
    atBottomRef.current = true

    // Clear any previous errors
    setError(null)

    // Add user message to chat
    const newUserMessage: Message = {
      role: "user",
      content: userMessage,
      timestamp: new Date().toISOString(),
    }

    setMessages(prev => [...prev, newUserMessage])
    setInput("")
    setIsLoading(true)

    // Create placeholder for assistant response
    const assistantResponse: Message = {
      role: "assistant",
      content: "",
      timestamp: new Date().toISOString(),
    }

    setMessages(prev => [...prev, assistantResponse])

    if (sessionsEnabled) {
      sessions.noteQuestion(requestSessionId, userMessage)
      if (chatParam !== requestSessionId) {
        // Name the chat in the URL; the URL effect has nothing to load for it
        lastChatParamRef.current = requestSessionId
        setSearchParams({ chat: requestSessionId }, { replace: true })
      }
    }

    const abortController = new AbortController()
    const { signal } = abortController
    abortControllerRef.current = abortController
    shownTextRef.current = ""
    setStreamStarted(false)
    // Outside the try so the catch can mark the stopped reply
    const toolCallMap = new Map<string, ToolCall>()
    // False once the user has moved to another chat
    const isActive = () => abortControllerRef.current === abortController

    try {
      // Get auth token from react-oidc-context
      const accessToken = auth.user?.access_token

      if (!accessToken) {
        throw new Error("Authentication required. Please log in again.")
      }

      const segments: MessageSegment[] = []
      let liveViewUrl: string | undefined
      let sources: Source[] | undefined
      let fallbackModel: string | undefined
      let errorText: string | undefined

      const updateMessage = () => {
        if (!isActive()) return
        // Build content from text segments for backward compat
        const content = segments
          .filter((s): s is Extract<MessageSegment, { type: "text" }> => s.type === "text")
          .map(s => s.content)
          .join("")
        shownTextRef.current = content

        setMessages(prev => {
          const updated = [...prev]
          updated[updated.length - 1] = {
            ...updated[updated.length - 1],
            content,
            segments: [...segments],
            liveViewUrl,
            sources,
            fallbackModel,
            errorText,
          }
          return updated
        })
      }

      const settlePendingTools = (status: "complete" | "stopped") => {
        for (const tc of toolCallMap.values()) {
          if (tc.status === "streaming" || tc.status === "executing") tc.status = status
        }
      }

      // User identity is extracted server-side from the validated JWT token,
      // not passed as a parameter — prevents impersonation via prompt injection.
      await client.invoke(userMessage, requestSessionId, accessToken, signal, event => {
        if (!isActive()) return
        setStreamStarted(true)
        switch (event.type) {
          case "text": {
            // If text arrives after a tool segment, mark all pending tools as complete
            const prev = segments[segments.length - 1]
            if (prev && prev.type === "tool") {
              settlePendingTools("complete")
            }
            // Append to last text segment, or create new one
            const last = segments[segments.length - 1]
            if (last && last.type === "text") {
              last.content += event.content
            } else {
              segments.push({ type: "text", content: event.content })
            }
            updateMessage()
            break
          }
          case "thinking": {
            const last = segments[segments.length - 1]
            if (last && last.type === "thinking") {
              last.content += event.content
            } else {
              segments.push({ type: "thinking", content: event.content })
            }
            updateMessage()
            break
          }
          case "tool_use_start": {
            const tc: ToolCall = {
              toolUseId: event.toolUseId,
              name: event.name,
              input: "",
              status: "streaming",
            }
            toolCallMap.set(event.toolUseId, tc)
            segments.push({ type: "tool", toolCall: tc })
            updateMessage()
            break
          }
          case "tool_use_delta": {
            const tc = toolCallMap.get(event.toolUseId)
            if (tc) {
              tc.input += event.input
            }
            updateMessage()
            break
          }
          case "tool_stream": {
            // One live view per turn: keep the first URL.
            const url = (event.data as { live_view_url?: string } | undefined)?.live_view_url
            if (url && !liveViewUrl) {
              liveViewUrl = url
              updateMessage()
            }
            break
          }
          case "tool_result": {
            const tc = toolCallMap.get(event.toolUseId)
            if (tc) {
              tc.result = event.result
              tc.status = "complete"
            }
            updateMessage()
            break
          }
          case "ui_resource": {
            const tc = toolCallMap.get(event.toolUseId)
            if (tc) {
              tc.ui = event.ui
              updateMessage()
            }
            break
          }
          case "message": {
            if (event.role === "assistant") {
              for (const tc of toolCallMap.values()) {
                if (tc.status === "streaming") tc.status = "executing"
              }
              updateMessage()
            }
            break
          }
          case "sources": {
            sources = event.sources.length ? event.sources : undefined
            updateMessage()
            break
          }
          case "fallback": {
            fallbackModel = event.toModel ?? ""
            updateMessage()
            break
          }
          case "session_title": {
            if (sessionsEnabled) sessions.applyTitle(event.sessionId, event.title)
            break
          }
          case "error": {
            errorText = event.message
            settlePendingTools("stopped")
            updateMessage()
            break
          }
          case "result": {
            settlePendingTools("complete")
            updateMessage()
            break
          }
        }
      })
    } catch (err) {
      // Stop was clicked, not an error
      if (signal.aborted) {
        if (isActive()) markLastMessageStopped(toolCallMap)
        return
      }
      // The user has moved to another chat; this one's failure is not theirs to see
      if (!isActive()) return
      const errorMessage = err instanceof Error ? err.message : "Unknown error"
      setError(`Failed to get response: ${errorMessage}`)
      console.error("Error invoking AgentCore:", err)

      // Update the assistant message with error
      setMessages(prev => {
        const updated = [...prev]
        updated[updated.length - 1] = {
          ...updated[updated.length - 1],
          content:
            "I apologize, but I encountered an error processing your request. Please try again.",
        }
        return updated
      })
    } finally {
      if (isActive()) {
        abortControllerRef.current = null
        setIsLoading(false)
      }
    }
  }

  // Keep the partial reply, flag it as stopped, and end spinners on unfinished tool calls
  const markLastMessageStopped = (toolCallMap: Map<string, ToolCall>) => {
    for (const tc of toolCallMap.values()) {
      if (tc.status === "streaming" || tc.status === "executing") tc.status = "stopped"
    }
    setMessages(prev => {
      const updated = [...prev]
      const last = updated[updated.length - 1]
      if (last?.role === "assistant") {
        updated[updated.length - 1] = {
          ...last,
          stopped: true,
          segments: last.segments ? [...last.segments] : last.segments,
        }
      }
      return updated
    })
  }

  // Aborting the stream does not reach the agent on AgentCore Runtime, so also send a cancel request
  const handleStop = () => {
    const accessToken = auth.user?.access_token
    if (client && accessToken) client.cancel(sessionId, accessToken, shownTextRef.current)
    abortControllerRef.current?.abort()
  }

  // Handle form submission
  const handleSubmit = (e: React.FormEvent) => {
    e.preventDefault()

    sendMessage(input)
  }

  // Handle feedback submission
  const handleFeedbackSubmit = async (
    messageContent: string,
    feedbackType: "positive" | "negative",
    comment: string
  ) => {
    try {
      // Use ID token for API Gateway Cognito authorizer (not access token)
      const idToken = auth.user?.id_token

      if (!idToken) {
        throw new Error("Authentication required. Please log in again.")
      }

      await submitFeedback(
        {
          sessionId,
          message: messageContent,
          feedbackType,
          comment: comment || undefined,
        },
        idToken
      )

      console.log("Feedback submitted successfully")
    } catch (err) {
      const errorMessage = err instanceof Error ? err.message : "Unknown error"
      console.error("Error submitting feedback:", err)
      setError(`Failed to submit feedback: ${errorMessage}`)
    }
  }

  // Start a new chat. With saved chats the URL leads, so Back returns to the previous one.
  const startNewChat = () => {
    if (sessionsEnabled && chatParam) {
      setSearchParams({})
    } else {
      resetToNewChat()
    }
  }

  const selectSession = (id: string) => {
    if (id === sessionIdRef.current) {
      // Clicking the open chat loads it again only if it failed to load
      if (!historyLoading && !isLoading && messages.length === 0) openSession(id)
      return
    }
    setSearchParams({ chat: id })
  }

  const deleteChat = async (id: string) => {
    // Stop an answer still streaming in this chat, so nothing is saved to it afterwards
    if (id === sessionIdRef.current) abandonActiveRequest()
    await sessions.remove(id)
    if (id === sessionIdRef.current) startNewChat()
  }

  // Check if this is the initial state (no messages)
  const isInitialState = messages.length === 0 && !historyLoading

  // Check if there are any assistant messages
  const lastMessage = messages[messages.length - 1]
  const liveViewUrl = lastMessage?.role === "assistant" ? lastMessage.liveViewUrl : undefined
  const hasAssistantMessages = messages.some(message => message.role === "assistant")
  const chatTitle = sessionsEnabled
    ? sessions.sessions.find(session => session.sessionId === sessionId)?.title
    : undefined
  const placeholder = sessionsEnabled ? "Ask a question… (Shift+Enter for a new line)" : undefined

  const chatInput = (
    <ChatInput
      input={input}
      setInput={setInput}
      handleSubmit={handleSubmit}
      isLoading={isLoading}
      onStop={handleStop}
      stopDisabled={!streamStarted}
      placeholder={placeholder}
    />
  )

  return (
    <SidebarProvider className="h-svh">
      {sessionsEnabled && (
        <ChatSidebar
          title={APP_TITLE}
          sessions={sessions.sessions}
          status={sessions.status}
          error={sessions.error}
          hasMore={sessions.hasMore}
          loadingMore={sessions.loadingMore}
          currentSessionId={sessionId}
          onSelect={selectSession}
          onNewChat={startNewChat}
          onRename={sessions.rename}
          onDelete={deleteChat}
          onRetry={sessions.refresh}
          onLoadMore={sessions.loadMore}
        />
      )}
      <SidebarInset className="h-svh min-w-0 overflow-hidden">
        <div className="flex h-full w-full">
          <div className="flex h-full min-w-0 grow flex-col">
            {/* Fixed header */}
            <div className="flex-none">
              <ChatHeader
                title={sessionsEnabled ? APP_TITLE : undefined}
                chatTitle={chatTitle}
                showSidebarTrigger={sessionsEnabled}
                onNewChat={startNewChat}
                canStartNewChat={hasAssistantMessages}
              />
              {error && (
                <div className="bg-red-50 border-l-4 border-red-500 p-4 mx-4 mt-2">
                  <p className="text-sm text-red-700">{error}</p>
                </div>
              )}
            </div>

            {/* Conditional layout based on whether there are messages */}
            {historyLoading ? (
              <div className="flex grow items-center justify-center gap-2 text-gray-500">
                <LoaderCircle className="h-4 w-4 animate-spin" />
                <span>Loading chat…</span>
              </div>
            ) : isInitialState ? (
              // Initial state - input in the middle
              <>
                {/* Empty space above */}
                <div className="grow" />

                {/* Centered welcome message */}
                <div className="text-center mb-6 px-4">
                  <h2 className="text-2xl font-bold text-gray-800">
                    {sessionsEnabled ? APP_TITLE : "Welcome to FAST Chat"}
                  </h2>
                  <p className="text-gray-600 mt-2">
                    {sessionsEnabled
                      ? "Ask a question about your knowledge base. Answers cite their sources."
                      : "Ask me anything to get started"}
                  </p>
                </div>

                {/* Centered input */}
                <div className="px-4 mb-16 max-w-4xl mx-auto w-full">{chatInput}</div>

                {/* Empty space below */}
                <div className="grow" />
              </>
            ) : (
              // Chat in progress - normal layout
              <>
                {/* Scrollable message area */}
                <div className="grow overflow-hidden">
                  <div className="max-w-4xl mx-auto w-full h-full">
                    <ChatMessages
                      messages={messages}
                      messagesEndRef={messagesEndRef}
                      sessionId={sessionId}
                      isLoading={isLoading}
                      onScroll={el => {
                        atBottomRef.current = el.scrollHeight - el.scrollTop - el.clientHeight < 60
                      }}
                      onFeedbackSubmit={handleFeedbackSubmit}
                    />
                  </div>
                </div>

                {/* Fixed input area at bottom */}
                <div className="flex-none">
                  <div className="max-w-4xl mx-auto w-full">
                    {chatInput}
                    {sessionsEnabled && (
                      <p className="-mt-2 px-4 pb-3 text-center text-xs text-gray-400">
                        Answers can be wrong. Check the sources.
                      </p>
                    )}
                  </div>
                </div>
              </>
            )}
          </div>
          <BrowserPanel
            url={liveViewUrl}
            isStreaming={isLoading}
            segments={lastMessage?.segments}
          />
        </div>
      </SidebarInset>
    </SidebarProvider>
  )
}
