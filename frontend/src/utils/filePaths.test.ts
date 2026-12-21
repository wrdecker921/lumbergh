import { describe, it, expect } from 'vitest'
import { findPaths, normalize, relativeTo } from './filePaths'

const known = new Set(['src/app.ts', 'README.md', 'docs/my notes.md', 'a/b/c.py'])
const root = { roots: ['/var/home/me/proj'], homes: ['/home/me', '/var/home/me'] }
const paths = (line: string) => findPaths(line, known, root).map((m) => [m.path, m.line])

describe('file paths in terminal output', () => {
  it('finds relative, ./ and absolute paths inside the session folder', () => {
    expect(paths('Updated src/app.ts and ./README.md')).toEqual([
      ['src/app.ts', undefined],
      ['README.md', undefined],
    ])
    expect(paths('see /var/home/me/proj/a/b/c.py now')).toEqual([['a/b/c.py', undefined]])
  })

  it('keeps a :line, and drops sentence punctuation and quotes around it', () => {
    expect(paths('at src/app.ts:42:7, then')).toEqual([['src/app.ts', 42]])
    expect(paths('("src/app.ts"). Also `README.md`.')).toEqual([
      ['src/app.ts', undefined],
      ['README.md', undefined],
    ])
  })

  it('marks exactly the characters of the path and its line', () => {
    const [m] = findPaths('x src/app.ts:9.', known, root)
    expect('x src/app.ts:9.'.slice(m.start, m.end)).toBe('src/app.ts:9')
  })

  it('leaves alone what only looks like a path', () => {
    for (const line of [
      'and/or 1/2 v1.2.3 e.g. TCP/IP',
      'https://example.com/src/app.ts',
      '/etc/passwd ~/README.md ~other/proj/README.md ../outside/README.md /var/home/me/projX/README.md',
      '/var/home/me/proj/../other/README.md ~/.config/app/README.md',
      'src/missing.ts docs/my',
    ])
      expect(paths(line)).toEqual([])
  })

  it('takes either spelling of the folder, and ~ for the home it is in', () => {
    const both = { roots: ['/home/me/proj', '/var/home/me/proj'], homes: ['/home/me'] }
    expect(findPaths('/var/home/me/proj/src/app.ts:7', known, both).map((m) => m.path)).toEqual([
      'src/app.ts',
    ])
    // The folder recorded under one spelling, ~ known under the other: both are tried.
    expect(paths('/var/home/me/proj/src/app.ts:7 and ~/proj/README.md')).toEqual([
      ['src/app.ts', 7],
      ['README.md', undefined],
    ])
    expect(paths('/home/me/projX/README.md /home/me/proj/README.md')).toEqual([])
  })

  it('normalizes, and never leaves the folder', () => {
    expect(normalize('a/./b/../c.py')).toBe('a/c.py')
    expect(normalize('../x')).toBeNull()
    expect(relativeTo('/var/home/me/proj/../other/x', root)).toBeNull()
    expect(relativeTo('/var/home/me/proj/a/../b', root)).toBe('b')
    expect(relativeTo('src/../../x', root)).toBeNull()
  })
})
