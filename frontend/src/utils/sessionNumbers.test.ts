import { describe, it, expect } from 'vitest'
import { digitSlot, slotLabel } from './sessionNumbers'

describe('session numbers', () => {
  it('maps Digit1..Digit9 to the first nine slots and Digit0 to the tenth', () => {
    expect(digitSlot('Digit1')).toBe(0)
    expect(digitSlot('Digit9')).toBe(8)
    expect(digitSlot('Digit0')).toBe(9)
    expect(digitSlot('KeyK')).toBeNull()
    expect(digitSlot('Numpad1')).toBe(0)
    expect(digitSlot('Numpad9')).toBe(8)
    expect(digitSlot('Numpad0')).toBe(9)
    expect(digitSlot('NumpadAdd')).toBeNull()
  })

  it('takes the pad only with NumLock on: NumLock off sends arrows and PageUp there', () => {
    expect(digitSlot('Numpad9', '9')).toBe(8)
    expect(digitSlot('Numpad9', 'PageUp')).toBeNull()
    expect(digitSlot('Numpad8', 'ArrowUp')).toBeNull()
    expect(digitSlot('Digit9', '(')).toBe(8)
  })

  it('labels the first ten rows 1..9 then 0, and none past the tenth', () => {
    expect([0, 1, 8, 9].map(slotLabel)).toEqual(['1', '2', '9', '0'])
    expect(slotLabel(10)).toBeNull()
    expect(slotLabel(-1)).toBeNull()
  })
})
