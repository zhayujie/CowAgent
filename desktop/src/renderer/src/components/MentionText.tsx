import React, { useMemo } from 'react'
import type { AgentBadge } from '../types'
import { useAgentStore, selectMultiAgent } from '../store/agentStore'
import { useSessionSettingsStore, selectSharedConversation } from '../store/sessionSettingsStore'
import { leadingMentions } from '../lib/mentions'
import AgentAvatar from './AgentAvatar'

/**
 * Renders a plain-text message with every leading `@name` it is addressed to
 * turned into an Agent chip (avatar + name), the way the web console does in
 * group chats. Only active when the open conversation is a group (more than
 * one Agent); otherwise the text is shown unchanged, so a solo chat and a
 * single-Agent install look exactly as before.
 *
 * The roster is the conversation's own (owner + members). Leading `@teammate`
 * mentions hand turns to those Agents in order, so making them read as chips
 * — not pasted ids — makes the routing obvious at a glance. Any non-leading
 * `@name` stays as typed: nobody receives it, and a chip would say otherwise.
 */
const MentionText: React.FC<{ text: string; onAccent?: boolean }> = ({ text, onAccent }) => {
  const multiAgent = useAgentStore(selectMultiAgent)
  const agents = useAgentStore((s) => s.agents)
  const activeAgentId = useAgentStore((s) => s.activeAgentId)
  const shared = useSessionSettingsStore(selectSharedConversation)
  const team = useSessionSettingsStore((s) => s.cfg?.team)

  const roster = useMemo<AgentBadge[]>(() => {
    if (!multiAgent || !shared) return []
    const owner = agents.find((a) => a.id === activeAgentId)
    const list: AgentBadge[] = owner ? [{ id: owner.id, name: owner.name || owner.id, avatar: owner.avatar }] : []
    for (const m of team?.members || []) {
      if (!list.some((a) => a.id === m.id)) list.push(m)
    }
    return list
  }, [multiAgent, shared, agents, activeAgentId, team])

  const mentions = useMemo(() => leadingMentions(text, roster), [roster, text])

  if (!mentions.length) return <>{text}</>
  const parts: React.ReactNode[] = []
  let cursor = 0
  mentions.forEach(({ agent, start, end }, idx) => {
    if (start > cursor) parts.push(text.slice(cursor, start))
    parts.push(
      <span
        key={`${agent.id}-${idx}`}
        className={`inline-flex items-center gap-1 align-middle rounded-full pl-0.5 pr-1.5 py-px font-medium ${
          onAccent ? 'bg-white/25 text-inherit' : 'bg-accent-soft text-accent'
        }`}
      >
        <AgentAvatar agent={agent} size={16} />
        <span className="whitespace-nowrap">{agent.name || agent.id}</span>
      </span>
    )
    cursor = end
  })
  if (cursor < text.length) parts.push(text.slice(cursor))
  return <>{parts}</>
}

export default MentionText
