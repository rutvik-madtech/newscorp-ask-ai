"use client"

import { useMemo, useState } from "react"
import ReactMarkdown, { type Options } from "react-markdown"
import remarkGfm from "remark-gfm"
import { Prism as SyntaxHighlighter } from "react-syntax-highlighter"
import { oneLight } from "react-syntax-highlighter/dist/esm/styles/prism"
import { Copy, Check } from "lucide-react"
import type { Source } from "@/lib/agentcore-client"
import { citationNumber, remarkCitations } from "@/lib/citations"

function completePartialMarkdown(text: string): string {
  const fenceCount = (text.match(/^```/gm) || []).length
  if (fenceCount % 2 !== 0) return text + "\n```"
  return text
}

function CopyButton({ text }: { text: string }) {
  const [copied, setCopied] = useState(false)
  const handleCopy = () => {
    navigator.clipboard.writeText(text)
    setCopied(true)
    setTimeout(() => setCopied(false), 2000)
  }
  return (
    <button
      onClick={handleCopy}
      className="p-1 text-gray-400 hover:text-gray-600 transition-colors"
      aria-label="Copy code"
    >
      {copied ? <Check size={14} /> : <Copy size={14} />}
    </button>
  )
}

// react-markdown v10 + React 19 has overly strict component types for element-specific refs.
// Using Record<string, ...> to avoid the type mismatch on pre, p, th, td, etc.
// eslint-disable-next-line @typescript-eslint/no-explicit-any
const components: Record<string, any> = {
  code({ className, children }: { className?: string; children?: React.ReactNode }) {
    const match = /language-(\w+)/.exec(className || "")
    const codeString = String(children).replace(/\n$/, "")
    if (match) {
      return (
        <div className="my-2 rounded-md overflow-hidden border border-gray-300 bg-white">
          <div className="flex items-center justify-between px-3 py-1 bg-gray-100 border-b border-gray-300">
            <span className="text-xs text-gray-500">{match[1]}</span>
            <CopyButton text={codeString} />
          </div>
          <SyntaxHighlighter
            style={oneLight}
            language={match[1]}
            PreTag="div"
            customStyle={{
              margin: 0,
              padding: "0.75rem",
              fontSize: "0.8rem",
              background: "white",
            }}
          >
            {codeString}
          </SyntaxHighlighter>
        </div>
      )
    }
    return (
      <code className="px-1 py-0.5 bg-gray-200/60 rounded text-[0.85em] font-mono">{children}</code>
    )
  },
  pre({ children }: { children?: React.ReactNode }) {
    return <>{children}</>
  },
}

/** A [n] citation marker: a small numbered button that shows its source. */
function CitationMarker({
  n,
  source,
  onCite,
}: {
  n: number
  source?: Source
  onCite?: (n: number) => void
}) {
  return (
    <sup className="mx-px">
      <button
        type="button"
        onClick={() => onCite?.(n)}
        disabled={!source || !onCite}
        title={source?.title}
        aria-label={source ? `Source ${n}: ${source.title}` : `Source ${n}`}
        className="inline-flex h-4 min-w-4 items-center justify-center rounded bg-gray-200 px-1 text-[0.65rem] font-medium leading-none text-gray-700 hover:bg-gray-300 disabled:cursor-default disabled:hover:bg-gray-200"
      >
        {n}
      </button>
    </sup>
  )
}

interface MarkdownRendererProps {
  content: string
  /** Sources of the answer; [n] markers that match one become citation buttons */
  sources?: Source[]
  /** Style every [n] marker as a citation while the answer is still streaming */
  pendingCitations?: boolean
  /** Called when a citation button is clicked */
  onCite?: (n: number) => void
}

export function MarkdownRenderer({
  content,
  sources,
  pendingCitations = false,
  onCite,
}: MarkdownRendererProps) {
  const remarkPlugins = useMemo<Options["remarkPlugins"]>(() => {
    const numbers = new Set((sources ?? []).map(source => source.n))
    if (numbers.size === 0 && !pendingCitations) return [remarkGfm]
    const isCitation = numbers.size ? (n: number) => numbers.has(n) : (n: number) => n > 0
    return [remarkGfm, [remarkCitations, { isCitation }]]
  }, [sources, pendingCitations])

  const rendererComponents = useMemo(
    () => ({
      ...components,
      a({ href, children }: { href?: string; children?: React.ReactNode }) {
        const n = citationNumber(href)
        if (n !== null) {
          const source = sources?.find(item => item.n === n)
          return <CitationMarker n={n} source={source} onCite={onCite} />
        }
        return (
          <a
            href={href}
            target="_blank"
            rel="noopener noreferrer"
            className="text-blue-700 underline underline-offset-2 hover:text-blue-900"
          >
            {children}
          </a>
        )
      },
    }),
    [sources, onCite]
  )

  if (!content) return null
  return (
    <div className="markdown-body leading-relaxed [&_p]:my-1.5 [&_ul]:my-1.5 [&_ul]:pl-5 [&_ul]:list-disc [&_ol]:my-1.5 [&_ol]:pl-5 [&_ol]:list-decimal [&_li]:my-0.5 [&_h1]:text-lg [&_h1]:font-semibold [&_h1]:mt-3 [&_h1]:mb-1.5 [&_h2]:text-base [&_h2]:font-semibold [&_h2]:mt-2.5 [&_h2]:mb-1 [&_h3]:text-sm [&_h3]:font-semibold [&_h3]:mt-2 [&_h3]:mb-1 [&_blockquote]:border-l-2 [&_blockquote]:border-gray-300 [&_blockquote]:pl-3 [&_blockquote]:my-1.5 [&_blockquote]:text-gray-600 [&_table]:my-2 [&_table]:min-w-full [&_table]:border-collapse [&_table]:text-xs [&_th]:px-2 [&_th]:py-1 [&_th]:bg-gray-100 [&_th]:border [&_th]:border-gray-300 [&_th]:text-left [&_th]:font-medium [&_td]:px-2 [&_td]:py-1 [&_td]:border [&_td]:border-gray-300 [&>*:first-child]:mt-0 [&>*:last-child]:mb-0">
      <ReactMarkdown remarkPlugins={remarkPlugins} components={rendererComponents}>
        {completePartialMarkdown(content)}
      </ReactMarkdown>
    </div>
  )
}
