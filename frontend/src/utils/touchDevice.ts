/** Whether the primary input is touch (phone/tablet). pointer:coarse is touch;
 * pointer:fine is a mouse/trackpad, even on a laptop with a touch screen. The one
 * definition behind every touch-only and desktop-only control. */
export function isTouchDevice(): boolean {
  if (typeof window === 'undefined') return false
  if (window.matchMedia) return window.matchMedia('(pointer: coarse)').matches
  return 'ontouchstart' in window || navigator.maxTouchPoints > 0
}
