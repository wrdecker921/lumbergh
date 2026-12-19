/**
 * @vitest-environment jsdom
 */
import { describe, it, expect, afterEach } from 'vitest'
import { render, screen, cleanup } from '@testing-library/react'
import RemoteStatusView from './RemoteStatusView'
import { HIDDEN_PANELS } from '../../utils/uiTrim'

const noop = () => {}

function renderInSync(onJumpToTodos?: () => void) {
  return render(
    <RemoteStatusView
      remoteStatus={{ branch: 'main', remote: 'origin', ahead: 0, behind: 0 }}
      isPushing={false}
      isPulling={false}
      onPush={noop}
      onPull={noop}
      onPullAndPush={noop}
      onJumpToTodos={onJumpToTodos}
    />
  )
}

afterEach(cleanup)

describe('the hidden Todo tab', () => {
  it("is hidden by this fork's UI trim", () => {
    expect(HIDDEN_PANELS.has('todos')).toBe(true)
  })

  it('leaves no "Jump to Todos" link when there is no tab to jump to', () => {
    renderInSync()
    expect(screen.getByText('All caught up')).toBeTruthy()
    expect(screen.queryByText(/Jump to Todos/)).toBeNull()
  })

  it('keeps the link when the tab is available', () => {
    renderInSync(noop)
    expect(screen.getByText(/Jump to Todos/)).toBeTruthy()
  })
})
