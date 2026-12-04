/**
 * @vitest-environment jsdom
 */
import { describe, it, expect, afterEach } from 'vitest'
import { render, screen, cleanup } from '@testing-library/react'
import TerminalHeader from './TerminalHeader'

const noop = () => {}

function renderHeader(isTouchDevice: boolean) {
  return render(
    <TerminalHeader
      sessionName="lumbergh"
      isConnected
      fontSize={14}
      onFontSizeChange={noop}
      headerExpanded
      onHeaderExpandedChange={noop}
      isTouchDevice={isTouchDevice}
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
    />
  )
}

afterEach(cleanup)

const PHONE_KEYS = ['^C', '^D', '1', '2', '3', '4', 'yes']

describe('phone hot keys in the "…" row', () => {
  it('are hidden on a desktop, which has a keyboard for them', () => {
    renderHeader(false)
    for (const key of PHONE_KEYS) expect(screen.queryByText(key)).toBeNull()
    expect(screen.queryByTitle('Send Up Arrow')).toBeNull()
    expect(screen.getByText('+ Window')).toBeTruthy()
  })

  it('stay on a touch device', () => {
    renderHeader(true)
    for (const key of PHONE_KEYS) expect(screen.getByText(key)).toBeTruthy()
    expect(screen.getByTitle('Send Up Arrow')).toBeTruthy()
  })
})
