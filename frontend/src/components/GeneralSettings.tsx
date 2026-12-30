import { useState } from 'react'
import { agentOptions } from '../utils/agentOptions'
import { isNotifyEnabled, setNotifyEnabled } from '../utils/attentionNotifications'

interface Props {
  repoSearchDir: string
  onRepoSearchDirChange: (value: string) => void
  gitGraphCommits: string
  onGitGraphCommitsChange: (value: string) => void
  myEmails: string
  onMyEmailsChange: (value: string) => void
  mineLookbackCommits: string
  onMineLookbackCommitsChange: (value: string) => void
  mineMaxBranchAgeDays: string
  onMineMaxBranchAgeDaysChange: (value: string) => void
  autoFetchMinutes: string
  onAutoFetchMinutesChange: (value: string) => void
  defaultAgent: string
  onDefaultAgentChange: (value: string) => void
  agentProviders: Record<string, { label: string }>
  ctrlVPastes: boolean
  onCtrlVPastesChange: (v: boolean) => void
  tabVisibility: Record<string, boolean>
  onTabVisibilityChange: (value: Record<string, boolean>) => void
  showSessionDots: boolean
  onShowSessionDotsChange: (value: boolean) => void
  questionDetectionEnabled: boolean
  onQuestionDetectionEnabledChange: (value: boolean) => void
  scratchMaxAgeDays: string
  onScratchMaxAgeDaysChange: (value: string) => void
  telemetryConsent: boolean
  onTelemetryConsentChange: (value: boolean) => void
}

const TELEMETRY_QUOTES = [
  {
    quote:
      'Yeahhh... if you could go ahead and keep those analytics on, that would be greaaaat. Mmmkay?',
    speaker: 'Bill Lumbergh',
    isMilton: false,
  },
  {
    quote: 'I... I was told there would be analytics. I could set the building on fire...',
    speaker: 'Milton Waddams',
    isMilton: true,
  },
  {
    quote:
      "Without analytics we can't file our TPS reports. And you remember what happened last time.",
    speaker: 'Bill Lumbergh',
    isMilton: false,
  },
  {
    quote: 'First they took my stapler. Then they took my analytics. I... I could...',
    speaker: 'Milton Waddams',
    isMilton: true,
  },
  {
    quote:
      "I'm gonna need you to go ahead and come in on Saturday... and turn those analytics back on.",
    speaker: 'Bill Lumbergh',
    isMilton: false,
  },
  {
    quote:
      'We need at least 15 pieces of flair. Analytics is one of them. Do you really want to be a bare minimum person?',
    speaker: "Stan, Chotchkie's",
    isMilton: false,
  },
  {
    quote:
      "Oh, and remember: Friday is Hawaiian shirt day. But without analytics, we won't know if anyone showed up.",
    speaker: 'Bill Lumbergh',
    isMilton: false,
  },
  {
    quote:
      "Excuse me... I believe you have my analytics. And if you don't give them back, I'm going to have to... I'll...",
    speaker: 'Milton Waddams',
    isMilton: true,
  },
]

const TAB_OPTIONS: [string, string][] = [
  ['git', 'Git'],
  ['files', 'Files'],
  ['prs', 'PRs'],
  ['todos', 'Todos'],
  ['prompts', 'Prompts'],
  ['shared', 'Shared'],
]

function Toggle({ on, onChange }: { on: boolean; onChange: (value: boolean) => void }) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      onClick={() => onChange(!on)}
      className={`relative inline-flex h-6 w-11 shrink-0 items-center rounded-full transition-colors ${
        on ? 'bg-action' : 'bg-control-bg-hover'
      }`}
    >
      <span
        className={`inline-block h-4 w-4 transform rounded-full bg-white transition-transform ${
          on ? 'translate-x-5.5' : 'translate-x-0.5'
        }`}
      />
    </button>
  )
}

