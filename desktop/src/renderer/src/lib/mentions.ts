import type { AgentBadge } from '../types'

/**
 * The mention that hands a message to a teammate, and where it sits in `text`,
 * or null for nobody. Mirrors the server's rule in agent/team_addressing.py:
 * only a leading mention counts (naming someone mid-sentence is talking *about*
 * them), matched by display name or id, longest label first so a name
 * containing another name still resolves to the one written.
 */
export function leadingMention(
  text: string,
  roster: AgentBadge[]
): { agent: AgentBadge; start: number; end: number } | null {
  const stripped = (text || '').replace(/^\s+/, '')
  if (!stripped.startsWith('@') || roster.length < 2) return null
  const labels: Array<[string, AgentBadge]> = []
  for (const a of roster) {
    for (const label of [a.name, a.id]) {
      if (label) labels.push([String(label), a])
    }
  }
  labels.sort((x, y) => y[0].length - x[0].length)
  const start = text.length - stripped.length
  for (const [label, agent] of labels) {
    const re = new RegExp(`^@${label.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}(?=[\\s,，:：、。！？；!?;]|$)`, 'i')
    const match = stripped.match(re)
    if (match) return { agent, start, end: start + match[0].length }
  }
  return null
}
