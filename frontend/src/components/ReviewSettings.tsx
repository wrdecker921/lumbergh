import type { Brand, ReviewSettingsState, Settings } from '../hooks/useReviewSettings'

const SELECT =
  'px-2 py-1 bg-input-bg text-text-primary text-sm rounded-[var(--radius-md)] border border-input-border focus:outline-none focus:border-action/50'

const capital = (s: string) => s.charAt(0).toUpperCase() + s.slice(1)

function ReviewerRow({
  label,
  hint,
  brands,
  brand,
  model,
  onBrand,
  onModel,
}: {
  label: string
  hint?: string
  brands: Brand[]
  brand: string
  model: string | null
  onBrand: (name: string) => void
  onModel: (model: string) => void
}) {
  const picked = brands.find((b) => b.name === brand)
  const shown = model ?? picked?.default_model ?? ''
  return (
    <div>
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-xs text-text-tertiary w-28">{label}</span>
        <select
          aria-label={`${label} brand`}
          value={brand}
          onChange={(e) => onBrand(e.target.value)}
          className={`${SELECT} w-28`}
        >
          {brands.map((b) => (
            <option key={b.name} value={b.name} disabled={!!b.blocked}>
              {b.label}
              {b.blocked ? ` (${b.blocked})` : ''}
            </option>
          ))}
        </select>
        <select
          aria-label={`${label} model`}
          value={shown}
          onChange={(e) => onModel(e.target.value)}
          className={SELECT}
        >
          {shown === '' && <option value="">Its own</option>}
          {picked?.models.map((m) => (
            <option key={m} value={m}>
              {capital(m)}
            </option>
          ))}
        </select>
      </div>
      {hint && <p className="text-xs text-text-muted mt-0.5">{hint}</p>}
    </div>
  )
}

/** The Review section of a session's create and edit dialogs. */
export default function ReviewSettings({
  review: { info, settings, change },
}: {
  review: ReviewSettingsState
}) {
  if (!info || !settings) return null
  return (
    <details data-testid="review-settings">
      <summary className="text-sm text-text-tertiary cursor-pointer">
        Review{' '}
        <span className="text-text-muted">
          (loop {settings.loop ? 'on' : 'off'}
          {info.repo ? `, for every session of ${info.repo.split('/').pop()}` : ''})
        </span>
      </summary>
      {!info.usable && (
        <p className="text-xs text-danger mt-2">
          The settings file can&rsquo;t be read, so nothing can be changed here until it is fixed.
        </p>
      )}
      <fieldset disabled={!info.usable} className="mt-2 ml-1 space-y-2 disabled:opacity-50">
        <label className="flex items-center gap-2 text-sm text-text-secondary">
          <input
            type="checkbox"
            checked={settings.loop}
            onChange={(e) => change({ loop: e.target.checked })}
            className="rounded border-input-border bg-input-bg"
          />
          Review loop: work said to be done is reviewed by itself
        </label>
        <ReviewerRow
          label="Loop reviewer"
          brands={info.brands.reviewer}
          brand={settings.reviewer}
          model={settings.model}
          onBrand={(reviewer) => change({ reviewer, model: null })}
          onModel={(model) => change({ model })}
        />
        <ReviewerRow
          label="Final reviewer"
          hint="Used when Lumbergh itself ships. Other repos have no final review yet."
          brands={info.brands.final_reviewer}
          brand={settings.final_reviewer}
          model={settings.final_model}
          onBrand={(final_reviewer) => change({ final_reviewer })}
          onModel={(final_model) => change({ final_model })}
        />
        <label className="flex items-center gap-2 text-xs text-text-tertiary">
          <span className="w-28">Rounds before you</span>
          <select
            value={settings.rounds}
            onChange={(e) => change({ rounds: Number(e.target.value) })}
            className={SELECT}
          >
            {Array.from({ length: info.max_rounds }, (_, i) => i + 1).map((n) => (
              <option key={n} value={n}>
                {n}
              </option>
            ))}
          </select>
        </label>
        <label className="flex items-center gap-2 text-sm text-text-secondary">
          <input
            type="checkbox"
            checked={settings.checks}
            onChange={(e) => change({ checks: e.target.checked })}
            className="rounded border-input-border bg-input-bg"
          />
          Run tests and lint first
        </label>
        <div>
          <label className="flex items-center gap-2 text-xs text-text-tertiary">
            <span className="w-28">Finish line</span>
            <select
              value={settings.finish}
              onChange={(e) => change({ finish: e.target.value as Settings['finish'] })}
              className={SELECT}
            >
              <option value="pr">PR</option>
              <option value="direct">Direct</option>
            </select>
          </label>
          <p className="text-xs text-text-muted mt-0.5">Kept for later: nothing acts on it yet.</p>
        </div>
      </fieldset>
    </details>
  )
}
