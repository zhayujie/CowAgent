// The entries of a task's activity, hung off one thread line: the user's
// follow-ups, the Agent's replies (the chat's bubble body, trace folded under
// a toggle), and events such as approvals and how the run ended.
import React, { useState } from 'react'
import {
  Check, CheckCircle2, ChevronDown, Clock, Copy, File as FileIcon, Flag, Hand, MinusCircle, User, XCircle,
} from 'lucide-react'
import { t, tf } from '../../../i18n'
import apiClient from '../../../api/client'
import Markdown from '../../../components/Markdown'
import MessageSteps, { ReplyStatus, ThinkingStep } from '../../../components/MessageSteps'
import FileCard from '../../../components/FileCard'
import AgentAvatar from '../../../components/AgentAvatar'
import Tooltip from '../../../components/Tooltip'
import ApprovalCard from '../../../components/inbox/ApprovalCard'
import { useLightboxStore } from '../../../components/Lightbox'
import { parseAttachmentMarkers } from '../../../lib/fileKind'
import { relTime } from '../taskFormat'
import { tint } from './status'
import type { AgentProfile, Attachment, ChatMessage } from '../../../types'
import type { BoardApproval, TaskPerson } from '../../../taskTypes'

export type Speaker = Pick<AgentProfile, 'id' | 'name' | 'avatar' | 'avatar_rev'> | null

export const speakerName = (agent: Speaker): string => (agent ? agent.name || agent.id : '') || 'Agent'

/** Time of day today, else the date as well. `sec` is epoch seconds. */
function formatTime(sec: number): string {
  if (!sec) return ''
  const date = new Date(sec * 1000)
  const now = new Date()
  const time = date.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
  if (date.toDateString() === now.toDateString()) return time
  const m = String(date.getMonth() + 1).padStart(2, '0')
  const d = String(date.getDate()).padStart(2, '0')
  if (date.getFullYear() === now.getFullYear()) return `${m}-${d} ${time}`
  return `${date.getFullYear()}-${m}-${d} ${time}`
}

const ThreadLine: React.FC<{ top: string }> = ({ top }) => (
  <span aria-hidden className={`absolute left-[15px] ${top} bottom-0 w-0.5 bg-[var(--border-subtle)]`} />
)

const ItemHead: React.FC<{ who: string; what?: string; when: string; children?: React.ReactNode }> = ({
  who,
  what,
  when,
  children,
}) => (
  <div className="flex items-center gap-2 min-h-8 text-[13px]">
    <span className="font-semibold text-content">{who}</span>
    {what && <span className="text-content-secondary">{what}</span>}
    <span className="text-xs text-content-tertiary">{when}</span>
    {children}
  </div>
)

const CARD = 'mt-0.5 px-4 py-3 rounded-2xl border bg-surface text-sm leading-relaxed text-content'

const TypingDots: React.FC = () => (
  <div className="flex items-center gap-1.5 py-1">
    {[0, 0.2, 0.4].map((delay) => (
      <span key={delay} className="w-2 h-2 rounded-full bg-accent animate-pulse-dot" style={{ animationDelay: `${delay}s` }} />
    ))}
  </div>
)

const UserFiles: React.FC<{ files: Attachment[] }> = ({ files }) => {
  const openLightbox = useLightboxStore((s) => s.open)
  return (
    <div className="flex flex-wrap gap-2 mb-2">
      {files.map((att, i) => {
        if (att.file_type === 'image') {
          const url = att.preview_url ? apiClient.getFileUrl(att.preview_url) : apiClient.getServeFileUrl(att.file_path)
          return (
            <img
              key={i}
              src={url}
              alt={att.file_name}
              onClick={() => openLightbox(url)}
              className="max-w-[220px] max-h-[180px] rounded-xl object-cover border border-default cursor-zoom-in"
            />
          )
        }
        return (
          <div key={i} title={att.file_path} className="flex items-center gap-1.5 px-3 py-2 bg-surface-2 rounded-xl text-xs text-content-secondary">
            <FileIcon size={13} />
            {att.file_name}
          </div>
        )
      })}
    </div>
  )
}

/** `by` is who wrote it, where that is known; `shared` whether the instance
 *  has members, without whom it is "you". */
