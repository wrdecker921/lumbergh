/**
 * @vitest-environment jsdom
 */
import { describe, it, expect, vi, afterEach } from 'vitest'
import { render, screen, cleanup } from '@testing-library/react'
import TerminalHeader from './TerminalHeader'
import { SHOWN_CONTROLS } from '../utils/uiTrim'

const noop = () => {}

function renderHeader(props: Record<string, unknown> = {}) {
  return render(
    <TerminalHeader
      sessionName="lumbergh"
      isConnected
      fontSize={14}
      onFontSizeChange={noop}
      headerExpanded
      onHeaderExpandedChange={noop}
      isTouchDevice={false}
      onSendRaw={noop}
      onSendViaApi={noop}
      onSendTmuxCommand={noop}
      onInterrupt={noop}
      onFit={noop}
      showSessionDots={false}
      view="term"
      onToggleView={noop}
      scale={1}
      onScaleChange={noop}
      {...props}
    />
  )
}

afterEach(cleanup)

describe('the quick worktree button', () => {
  it("is hidden by this fork's UI trim even when the session has a repo", () => {
    renderHeader({ onQuickWorktree: vi.fn(), onSpawnSession: noop })

    expect(screen.queryByTestId('quick-worktree')).toBeNull()
  })

  it('is offered alongside the deliberate New Session button when re-enabled', () => {
    const saved = { ...SHOWN_CONTROLS }
    Object.assign(SHOWN_CONTROLS, { quickWorktreeButton: true, newSessionButton: true })
    try {
      const onQuickWorktree = vi.fn()
      renderHeader({ onQuickWorktree, onSpawnSession: noop })

      screen.getByTestId('quick-worktree').click()

      expect(onQuickWorktree).toHaveBeenCalledTimes(1)
    } finally {
      Object.assign(SHOWN_CONTROLS, saved)
    }
  })

  it('stays out of the way when the session has no repo to branch', () => {
    renderHeader()

    expect(screen.queryByTestId('quick-worktree')).toBeNull()
  })
})
