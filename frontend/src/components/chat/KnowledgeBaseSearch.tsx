"use client"

import { useState } from "react"
import {
  ChevronDown,
  ChevronRight,
  CircleAlert,
  CircleCheck,
  CircleSlash,
  LoaderCircle,
  Search,
} from "lucide-react"
import type { ToolRenderProps } from "@/hooks/useToolRenderer"
import { isWebUrl } from "@/lib/citations"

/** Name of the agent's search tool (patterns/anthropic-kb-agent/prompts.py) */
export const KNOWLEDGE_BASE_TOOL = "search_knowledge_base"

interface SearchOutcome {
  isError: boolean
  resultCount: number
  documents: { title: string; uri?: string }[]
}

function parseQuery(args: string): string {
  try {
    const query = (JSON.parse(args) as { query?: unknown }).query
    return typeof query === "string" ? query : ""
  } catch {
    return ""
  }
}

function parseOutcome(result: string | undefined): SearchOutcome | null {
  if (!result) return null
  try {
    const value = JSON.parse(result) as Partial<SearchOutcome>
    const documents = Array.isArray(value.documents)
      ? value.documents.filter(doc => doc && typeof doc.title === "string")
      : []
    return {
      isError: value.isError === true,
      resultCount: typeof value.resultCount === "number" ? value.resultCount : 0,
      documents,
    }
  } catch {
    return null
  }
}

function summary(query: string, status: ToolRenderProps["status"], outcome: SearchOutcome | null) {
  const quoted = query ? ` for “${query}”` : ""
  if (status === "streaming" || status === "executing") {
    return `Searching the knowledge base${quoted}`
  }
  if (status === "stopped") return `Search stopped${quoted}`
  if (outcome?.isError) return `The search${quoted} failed`
  const count = outcome?.resultCount ?? 0
  const found = count === 0 ? "no matches" : `${count} ${count === 1 ? "passage" : "passages"}`
  return `Searched the knowledge base${quoted}: ${found}`
}

/** One knowledge base search in an answer: what was searched and what came back. */
export function KnowledgeBaseSearch({ args, status, result }: ToolRenderProps) {
  const [expanded, setExpanded] = useState(false)
  const query = parseQuery(args)
  const outcome = parseOutcome(result)
  const documents = outcome?.documents ?? []
  const running = status === "streaming" || status === "executing"

  return (
    <div className="my-1 text-sm">
      <button
        type="button"
        onClick={() => setExpanded(!expanded)}
        disabled={documents.length === 0}
        aria-expanded={documents.length > 0 ? expanded : undefined}
        className="flex w-full items-center gap-1.5 rounded px-2 py-1 text-left text-gray-600 transition-colors enabled:hover:bg-gray-200/50"
      >
        {documents.length > 0 ? (
          expanded ? (
            <ChevronDown size={12} className="shrink-0 text-gray-400" />
          ) : (
            <ChevronRight size={12} className="shrink-0 text-gray-400" />
          )
        ) : (
          <span className="w-3 shrink-0" />
        )}
        <Search size={12} className="shrink-0 text-gray-400" />
        <span className="min-w-0 truncate">{summary(query, status, outcome)}</span>
        {running && (
          <LoaderCircle size={12} className="ml-auto shrink-0 animate-spin text-blue-500" />
        )}
        {status === "complete" &&
          (outcome?.isError ? (
            <CircleAlert size={12} className="ml-auto shrink-0 text-amber-500" />
          ) : (
            <CircleCheck size={12} className="ml-auto shrink-0 text-green-500" />
          ))}
        {status === "stopped" && (
          <CircleSlash size={12} className="ml-auto shrink-0 text-gray-400" />
        )}
      </button>

      {expanded && documents.length > 0 && (
        <ul className="mt-1 ml-6 space-y-0.5 border-l-2 border-gray-200 pl-3 text-xs text-gray-600">
          {documents.map(doc => (
            <li key={doc.uri ?? doc.title} className="truncate" title={doc.uri ?? doc.title}>
              {isWebUrl(doc.uri) ? (
                <a
                  href={doc.uri}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="text-blue-700 hover:underline"
                >
                  {doc.title}
                </a>
              ) : (
                doc.title
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
