import { beforeEach, describe, it, expect, vi } from "vitest"
import { render, screen, waitFor, within } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { ChatSidebar } from "@/components/chat/ChatSidebar"
import { SidebarProvider } from "@/components/ui/sidebar"
import type { SessionSummary } from "@/services/sessionsService"
import { installDomStubs } from "./dom-stubs"

const now = new Date().toISOString()
const sessions: SessionSummary[] = [
  { sessionId: "a", title: "Leave policy", createdAt: now, updatedAt: now, turnCount: 2 },
  {
    sessionId: "b",
    title: "Expense rules",
    createdAt: "2020-01-01T00:00:00Z",
    updatedAt: "2020-01-01T00:00:00Z",
    turnCount: 1,
  },
]

type Props = Partial<React.ComponentProps<typeof ChatSidebar>>

function renderSidebar(props: Props = {}) {
  const handlers = {
    onSelect: vi.fn(),
    onNewChat: vi.fn(),
    onRename: vi.fn().mockResolvedValue(undefined),
    onDelete: vi.fn().mockResolvedValue(undefined),
    onRetry: vi.fn(),
    onLoadMore: vi.fn(),
  }
  const { unmount } = render(
    <SidebarProvider>
      <ChatSidebar
        title="Ask AI"
        sessions={sessions}
        status="ready"
        hasMore={false}
        loadingMore={false}
        currentSessionId="a"
        {...handlers}
        {...props}
      />
    </SidebarProvider>
  )
  return { ...handlers, unmount }
}

describe("ChatSidebar", () => {
  beforeEach(() => installDomStubs())

  it("lists chats by date and opens one", async () => {
    const { onSelect, onNewChat } = renderSidebar()

    expect(screen.getByText("Today")).toBeInTheDocument()
    expect(screen.getByText("Older")).toBeInTheDocument()
    const current = screen.getByRole("button", { name: "Leave policy" })
    expect(current).toHaveAttribute("data-active", "true")

    await userEvent.click(screen.getByRole("button", { name: "Expense rules" }))
    expect(onSelect).toHaveBeenCalledWith("b")

    await userEvent.click(screen.getByRole("button", { name: "New chat" }))
    expect(onNewChat).toHaveBeenCalled()
  })

  it("renames a chat from its menu", async () => {
    const { onRename } = renderSidebar()

    await userEvent.click(screen.getByRole("button", { name: "Options for Expense rules" }))
    await userEvent.click(await screen.findByRole("menuitem", { name: "Rename" }))

    const dialog = await screen.findByRole("dialog")
    const field = within(dialog).getByRole("textbox", { name: "Chat name" })
    expect(field).toHaveValue("Expense rules")
    await userEvent.clear(field)
    await userEvent.type(field, "Travel expenses")
    await userEvent.click(within(dialog).getByRole("button", { name: "Save" }))

    expect(onRename).toHaveBeenCalledWith("b", "Travel expenses")
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull())
  })

  it("asks before deleting and shows a failure", async () => {
    const onDelete = vi
      .fn()
      .mockRejectedValueOnce(new Error("Delete failed"))
      .mockResolvedValueOnce(undefined)
    renderSidebar({ onDelete })

    await userEvent.click(screen.getByRole("button", { name: "Options for Leave policy" }))
    await userEvent.click(await screen.findByRole("menuitem", { name: "Delete" }))

    const dialog = await screen.findByRole("alertdialog")
    expect(dialog).toHaveTextContent("“Leave policy” and its messages will be deleted.")
    await userEvent.click(within(dialog).getByRole("button", { name: "Delete" }))
    expect(await within(dialog).findByText("Delete failed")).toBeInTheDocument()

    await userEvent.click(within(dialog).getByRole("button", { name: "Delete" }))
    expect(onDelete).toHaveBeenCalledTimes(2)
    expect(onDelete).toHaveBeenLastCalledWith("a")
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull())
  })

  it("shows loading, empty, error and more states", async () => {
    let view = renderSidebar({ status: "loading", sessions: [] })
    expect(screen.getByRole("list", { name: "Loading chats" })).toBeInTheDocument()
    view.unmount()

    view = renderSidebar({ sessions: [] })
    expect(
      screen.getByText("No chats yet. Your conversations will appear here.")
    ).toBeInTheDocument()
    view.unmount()

    view = renderSidebar({ status: "error", error: "Network error", sessions: [] })
    expect(screen.getByText("Network error")).toBeInTheDocument()
    await userEvent.click(screen.getByRole("button", { name: "Try again" }))
    expect(view.onRetry).toHaveBeenCalled()
    view.unmount()

    view = renderSidebar({ hasMore: true })
    await userEvent.click(screen.getByRole("button", { name: "Show more" }))
    expect(view.onLoadMore).toHaveBeenCalled()
  })
})
