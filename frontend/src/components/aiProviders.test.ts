import { describe, it, expect } from 'vitest'
import { PROVIDERS } from './aiProviders'

describe('the AI provider registry', () => {
  it('leads with the one that needs no key', () => {
    expect(PROVIDERS[0].id).toBe('claude_cli')
  })

  it('asks the CLI provider for nothing but a model', () => {
    const claudeCli = PROVIDERS.find((p) => p.id === 'claude_cli')!

    expect(claudeCli.fields.map((f) => f.key)).toEqual(['model'])
    expect(claudeCli.defaultModel).toBe('haiku')
  })

  it('offers only current Anthropic models, the default among them', () => {
    const anthropic = PROVIDERS.find((p) => p.id === 'anthropic')!
    const model = anthropic.fields.find((f) => f.key === 'model')!
    const ids = (model.options ?? []).map((o) => o.value)

    expect(ids).toEqual(['claude-sonnet-5-6', 'claude-opus-5-6', 'claude-haiku-5-5'])
    expect(ids).toContain(anthropic.defaultModel)
  })
})
