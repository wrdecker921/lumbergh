/**
 * @vitest-environment jsdom
 */
import { describe, it, expect, vi, afterEach } from 'vitest'
import { render, screen, cleanup } from '@testing-library/react'
import TerminalHeader from './TerminalHeader'
import { SHOWN_CONTROLS } from '../utils/uiTrim'

const noop = () => {}

function renderHeader() {
  return render(
    <TerminalHeader
      sessionName="lumbergh-fix"
      isConnected
      fontSize={14}
      onFontSizeChange={noop}
      headerExpanded={false}
      onHeaderExpandedChange={noop}
      isTouchDevice={false}
      onSendRaw={noop}
      onSendViaApi={noop}
      onSendTmuxCommand={noop}
      onInterrupt={noop}
      onFit={noop}
      onDone={vi.fn()}
      showSessionDots={false}
      view="term"
      onToggleView={noop}
      scale={1}
      onScaleChange={noop}
    />
  )
}

afterEach(cleanup)

describe("upstream's Done button", () => {
  it("is hidden by this fork's UI trim even on a worktree sub-session", () => {
    renderHeader()
    expect(screen.queryByText('Done')).toBeNull()
  })

  it('comes back when its flag is turned on', () => {
    const saved = SHOWN_CONTROLS.doneButton
    SHOWN_CONTROLS.doneButton = true
    try {
      renderHeader()
      expect(screen.getByText('Done')).toBeTruthy()
    } finally {
      SHOWN_CONTROLS.doneButton = saved
    }
  })
})
