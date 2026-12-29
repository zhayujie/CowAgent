// The addresses handed to the system to open: web pages and mail.
const EXTERNAL_PROTOCOLS = new Set(['http:', 'https:', 'mailto:'])

export function isExternalUrl(url: string | undefined): boolean {
  try {
    return EXTERNAL_PROTOCOLS.has(new URL(url ?? '').protocol)
  } catch {
    return false
  }
}
