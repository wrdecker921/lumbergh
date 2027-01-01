/**
 * @vitest-environment jsdom
 */
import { describe, it, expect, vi, afterEach } from 'vitest'
import { render, screen, cleanup, fireEvent, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import CreateSessionModal from './CreateSessionModal'
import SessionCardEditForm from './SessionCardEditForm'

const GEMINI = {
  name: 'gemini',
  label: 'Gemini',
  blocked: 'needs a sealed space first',
  models: [],
}
const CLAUDE = { name: 'claude', label: 'Claude', models: ['haiku', 'sonnet', 'opus'] }
const DEFAULTS = {
  loop: false,
  reviewer: 'claude',
  model: null,
  final_reviewer: 'claude',
  final_model: 'opus',
  rounds: 3,
  checks: true,
  finish: 'direct',
}
const INFO = {
  defaults: DEFAULTS,
  usable: true,
  max_rounds: 5,
  brands: {
    reviewer: [{ ...CLAUDE, default_model: 'sonnet' }, GEMINI],
    final_reviewer: [{ ...CLAUDE, default_model: 'opus' }, GEMINI],
  },
}

const answer = (body: unknown, status = 200) =>
  ({
    ok: status < 400,
    status,
    json: async () => body,
    text: async () => JSON.stringify(body),
  }) as Response

/** A backend that keeps what it was sent; `put` is how it answers a save. */
function stub(info: unknown, put: () => Response | Promise<Response> = () => answer({})) {
  const sent: { method: string; url: string; body: unknown }[] = []
  const asked: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      if (init?.method) sent.push({ method: init.method, url, body: JSON.parse(String(init.body)) })
      if (init?.method === 'PUT') return put()
      if (init?.method === 'POST')
        return sent.filter((s) => s.method === 'POST').length > 1
          ? answer({ detail: "Session 'app' already exists" }, 409) // as the server does
          : answer({ name: 'app' })
      if (url.includes('/review/repos')) {
        asked.push(url.split('?')[1])
        return info ? answer(info) : answer({ detail: 'not a git folder' }, 400)
      }
      return answer(url.includes('/settings') ? { repoSearchDir: '/home/me' } : {})
    })
  )
  return { sent, asked }
}

