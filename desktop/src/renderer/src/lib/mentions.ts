import type { AgentBadge } from '../types'

// Mirrors _SEPARATORS and _CHAIN_SEPARATORS in agent/team_addressing.py.
const MENTION_BOUNDARY = '(?=[\\s,，:：、。！？；!?;]|$)'
const MENTION_CHAIN_SEP = /^[\s,，、;；]+/

export interface AddressedMention {
  agent: AgentBadge
  start: number
  end: number
}

/**
 * Every leading `@mention` that hands a message to a teammate, with its span
 * in `text`. Mirrors the server's rule in agent/team_addressing.py: leading
 * mentions only (separated by whitespace, commas, enumeration commas, or
 * semicolons), matched by display name or id, longest label first so a name
 * containing another name still resolves to the one written.
 */
export function leadingMentions(text: string, roster: AgentBadge[]): AddressedMention[] {
  const raw = text || ''
  const stripped = raw.replace(/^\s+/, '')
  if (!stripped.startsWith('@') || roster.length < 2) return []
  const labels: Array<[string, AgentBadge]> = []
  for (const a of roster) {
    for (const label of [a.name, a.id]) {
      if (label) labels.push([String(label), a])
    }
  }
  labels.sort((x, y) => y[0].length - x[0].length)
  const patterns: Array<[RegExp, AgentBadge]> = labels.map(([label, agent]) => [
    new RegExp(`^@${label.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')}${MENTION_BOUNDARY}`, 'i'),
    agent,
  ])

  let pos = raw.length - stripped.length
  const results: AddressedMention[] = []
  while (pos < raw.length && raw[pos] === '@') {
    const rest = raw.slice(pos)
    let hit: AddressedMention | null = null
    for (const [re, agent] of patterns) {
      const match = rest.match(re)
      if (match) {
        hit = { agent, start: pos, end: pos + match[0].length }
        break
      }
    }
    if (!hit) break
    results.push(hit)
    pos = hit.end
    const sep = raw.slice(pos).match(MENTION_CHAIN_SEP)
    if (!sep) break
    pos += sep[0].length
  }
  return results
}

/**
 * The first leading mention that hands a message to a teammate, and where it
 * sits in `text`, or null for nobody.
 */
export function leadingMention(text: string, roster: AgentBadge[]): AddressedMention | null {
  const mentions = leadingMentions(text, roster)
  return mentions.length ? mentions[0] : null
}
