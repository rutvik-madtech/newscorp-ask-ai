"use client"

import { FormEvent, useMemo, useState } from "react"
import { Ellipsis, LoaderCircle, MessageSquare, Pencil, Plus, RotateCw, Trash2 } from "lucide-react"
import {
  Sidebar,
  SidebarContent,
  SidebarGroup,
  SidebarGroupContent,
  SidebarGroupLabel,
  SidebarHeader,
  SidebarMenu,
  SidebarMenuAction,
  SidebarMenuButton,
  SidebarMenuItem,
  SidebarMenuSkeleton,
  useSidebar,
} from "@/components/ui/sidebar"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog"
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog"
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu"
import { groupSessionsByDate } from "@/lib/chat-sessions"
import type { SessionsStatus } from "@/hooks/useSessions"
import type { SessionSummary } from "@/services/sessionsService"

/** Longest title the sessions API keeps */
const MAX_TITLE_CHARS = 80

type ChatSidebarProps = {
  title: string
  sessions: SessionSummary[]
  status: SessionsStatus
  error?: string | null
  hasMore: boolean
  loadingMore: boolean
  currentSessionId?: string
  onSelect: (sessionId: string) => void
  onNewChat: () => void
  onRename: (sessionId: string, title: string) => Promise<void>
  onDelete: (sessionId: string) => Promise<void>
  onRetry: () => void
  onLoadMore: () => void
}

const errorText = (err: unknown) => (err instanceof Error ? err.message : "Something went wrong.")

