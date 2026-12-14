"use client"

import type { Source } from "@/lib/agentcore-client"
import { isWebUrl } from "@/lib/citations"
import { cn } from "@/lib/utils"

/** Element id of a source in the list, so a citation can scroll to it. */
export const sourceElementId = (prefix: string, n: number) => `${prefix}-source-${n}`

interface SourceListProps {
  sources: Source[]
  /** Unique per message, so ids do not clash between answers */
  idPrefix: string
  /** The source whose citation was clicked last, shown highlighted */
  highlighted?: number | null
}

/** Numbered list of the documents an answer cites. */
export function SourceList({ sources, idPrefix, highlighted }: SourceListProps) {
  return (
    <div className="mt-3 border-t border-gray-200 pt-2">
      <div className="mb-1 text-xs font-medium text-gray-500">Sources</div>
      <ol className="space-y-1">
        {sources.map(source => (
          <li
            key={source.n}
            id={sourceElementId(idPrefix, source.n)}
            className={cn(
              "flex gap-2 rounded px-1 py-0.5 text-sm transition-colors duration-700",
              highlighted === source.n && "bg-amber-100"
            )}
          >
            <span className="mt-0.5 inline-flex h-4 min-w-4 shrink-0 items-center justify-center rounded bg-gray-200 px-1 text-[0.65rem] font-medium text-gray-700">
              {source.n}
            </span>
            <div className="min-w-0">
              {isWebUrl(source.uri) ? (
                <a
                  href={source.uri}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="font-medium break-words text-blue-700 hover:underline"
                >
                  {source.title}
                </a>
              ) : (
                <span className="font-medium break-words text-gray-800">{source.title}</span>
              )}
              {source.uri && !isWebUrl(source.uri) && source.uri !== source.title && (
                <div className="truncate text-xs text-gray-500" title={source.uri}>
                  {source.uri}
                </div>
              )}
              {source.snippet && (
                <p className="line-clamp-2 text-xs text-gray-600" title={source.snippet}>
                  {source.snippet}
                </p>
              )}
            </div>
          </li>
        ))}
      </ol>
    </div>
  )
}
