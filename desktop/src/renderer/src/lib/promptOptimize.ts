// "Optimize prompt": what is sent to /api/prompt/optimize and how its answer
// goes back into the composer.
import type { AgentBadge, ChatMessage } from '../types'
import { leadingMentions } from './mentions'

export interface PromptContextMessage {
  role: string
  content: string
}

// The backend reads no more than this either.
const CONTEXT_MESSAGES = 6
const CONTEXT_CHARS = 200

/** The latest messages the Agent still remembers, to resolve words like "it". */
export function promptContext(messages: ChatMessage[]): PromptContextMessage[] {
  // An unlabelled divider marks a cleared context; a compacted one has a label.
  const cleared = messages.map((m) => m.kind === 'divider' && !m.content).lastIndexOf(true)
  return messages
    .slice(cleared + 1)
    .filter((m) => !m.kind)
    .map((m) => ({ role: m.role, content: (m.display ?? m.content ?? '').trim().slice(0, CONTEXT_CHARS) }))
    .filter((m) => m.content)
    .slice(-CONTEXT_MESSAGES)
}

/** A slash command such as "/steer be brief", but not a path like "/etc/hosts". */
export function isSlashCommand(text: string): boolean {
  return /^\s*\/[\w-]+(\s|$)/.test(text)
}

/**
 * Split off the leading @mentions, which route the message in a group chat and
 * must survive the rewrite. `address + body` is always `text`.
 */
export function splitAddress(text: string, roster: AgentBadge[]): { address: string; body: string } {
  const last = leadingMentions(text, roster).pop()
  if (!last) return { address: '', body: text }
  const separator = text.slice(last.end).match(/^[\s,，:：、。！？；!?;]*/)?.[0] ?? ''
  const end = last.end + separator.length
  return { address: text.slice(0, end), body: text.slice(end) }
}
