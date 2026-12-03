import { useEffect, useState } from 'react'

type MemoryInfo = { usedJSHeapSize: number; totalJSHeapSize: number }

function readHeap(): MemoryInfo | null {
  // Chromium-only, non-standard; absent in Firefox/Safari.
  const mem = (performance as Performance & { memory?: MemoryInfo }).memory
  return mem && typeof mem.usedJSHeapSize === 'number' ? mem : null
}

/** Dev-server-only JS heap readout, bottom-left. Renders nothing in a production
 * build or in browsers without `performance.memory`. */
export default function DevMemoryReadout() {
  const [mem, setMem] = useState<MemoryInfo | null>(() => readHeap())

  useEffect(() => {
    const id = setInterval(() => setMem(readHeap()), 5000)
    return () => clearInterval(id)
  }, [])

  if (!mem) return null
  const mb = (n: number) => (n / 1048576).toFixed(0)
  return (
    <div
      data-testid="dev-memory"
      title="JS heap used / allocated (dev build only, refreshes every 5s)"
      className="fixed bottom-1 left-1 z-[60] pointer-events-none select-none px-1.5 py-0.5 rounded bg-bg-base/70 text-[10px] font-mono text-text-tertiary"
    >
      heap {mb(mem.usedJSHeapSize)}/{mb(mem.totalJSHeapSize)} MB
    </div>
  )
}
