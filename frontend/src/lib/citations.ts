/** The parts of a Markdown syntax tree (mdast) node that the citation plugin reads. */
export interface MdNode {
  type: string
  value?: string
  url?: string
  children?: MdNode[]
}

/** Links made from [n] markers point here, followed by the citation number. */
export const CITATION_HREF_PREFIX = "#cite-"

const MARKER = /\[(\d{1,3})\]/g

// Text inside these nodes is left alone: code, and links (a link cannot hold a link)
const SKIP = new Set(["code", "inlineCode", "link", "linkReference", "definition", "html"])

/** Split a text node's value so that [n] markers become citation links. */
export function splitCitationMarkers(value: string, isCitation: (n: number) => boolean): MdNode[] {
  const nodes: MdNode[] = []
  let last = 0
  for (const match of value.matchAll(MARKER)) {
    const n = Number(match[1])
    if (!isCitation(n)) continue
    const start = match.index ?? 0
    if (start > last) nodes.push({ type: "text", value: value.slice(last, start) })
    nodes.push({
      type: "link",
      url: `${CITATION_HREF_PREFIX}${n}`,
      children: [{ type: "text", value: String(n) }],
    })
    last = start + match[0].length
  }
  if (nodes.length === 0) return [{ type: "text", value }]
  if (last < value.length) nodes.push({ type: "text", value: value.slice(last) })
  return nodes
}

function visit(node: MdNode, isCitation: (n: number) => boolean): void {
  if (!node.children || SKIP.has(node.type)) return
  node.children = node.children.flatMap(child => {
    if (child.type === "text" && child.value) return splitCitationMarkers(child.value, isCitation)
    visit(child, isCitation)
    return [child]
  })
}

/** Remark plugin: turn [n] markers in the answer text into links to #cite-n. */
export function remarkCitations(options: { isCitation: (n: number) => boolean }) {
  return (tree: MdNode) => visit(tree, options.isCitation)
}

/** Citation number from a link made by remarkCitations, or null for any other link. */
export function citationNumber(href: string | undefined): number | null {
  if (!href?.startsWith(CITATION_HREF_PREFIX)) return null
  const n = Number(href.slice(CITATION_HREF_PREFIX.length))
  return Number.isInteger(n) && n > 0 ? n : null
}

/** Only http(s) links open in the browser; S3 and other URIs are shown as text. */
export function isWebUrl(uri: string | undefined): uri is string {
  return Boolean(uri && /^https?:\/\//i.test(uri))
}
