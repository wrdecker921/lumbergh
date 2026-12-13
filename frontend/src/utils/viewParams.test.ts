import { describe, it, expect } from 'vitest'
import { readViewParams } from './viewParams'

describe('readViewParams', () => {
  it('reads the tab and the layout from a link', () => {
    expect(readViewParams('?tab=prs&focus=panel')).toEqual({ tab: 'prs', focus: 'panel' })
    expect(readViewParams('?tab=Git&focus=terminal')).toEqual({ tab: 'git', focus: 'main' })
    expect(readViewParams('?focus=split')).toEqual({ focus: 'none' })
  })

  it('ignores a plain link and anything it does not know', () => {
    expect(readViewParams('')).toEqual({})
    expect(readViewParams('?tab=bogus&focus=sideways&x=1')).toEqual({})
  })
})
