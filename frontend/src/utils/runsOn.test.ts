import { describe, expect, it } from 'vitest'
import { modelLabel, providerLabel, runsOnLabel } from './runsOn'

describe('runsOnLabel', () => {
  it('names the provider a default-agent session runs on, with its model', () => {
    expect(
      runsOnLabel({ agent: 'claude-code', agentProvider: null, model: 'claude-opus-5-5' })
    ).toBe('Claude Code · Opus 5.5')
  })

  it('shows the provider alone where the model is not known', () => {
    expect(runsOnLabel({ agent: 'agy', model: null })).toBe('Antigravity CLI')
    expect(runsOnLabel({ agent: 'gemini-cli' })).toBe('Gemini CLI')
  })

  it('falls back to the stored provider for a row without agent', () => {
    expect(runsOnLabel({ agentProvider: 'codex' })).toBe('Codex CLI')
  })

  it('shows nothing when nothing is known', () => {
    expect(runsOnLabel({ agent: null, agentProvider: null, model: null })).toBeNull()
  })

  it('shows an unknown or removed provider as its raw key', () => {
    expect(runsOnLabel({ agent: 'gone-cli' })).toBe('gone-cli')
    expect(providerLabel('constructor')).toBe('constructor')
    expect(providerLabel('toString')).toBe('toString')
  })
})

describe('modelLabel', () => {
  it('shortens Claude model ids', () => {
    expect(modelLabel('claude-opus-5-5')).toBe('Opus 5.5')
    expect(modelLabel('claude-sonnet-4-5-20250929')).toBe('Sonnet 4.5')
    expect(modelLabel('claude-haiku-5-5')).toBe('Haiku 5.5')
  })

  it('leaves any other model name as given', () => {
    expect(modelLabel('gemini-3-pro')).toBe('gemini-3-pro')
    expect(modelLabel('claude-3-5-sonnet-20241022')).toBe('claude-3-5-sonnet-20241022')
  })
})
