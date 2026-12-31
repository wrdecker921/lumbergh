// What a session runs on (QUA-342): the provider always, plus the model where the backend
// knows it. The backend's `agent` is the provider the session actually launches with;
// `agentProvider` is only a stored override (null on the default), kept as a fallback for
// rows from a backend that predates `agent`.

export const PROVIDER_LABELS: Record<string, string> = {
  'claude-code': 'Claude Code',
  cursor: 'Cursor',
  opencode: 'OpenCode',
  'gemini-cli': 'Gemini CLI',
  aider: 'Aider',
  codex: 'Codex CLI',
  pi: 'Pi',
  agy: 'Antigravity CLI',
}

/** An unknown or removed provider shows its raw key, never another provider's name (QUA-338). */
export function providerLabel(key: string): string {
  return Object.hasOwn(PROVIDER_LABELS, key) ? PROVIDER_LABELS[key] : key
}

/** `claude-opus-5-5` -> `Opus 5.5`, `claude-sonnet-4-5-20250929` -> `Sonnet 4.5`; anything else as given. */
export function modelLabel(model: string): string {
  const m = /^claude-([a-z]+)((?:-\d{1,2}){1,3})(?:-\d{8})?$/.exec(model)
  if (!m) return model
  const family = m[1].charAt(0).toUpperCase() + m[1].slice(1)
  return `${family} ${m[2].slice(1).replace(/-/g, '.')}`
}

export interface RunsOnFields {
  agent?: string | null
  agentProvider?: string | null
  model?: string | null
}

/** "Claude Code · Opus 5.5", "Antigravity CLI", or null when nothing is known. */
export function runsOnLabel(s: RunsOnFields): string | null {
  const key = s.agent || s.agentProvider
  if (!key) return null
  return s.model ? `${providerLabel(key)} · ${modelLabel(s.model)}` : providerLabel(key)
}
