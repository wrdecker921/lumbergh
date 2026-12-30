// The backend's agentProviders lists only the providers this machine may
// launch, but a stored agent (defaultAgent, Bill's harness, a session's own
// provider) can be one that is switched off here — e.g. settings restored from
// another machine. A <select> with no matching option silently shows its first
// entry, so the page would claim Claude while the stored value stays gated.
// These options always include the current value, labelled as off, so the
// picker tells the truth and changing away from it fires a real change event.

export function agentOptions(
  providers: Record<string, { label: string }>,
  current: string | null | undefined
): [string, { label: string }][] {
  const entries: [string, { label: string }][] = Object.entries(providers)
  if (current && !(current in providers)) {
    entries.push([current, { label: `${current} (off on this machine)` }])
  }
  return entries
}