export const UserItem: React.FC<{
  text: string
  at: number
  queued?: boolean
  files?: Attachment[]
  by?: TaskPerson
  shared?: boolean
}> = ({
  text,
  at,
  queued,
  files,
  by,
  shared,
}) => {
  const parsed = files ? { text, attachments: files } : parseAttachmentMarkers(text)
  return (
    <div className="group/item relative flex gap-3 pb-[18px]">
      <ThreadLine top="top-9" />
      <div className="relative z-[1] w-8 h-8 shrink-0 rounded-full flex items-center justify-center bg-surface-2 text-content-tertiary">
        {by?.avatar ? (
          <img src={by.avatar} alt="" referrerPolicy="no-referrer" className="w-8 h-8 rounded-full object-cover" />
        ) : by?.name ? (
          <AgentAvatar agent={{ id: `person:${by.id}`, name: by.name }} size={32} />
        ) : (
          <User size={14} />
        )}
      </div>
      <div className="min-w-0 flex-1">
        <ItemHead who={by?.name || t(shared ? 'task_someone' : 'task_you')} what={t('task_followup')} when={formatTime(at)}>
          {queued && (
            <span className="inline-flex items-center gap-1 text-[11px] text-content-tertiary">
              <Clock size={11} />
              {t('board_reply_waiting')}
            </span>
          )}
        </ItemHead>
        <div className={`${CARD} border-default ${queued ? 'opacity-65' : ''}`}>
          {!!parsed.attachments?.length && <UserFiles files={parsed.attachments} />}
          {!!parsed.text && <Markdown content={parsed.text} />}
        </div>
      </div>
    </div>
  )
}

/** The Agent about to reply: its face and the typing dots, as in a chat. */
export const PendingItem: React.FC<{ agent: Speaker }> = ({ agent }) => (
  <div className="group/item relative flex gap-3 pb-[18px]">
    <ThreadLine top="top-9" />
    <div className="relative z-[1] shrink-0">
      <AgentAvatar agent={agent} size={32} />
    </div>
    <div className="min-w-0 flex-1">
      <ItemHead who={speakerName(agent)} when="" />
      <div className={`${CARD} border-default`}>
        <TypingDots />
      </div>
    </div>
  </div>
)

interface AgentItemProps {
  msg: ChatMessage
  speaker: Speaker
  roundNo: number
  /** The task's result: badged and outlined, and where "see the result" jumps. */
  result?: boolean
  /** Receiving the live stream right now. */
  streaming?: boolean
  /** End with the typing dots: the run goes on and nothing streams here. */
  dots?: boolean
  /** Folded or unfolded by the user; unset follows the default. */
  traceOpen?: boolean
  onToggleTrace: (open: boolean) => void
}

/**
 * A reply reads as a comment: what the Agent concluded, with how it got there
 * folded under a toggle. The body is the chat bubble's, so steps, files and
 * the live stream look the same as in a conversation.
 */