export default function GeneralSettings({
  repoSearchDir,
  onRepoSearchDirChange,
  gitGraphCommits,
  myEmails,
  onMyEmailsChange,
  mineLookbackCommits,
  onMineLookbackCommitsChange,
  mineMaxBranchAgeDays,
  onMineMaxBranchAgeDaysChange,
  autoFetchMinutes,
  onAutoFetchMinutesChange,
  onGitGraphCommitsChange,
  defaultAgent,
  onDefaultAgentChange,
  agentProviders,
  tabVisibility,
  onTabVisibilityChange,
  showSessionDots,
  ctrlVPastes,
  onCtrlVPastesChange,
  onShowSessionDotsChange,
  questionDetectionEnabled,
  onQuestionDetectionEnabledChange,
  scratchMaxAgeDays,
  onScratchMaxAgeDaysChange,
  telemetryConsent,
  onTelemetryConsentChange,
}: Props) {
  const [guiltTrip, setGuiltTrip] = useState<{
    quote: string
    speaker: string
    isMilton: boolean
  } | null>(null)

  const notifySupported = typeof window !== 'undefined' && 'Notification' in window
  const [notifyOn, setNotifyOn] = useState<boolean>(() => isNotifyEnabled())
  const [notifyDenied, setNotifyDenied] = useState<boolean>(
    notifySupported && Notification.permission === 'denied'
  )

  const handleNotifyToggle = async (next: boolean) => {
    if (next && notifySupported && Notification.permission !== 'granted') {
      const perm = await Notification.requestPermission()
      if (perm !== 'granted') {
        setNotifyDenied(perm === 'denied')
        setNotifyEnabled(false)
        setNotifyOn(false)
        return
      }
    }
    setNotifyDenied(false)
    setNotifyEnabled(next)
    setNotifyOn(next)
  }

  return (
    <>
      {guiltTrip && (
        <div
          role="dialog"
          aria-modal="true"
          className="fixed inset-0 bg-black/60 flex items-center justify-center z-[60] p-4"
        >
          <div className="bg-bg-surface rounded-[var(--radius-xl)] w-full max-w-sm border border-border-default p-6 space-y-4 text-center">
            <div className="text-4xl leading-none">
              {guiltTrip.isMilton ? (
                <span className="font-mono tracking-tighter">-_-</span>
              ) : (
                <span>&#9749;</span>
              )}
            </div>
            <p className="text-sm text-text-secondary italic leading-relaxed">
              &ldquo;{guiltTrip.quote}&rdquo;
            </p>
            <p className="text-xs text-text-muted">&mdash; {guiltTrip.speaker}</p>
            <div className="flex justify-center gap-3 pt-2">
              <button
                type="button"
                onClick={() => {
                  onTelemetryConsentChange(false)
                  setGuiltTrip(null)
                }}
                className="px-4 py-2 text-text-tertiary hover:text-text-primary transition-colors text-sm"
              >
                Turn it off anyway
              </button>
              <button
                type="button"
                onClick={() => setGuiltTrip(null)}
                className="px-4 py-2 bg-action hover:bg-action/80 text-white rounded-[var(--radius-md)] transition-colors text-sm"
              >
                Fine, keep it on
              </button>
            </div>
          </div>
        </div>
      )}

      <div className="space-y-4">
        <div>
          <label className="block text-sm text-text-tertiary mb-1">
            Repository Search Directory
          </label>
          <input
            type="text"
            value={repoSearchDir}
            onChange={(e) => onRepoSearchDirChange(e.target.value)}
            placeholder="e.g., ~/src or /home/user/projects"
            className="w-full px-3 py-2 bg-input-bg text-text-primary rounded-[var(--radius-lg)] border border-input-border focus:outline-none focus:border-action/50 font-mono text-sm"
          />
          <p className="text-xs text-text-muted mt-1">Directory to search for git repositories</p>
        </div>
        <div>
          <label className="block text-sm text-text-tertiary mb-1">Git Graph Commits</label>
          <input
            type="number"
            min={10}
            max={1000}
            step={10}
            value={gitGraphCommits}
            onChange={(e) => onGitGraphCommitsChange(e.target.value)}
            className="w-32 px-3 py-2 bg-input-bg text-text-primary rounded-[var(--radius-lg)] border border-input-border focus:outline-none focus:border-action/50 font-mono text-sm"
          />
          <p className="text-xs text-text-muted mt-1">
            Number of commits to show in the git graph (10-1000)
          </p>
        </div>
        <div>
          <label className="block text-sm text-text-tertiary mb-1">My Email Addresses</label>
          <input
            type="text"
            value={myEmails}
            onChange={(e) => onMyEmailsChange(e.target.value)}
            placeholder="you@work.com, you@personal.com"
            className="w-full px-3 py-2 bg-input-bg text-text-primary rounded-[var(--radius-lg)] border border-input-border focus:outline-none focus:border-action/50 font-mono text-sm"
          />
          <p className="text-xs text-text-muted mt-1">
            Extra addresses that count as yours for the git graph&rsquo;s &ldquo;Just mine&rdquo;
            filter, on top of the repo&rsquo;s own git user.email. Comma separated.
          </p>
        </div>
        <div>
          <label className="block text-sm text-text-tertiary mb-1">Mine Lookback Commits</label>
          <input
            type="number"
            min={1}
            max={50}
            value={mineLookbackCommits}
            onChange={(e) => onMineLookbackCommitsChange(e.target.value)}
            className="w-32 px-3 py-2 bg-input-bg text-text-primary rounded-[var(--radius-lg)] border border-input-border focus:outline-none focus:border-action/50 font-mono text-sm"
          />
          <p className="text-xs text-text-muted mt-1">
            How far back a branch is searched for your commits before it stops counting as yours
            (1-50)
          </p>
        </div>
        <div>
          <label className="block text-sm text-text-tertiary mb-1">
            Ignore Branches Older Than
          </label>
          <input
            type="number"
            min={0}
            max={3650}
            value={mineMaxBranchAgeDays}
            onChange={(e) => onMineMaxBranchAgeDaysChange(e.target.value)}
            className="w-32 px-3 py-2 bg-input-bg text-text-primary rounded-[var(--radius-lg)] border border-input-border focus:outline-none focus:border-action/50 font-mono text-sm"
          />
          <p className="text-xs text-text-muted mt-1">
            Days since a branch last saw work before it drops out of &ldquo;Just mine&rdquo;.
            Abandoned branches otherwise crowd out live ones. 0 keeps them all.
          </p>
        </div>
        <div>
          <label className="block text-sm text-text-tertiary mb-1">Auto-fetch Interval</label>
          <input
            type="number"
            min={0}
            max={1440}
            value={autoFetchMinutes}
            onChange={(e) => onAutoFetchMinutesChange(e.target.value)}
            className="w-32 px-3 py-2 bg-input-bg text-text-primary rounded-[var(--radius-lg)] border border-input-border focus:outline-none focus:border-action/50 font-mono text-sm"
          />
          <p className="text-xs text-text-muted mt-1">
            Minutes between background <code>git fetch --prune</code> runs for the session
            you&rsquo;re viewing, so remote branches stay current. Backs off on failure. 0 disables.
          </p>
        </div>
        {Object.keys(agentProviders).length > 1 && (
          <div>
            <label className="block text-sm text-text-tertiary mb-1">Default Agent</label>
            <select
              value={defaultAgent}
              onChange={(e) => onDefaultAgentChange(e.target.value)}
              className="w-full px-3 py-2 bg-input-bg text-text-primary rounded-[var(--radius-lg)] border border-input-border focus:outline-none focus:border-action/50 text-sm"
            >
              {agentOptions(agentProviders, defaultAgent).map(([key, provider]) => (
                <option key={key} value={key}>
                  {provider.label}
                </option>
              ))}
            </select>
            <p className="text-xs text-text-muted mt-1">Agent used for new sessions by default</p>
          </div>
        )}
        <div>
          <label className="block text-sm text-text-tertiary mb-2">Default Tab Visibility</label>
          <div className="flex flex-wrap gap-3">
            {TAB_OPTIONS.map(([key, label]) => {
              const isEnabled = tabVisibility[key] !== false
              const enabledCount = Object.values(tabVisibility).filter(Boolean).length
              const isLastEnabled = isEnabled && enabledCount <= 1
              return (
                <label
                  key={key}
                  className={`flex items-center gap-1.5 text-sm ${isLastEnabled ? 'opacity-50' : ''}`}
                >
                  <input
                    type="checkbox"
                    checked={isEnabled}
                    disabled={isLastEnabled}
                    onChange={() =>
                      onTabVisibilityChange({ ...tabVisibility, [key]: !tabVisibility[key] })
                    }
                    className="rounded border-input-border bg-input-bg"
                  />
                  <span className="text-text-secondary">{label}</span>
                </label>
              )
            })}
          </div>
          <p className="text-xs text-text-muted mt-1">
            Tabs shown in the session detail view by default
          </p>
        </div>
        <div className="flex items-center justify-between">
          <div>
            <label className="block text-sm text-text-tertiary">
              Ctrl+V pastes in the terminal
            </label>
            <p className="text-xs text-text-muted mt-0.5">
              On, so dictation, clipboard tools and pasted pictures work. Turn it off to send a
              literal ^V instead — vim's visual-block key. Ctrl+Shift+V always pastes either way.
            </p>
          </div>
          <Toggle on={ctrlVPastes} onChange={onCtrlVPastesChange} />
        </div>
        <div className="flex items-center justify-between">
          <div>
            <label className="block text-sm text-text-tertiary">Session Navigator Dots</label>
            <p className="text-xs text-text-muted mt-0.5">
              Show session dots in the terminal header for quick switching
            </p>
          </div>
          <Toggle on={showSessionDots} onChange={onShowSessionDotsChange} />
        </div>
        <div className="flex items-center justify-between">
          <div>
            <label className="block text-sm text-text-tertiary">Detect questions (local LLM)</label>
            <p className="text-xs text-text-muted mt-0.5">
              When a session sits idle, ask your configured AI provider whether the agent is waiting
              on an answer, and flag it "Question — waiting on you". Best with a cheap local model
              (Ollama). Runs at most once per idle period.
            </p>
          </div>
          <Toggle on={questionDetectionEnabled} onChange={onQuestionDetectionEnabledChange} />
        </div>
        <div className="flex items-center justify-between">
          <div>
            <label className="block text-sm text-text-tertiary">Notify while away</label>
            <p className="text-xs text-text-muted mt-0.5">
              System notification when a session needs attention. Fires only while the app is open
              in the background — not when it is fully closed.
            </p>
            {notifyDenied && (
              <p className="text-xs text-warning mt-0.5">
                Notifications are blocked in your browser settings for this site.
              </p>
            )}
          </div>
          <Toggle on={notifyOn} onChange={(v) => void handleNotifyToggle(v)} />
        </div>
        <div>
          <label className="block text-sm text-text-tertiary">Scratch Session Max Age (days)</label>
          <p className="text-xs text-text-muted mt-0.5 mb-1">
            Auto-delete scratch sessions older than this many days. Set to 0 to disable.
          </p>
          <input
            type="number"
            min="0"
            value={scratchMaxAgeDays}
            onChange={(e) => onScratchMaxAgeDaysChange(e.target.value)}
            className="w-24 px-2 py-1 text-sm bg-bg-base border border-border-default rounded-[var(--radius-lg)] focus:border-action/50 focus:outline-none"
          />
        </div>
        <div className="flex items-center justify-between">
          <div>
            <label className="block text-sm text-text-tertiary">Anonymous Usage Statistics</label>
            <p className="text-xs text-text-muted mt-0.5">
              Help improve Lumbergh by sending anonymous usage data.{' '}
              <a
                href="https://app.lumbergh.dev/privacy"
                target="_blank"
                rel="noopener noreferrer"
                className="text-action hover:text-action/80"
              >
                What we collect
              </a>
            </p>
          </div>
          <Toggle
            on={telemetryConsent}
            onChange={(on) => {
              if (!on) {
                setGuiltTrip(TELEMETRY_QUOTES[Math.floor(Math.random() * TELEMETRY_QUOTES.length)])
              } else {
                onTelemetryConsentChange(true)
              }
            }}
          />
        </div>
      </div>
    </>
  )
}
