/** What reaping a worktree would cost, from GET /api/worktrees/readiness. */
export interface Readiness {
  landed: boolean | null
  commits: number | null
  blocker: 'dirty' | 'unlanded' | 'unknown' | string | null
  processes: { pid: number; cmd: string }[]
  dirty: number | null
  session: string | null
  /** Set when the server refuses to reap it at all (see worktree_protection). */
  protected?: { reason: string; auto: boolean } | null
}

export interface Verdict {
  safe: boolean
  /** Each thing removing this worktree would lose or stop, in plain words. */
  losses: string[]
  /** Whether the server will refuse without force (dirty / unlanded / unknown). */
  needsForce: boolean
}

const plural = (n: number, one: string) => `${n} ${one}${n === 1 ? '' : 's'}`

/** Safe means nothing is lost: clean, its commits landed, and nothing running in it.
 * Anything else lists what removal would cost, so an override names it exactly. */
export function reapVerdict(r: Readiness): Verdict {
  const losses: string[] = []
  if (r.blocker === 'dirty' || (r.dirty ?? 0) > 0)
    losses.push(
      r.dirty ? `${plural(r.dirty, 'uncommitted file')} deleted` : 'uncommitted changes deleted'
    )
  if (r.blocker === 'unlanded')
    losses.push(
      r.commits
        ? `${plural(r.commits, 'commit')} not merged anywhere`
        : 'commits not merged anywhere'
    )
  if (r.blocker === 'unknown') losses.push("can't tell whether its commits landed")
  if (r.processes.length > 0)
    losses.push(`${plural(r.processes.length, 'running process')} stopped`)
  if (r.session) losses.push(`session "${r.session}" closed`)
  return { safe: losses.length === 0, losses, needsForce: !!r.blocker }
}
