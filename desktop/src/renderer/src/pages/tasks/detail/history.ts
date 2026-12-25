// A task's stored transcript as the task page shows it: rounds of the user's
// follow-ups, the Agent's replies and the approvals asked along the way.
// The message conversion mirrors store/chatStore.ts so a reply reads the same
// here as in a chat.
import apiClient from '../../../api/client'
import { handoffPayload } from '../../../lib/handoff'
import type { Attachment, ChatMessage, HistoryMessage, MessageStep } from '../../../types'
import type { BoardApproval, BoardTaskDetail, TaskPerson, TaskReply } from '../../../taskTypes'
import { isActiveStatus } from '../taskFormat'

// A decision's line in the transcript (agent/task/approval.py, and the
// "已通过审批 #N" of earlier versions); the approval entry already says it,
// so the line itself is not shown again.
const DECISION_LINE = /^(?:(?:已通过|已驳回)(?:审批)? ?|(?:Approved|Rejected) )#\d+/

/** What the user wrote, without the lines that only record a decision. */
export function userText(text?: string): string {
  return String(text || '')
    .split(/\n{2,}/)
    .filter((p) => !DECISION_LINE.test(p.trim()))
    .join('\n\n')
    .trim()
}

function stripCancelMarker(text: string): string {
  if (!text) return text
  return text
    .replace(/_\(Cancelled by user\)_/g, '')
    .replace(/_\(Cancelled\)_/g, '')
    .trim()
}

function hasCancelMarker(text: string): boolean {
  return /_\(Cancelled(?: by user)?\)_/.test(text || '')
}

/** Media a `send` tool call delivered, recovered from its stored result. */
function attachmentsFromSteps(steps: MessageStep[]): Attachment[] {
  const out: Attachment[] = []
  for (const s of steps) {
    if (s.type !== 'tool' || !s.result) continue
    let payload: Record<string, unknown>
    try {
      payload = typeof s.result === 'string' ? JSON.parse(s.result) : (s.result as unknown as Record<string, unknown>)
    } catch {
      continue
    }
    if (!payload || payload.type !== 'file_to_send') continue
    const rawPath = (payload.path as string) || ''
    const url = (payload.url as string) || ''
    if (!rawPath && !url) continue
    const isHttp = (v: string) => /^https?:\/\//i.test(v)
    const isRemote = !rawPath || isHttp(rawPath)
    const previewUrl = !isRemote ? apiClient.getServeFileUrl(rawPath) : isHttp(url) ? url : rawPath
    const kind = (payload.file_type as string) || 'file'
    out.push({
      file_path: previewUrl,
      file_name: (payload.file_name as string) || 'file',
      file_type: kind === 'image' ? 'image' : kind === 'video' ? 'video' : 'file',
      preview_url: previewUrl,
      abs_path: isRemote ? undefined : rawPath,
    })
  }
  return out
}

function historyToMessage(m: HistoryMessage): ChatMessage {
  const cancelled = hasCancelMarker(m.content)
  const answer = stripCancelMarker(m.content || '')
  const unanswered = !!m.run_state || (cancelled && !answer)
  const raw = (m.steps || []).filter(
    (s) => !(s.type === 'content' && hasCancelMarker(s.content || '') && !stripCancelMarker(s.content || ''))
  )
  // The final answer is also stored as the last content step.
  let lastContentIdx = -1
  for (let i = raw.length - 1; i >= 0 && !unanswered; i--) {
    if (raw[i].type === 'content') {
      lastContentIdx = i
      break
    }
  }
  const steps = raw.filter((_, i) => i !== lastContentIdx).map((s) => ({ ...s }))
  const content = unanswered
    ? ''
    : answer || (lastContentIdx >= 0 ? stripCancelMarker(raw[lastContentIdx].content || '') : '')
  const artifacts = m.artifacts || []
  const carded = new Set(artifacts.map((a) => a.abs_path))
  const attachments = attachmentsFromSteps(raw).filter((a) => !a.abs_path || !carded.has(a.abs_path))
  return {
    id: '',
    role: 'assistant',
    content,
    timestamp: m.created_at,
    steps,
    reasoning: m.reasoning,
    kind: m.kind,
    extras: m.extras,
    botSeq: m._seq,
    usage: m.usage,
    isCancelled: cancelled || undefined,
    runState: m.run_state,
    attachments: attachments.length ? attachments : undefined,
    artifacts: artifacts.length ? artifacts : undefined,
  }
}

