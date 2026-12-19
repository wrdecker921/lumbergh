import { useCallback, useEffect, useRef, useState } from 'react'
import { GitBranch } from 'lucide-react'
import { useApiClient } from '../hooks/useApiClient'

interface WorktreeRow {
  path: string
  repo: string
  parent_repo: string | null
  branch: string
  session: string | null
  agent: string | null
  task_intent: string | null
  state: 'active' | 'orphan'
  protected?: boolean
}

interface ReapResponse {
  status?: string
  path?: string
  error?: string
  reason?: string
}

export default function WorktreePanel() {
  const api = useApiClient({})
  const [worktrees, setWorktrees] = useState<WorktreeRow[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [reapingPath, setReapingPath] = useState<string | null>(null)
  const [refusal, setRefusal] = useState<{ path: string; message: string } | null>(null)

  // useApiClient({}) returns a new wrapper object every render (only its
  // individual methods are memoized), so we depend on the stable `api.get`
  // reference here rather than `api` itself to avoid retriggering the effect
  // below on every render.
  const apiGet = api.get
  const mountedRef = useRef(true)

  const fetchWorktrees = useCallback(async () => {
    try {
      const data = await apiGet<{ worktrees: WorktreeRow[] }>('/worktrees')
      if (mountedRef.current) {
        // Only orphans need a reap affordance here — a worktree backing a live session
        // is already represented by that session's card, so it would just be clutter. Nor a
        // protected one (the dev checkout): a red button that can only refuse.
        setWorktrees((data.worktrees || []).filter((w) => w.state === 'orphan' && !w.protected))
        setError(null)
      }
    } catch (err) {
      if (mountedRef.current) {
        setError(err instanceof Error ? err.message : 'Failed to fetch worktrees')
      }
    } finally {
      if (mountedRef.current) setLoading(false)
    }
  }, [apiGet])

  useEffect(() => {
    mountedRef.current = true
    fetchWorktrees()
    return () => {
      mountedRef.current = false
    }
  }, [fetchWorktrees])

  const reap = async (path: string) => {
    setReapingPath(path)
    setRefusal(null)
    try {
      const res = await api.post<ReapResponse>('/worktrees/reap', { path })
      if (res.error) {
        setRefusal({
          path,
          message: res.reason ? `${res.error} (${res.reason})` : res.error,
        })
      } else {
        await fetchWorktrees()
      }
    } catch (err) {
      setRefusal({
        path,
        message: err instanceof Error ? err.message : 'Failed to reap worktree',
      })
    } finally {
      setReapingPath(null)
    }
  }

  if (loading) return null
  if (!worktrees.length && !error) return null

  return (
    <section className="mb-8" data-testid="worktree-panel">
      <h2 className="text-sm font-medium text-text-tertiary mb-3 uppercase tracking-wide">
        Worktrees
      </h2>

      {error && <div className="mb-2 p-2 bg-danger/15 text-danger text-sm rounded">{error}</div>}

      {worktrees.length > 0 && (
        <div className="space-y-1">
          {worktrees.map((w) => (
            <div
              key={w.path}
              className="flex items-start justify-between gap-2 p-2 bg-bg-surface rounded text-sm"
              data-testid={`worktree-row-${w.path}`}
            >
              <div className="min-w-0">
                <div className="flex items-center gap-2 min-w-0">
                  <GitBranch size={14} className="text-text-tertiary flex-shrink-0" />
                  <span className="truncate text-text-secondary" title={w.path}>
                    {w.branch}
                  </span>
                  <span
                    data-testid="worktree-repo"
                    className="flex-shrink-0 text-xs text-text-muted"
                    title={w.parent_repo || undefined}
                  >
                    from {w.repo}
                  </span>
                  {w.state === 'orphan' && (
                    <span
                      data-testid="orphan-badge"
                      className="flex-shrink-0 rounded bg-warning/20 px-1.5 py-0.5 text-[10px] font-medium uppercase tracking-wide text-warning"
                    >
                      Orphan
                    </span>
                  )}
                  {w.session && (
                    <span className="truncate text-xs text-text-muted">→ {w.session}</span>
                  )}
                </div>
                {w.task_intent && (
                  <div
                    data-testid="worktree-intent"
                    className="mt-0.5 truncate pl-[22px] text-xs text-text-muted"
                    title={w.task_intent}
                  >
                    {w.task_intent}
                  </div>
                )}
              </div>
              <button
                onClick={() => reap(w.path)}
                disabled={reapingPath === w.path}
                className="flex-shrink-0 text-xs px-2 py-1 text-danger hover:bg-danger/10 rounded disabled:opacity-50 transition-colors"
              >
                {reapingPath === w.path ? 'Reaping...' : 'Reap'}
              </button>
            </div>
          ))}
        </div>
      )}

      {refusal && (
        <div
          role="alert"
          data-testid="reap-refusal"
          className="mt-2 p-2 bg-warning/15 text-warning text-sm rounded"
        >
          Reap blocked for <span className="font-mono">{refusal.path}</span>: {refusal.message}
        </div>
      )}
    </section>
  )
}
