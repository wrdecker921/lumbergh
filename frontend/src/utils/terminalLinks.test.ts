/**
 * @vitest-environment jsdom
 */
import { afterEach, describe, expect, it, vi } from 'vitest'
import { openTerminalLink } from './terminalLinks'

const LEFT = { button: 0 }

describe('openTerminalLink', () => {
  afterEach(() => vi.restoreAllMocks())

  it('opens a web link in a new tab without asking first', () => {
    const open = vi.fn()
    vi.spyOn(window, 'open').mockImplementation(open)

    openTerminalLink(LEFT, 'https://example.com/browse/KB-123')

    expect(open).toHaveBeenCalledWith(
      'https://example.com/browse/KB-123',
      '_blank',
      'noopener,noreferrer'
    )
  })

  it('ignores anything that is not http or https', () => {
    const open = vi.fn()
    vi.spyOn(window, 'open').mockImplementation(open)

    openTerminalLink(LEFT, 'file:///etc/passwd')
    openTerminalLink(LEFT, 'javascript:alert(1)')
    openTerminalLink(LEFT, 'not a url')

    expect(open).not.toHaveBeenCalled()
  })

  it('ignores a middle or right click over the link', () => {
    const open = vi.fn()
    vi.spyOn(window, 'open').mockImplementation(open)

    openTerminalLink({ button: 1 }, 'https://example.com/a')
    openTerminalLink({ button: 2 }, 'https://example.com/a')

    expect(open).not.toHaveBeenCalled()
  })
})
