/**
 * @vitest-environment jsdom
 */
import { describe, it, expect, beforeEach } from 'vitest'
import { ancestorDirs, readLastFile, writeLastFile } from './lastFile'

beforeEach(() => sessionStorage.clear())

describe('last file per session', () => {
  it('remembers a path per session and forgets it on null', () => {
    writeLastFile('api', 'docs/README.md')
    writeLastFile('web', 'src/app.ts')

    expect(readLastFile('api')).toBe('docs/README.md')
    expect(readLastFile('web')).toBe('src/app.ts')

    writeLastFile('api', null)
    expect(readLastFile('api')).toBeNull()
  })
})

describe('ancestorDirs', () => {
  it('lists each parent directory from the top', () => {
    expect(ancestorDirs('a/b/c.md')).toEqual(['a', 'a/b'])
    expect(ancestorDirs('c.md')).toEqual([])
  })
})
