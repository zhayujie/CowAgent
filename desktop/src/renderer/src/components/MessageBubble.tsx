import React, { useEffect, useState } from 'react'
import {
  Copy,
  Check,
  ChartColumn,
  RefreshCw,
  Trash2,
  File as FileIcon,
  Folder,
  Sprout,
  Volume2,
  Square,
  Loader2,
} from 'lucide-react'
import type { Attachment, ChatMessage, MessageUsage } from '../types'
import { t, tf } from '../i18n'
import apiClient from '../api/client'
import { useWorkspaceStore } from '../store/workspaceStore'
import Markdown from './Markdown'
import MentionText from './MentionText'
import MessageSteps, { ReplyStatus, ThinkingStep } from './MessageSteps'
import FileCard from './FileCard'
import ScheduleCard from './ScheduleCard'
import { scheduleLinksOf } from '../lib/scheduleLink'
import TaskLinkCard from './TaskLinkCard'
import { taskLinksOf } from '../lib/taskLink'
import { useLightboxStore } from './Lightbox'
import AgentAvatar from './AgentAvatar'
import VoicePill from './VoicePill'
import Tooltip from './Tooltip'
import { useAgentStore } from '../store/agentStore'
import { useSessionSettingsStore, selectSharedConversation } from '../store/sessionSettingsStore'
import { useSessionStore } from '../store/sessionStore'
import { isTtsReady, playSpeech, speechUrlOf, stopSpeech, useSpeechPlaying } from '../lib/speech'
import { product } from '@product'

interface MessageBubbleProps {
  message: ChatMessage
  onRegenerate?: (id: string) => void
  onEdit?: (id: string) => void
  onDelete?: (msg: ChatMessage) => void
  /** Fired when an inline image/video finishes loading, so the parent can
   *  re-scroll to the bottom (async media changes bubble height after mount). */
  onMediaLoad?: () => void
  /** Seq of the question opening this turn, for the file cards it shows. */
  turnSeq?: number | null
  /** Current UI language. Unused in the body: the bubble is memoized, and `t()`
   *  reads a module global, so this prop is what makes a language switch
   *  re-render it. */
  lang?: string
}

function fmtTime(ts: number): string {
  if (!ts) return ''
  const d = new Date(ts * 1000)
  return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
}

const HoverAction: React.FC<{ onClick: () => void; title: string; danger?: boolean; children: React.ReactNode }> = ({
  onClick,
  title,
  danger,
  children,
}) => (
  <Tooltip label={title}>
    <button
      onClick={onClick}
      className={`inline-flex items-center justify-center w-7 h-7 rounded-md cursor-pointer transition-colors text-content-tertiary ${
        danger ? 'hover:text-danger hover:bg-danger-soft' : 'hover:text-content hover:bg-surface-2'
      }`}
    >
      {children}
    </button>
  </Tooltip>
)

/** One-line summary of a reply's provider usage, or '' when there is none. */
function usageLabel(usage?: MessageUsage): string {
  if (!usage) return ''
  const n = (v?: number) => Math.max(0, Number(v) || 0)
  const input = n(usage.prompt_tokens)
  const output = n(usage.completion_tokens)
  const total = n(usage.total_tokens) || input + output
  if (!total) return ''
  const cached = n(usage.prompt_cache_hit_tokens)
  const calls = n(usage.calls)
  const parts = [
    `${t('msg_usage_total')} ${total.toLocaleString()}`,
    `${t('msg_usage_in')} ${input.toLocaleString()}`,
    `${t('msg_usage_out')} ${output.toLocaleString()}`,
  ]
  if (cached && input) parts.push(`${t('msg_usage_cached')} ${Math.round((cached * 100) / input)}%`)
  if (calls > 1) parts.push(tf('msg_usage_calls', { n: calls }))
  return parts.join(' · ')
}

