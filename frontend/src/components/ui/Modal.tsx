import {
  useEffect,
  useRef,
  useState,
  type CSSProperties,
  type PointerEvent,
  type ReactNode,
} from 'react'

interface ModalProps {
  open: boolean
  onClose: () => void
  title: string
  children: ReactNode
  footer?: ReactNode
  maxWidth?: string
  /** 'clear' leaves the page behind sharp and undimmed, for forms that describe it. */
  backdrop?: 'dim' | 'clear'
  /** false keeps a click outside the box from closing it (and losing a draft). */
  closeOnBackdrop?: boolean
  /** Lets the title bar drag the box, for forms that would cover what they describe. */
  draggable?: boolean
}

/** Moves a box by its title bar. Until the first drag the box keeps its own layout. */
function useTitleBarDrag() {
  const grab = useRef<{ dx: number; dy: number; width: number; barHeight: number } | null>(null)
  const [style, setStyle] = useState<CSSProperties>()

  const bar = {
    onPointerDown: (e: PointerEvent<HTMLDivElement>) => {
      if (e.button !== 0 || (e.target as Element).closest('button')) return
      const box = e.currentTarget.parentElement!.getBoundingClientRect()
      grab.current = {
        dx: e.clientX - box.left,
        dy: e.clientY - box.top,
        width: box.width,
        barHeight: e.currentTarget.offsetHeight,
      }
      e.currentTarget.setPointerCapture(e.pointerId)
    },
    onPointerMove: (e: PointerEvent<HTMLDivElement>) => {
      if (!grab.current) return
      const { dx, dy, width, barHeight } = grab.current
      // Clamped in CSS, so the bar also stays reachable when the window shrinks later.
      setStyle({
        position: 'fixed',
        width,
        left: `max(0px, min(${e.clientX - dx}px, 100vw - ${width}px))`,
        top: `max(0px, min(${e.clientY - dy}px, 100dvh - ${barHeight}px))`,
      })
    },
    onPointerUp: () => {
      grab.current = null
    },
    onPointerCancel: () => {
      grab.current = null
    },
  }
  return { style, bar }
}

export default function Modal({
  open,
  onClose,
  title,
  children,
  footer,
  maxWidth = 'max-w-lg',
  backdrop = 'dim',
  closeOnBackdrop = true,
  draggable = false,
}: ModalProps) {
  const drag = useTitleBarDrag()
  useEffect(() => {
    if (!open) return
    const handler = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose()
    }
    window.addEventListener('keydown', handler)
    return () => window.removeEventListener('keydown', handler)
  }, [open, onClose])

  if (!open) return null

  return (
    <div
      data-testid="modal-backdrop"
      role="dialog"
      aria-modal="true"
      className={`fixed inset-0 ${backdrop === 'dim' ? 'bg-bg-overlay backdrop-blur-[8px]' : ''} flex items-center justify-center z-50 p-4`}
      onClick={closeOnBackdrop ? onClose : undefined}
    >
      <div
        className={`bg-bg-surface border border-border-default rounded-[var(--radius-2xl)] w-full ${maxWidth} shadow-[var(--shadow-high)] flex flex-col max-h-[90vh]`}
        style={draggable ? drag.style : undefined}
        onClick={(e) => e.stopPropagation()}
      >
        <div
          className={`flex items-center justify-between p-6 pb-4 ${draggable ? 'cursor-move select-none touch-none' : ''}`}
          {...(draggable ? drag.bar : {})}
        >
          <h2 className="text-[17px] font-semibold text-text-primary">{title}</h2>
          <button
            onClick={onClose}
            className="w-7 h-7 rounded-full bg-control-bg hover:bg-control-bg-hover flex items-center justify-center text-text-tertiary hover:text-text-primary transition-colors cursor-pointer"
          >
            ✕
          </button>
        </div>
        <div className="flex-1 overflow-y-auto px-6 pb-6">{children}</div>
        {footer && <div className="flex justify-end gap-2 px-6 pb-6 pt-2">{footer}</div>}
      </div>
    </div>
  )
}
