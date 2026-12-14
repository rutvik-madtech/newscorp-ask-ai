"use client"

import { useState } from "react"
import { Brain, ChevronDown, ChevronRight, LoaderCircle } from "lucide-react"
import { MarkdownRenderer } from "./MarkdownRenderer"

interface ThinkingBlockProps {
  content: string
  /** True while this reasoning is still streaming */
  active: boolean
}

/** Claude's reasoning summary for part of an answer, collapsed by default. */
export function ThinkingBlock({ content, active }: ThinkingBlockProps) {
  const [open, setOpen] = useState(false)

  return (
    <div className="my-1 text-sm">
      <button
        type="button"
        onClick={() => setOpen(!open)}
        aria-expanded={open}
        className="flex items-center gap-1.5 rounded px-2 py-1 text-gray-500 transition-colors hover:bg-gray-200/50"
      >
        {open ? <ChevronDown size={12} /> : <ChevronRight size={12} />}
        <Brain size={12} />
        <span>{active ? "Thinking…" : "Reasoning"}</span>
        {active && <LoaderCircle size={12} className="animate-spin text-blue-500" />}
      </button>
      {open && (
        <div className="mt-1 ml-6 border-l-2 border-gray-200 pl-3 text-[0.85rem] text-gray-600">
          <MarkdownRenderer content={content} />
        </div>
      )}
    </div>
  )
}
