/**
 * Sessions Service
 * Lists, reopens, renames and deletes the signed-in user's chats through the REST API.
 * Calls carry the Cognito ID token, which the API Gateway authorizer validates.
 */

import type { Source } from "@/lib/agentcore-client"
import { loadAppConfig } from "@/lib/app-config"

export interface SessionSummary {
  sessionId: string
  title: string
  createdAt: string | null
  updatedAt: string | null
  turnCount: number
}

export type TurnStatus = "complete" | "cancelled" | "error"

/** One question and its answer, as saved in AgentCore Memory */
export interface SessionTurn {
  turnId: string | null
  question: string
  answer: string
  sources: Source[]
  status: TurnStatus
  createdAt: string | null
}

export interface SessionPage {
  sessions: SessionSummary[]
  nextToken: string | null
}

export interface SessionDetail {
  session: SessionSummary
  turns: SessionTurn[]
}

/** Same rule as the agent and the API: what AgentCore Runtime accepts as a session id. */
export const SESSION_ID_PATTERN = /^[a-zA-Z0-9][a-zA-Z0-9_-]{32,99}$/

export class SessionsApiError extends Error {
  readonly status: number

  constructor(message: string, status: number) {
    super(message)
    this.name = "SessionsApiError"
    this.status = status
  }
}

async function sessionsUrl(path: string): Promise<string> {
  const { feedbackApiUrl } = await loadAppConfig()
  if (!feedbackApiUrl) throw new SessionsApiError("The chat history API is not configured.", 0)
  const base = feedbackApiUrl.endsWith("/") ? feedbackApiUrl : `${feedbackApiUrl}/`
  return `${base}sessions${path}`
}

function errorMessage(status: number, body: unknown): string {
  if (status === 401) return "Your sign-in has expired. Sign in again."
  const message = (body as { message?: unknown } | null)?.message
  if (typeof message === "string" && message) return message
  return `Request failed (HTTP ${status})`
}

async function request<T>(idToken: string, path: string, init: RequestInit = {}): Promise<T> {
  if (!idToken) throw new SessionsApiError("Authentication required. Please sign in again.", 401)
  const headers: Record<string, string> = { Authorization: `Bearer ${idToken}` }
  if (init.body) headers["Content-Type"] = "application/json"
  const response = await fetch(await sessionsUrl(path), { ...init, headers })
  const body = await response.json().catch(() => null)
  if (!response.ok) throw new SessionsApiError(errorMessage(response.status, body), response.status)
  return body as T
}

const sessionPath = (sessionId: string) => `/${encodeURIComponent(sessionId)}`

export function listSessions(
  idToken: string,
  options: { limit?: number; nextToken?: string | null } = {}
): Promise<SessionPage> {
  const query = new URLSearchParams()
  if (options.limit) query.set("limit", String(options.limit))
  if (options.nextToken) query.set("nextToken", options.nextToken)
  const queryString = query.toString()
  return request<SessionPage>(idToken, queryString ? `?${queryString}` : "")
}

export function getSession(idToken: string, sessionId: string): Promise<SessionDetail> {
  return request<SessionDetail>(idToken, sessionPath(sessionId))
}

export async function renameSession(
  idToken: string,
  sessionId: string,
  title: string
): Promise<SessionSummary> {
  const body = await request<{ session: SessionSummary }>(idToken, sessionPath(sessionId), {
    method: "PATCH",
    body: JSON.stringify({ title }),
  })
  return body.session
}

export async function deleteSession(idToken: string, sessionId: string): Promise<void> {
  await request<unknown>(idToken, sessionPath(sessionId), { method: "DELETE" })
}