export const AgentItem: React.FC<AgentItemProps> = ({
  msg,
  speaker,
  roundNo,
  result,
  streaming,
  dots,
  traceOpen,
  onToggleTrace,
}) => {
  const [copied, setCopied] = useState(false)
  const openLightbox = useLightboxStore((s) => s.open)
  const steps = msg.steps || []
  const hasSteps = steps.length > 0
  const tools = steps.filter((s) => s.type === 'tool').length
  // With no answer of its own (stopped, cut off) the trace is all there is,
  // and watching it work is the point while it runs.
  const bare = !msg.content.trim()
  const showTrace = traceOpen ?? (!!streaming || bare)
  const hasLiveReasoning = !!(msg.reasoning && streaming)
  // A run still going says so with the dots, not a status line.
  const status = msg.runState === 'running' ? null : msg.runState || (msg.isCancelled ? 'cancelled' : null)
  const typing = dots || (streaming && !msg.content && !hasSteps && !msg.reasoning)

  const carded = new Set((msg.artifacts || []).map((a) => a.abs_path))
  const isLocalFile = (att: Attachment) => att.file_type === 'file' && !!att.abs_path
  const sentFiles = (msg.attachments || []).filter((a) => isLocalFile(a) && !carded.has(a.abs_path!))
  const sentMedia = (msg.attachments || []).filter((a) => !isLocalFile(a))

  const copy = () => {
    navigator.clipboard.writeText(msg.content)
    setCopied(true)
    setTimeout(() => setCopied(false), 1500)
  }

  const openAttachment = (att: Attachment) => {
    if (att.abs_path && window.electronAPI?.openPath && !apiClient.isRemote()) {
      window.electronAPI.openPath(att.abs_path)
      return
    }
    window.open(apiClient.getFileUrl(att.preview_url || att.file_path), '_blank')
  }

  return (
    <div id={result ? 'td-result' : undefined} className="group/item relative flex gap-3 pb-[18px] scroll-mt-4">
      <ThreadLine top="top-9" />
      <div className="relative z-[1] shrink-0">
        <AgentAvatar agent={speaker} size={32} />
      </div>
      <div className="min-w-0 flex-1">
        <ItemHead
          who={speakerName(speaker)}
          what={roundNo ? tf('task_round_n', { n: roundNo }) : ''}
          when={formatTime(msg.timestamp)}
        >
          {result && (
            <span className={`inline-flex items-center gap-1 px-2 py-px rounded-full text-[11.5px] font-medium text-success ${tint.success}`}>
              <Flag size={10} />
              {t('board_section_result')}
            </span>
          )}
          <span className="flex-1" />
          {hasSteps && (
            <button
              type="button"
              onClick={() => onToggleTrace(!showTrace)}
              className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded-md text-xs text-content-secondary hover:bg-surface-2 cursor-pointer transition-colors"
            >
              <span>{tools ? tf('task_trace_n', { n: tools }) : t('task_trace')}</span>
              <ChevronDown size={11} className={`transition-transform ${showTrace ? 'rotate-180' : ''}`} />
            </button>
          )}
          {!bare && !streaming && (
            <Tooltip label={t('board_copy')}>
              <button
                type="button"
                onClick={copy}
                className="px-1 py-0.5 text-content-disabled hover:text-content-secondary cursor-pointer transition-colors"
              >
                {copied ? <Check size={12} /> : <Copy size={12} />}
              </button>
            </Tooltip>
          )}
        </ItemHead>
        <div
          className={`${CARD} ${
            result
              ? 'border-[color:color-mix(in_srgb,var(--success)_45%,transparent)] shadow-[0_0_0_3px_color-mix(in_srgb,var(--success)_8%,transparent)]'
              : 'border-default'
          }`}
        >
          {showTrace && (hasSteps || hasLiveReasoning || status) && (
            <div className={status && !msg.content ? '' : 'mb-2.5 pb-2 border-b border-dashed border-default'}>
              {hasSteps && <MessageSteps steps={steps} />}
              {hasLiveReasoning && (
                <div className={hasSteps ? 'mt-1' : ''}>
                  <ThinkingStep content={msg.reasoning!} streaming />
                </div>
              )}
              {status && (
                <div className={hasSteps || hasLiveReasoning ? 'mt-1' : ''}>
                  <ReplyStatus kind={status} />
                </div>
              )}
            </div>
          )}

          {msg.content && <Markdown content={msg.content} />}

          {msg.artifacts && msg.artifacts.length > 0 && (
            <div className="flex flex-col items-start">
              {msg.artifacts.map((a) => (
                <FileCard key={a.abs_path || a.rel_path} meta={a} />
              ))}
            </div>
          )}
          {sentFiles.length > 0 && (
            <div className="flex flex-col items-start">
              {sentFiles.map((att) => (
                <FileCard
                  key={att.abs_path}
                  meta={{ file_name: att.file_name, rel_path: att.file_name, abs_path: att.abs_path }}
                  openLocallyIfDenied
                />
              ))}
            </div>
          )}
          {sentMedia.length > 0 && (
            <div className="flex flex-wrap gap-2 mt-2">
              {sentMedia.map((att, i) => {
                const url = apiClient.getFileUrl(att.preview_url || att.file_path)
                if (att.file_type === 'image') {
                  return (
                    <img
                      key={i}
                      src={url}
                      alt={att.file_name}
                      onClick={() => openLightbox(url)}
                      className="max-w-[320px] w-full rounded-xl border border-default cursor-zoom-in"
                    />
                  )
                }
                if (att.file_type === 'video') {
                  return <video key={i} src={url} controls className="max-w-[360px] w-full rounded-xl border border-default" />
                }
                return (
                  <button
                    key={i}
                    type="button"
                    onClick={() => openAttachment(att)}
                    className="flex items-center gap-1.5 px-3 py-2 bg-surface-2 rounded-xl text-xs text-content-secondary hover:text-content cursor-pointer"
                  >
                    <FileIcon size={13} />
                    {att.file_name}
                  </button>
                )
              })}
            </div>
          )}

          {streaming && msg.content && (
            <span className="inline-block w-[6px] h-[14px] bg-accent ml-0.5 align-middle animate-blink" />
          )}
          {typing && <TypingDots />}
          {msg.error && <div className="text-xs text-danger mt-1">{msg.error}</div>}
        </div>
      </div>
    </div>
  )
}

