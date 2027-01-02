/** The sender name of a review run's hand-back: a send from "rev:<run_id>". */
export const RUN_SENDER = 'rev:'

export function runIdOf(from: string | null | undefined): string | null {
  return from?.startsWith(RUN_SENDER) ? from.slice(RUN_SENDER.length) || null : null
}
