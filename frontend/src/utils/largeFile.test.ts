import { describe, it, expect } from 'vitest'
import {
  LARGE_FILE_BYTES,
  PLAIN_PREVIEW_LINES,
  escapeHtml,
  formatSize,
  isLargeFile,
  needsPlainPreview,
} from './largeFile'

describe('isLargeFile', () => {
  it('flags files at or over the limit and nothing else', () => {
    expect(isLargeFile(LARGE_FILE_BYTES)).toBe(true)
    expect(isLargeFile(LARGE_FILE_BYTES - 1)).toBe(false)
    expect(isLargeFile(null)).toBe(false)
    expect(isLargeFile(undefined)).toBe(false)
  })
})

describe('formatSize', () => {
  it('reads like a person would say it', () => {
    expect(formatSize(3_200_000)).toBe('3.2 MB')
    expect(formatSize(48_400)).toBe('48 KB')
    expect(formatSize(12)).toBe('12 B')
  })
})

describe('needsPlainPreview', () => {
  it('leaves ordinary files to the normal highlighted preview', () => {
    expect(needsPlainPreview('# Title\n\nbody')).toBe(false)
  })

  it('sends very large or very long content to the plain view', () => {
    expect(needsPlainPreview('x'.repeat(LARGE_FILE_BYTES))).toBe(true)
    expect(needsPlainPreview('x\n'.repeat(PLAIN_PREVIEW_LINES + 1))).toBe(true)
  })
})

describe('escapeHtml', () => {
  it('makes text safe to inject as the preview body', () => {
    expect(escapeHtml('<b>&</b>')).toBe('&lt;b&gt;&amp;&lt;/b&gt;')
  })
})
