import { describe, expect, it } from 'vitest'

import { agentOptions } from './agentOptions'

const providers = {
  'claude-code': { label: 'Claude Code' },
  cursor: { label: 'Cursor' },
}

describe('agentOptions', () => {
  it('passes enabled providers through', () => {
    expect(agentOptions(providers, 'cursor')).toEqual(Object.entries(providers))
  })

  it('keeps a stored but switched-off agent visible instead of faking Claude', () => {
    const options = agentOptions(providers, 'agy')
    expect(options).toContainEqual(['agy', { label: 'agy (off on this machine)' }])
    expect(options).toHaveLength(3)
  })

  it('adds nothing for an empty selection', () => {
    expect(agentOptions(providers, null)).toHaveLength(2)
    expect(agentOptions(providers, '')).toHaveLength(2)
  })
})
