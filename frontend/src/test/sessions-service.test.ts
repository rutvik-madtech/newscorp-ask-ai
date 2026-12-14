import { afterEach, beforeEach, describe, it, expect, vi } from "vitest"
import { resetAppConfig } from "@/lib/app-config"
import {
  deleteSession,
  getSession,
  listSessions,
  renameSession,
  SESSION_ID_PATTERN,
  SessionsApiError,
} from "@/services/sessionsService"

const API = "https://abc123.execute-api.us-east-1.amazonaws.com/prod/"

function mockFetch(apiResponse: Response, apiUrl: string | null = API) {
  // Each mock serves its own aws-exports.json, so forget the cached one
  resetAppConfig()
  const fetchMock = vi.fn<(url: string, init?: RequestInit) => Promise<Response>>(url =>
    Promise.resolve(
      url === "/aws-exports.json"
        ? new Response(JSON.stringify({ feedbackApiUrl: apiUrl }))
        : apiResponse.clone()
    )
  )
  vi.stubGlobal("fetch", fetchMock)
  return fetchMock
}

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status })

describe("sessionsService", () => {
  beforeEach(() => resetAppConfig())
  afterEach(() => vi.unstubAllGlobals())

  it("lists chats with the ID token and paging parameters", async () => {
    const fetchMock = mockFetch(json({ sessions: [], nextToken: null }))
    await listSessions("id-token", { limit: 50, nextToken: "abc/+=" })

    const [url, init = {}] = fetchMock.mock.calls[1]
    expect(url).toBe(`${API}sessions?limit=50&nextToken=abc%2F%2B%3D`)
    expect(init.headers).toEqual({ Authorization: "Bearer id-token" })
    expect(init.method).toBeUndefined()
  })

  it("adds the missing slash to the API URL", async () => {
    const fetchMock = mockFetch(json({ sessions: [], nextToken: null }), API.slice(0, -1))
    await listSessions("id-token")
    expect(fetchMock.mock.calls[1][0]).toBe(`${API}sessions`)
  })

  it("reads, renames and deletes one chat", async () => {
    const session = {
      sessionId: "s 1",
      title: "Leave",
      createdAt: null,
      updatedAt: null,
      turnCount: 1,
    }
    let fetchMock = mockFetch(json({ session, turns: [] }))
    expect(await getSession("t", "s 1")).toEqual({ session, turns: [] })
    expect(fetchMock.mock.calls[1][0]).toBe(`${API}sessions/s%201`)

    fetchMock = mockFetch(json({ session }))
    expect(await renameSession("t", "s 1", "Leave")).toEqual(session)
    const renameInit = fetchMock.mock.calls[1][1] as RequestInit
    expect(renameInit.method).toBe("PATCH")
    expect(renameInit.body).toBe(JSON.stringify({ title: "Leave" }))
    expect(renameInit.headers).toEqual({
      Authorization: "Bearer t",
      "Content-Type": "application/json",
    })

    fetchMock = mockFetch(json({ deleted: true, sessionId: "s 1" }))
    await deleteSession("t", "s 1")
    expect((fetchMock.mock.calls[1][1] as RequestInit).method).toBe("DELETE")
  })

  it("explains failures", async () => {
    mockFetch(json({ message: "Unauthorized" }, 401))
    await expect(listSessions("t")).rejects.toMatchObject({
      status: 401,
      message: "Your sign-in has expired. Sign in again.",
    })

    mockFetch(json({ statusCode: 404, message: "Chat not found" }, 404))
    const error = await getSession("t", "missing").catch(err => err)
    expect(error).toBeInstanceOf(SessionsApiError)
    expect(error).toMatchObject({ status: 404, message: "Chat not found" })

    mockFetch(new Response("<html>Bad gateway</html>", { status: 502 }))
    await expect(listSessions("t")).rejects.toMatchObject({
      status: 502,
      message: "Request failed (HTTP 502)",
    })
  })

  it("needs a token and a configured API", async () => {
    const fetchMock = mockFetch(json({}))
    await expect(listSessions("")).rejects.toMatchObject({ status: 401 })
    expect(fetchMock).not.toHaveBeenCalled()

    mockFetch(json({}), null)
    await expect(listSessions("t")).rejects.toThrow("The chat history API is not configured.")
  })

  it("accepts the session ids the runtime accepts", () => {
    expect(SESSION_ID_PATTERN.test(crypto.randomUUID())).toBe(true)
    expect(SESSION_ID_PATTERN.test("short-id")).toBe(false)
    expect(SESSION_ID_PATTERN.test(`-${"a".repeat(40)}`)).toBe(false)
    expect(SESSION_ID_PATTERN.test(`${"a".repeat(40)}/x`)).toBe(false)
  })
})