export type EventTone = 'running' | 'pending' | 'approved' | 'rejected' | 'expired'

const EVENT_TONE: Record<EventTone, string> = {
  running: `${tint.info} text-info`,
  pending: `${tint.warning} text-warning`,
  approved: `${tint.success} text-success`,
  rejected: 'bg-danger-soft text-danger',
  expired: 'bg-surface-2 text-content-tertiary',
}

/** Events (approvals, the end of a run) are slimmer than comments. */
export const EventItem: React.FC<{
  icon: React.ReactNode
  tone: EventTone
  line: React.ReactNode
  when: number
  children?: React.ReactNode
}> = ({ icon, tone, line, when, children }) => (
  <div className="group/item relative flex gap-3 pb-[18px]">
    <ThreadLine top="top-[30px]" />
    <div className="relative z-[1] w-8 h-[26px] shrink-0 flex items-center justify-center">
      <span className={`w-6 h-6 rounded-full flex items-center justify-center ${EVENT_TONE[tone]}`}>{icon}</span>
    </div>
    <div className="min-w-0 flex-1">
      <div className="flex items-center flex-wrap gap-1.5 min-h-[26px] text-[13px] text-content-secondary">
        {line}
        <span className="text-xs text-content-tertiary">{relTime(when)}</span>
      </div>
      {children}
    </div>
  </div>
)

const OUTCOME: Record<string, { tone: EventTone; Icon: typeof CheckCircle2; color: string; label: string }> = {
  approved: { tone: 'approved', Icon: CheckCircle2, color: 'text-success', label: 'approval_state_approved' },
  rejected: { tone: 'rejected', Icon: XCircle, color: 'text-danger', label: 'approval_state_rejected' },
  expired: { tone: 'expired', Icon: MinusCircle, color: 'text-content-tertiary', label: 'approval_state_expired' },
}

function viaLabel(via: string): string {
  if (!via) return ''
  const key = `task_via_${via}`
  const text = t(key)
  return text === key ? via : text
}

/** An approval where it happened: what was asked and, once decided, the answer. */
export const ApprovalItem: React.FC<{
  approval: BoardApproval
  agent: Speaker
  onDecided: () => void
}> = ({ approval, agent, onDecided }) => {
  const line = (
    <>
      <b className="font-semibold text-content">{speakerName(agent)}</b>
      <span>{t('task_event_asked')}</span>
      <span className="font-mono text-xs">#{approval.id}</span>
    </>
  )
  if (approval.status === 'pending') {
    return (
      <EventItem icon={<Hand size={11} />} tone="pending" line={line} when={approval.created_at}>
        <div className="mt-1 scroll-mt-4" data-pending-approval="1">
          <ApprovalCard approval={approval} onDecided={onDecided} />
        </div>
      </EventItem>
    )
  }
  const outcome = OUTCOME[approval.status] || OUTCOME.expired
  const parts = [
    t(outcome.label),
    approval.choice || '',
    viaLabel(approval.decided_via),
    approval.decided_at ? relTime(approval.decided_at) : '',
  ].filter(Boolean)
  return (
    <EventItem icon={<Hand size={11} />} tone={outcome.tone} line={line} when={approval.created_at}>
      <div className="mt-1 px-3 py-2.5 rounded-[10px] border border-default bg-surface text-[13px]">
        <div className="font-medium text-content">{approval.label}</div>
        {approval.summary && (
          <div className="mt-1.5 max-h-60 overflow-y-auto [&_.msg-content]:text-[13px] [&_.msg-content]:text-content-secondary">
            <Markdown content={approval.summary} />
          </div>
        )}
        <div className={`flex items-center gap-1.5 mt-2 text-xs font-medium ${outcome.color}`}>
          <outcome.Icon size={12} />
          {parts.join(' · ')}
        </div>
        {approval.decision_note && (
          <div className="mt-1 text-[12.5px] text-content-secondary whitespace-pre-wrap break-words">
            {approval.decision_note}
          </div>
        )}
      </div>
    </EventItem>
  )
}
