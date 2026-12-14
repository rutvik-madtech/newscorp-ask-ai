import { vi } from "vitest"

/** Browser APIs that jsdom lacks but the sidebar, menus and chat view use. */
export function installDomStubs(width = 1280): void {
  Object.defineProperty(window, "innerWidth", { configurable: true, value: width })
  window.matchMedia = vi.fn().mockImplementation((query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    addListener: vi.fn(),
    removeListener: vi.fn(),
    dispatchEvent: vi.fn(),
  }))
  globalThis.ResizeObserver = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  Element.prototype.scrollIntoView = vi.fn()
}
