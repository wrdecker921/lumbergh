/**
 * @vitest-environment jsdom
 */
import { describe, it, expect, beforeEach } from 'vitest'
import {
  EXPLORER_WIDTH_DEFAULT,
  EXPLORER_WIDTH_MAX,
  EXPLORER_WIDTH_MIN,
  clampExplorerWidth,
  readExplorerWidth,
  writeExplorerWidth,
} from './explorerWidth'

beforeEach(() => localStorage.clear())

describe('explorer width', () => {
  it('defaults when nothing is stored or the value is junk', () => {
    expect(readExplorerWidth()).toBe(EXPLORER_WIDTH_DEFAULT)
    localStorage.setItem('lumbergh:explorerWidth', 'wide')
    expect(readExplorerWidth()).toBe(EXPLORER_WIDTH_DEFAULT)
  })

  it('remembers a width and clamps it into range', () => {
    writeExplorerWidth(300.4)
    expect(readExplorerWidth()).toBe(300)
    writeExplorerWidth(5)
    expect(readExplorerWidth()).toBe(EXPLORER_WIDTH_MIN)
    expect(clampExplorerWidth(5000)).toBe(EXPLORER_WIDTH_MAX)
  })
})
