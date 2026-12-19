/** The kinds the server accepts; it checks the content again, so this only spares a
 * round trip. */
export const IMAGE_TYPES = ['image/png', 'image/jpeg', 'image/webp']
export const MAX_IMAGES = 5
export const MAX_BYTES = 10 * 1024 * 1024

/** Pictures from a paste, a drop or the picker: images only, within the limits. */
export function pickImages(
  have: File[],
  incoming: Iterable<File>
): { files: File[]; problem: string | null } {
  const files = [...have]
  let problem: string | null = null
  for (const f of incoming) {
    if (!IMAGE_TYPES.includes(f.type)) problem = 'Only PNG, JPEG or WebP pictures.'
    else if (f.size > MAX_BYTES) problem = 'A picture is over 10 MB.'
    else if (files.length >= MAX_IMAGES) problem = `At most ${MAX_IMAGES} pictures.`
    else files.push(f)
  }
  return { files, problem }
}