/** A peer is the teammate a hand-off went to, answering in its own entry. */
export interface ReplyPart {
  msg: ChatMessage
  peer: { id: string; name: string } | null
}

/**
 * One stored reply as the entries it was watched as: a hand-off splits the
 * turn into what the Agent did up to it, the teammate's answer, and the rest.
 */
function splitReply(m: HistoryMessage): ReplyPart[] {
  const steps = m.steps || []
  if (!steps.some(handoffPayload)) return [{ msg: historyToMessage(m), peer: null }]
  const out: ReplyPart[] = []
  let pending: MessageStep[] = []
  for (const step of steps) {
    pending.push(step)
    const payload = handoffPayload(step)
    if (!payload) continue
    out.push({
      msg: historyToMessage({ ...m, steps: pending, content: '', artifacts: undefined, extras: undefined, run_state: undefined }),
      peer: null,
    })
    out.push({
      msg: { id: '', role: 'assistant', content: payload.content, timestamp: m.created_at, steps: [] },
      peer: { id: payload.agent_id, name: payload.agent_name },
    })
    pending = []
  }
  if (pending.length || (m.content || '').trim() || m.run_state) {
    out.push({ msg: historyToMessage({ ...m, steps: pending }), peer: null })
  }
  return out
}

export interface AgentEntry {
  kind: 'agent'
  key: string
  msg: ChatMessage
  peer: ReplyPart['peer']
  roundNo: number
  /** The run still going in this entry, read from the store. */
  live?: boolean
  result?: boolean
}

export type TranscriptEntry =
  | { kind: 'user'; key: string; text: string; at: number; queued?: boolean; by?: TaskPerson }
  | AgentEntry
  | { kind: 'approval'; key: string; approval: BoardApproval }

export interface Transcript {
  task: BoardTaskDetail
  entries: TranscriptEntry[]
  /** Key of the entry a live stream continues, if one is running. */
  liveKey: string | null
  rounds: number
  lastUserText: string
  /** The run is going and has no entry yet: the Agent's face with dots. */
  pending: boolean
}

interface Round {
  start: number
  user: string
  userAt: number
  replies: HistoryMessage[]
  approvals: BoardApproval[]
}

export interface SentReply {
  taskId: number
  text: string
  at: number
}

// How much of `text` this reply is, from its start; 0 when it is not there.
function replyLength(text: string, reply: TaskReply): number {
  const said = userText(reply.text)
  if (!said) return 0
  const found = [said, `${reply.by.name}: ${said}`].find((s) => text === s || text.startsWith(`${s}\n\n`))
  return found ? found.length : 0
}

/** What was sent, one entry per person: follow-ups that arrive together reach
 *  the Agent as one message. `replies` is used up as they are found. */
function userEntries(key: string, text: string, at: number, replies: TaskReply[], queued?: boolean): TranscriptEntry[] {
  const out: TranscriptEntry[] = []
  let rest = text
  while (rest) {
    const i = replies.findIndex((r) => replyLength(rest, r) > 0)
    if (i < 0) break
    const [reply] = replies.splice(i, 1)
    out.push({
      kind: 'user', key: `${key}:${out.length}`, text: userText(reply.text), at: reply.created_at, queued, by: reply.by,
    })
    rest = rest.slice(replyLength(rest, reply)).trim()
  }
  if (rest) out.push({ kind: 'user', key, text: rest, at, queued })
  return out
}

/**
 * Lay out the transcript. `sent` is a follow-up just sent that neither the
 * history nor the task carries yet; returns whether it is now accounted for.
 * `halted` means the user stopped the live reply: it reads as cancelled, not live.
 */
