import { describe, it, expect } from 'vitest'
import {
  branchLabelHashes,
  prForRef,
  prsByBranch,
  refBranchName,
  type PullRequest,
} from './pullRequests'

const pr = (number: number, headRefName: string, headRefOid?: string): PullRequest => ({
  number,
  headRefName,
  headRefOid,
  title: `pr ${number}`,
  state: 'OPEN',
  url: `https://github.com/o/r/pull/${number}`,
  isDraft: false,
})

describe('refBranchName', () => {
  it('reads a remote ref as the branch it tracks', () => {
    expect(refBranchName('origin/feat/split-panes')).toBe('feat/split-panes')
    expect(refBranchName('feat/split-panes')).toBe('feat/split-panes')
  })

  it('leaves another remote alone rather than guessing', () => {
    expect(refBranchName('other-remote/main')).toBe('other-remote/main')
  })
})

describe('prsByBranch', () => {
  it('finds the PR for a branch under either of its names', () => {
    const byBranch = prsByBranch([pr(77, 'feat/split-panes')])

    expect(byBranch.get(refBranchName('feat/split-panes'))?.number).toBe(77)
    expect(byBranch.get(refBranchName('origin/feat/split-panes'))?.number).toBe(77)
    expect(byBranch.get('main')).toBeUndefined()
  })

  it('survives an empty list, which is what a non-GitHub repo gives', () => {
    expect(prsByBranch([]).size).toBe(0)
  })

  it('keeps the lowest-numbered PR when a branch somehow has two', () => {
    const byBranch = prsByBranch([pr(78, 'shared'), pr(77, 'shared')])

    expect(byBranch.get('shared')?.number).toBe(77)
  })
})

describe('branchLabelHashes', () => {
  it('lists, per branch, the commits that carry one of its labels', () => {
    const labels = branchLabelHashes([
      {
        hash: 'aaaa11112222',
        refs: [
          { name: 'feat/split-panes', remote: false },
          { name: 'v1', remote: false, tag: true },
        ],
      },
      { hash: 'bbbb33334444', refs: [{ name: 'origin/feat/split-panes', remote: true }] },
      { hash: 'dddd77778888', refs: [{ name: 'local-only', remote: false }] },
      { hash: 'cccc55556666', refs: [] },
    ])

    expect(labels.get('feat/split-panes')).toEqual({
      hashes: ['aaaa11112222', 'bbbb33334444'],
      remote: true,
    })
    expect(labels.get('local-only')).toEqual({ hashes: ['dddd77778888'], remote: false })
    expect(labels.has('v1')).toBe(false)
  })
})

describe('prForRef', () => {
  const branch = 'feat/split-panes'
  const head = 'f00dcafe1234abcd0000000000000000000000aa'
  const short = head.slice(0, 12)
  const behind = 'deadbeef5678'
  const newer = 'c0ffee901234'
  const byBranch = prsByBranch([pr(77, branch, head)])
  const local = { name: branch, remote: false }
  const remote = { name: `origin/${branch}`, remote: true }
  // Local and origin/ on one commit: the graph draws one label with the bare name.
  const both = { name: branch, remote: true }
  // The branch's labels as the graph draws them: which commits carry one, and whether
  // one of them is the remote's.
  const labelsAt = (hashes: string[], remoteDrawn = true) =>
    new Map([[branch, { hashes, remote: remoteDrawn }]])

  it('links only the label on the commit the PR actually points at', () => {
    const labels = labelsAt([short, behind])

    expect(prForRef(byBranch, remote, short, labels)?.number).toBe(77)
    expect(prForRef(byBranch, local, behind, labels)).toBeUndefined()
  })

  it('links the one label a branch has when local and origin/ sit together on its head', () => {
    expect(prForRef(byBranch, both, short, labelsAt([short]))?.number).toBe(77)
  })

  it('keeps the badge after a push, while the PR list still names the old head', () => {
    // The graph has moved on: both names sit on the new commit, and the head gh
    // reported is still drawn below it, as its parent, with no label left on it.
    expect(prForRef(byBranch, both, newer, labelsAt([newer]))?.number).toBe(77)
  })

  it('puts a stale head on the remote label only, when local and origin/ are apart', () => {
    const labels = labelsAt([newer, behind])

    expect(prForRef(byBranch, remote, newer, labels)?.number).toBe(77)
    expect(prForRef(byBranch, local, behind, labels)).toBeUndefined()
  })

  it('falls back to the remote label when the head commit is not in the graph', () => {
    const labels = labelsAt(['b0b0b0b0b0b0', behind])

    expect(prForRef(byBranch, remote, 'b0b0b0b0b0b0', labels)?.number).toBe(77)
    expect(prForRef(byBranch, local, behind, labels)).toBeUndefined()
  })

  it('gives a lone local label the badge when no remote label of the branch is drawn', () => {
    // Pushed to another remote (or origin/ past the commit limit): one local commit
    // moves the only label off the PR's head, and there is no remote label to take it.
    expect(prForRef(byBranch, local, newer, labelsAt([newer], false))?.number).toBe(77)
  })

  it('still prefers the remote label when one is drawn', () => {
    const labels = labelsAt([newer, behind])

    expect(prForRef(byBranch, local, behind, labels)).toBeUndefined()
  })

  it('links every name of the branch when gh gave no head commit', () => {
    const old = prsByBranch([pr(77, branch)])

    expect(prForRef(old, local, 'c1', labelsAt(['c1']))?.number).toBe(77)
  })
})
