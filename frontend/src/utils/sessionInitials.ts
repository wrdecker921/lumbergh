/** Two-letter bubble label: first letters of the first two dash-separated parts,
 * else of a camelCase pair, else the first two characters. */
export function initialsFor(label: string) {
  if (label.includes('-')) {
    const parts = label.split('-')
    return (parts[0][0] + parts[1][0]).toUpperCase()
  }
  const camelMatch = label.match(/^(.).*?([A-Z])/)
  if (camelMatch) {
    return (camelMatch[1] + camelMatch[2]).toUpperCase()
  }
  return label.slice(0, 2).toUpperCase()
}