export function buildTranscript(
  task: BoardTaskDetail,
  history: HistoryMessage[],
  approvals: BoardApproval[],
  sent: SentReply | null,
  halted = false
): { transcript: Transcript; sentSeen: boolean } {
  let messages = history
  // A schedule keeps one session across its firings; show this one's.
  if (!/^task_\d+$/.test(task.session_id || '')) {
    const since = (task.created_at || 0) - 2
    messages = messages.filter((m) => (m.created_at || 0) >= since)
  }

  // Rounds start at each user message; the first one is the task's own brief,
  // which the description above already shows.
  const rounds: Round[] = []
  let round: Round | null = null
  let lastUserText = ''
  for (const msg of messages) {
    if (msg.role === 'user') {
      lastUserText = userText(msg.display || msg.content)
      round = {
        start: msg.created_at || 0,
        user: rounds.length ? lastUserText : '',
        userAt: msg.created_at || 0,
        replies: [],
        approvals: [],
      }
      rounds.push(round)
      continue
    }
    if (!round) {
      round = { start: 0, user: '', userAt: 0, replies: [], approvals: [] }
      rounds.push(round)
    }
    const hasSteps = !!msg.steps && msg.steps.length > 0
    if (!(msg.content && msg.content.trim()) && !hasSteps && !msg.run_state) continue
    round.replies.push(msg)
  }
  if (!rounds.length) rounds.push({ start: 0, user: '', userAt: 0, replies: [], approvals: [] })
  for (const appr of approvals) {
    let at = 0
    rounds.forEach((r, i) => {
      if (r.start <= (appr.created_at || 0) + 1) at = i
    })
    rounds[at].approvals.push(appr)
  }

  const entries: TranscriptEntry[] = []
  const replies = (task.replies || []).slice()
  let liveKey: string | null = null
  let lastReply: AgentEntry | null = null
  let lastShownUser = ''
  for (let ri = 0; ri < rounds.length; ri++) {
    const r = rounds[ri]
    if (r.user && r.user !== lastShownUser) {
      entries.push(...userEntries(`u:${ri}`, r.user, r.userAt, replies))
      lastShownUser = r.user
    }
    for (const msg of r.replies) {
      const parts = splitReply(msg)
      for (let i = 0; i < parts.length; i++) {
        const part = parts[i]
        const key = `${task.id}:${ri}:${msg._seq ?? msg.created_at}:${i}`
        const entry: AgentEntry = {
          kind: 'agent',
          key,
          msg: { ...part.msg, id: key },
          peer: part.peer,
          roundNo: rounds.length > 1 ? ri + 1 : 0,
        }
        if (msg.run_state === 'running' && i === parts.length - 1 && !part.peer) {
          if (halted) {
            entry.msg = { ...entry.msg, runState: undefined, isCancelled: true }
          } else {
            entry.live = true
            liveKey = key
          }
        }
        if (!part.peer) lastReply = entry
        entries.push(entry)
      }
    }
    for (const approval of r.approvals) entries.push({ kind: 'approval', key: `a:${approval.id}`, approval })
  }

  // Input still waiting for a round. The task is read just before its
  // history, so a round that took it in between already shows it.
  const pendingText = userText(task.pending_display)
  let sentSeen = false
  let shownSent = sent && sent.taskId === task.id ? sent : null
  if (shownSent && lastUserText.includes(shownSent.text)) {
    shownSent = null
    sentSeen = true
  }
  if (pendingText && pendingText !== lastShownUser && pendingText !== lastUserText) {
    entries.push(...userEntries('pending-input', pendingText, Date.now() / 1000, replies, true))
  } else if (shownSent) {
    entries.push({ kind: 'user', key: 'sent-input', text: shownSent.text, at: shownSent.at, by: task.me })
  }
  if (task.status === 'done' && lastReply) lastReply.result = true

  const going = isActiveStatus(task.status) && !halted
  return {
    transcript: {
      task,
      entries,
      liveKey,
      rounds: rounds.length,
      lastUserText,
      pending: going && !liveKey,
    },
    sentSeen,
  }
}
