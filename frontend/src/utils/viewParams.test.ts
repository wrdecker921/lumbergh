import { describe, it, expect } from 'vitest'
import { readViewParams } from './viewParams'

describe('readViewParams', () => {
  it('reads the tab and the layout from a link', () => {
    expect(readViewParams('?tab=prs&focus=panel')).toEqual({ tab: 'prs', focus: 'panel' })
    expect(readViewParams('?tab=Git&focus=terminal')).toEqual({ tab: 'git', focus: 'main' })
    expect(readViewParams('?focus=split')).toEqual({ focus: 'none' })
  })

  it('reads the two commits to compare, and nothing that is not two commits', () => {
    expect(readViewParams('?tab=git&compare=abcdef1..1234567')).toEqual({
      tab: 'git',
      compare: { base: 'abcdef1', head: '1234567' },
    })
    expect(readViewParams('?compare=main..HEAD')).toEqual({})
    expect(readViewParams('?compare=abcdef1')).toEqual({})
  })

  it('ignores a plain link and anything it does not know', () => {
    expect(readViewParams('')).toEqual({})
    expect(readViewParams('?tab=bogus&focus=sideways&x=1')).toEqual({})
  })
})
