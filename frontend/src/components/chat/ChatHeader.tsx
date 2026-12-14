import { Button } from "@/components/ui/button"
import { SidebarTrigger } from "@/components/ui/sidebar"
import { Plus } from "lucide-react"
import { useAuth } from "@/hooks/useAuth"
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog"

type ChatHeaderProps = {
  title?: string | undefined
  /** Name of the open chat, shown next to the title */
  chatTitle?: string
  /** Show the button that opens and closes the chat list (needs a SidebarProvider) */
  showSidebarTrigger?: boolean
  onNewChat: () => void
  canStartNewChat: boolean
}

export function ChatHeader({
  title,
  chatTitle,
  showSidebarTrigger = false,
  onNewChat,
  canStartNewChat,
}: ChatHeaderProps) {
  const { isAuthenticated, signOut } = useAuth()

  return (
    <header className="flex items-center justify-between gap-4 p-4 border-b w-full">
      <div className="flex min-w-0 items-center gap-2">
        {showSidebarTrigger && <SidebarTrigger aria-label="Show or hide chats" />}
        <h1 className="shrink-0 text-xl font-bold">
          {title || "Fullstack AgentCore Solution Template"}
        </h1>
        {chatTitle && (
          <span
            className="hidden min-w-0 truncate text-sm text-gray-500 sm:inline"
            title={chatTitle}
          >
            {chatTitle}
          </span>
        )}
      </div>
      <div className="flex shrink-0 items-center gap-2">
        <Button onClick={onNewChat} variant="outline" className="gap-2" disabled={!canStartNewChat}>
          <Plus className="h-4 w-4" />
          New Chat
        </Button>
        {isAuthenticated && (
          <AlertDialog>
            <AlertDialogTrigger asChild>
              <Button variant="outline">Logout</Button>
            </AlertDialogTrigger>
            <AlertDialogContent>
              <AlertDialogHeader>
                <AlertDialogTitle>Confirm Logout</AlertDialogTitle>
                <AlertDialogDescription>
                  Are you sure you want to log out? You will need to sign in again to access your
                  account.
                </AlertDialogDescription>
              </AlertDialogHeader>
              <AlertDialogFooter>
                <AlertDialogCancel>Cancel</AlertDialogCancel>
                <AlertDialogAction onClick={() => signOut()}>Confirm</AlertDialogAction>
              </AlertDialogFooter>
            </AlertDialogContent>
          </AlertDialog>
        )}
      </div>
    </header>
  )
}