const MessageBubble: React.FC<MessageBubbleProps> = ({
  message,
  onRegenerate,
  onEdit,
  onDelete,
  onMediaLoad,
  turnSeq = null,
}) => {
  const isUser = message.role === 'user'
  const [copied, setCopied] = useState(false)
  const preview = useWorkspaceStore((s) => s.preview)
  const openLightbox = useLightboxStore((s) => s.open)
  // Show the speaking Agent's own face on assistant bubbles. A teammate's turn
  // is tagged with its author (`extras.agent_id`); untagged replies are the
  // conversation owner's, and the owner is always the active Agent (opening a
  // chat activates its owner; switching Agents on a chat that has messages
  // starts a new one), so falling back to it never rewrites who spoke in past
  // turns. An Agent with no face of its own falls back to the brand one, which
  // is what a lone default Agent has always worn.
  const activeAgentId = useAgentStore((s) => s.activeAgentId)
  const speakerId = (message.extras?.agent_id as string) || activeAgentId
  // Subscribed rather than read once: a memoized bubble only re-renders on
  // its own changes, so an edited name or avatar must reach it directly.
  const speaker = useAgentStore((s) => (speakerId ? s.agents.find((a) => a.id === speakerId) : undefined))
  // In a group conversation several Agents answer, so each reply is labelled
  // with its speaker's name (as in the web console). A solo chat keeps the
  // plain bubble — the face alone says who it is.
  const shared = useSessionSettingsStore(selectSharedConversation)
  const speakerName = shared && speaker ? speaker.name || speaker.id : ''

  const copy = () => {
    navigator.clipboard.writeText(message.content)
    setCopied(true)
    setTimeout(() => setCopied(false), 1800)
  }

  const sessionId = useSessionStore((s) => s.activeId)
  const playing = useSpeechPlaying(message.id)
  const [speechUrl, setSpeechUrl] = useState('')
  const [speechBusy, setSpeechBusy] = useState(false)
  const [speechFailed, setSpeechFailed] = useState(false)
  const [ttsReady, setTtsReady] = useState(false)
  const storedSpeechUrl = speechUrlOf(message.extras)
  const canSpeak = !isUser && !message.isStreaming && !!message.content.trim()
  useEffect(() => {
    if (!canSpeak || storedSpeechUrl) return
    let live = true
    isTtsReady().then((ready) => live && setTtsReady(ready))
    return () => {
      live = false
    }
  }, [canSpeak, storedSpeechUrl])

  const speechLoading = speechBusy || !!message.speechPending

  // A read-aloud adds the voice pill, making the bubble taller.
  useEffect(() => {
    if (speechUrl) onMediaLoad?.()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [speechUrl])

  const speak = async () => {
    if (playing) {
      stopSpeech()
      return
    }
    if (speechLoading) return
    let url = storedSpeechUrl || speechUrl
    if (!url) {
      setSpeechBusy(true)
      try {
        const res = await apiClient.voiceTts(message.content, sessionId || undefined, message.botSeq)
        if (res.status === 'success' && res.audio_url) {
          url = res.audio_url
          setSpeechUrl(url)
        }
      } catch {
        /* reported below */
      } finally {
        setSpeechBusy(false)
      }
    }
    if (!url) {
      setSpeechFailed(true)
      setTimeout(() => setSpeechFailed(false), 2500)
      return
    }
    playSpeech(message.id, url)
  }

  // Open a sent file: prefer the local path via Electron (Finder / default
  // app); fall back to the served URL in a browser when unavailable.
  const openAttachment = (att: { abs_path?: string; preview_url?: string; file_path: string }) => {
    if (att.abs_path && window.electronAPI?.openPath && !apiClient.isRemote()) {
      window.electronAPI.openPath(att.abs_path)
      return
    }
    window.open(apiClient.getFileUrl(att.preview_url || att.file_path), '_blank')
  }

  if (isUser) {
    return (
      <div className="group flex flex-col items-end px-4 sm:px-6 py-2">
        {message.attachments && message.attachments.length > 0 && (
          <div className="flex flex-wrap gap-2 mb-1.5 justify-end max-w-[75%]">
            {message.attachments.map((att, i) => {
              if (att.file_type === 'image' && (att.preview_url || att.file_path)) {
                // History replay recovers attachments from prompt markers,
                // which carry only the local file_path — serve it via /api/file.
                const url = att.preview_url
                  ? apiClient.getFileUrl(att.preview_url)
                  : apiClient.getServeFileUrl(att.file_path)
                return (
                  <img
                    key={i}
                    src={url}
                    alt={att.file_name}
                    onClick={() => openLightbox(url)}
                    className="max-w-[260px] max-h-[220px] rounded-xl object-cover border border-default cursor-zoom-in"
                  />
                )
              }
              if (att.file_type === 'workspace_ref') {
                return (
                  <div
                    key={i}
                    title={att.file_path}
                    onClick={() => preview(att.file_path)}
                    className="flex items-center gap-1.5 px-3 py-2 bg-surface-2 hover:bg-surface-3 rounded-xl text-xs text-content-secondary cursor-pointer transition-colors"
                  >
                    {att.is_dir ? <Folder size={13} /> : <FileIcon size={13} />}
                    {att.file_name}
                  </div>
                )
              }
              return (
                <div key={i} className="flex items-center gap-1.5 px-3 py-2 bg-surface-2 rounded-xl text-xs text-content-secondary">
                  <FileIcon size={13} />
                  {att.file_name}
                </div>
              )
            })}
          </div>
        )}
        <div className="max-w-[75%] rounded-2xl rounded-br-md px-4 py-2.5 bg-bubble-user text-bubble-user-text">
          {message.voiceUrl && <VoicePill speechKey={message.id} url={message.voiceUrl} onAccent />}
          <div
            className={
              message.voiceUrl
                ? 'mt-1.5 text-xs opacity-80 whitespace-pre-wrap break-words'
                : 'text-sm whitespace-pre-wrap break-words'
            }
          >
            <MentionText text={message.display || message.content} onAccent />
          </div>
        </div>
        <div className="flex items-center gap-0.5 mt-1 opacity-0 group-hover:opacity-100 transition-opacity">
          <span className="text-[11px] text-content-tertiary mr-1">{fmtTime(message.timestamp)}</span>
          {/* Edit entry hidden: editing a past question cascade-deletes all
              subsequent turns, which surprises users. Kept off until we support
              non-destructive editing. */}
          {onDelete && message.userSeq != null && (
            <HoverAction onClick={() => onDelete(message)} title={t('msg_delete')} danger>
              <Trash2 size={13} />
            </HoverAction>
          )}
        </div>
      </div>
    )
  }

  // Assistant
  const showCursor = message.isStreaming && !message.content && (!message.steps || message.steps.length === 0)

  const hasSteps = !!(message.steps && message.steps.length > 0)
  const hasLiveReasoning = !!(message.reasoning && message.isStreaming)
  const status = message.runState || (message.isCancelled ? 'cancelled' : null)

  const carded = new Set((message.artifacts || []).map((a) => a.abs_path))
  const isLocalFile = (att: Attachment) => att.file_type === 'file' && !!att.abs_path
  const sentFiles = (message.attachments || []).filter((a) => isLocalFile(a) && !carded.has(a.abs_path!))
  const sentMedia = (message.attachments || []).filter((a) => !isLocalFile(a))
  const schedules = scheduleLinksOf(message.steps, message.scheduleTaskId)
  const tasks = taskLinksOf(message.steps)

  return (
    <div className="group flex gap-3 px-4 sm:px-6 py-2">
      {speaker ? (
        <div className="mt-1">
          <AgentAvatar agent={speaker} size={28} shape="square" />
        </div>
      ) : product.slots?.AssistantAvatar ? (
        <div className="w-7 h-7 rounded-lg flex-shrink-0 mt-1 overflow-hidden">
          <product.slots.AssistantAvatar />
        </div>
      ) : (
        <img src="./logo.jpg" alt="Agent" className="w-7 h-7 rounded-lg flex-shrink-0 mt-1" />
      )}
      <div className="flex-1 min-w-0 max-w-[calc(100%-2.5rem)]">
        {speakerName && (
          <div className="text-[11px] font-medium text-content-tertiary mb-1 ml-1 truncate">{speakerName}</div>
        )}
        <div className="inline-block w-full rounded-2xl border border-default bg-surface px-4 py-3">
          {message.kind === 'evolution' && (
            <div className="inline-flex items-center gap-1 mb-1.5 text-[11px] text-content-tertiary">
              <Sprout size={11} />
              {t('msg_self_learned')}
            </div>
          )}

          {/* Steps area (thinking / tools / intermediate content), web-aligned:
              muted, separated from the final answer by a dashed divider, which
              a reply closed without an answer has no use for. */}
          {(hasSteps || hasLiveReasoning || status) && (
            <div className={status && !message.content ? '' : 'mb-2.5 pb-2 border-b border-dashed border-default'}>
              {hasSteps && <MessageSteps steps={message.steps!} />}
              {/* Live reasoning is the current, not-yet-committed thinking, so it
                  must render after all committed steps (tools/thinking), not at
                  the very top of the bubble. */}
              {hasLiveReasoning && (
                <div className={hasSteps ? 'mt-1' : ''}>
                  <ThinkingStep content={message.reasoning!} streaming />
                </div>
              )}
              {status && (
                <div className={hasSteps || hasLiveReasoning ? 'mt-1' : ''}>
                  <ReplyStatus kind={status} />
                </div>
              )}
            </div>
          )}

          {/* Final answer */}
          {message.content && <Markdown content={message.content} />}
          {message.errorDetail && (
            <details className="mt-2 text-xs text-content-tertiary">
              <summary className="cursor-pointer select-none hover:text-content-secondary">{t('chat_error_detail')}</summary>
              <pre className="mt-1.5 p-2 rounded-md bg-surface-2 text-content-secondary whitespace-pre-wrap break-all font-mono">
                {message.errorDetail}
              </pre>
            </details>
          )}

          {/* Files the agent wrote this turn — click to open the preview panel. */}
          {message.artifacts && message.artifacts.length > 0 && (
            <div className="flex flex-col items-start">
              {message.artifacts.map((a) => (
                <FileCard key={a.abs_path || a.rel_path} meta={a} turnSeq={turnSeq} />
              ))}
            </div>
          )}

          {/* Local files sent via the `send` tool open in the preview panel like
              the files written this turn; a file already carded is shown once. */}
          {sentFiles.length > 0 && (
            <div className="flex flex-col items-start">
              {sentFiles.map((att) => (
                <FileCard
                  key={att.abs_path}
                  meta={{ file_name: att.file_name, rel_path: att.file_name, abs_path: att.abs_path }}
                  turnSeq={turnSeq}
                  openLocallyIfDenied
                />
              ))}
            </div>
          )}

          {/* Scheduled tasks this turn created or changed, and the one that sent this message. */}
          {schedules.length > 0 && (
            <div className="flex flex-col items-start">
              {schedules.map((s) => (
                <ScheduleCard key={s.id} taskId={s.id} name={s.name} sent={s.sent} />
              ))}
            </div>
          )}

          {/* Background tasks this turn started. */}
          {tasks.length > 0 && (
            <div className="flex flex-col items-start">
              {tasks.map((task) => (
                <TaskLinkCard key={task.id} taskId={task.id} name={task.name} />
              ))}
            </div>
          )}

          {/* Media attachments sent via the `send` tool (images / videos / remote files). */}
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
                      onLoad={() => onMediaLoad?.()}
                      onClick={() => openLightbox(url)}
                      className="max-w-[320px] w-full rounded-xl border border-default cursor-zoom-in"
                    />
                  )
                }
                if (att.file_type === 'video') {
                  return (
                    <video
                      key={i}
                      src={url}
                      controls
                      onLoadedData={() => onMediaLoad?.()}
                      className="max-w-[360px] w-full rounded-xl border border-default"
                    />
                  )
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

          {canSpeak && (storedSpeechUrl || speechUrl) && (
            <div className="mt-2">
              <VoicePill speechKey={message.id} url={storedSpeechUrl || speechUrl} />
            </div>
          )}

          {showCursor && (
            <div className="flex items-center gap-1 py-0.5">
              <span className="typing-dot" />
              <span className="typing-dot" />
              <span className="typing-dot" />
            </div>
          )}

          {message.isStreaming && message.content && (
            <span className="inline-block w-[6px] h-[14px] bg-accent ml-0.5 align-middle animate-blink" />
          )}

          {message.error && <div className="text-xs text-danger mt-1">{message.error}</div>}
        </div>

        {/* Hover actions (only when finished) */}
        {!message.isStreaming && (message.content || message.error) && (
          <div
            className={`flex items-center gap-0.5 mt-1 transition-opacity ${
              playing || speechLoading ? 'opacity-100' : 'opacity-0 group-hover:opacity-100'
            }`}
          >
            <span className="text-[11px] text-content-tertiary mr-1">{fmtTime(message.timestamp)}</span>
            <HoverAction onClick={copy} title={t('msg_copy')}>
              {copied ? <Check size={13} /> : <Copy size={13} />}
            </HoverAction>
            {canSpeak && (storedSpeechUrl || ttsReady || message.speechPending) && (
              <HoverAction
                onClick={speak}
                title={t(
                  speechFailed
                    ? 'msg_speak_failed'
                    : speechLoading
                      ? 'msg_speak_loading'
                      : playing
                        ? 'msg_speak_stop'
                        : 'msg_speak',
                )}
              >
                {speechLoading ? (
                  <Loader2 size={13} className="animate-spin" />
                ) : playing ? (
                  <Square size={11} />
                ) : (
                  <Volume2 size={13} />
                )}
              </HoverAction>
            )}
            {usageLabel(message.usage) && (
              <Tooltip label={usageLabel(message.usage)}>
                <span className="inline-flex items-center justify-center w-7 h-7 rounded-md cursor-pointer transition-colors text-content-tertiary hover:text-content hover:bg-surface-2">
                  <ChartColumn size={13} />
                </span>
              </Tooltip>
            )}
            {onRegenerate && (
              <HoverAction onClick={() => onRegenerate(message.id)} title={t('msg_regenerate')}>
                <RefreshCw size={13} />
              </HoverAction>
            )}
          </div>
        )}
      </div>
    </div>
  )
}

// Memoized: a streaming turn commits every frame, and re-rendering every
// bubble of a long session on each commit froze the window.
export default React.memo(MessageBubble)
