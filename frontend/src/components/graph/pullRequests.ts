/** Open pull requests, as `gh` reported them to the backend. */
export interface PullRequest {
  number: number
  title: string
  state: string
  url: string
  headRefName: string
  /** The commit the PR's branch points at on GitHub. Absent from older backends. */
  headRefOid?: string
  isDraft: boolean
}

/** The branch a ref names. `origin/x` and `x` are the same branch as far as a
 * PR is concerned; another remote's ref is left alone, since its branches are
 * not the ones this repo's PRs are opened from. */
export function refBranchName(name: string): string {
  return name.startsWith('origin/') ? name.slice('origin/'.length) : name
}

export function prsByBranch(prs: PullRequest[]): Map<string, PullRequest> {
  const byBranch = new Map<string, PullRequest>()
  for (const pr of prs) {
    const existing = byBranch.get(pr.headRefName)
    if (!existing || pr.number < existing.number) byBranch.set(pr.headRefName, pr)
  }
  return byBranch
}

/** Where a branch's labels sit in the graph: the (abbreviated) hashes of the commits
 * that carry one of them, under either name, and whether one of them is the remote's. */
export interface BranchLabels {
  hashes: string[]
  remote: boolean
}

/** Every branch's labels in the graph. Tags and stashes are not branches. */
export function branchLabelHashes(
  commits: {
    hash: string
    refs: { name: string; remote: boolean; tag?: boolean; stash?: boolean }[]
  }[]
): Map<string, BranchLabels> {
  const byBranch = new Map<string, BranchLabels>()
  for (const commit of commits) {
    for (const ref of commit.refs) {
      if (ref.tag || ref.stash) continue
      const branch = refBranchName(ref.name)
      const labels = byBranch.get(branch) ?? { hashes: [], remote: false }
      if (!labels.hashes.includes(commit.hash)) labels.hashes.push(commit.hash)
      labels.remote ||= ref.remote
      byBranch.set(branch, labels)
    }
  }
  return byBranch
}

/** The PR to show beside a branch label, if any.
 *
 * A branch's local and `origin/` labels sit on different commits whenever one is
 * ahead of the other, and linking both draws the same PR twice. Only the label on
 * the PR's head commit gets it. When no label of the branch is on that commit, the
 * label carrying the remote stands in for it: the head is not in the graph yet (not
 * fetched, or past the commit limit), or the PR list is older than the graph, as
 * right after a push, when the head gh reported is still drawn as the new commit's
 * parent. That label is `origin/<branch>` when the two names are apart, and the bare
 * name with `remote` set when they sit on one commit. A branch with no remote label
 * drawn (pushed to a remote other than origin, or its origin/ tip past the commit
 * limit) has only its local label, so that one takes the badge: there is nothing to
 * draw it twice on. Graph hashes are abbreviated, so they are compared as prefixes
 * of the full one. */
export function prForRef(
  byBranch: Map<string, PullRequest>,
  ref: { name: string; remote: boolean },
  commitHash: string,
  labels: Map<string, BranchLabels>
): PullRequest | undefined {
  const branch = refBranchName(ref.name)
  const pr = byBranch.get(branch)
  if (!pr?.headRefOid) return pr
  const head = pr.headRefOid
  if (head.startsWith(commitHash)) return pr
  const drawn = labels.get(branch)
  if (drawn?.hashes.some((hash) => head.startsWith(hash))) return undefined
  return ref.remote || !drawn?.remote ? pr : undefined
}