export function ChatSidebar({
  title,
  sessions,
  status,
  error,
  hasMore,
  loadingMore,
  currentSessionId,
  onSelect,
  onNewChat,
  onRename,
  onDelete,
  onRetry,
  onLoadMore,
}: ChatSidebarProps) {
  const { isMobile, setOpenMobile } = useSidebar()
  const groups = useMemo(() => groupSessionsByDate(sessions), [sessions])

  const [renaming, setRenaming] = useState<SessionSummary | null>(null)
  const [renameValue, setRenameValue] = useState("")
  const [deleting, setDeleting] = useState<SessionSummary | null>(null)
  const [busy, setBusy] = useState(false)
  const [dialogError, setDialogError] = useState<string | null>(null)

  // On phones the sidebar is a sheet over the chat; close it once a choice is made
  const closeOnMobile = () => {
    if (isMobile) setOpenMobile(false)
  }

  const startRename = (session: SessionSummary) => {
    setDialogError(null)
    setRenameValue(session.title)
    setRenaming(session)
  }

  const startDelete = (session: SessionSummary) => {
    setDialogError(null)
    setDeleting(session)
  }

  const submitRename = async (e: FormEvent) => {
    e.preventDefault()
    const value = renameValue.trim()
    if (!renaming || !value || busy) return
    setBusy(true)
    setDialogError(null)
    try {
      await onRename(renaming.sessionId, value)
      setRenaming(null)
    } catch (err) {
      setDialogError(errorText(err))
    } finally {
      setBusy(false)
    }
  }

  const confirmDelete = async () => {
    if (!deleting || busy) return
    setBusy(true)
    setDialogError(null)
    try {
      await onDelete(deleting.sessionId)
      setDeleting(null)
    } catch (err) {
      setDialogError(errorText(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <Sidebar>
      <SidebarHeader className="gap-3 p-4">
        <div className="text-lg font-semibold">{title}</div>
        <Button
          onClick={() => {
            onNewChat()
            closeOnMobile()
          }}
          className="w-full justify-start gap-2"
        >
          <Plus className="h-4 w-4" />
          New chat
        </Button>
      </SidebarHeader>

      <SidebarContent>
        {status === "loading" && (
          <SidebarGroup>
            <SidebarGroupContent>
              <SidebarMenu aria-label="Loading chats">
                {Array.from({ length: 6 }, (_, i) => (
                  <SidebarMenuItem key={i}>
                    <SidebarMenuSkeleton />
                  </SidebarMenuItem>
                ))}
              </SidebarMenu>
            </SidebarGroupContent>
          </SidebarGroup>
        )}

        {status === "error" && (
          <div className="space-y-2 p-4 text-sm text-gray-600">
            <p>Could not load your chats.</p>
            {error && <p className="text-xs text-gray-500">{error}</p>}
            <Button variant="outline" size="sm" onClick={onRetry} className="gap-2">
              <RotateCw className="h-3.5 w-3.5" />
              Try again
            </Button>
          </div>
        )}

        {status === "ready" && sessions.length === 0 && (
          <p className="p-4 text-sm text-gray-500">
            No chats yet. Your conversations will appear here.
          </p>
        )}

        {status === "ready" &&
          groups.map(group => (
            <SidebarGroup key={group.label}>
              <SidebarGroupLabel>{group.label}</SidebarGroupLabel>
              <SidebarGroupContent>
                <SidebarMenu>
                  {group.sessions.map(session => (
                    <SidebarMenuItem key={session.sessionId}>
                      <SidebarMenuButton
                        onClick={() => {
                          onSelect(session.sessionId)
                          closeOnMobile()
                        }}
                        isActive={currentSessionId === session.sessionId}
                        title={session.title}
                      >
                        <MessageSquare />
                        <span>{session.title}</span>
                      </SidebarMenuButton>
                      <DropdownMenu modal={false}>
                        <DropdownMenuTrigger asChild>
                          <SidebarMenuAction
                            showOnHover
                            aria-label={`Options for ${session.title}`}
                          >
                            <Ellipsis />
                          </SidebarMenuAction>
                        </DropdownMenuTrigger>
                        <DropdownMenuContent side={isMobile ? "bottom" : "right"} align="start">
                          <DropdownMenuItem onSelect={() => startRename(session)}>
                            <Pencil />
                            Rename
                          </DropdownMenuItem>
                          <DropdownMenuItem
                            variant="destructive"
                            onSelect={() => startDelete(session)}
                          >
                            <Trash2 />
                            Delete
                          </DropdownMenuItem>
                        </DropdownMenuContent>
                      </DropdownMenu>
                    </SidebarMenuItem>
                  ))}
                </SidebarMenu>
              </SidebarGroupContent>
            </SidebarGroup>
          ))}

        {status === "ready" && (hasMore || error) && (
          <div className="space-y-2 px-4 pb-4">
            {error && <p className="text-xs text-red-600">{error}</p>}
            {hasMore && (
              <Button
                variant="ghost"
                size="sm"
                onClick={onLoadMore}
                disabled={loadingMore}
                className="w-full gap-2"
              >
                {loadingMore && <LoaderCircle className="h-3.5 w-3.5 animate-spin" />}
                Show more
              </Button>
            )}
          </div>
        )}
      </SidebarContent>

      <Dialog open={renaming !== null} onOpenChange={open => !open && !busy && setRenaming(null)}>
        <DialogContent>
          <form onSubmit={submitRename} className="space-y-4">
            <DialogHeader>
              <DialogTitle>Rename chat</DialogTitle>
              <DialogDescription>Give this chat a name you will recognize.</DialogDescription>
            </DialogHeader>
            <Input
              value={renameValue}
              onChange={e => setRenameValue(e.target.value)}
              maxLength={MAX_TITLE_CHARS}
              aria-label="Chat name"
              autoFocus
            />
            {dialogError && <p className="text-sm text-red-600">{dialogError}</p>}
            <DialogFooter>
              <Button
                type="button"
                variant="outline"
                onClick={() => setRenaming(null)}
                disabled={busy}
              >
                Cancel
              </Button>
              <Button type="submit" disabled={busy || !renameValue.trim()}>
                {busy ? "Saving…" : "Save"}
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>

      <AlertDialog
        open={deleting !== null}
        onOpenChange={open => !open && !busy && setDeleting(null)}
      >
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>Delete this chat?</AlertDialogTitle>
            <AlertDialogDescription>
              “{deleting?.title}” and its messages will be deleted. This cannot be undone.
            </AlertDialogDescription>
          </AlertDialogHeader>
          {dialogError && <p className="text-sm text-red-600">{dialogError}</p>}
          <AlertDialogFooter>
            <AlertDialogCancel disabled={busy}>Cancel</AlertDialogCancel>
            <AlertDialogAction
              onClick={e => {
                // Stay open until the delete finishes, so errors can be shown
                e.preventDefault()
                confirmDelete()
              }}
              disabled={busy}
              className="bg-red-600 text-white hover:bg-red-700"
            >
              {busy ? "Deleting…" : "Delete"}
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </Sidebar>
  )
}
