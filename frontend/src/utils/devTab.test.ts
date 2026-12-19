/**
 * @vitest-environment jsdom
 */
import { describe, it, expect } from 'vitest'
import { markDevTab, withDevPrefix } from './devTab'

describe('dev tab title', () => {
  it('prefixes once', () => {
    expect(withDevPrefix('Lumbergh')).toBe('DEV Lumbergh')
    expect(withDevPrefix('DEV Lumbergh')).toBe('DEV Lumbergh')
  })

  it('keeps the prefix when something later changes the title', async () => {
    document.head.innerHTML = '<title>Lumbergh</title>'
    markDevTab(document)
    expect(document.title).toBe('DEV Lumbergh')

    document.title = 'api · Lumbergh'
    await new Promise((r) => setTimeout(r, 0))
    expect(document.title).toBe('DEV api · Lumbergh')
  })
})

describe('dev greys', () => {
  it('puts dev-ui on <html> and leaves the theme class alone', () => {
    document.documentElement.className = 'dark'
    markDevTab(document)
    expect([...document.documentElement.classList]).toEqual(['dark', 'dev-ui'])
  })
})
