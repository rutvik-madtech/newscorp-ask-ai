import { describe, it, expect, vi } from "vitest"
import { render, screen } from "@testing-library/react"
import userEvent from "@testing-library/user-event"
import { MarkdownRenderer } from "@/components/chat/MarkdownRenderer"
import { citationNumber, isWebUrl, splitCitationMarkers } from "@/lib/citations"

const sources = [
  { n: 1, title: "policy-2024.pdf", uri: "s3://kb/policy-2024.pdf" },
  { n: 2, title: "Benefits", uri: "https://intranet.example.com/benefits" },
]

describe("splitCitationMarkers", () => {
  const upTo2 = (n: number) => n >= 1 && n <= 2

  it("turns known markers into citation links and keeps the text around them", () => {
    expect(splitCitationMarkers("Changed[1][2] in 2024.", upTo2)).toEqual([
      { type: "text", value: "Changed" },
      { type: "link", url: "#cite-1", children: [{ type: "text", value: "1" }] },
      { type: "link", url: "#cite-2", children: [{ type: "text", value: "2" }] },
      { type: "text", value: " in 2024." },
    ])
  })

  it("leaves unknown numbers and text without markers alone", () => {
    expect(splitCitationMarkers("See [3] and [x]", upTo2)).toEqual([
      { type: "text", value: "See [3] and [x]" },
    ])
    expect(splitCitationMarkers("[2]", upTo2)).toEqual([
      { type: "link", url: "#cite-2", children: [{ type: "text", value: "2" }] },
    ])
  })
})

describe("citation helpers", () => {
  it("reads citation numbers from citation links only", () => {
    expect(citationNumber("#cite-3")).toBe(3)
    expect(citationNumber("#cite-x")).toBeNull()
    expect(citationNumber("https://example.com")).toBeNull()
    expect(citationNumber(undefined)).toBeNull()
  })

  it("opens only http(s) addresses as links", () => {
    expect(isWebUrl("https://example.com/a")).toBe(true)
    expect(isWebUrl("HTTP://example.com")).toBe(true)
    expect(isWebUrl("s3://bucket/key.pdf")).toBe(false)
    expect(isWebUrl("javascript:alert(1)")).toBe(false)
    expect(isWebUrl(undefined)).toBe(false)
  })
})

describe("MarkdownRenderer citations", () => {
  it("renders markers as buttons that report their number", async () => {
    const onCite = vi.fn()
    render(
      <MarkdownRenderer
        content={"Leave grew to 25 days[1][2].\n\nCode stays as is: `items[1]`"}
        sources={sources}
        onCite={onCite}
      />
    )

    const first = screen.getByRole("button", { name: "Source 1: policy-2024.pdf" })
    expect(screen.getByRole("button", { name: "Source 2: Benefits" })).toBeInTheDocument()
    expect(screen.getByText("items[1]").tagName).toBe("CODE")

    await userEvent.click(first)
    expect(onCite).toHaveBeenCalledWith(1)
  })

  it("styles markers while the answer streams, before sources arrive", () => {
    render(<MarkdownRenderer content="Streaming[1]" pendingCitations />)
    expect(screen.getByRole("button", { name: "Source 1" })).toBeDisabled()
  })

  it("leaves markers as text when there are no sources", () => {
    render(<MarkdownRenderer content="Plain [1] text" />)
    expect(screen.queryByRole("button")).toBeNull()
    expect(screen.getByText("Plain [1] text")).toBeInTheDocument()
  })

  it("opens other links in a new tab", () => {
    render(<MarkdownRenderer content="[Handbook](https://example.com/handbook)" />)
    const link = screen.getByRole("link", { name: "Handbook" })
    expect(link).toHaveAttribute("target", "_blank")
    expect(link).toHaveAttribute("rel", "noopener noreferrer")
  })
})