const value = (label: string) => (screen.getByLabelText(label) as HTMLSelectElement).value
const pick = (label: string, to: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value: to } })

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('the Review section of the edit dialog', () => {
  function open() {
    const onSave = vi.fn()
    const onCancel = vi.fn()
    render(
      <SessionCardEditForm
        sessionName="api"
        displayName="api"
        description={null}
        agentProvider={null}
        tabVisibility={null}
        onSave={onSave}
        onCancel={onCancel}
      />
    )
    return { onSave, onCancel }
  }

  it("shows the repo's settings and saves only what was changed", async () => {
    const settings = { ...DEFAULTS, loop: true, rounds: 2, finish: 'pr' }
    const { sent, asked } = stub({ ...INFO, repo: '/home/me/app', settings })
    const { onCancel } = open()
    const section = await screen.findByTestId('review-settings')
    expect(asked).toEqual(['session=api'])
    expect(section.textContent).toContain('loop on, for every session of app')
    expect(value('Loop reviewer model')).toBe('sonnet')
    expect(value('Final reviewer model')).toBe('opus')
    expect(value('Rounds before you')).toBe('2')
    expect(value('Finish line')).toBe('pr')
    pick('Loop reviewer model', 'opus')
    fireEvent.click(screen.getByLabelText('Run tests and lint first'))
    fireEvent.click(screen.getByText('Save'))
    await waitFor(() => expect(onCancel).toHaveBeenCalled())
    expect(sent).toHaveLength(1)
    expect(sent[0].body).toEqual({ session: 'api', settings: { model: 'opus', checks: false } })
  })

  it('shows Gemini greyed out with the reason, for both reviewers', async () => {
    stub({ ...INFO, repo: '/home/me/app', settings: DEFAULTS })
    open()
    await screen.findByTestId('review-settings')
    const options = screen.getAllByText(/Gemini/) as HTMLOptionElement[]
    expect(options.map((o) => [o.disabled, o.textContent])).toEqual([
      [true, 'Gemini (needs a sealed space first)'],
      [true, 'Gemini (needs a sealed space first)'],
    ])
  })

  it('stays open and says so when the settings are not saved', async () => {
    stub({ ...INFO, repo: '/home/me/app', settings: DEFAULTS }, () =>
      answer({ detail: 'fix it first' }, 409)
    )
    const { onSave, onCancel } = open()
    await screen.findByTestId('review-settings')
    fireEvent.click(screen.getByLabelText(/^Review loop/))
    fireEvent.click(screen.getByText('Save'))
    await screen.findByText('Review settings not saved: fix it first')
    expect(onSave).not.toHaveBeenCalled()
    expect(onCancel).not.toHaveBeenCalled()
  })

  it('saves once when Save is clicked twice, and can be tried again after a problem', async () => {
    let finish: (r: Response) => void = () => {}
    const { sent } = stub(
      { ...INFO, repo: '/home/me/app', settings: DEFAULTS },
      () => new Promise<Response>((done) => (finish = done))
    )
    const { onCancel } = open()
    await screen.findByTestId('review-settings')
    fireEvent.click(screen.getByLabelText(/^Review loop/))
    const save = screen.getByText('Save') as HTMLButtonElement
    const form = save.closest('form') as HTMLFormElement
    fireEvent.submit(form)
    fireEvent.submit(form) // Enter in a field, which a disabled button does not stop in time
    await waitFor(() => expect(save.disabled).toBe(true))
    fireEvent.submit(form)
    expect(sent).toHaveLength(1)
    finish(answer({ detail: 'busy' }, 500))
    await screen.findByText('Review settings not saved: busy')
    expect(save.disabled).toBe(false)
    fireEvent.click(save)
    await waitFor(() => expect(sent).toHaveLength(2))
    finish(answer({}))
    await waitFor(() => expect(onCancel).toHaveBeenCalledTimes(1))
  })

  it('is not there for a folder outside git, and nothing is saved', async () => {
    const { sent, asked } = stub(null)
    const { onCancel } = open()
    await waitFor(() => expect(asked).toHaveLength(1))
    expect(screen.queryByTestId('review-settings')).toBeNull()
    fireEvent.click(screen.getByText('Save'))
    await waitFor(() => expect(onCancel).toHaveBeenCalled())
    expect(sent).toEqual([])
  })
})

describe('the Review section of the create dialog', () => {
  const open = (mode: 'new' | 'worktree') => {
    const onClose = vi.fn()
    const onCreated = vi.fn()
    render(
      <MemoryRouter>
        <CreateSessionModal
          onClose={onClose}
          onCreated={onCreated}
          initialMode={mode}
          initialParentRepo="/home/me/app"
        />
      </MemoryRouter>
    )
    return { onClose, onCreated }
  }

  it("shows the parent repo's settings for a worktree", async () => {
    const { asked } = stub({ ...INFO, repo: '/home/me/app', settings: { ...DEFAULTS, loop: true } })
    open('worktree')
    await waitFor(() => expect(screen.getByTestId('review-settings').textContent).toContain('on'))
    expect(asked).toEqual(['path=%2Fhome%2Fme%2Fapp'])
  })

  it('starts a new repo from the defaults and saves after it is made', async () => {
    let puts = 0
    const { sent, asked } = stub(INFO, () =>
      ++puts === 1 ? answer({ detail: 'busy' }, 500) : answer({})
    )
    const { onClose, onCreated } = open('new')
    await screen.findByTestId('review-settings')
    expect(asked).toEqual([''])
    fireEvent.change(screen.getByPlaceholderText(/project/i), { target: { value: 'App' } })
    fireEvent.click(screen.getByLabelText(/^Review loop/))
    fireEvent.click(screen.getByTestId('create-session-submit'))
    await screen.findByText('The session is there. Review settings not saved: busy')
    expect(onCreated).not.toHaveBeenCalled() // a caller may close the dialog on it
    expect(onClose).not.toHaveBeenCalled()
    fireEvent.click(screen.getByTestId('create-session-submit'))
    await waitFor(() => expect(onClose).toHaveBeenCalled())
    expect(onCreated).toHaveBeenCalledTimes(1)
    expect(sent.map((s) => s.method)).toEqual(['POST', 'PUT', 'PUT'])
    expect(sent[2].body).toEqual({ path: '/home/me/app', settings: { loop: true } })
  })
})
