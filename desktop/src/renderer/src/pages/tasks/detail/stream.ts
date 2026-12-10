// A task's live round over the chat's stream protocol, applied to one reply
// the same way store/chatStore.ts attachStream applies it to a chat bubble.
import apiClient from '../../../api/client'
import type { Artifact, Attachment, ChatMessage, MessageStep, StreamEvent } from '../../../types'

const SUBSTEP_ARGS_CHARS = 90

function summarizeArgs(args?: Record<string, unknown>): string {
  if (!args || typeof args !== 'object') return ''
  const joined = Object.entries(args)
    .map(([key, value]) => `${key}=${typeof value === 'object' ? JSON.stringify(value) : String(value)}`)
    .join(', ')
  return joined.length > SUBSTEP_ARGS_CHARS ? joined.slice(0, SUBSTEP_ARGS_CHARS) + '…' : joined
}

function stripCancelMarker(text: string): string {
  if (!text) return text
  return text
    .replace(/_\(Cancelled by user\)_/g, '')
    .replace(/_\(Cancelled\)_/g, '')
    .trim()
}

const mapTool = (m: ChatMessage, id: string | undefined, fn: (s: MessageStep) => MessageStep): ChatMessage =>
  !id ? m : { ...m, steps: (m.steps || []).map((s) => (s.type === 'tool' && s.id === id ? fn(s) : s)) }

/** One stream event applied to the reply it streams into. */
export function applyStreamEvent(m: ChatMessage, data: StreamEvent): ChatMessage {
  switch (data.type) {
    case 'reasoning':
      return { ...m, reasoning: (m.reasoning || '') + (data.content || '') }

    case 'delta':
      return { ...m, content: m.content + (data.content || '') }

    case 'message_end':
      if (!data.has_tool_calls || !m.content.trim()) return m
      return { ...m, steps: [...(m.steps || []), { type: 'content', content: m.content.trim() }], content: '' }

    case 'tool_retrieval':
      return {
        ...m,
        steps: [
          ...(m.steps || []),
          {
            type: 'retrieval',
            retrieval: {
              mode: data.mode === 'fallback' ? 'fallback' : 'retrieved',
              total_mcp_tools: data.total_mcp_tools || 0,
              selected_mcp_tools: data.selected_mcp_tools || 0,
              builtin_tools: data.builtin_tools || 0,
              top_k: data.top_k || 0,
              candidate_count: data.candidate_count || 0,
              selected_tools: data.selected_tools || [],
              ranked_tools: data.ranked_tools || [],
              fallback_reason: data.fallback_reason,
            },
          },
        ],
      }

    case 'model_fallback':
      if (!data.model) return m
      return { ...m, steps: [...(m.steps || []), { type: 'fallback', fallback: { model: data.model, reason: data.reason } }] }

    case 'tool_start': {
      const steps = [...(m.steps || [])]
      if (m.reasoning && m.reasoning.trim()) steps.push({ type: 'thinking', content: m.reasoning.trim() })
      steps.push({ type: 'tool', id: data.tool_call_id, name: data.tool, arguments: data.arguments, status: 'running' })
      return { ...m, steps, reasoning: '', content: '' }
    }

    case 'tool_progress':
      return mapTool(m, data.tool_call_id, (s) => ({ ...s, result: data.content }))

    case 'tool_end':
      return mapTool(m, data.tool_call_id, (s) => ({
        ...s,
        status: data.status,
        result: data.result ?? s.result,
        display: data.display ?? s.display,
        execution_time: data.execution_time,
        is_error: data.status !== 'success',
        permission_denied: data.permission_denied,
        permission_mode: data.permission_mode,
      }))

    case 'subagent_step':
      if (!data.step_id) return m
      return mapTool(m, data.card_id, (s) => {
        const substeps = [...(s.substeps || [])]
        const at = substeps.findIndex((sub) => sub.id === data.step_id)
        if (at < 0) {
          if (data.phase !== 'start') return s
          substeps.push({ id: data.step_id!, name: data.tool || 'tool', args: summarizeArgs(data.arguments), status: 'running' })
        } else {
          if (data.phase !== 'end') return s
          substeps[at] = { ...substeps[at], status: data.status || 'success', execution_time: data.execution_time, error: data.error }
        }
        return { ...s, substeps }
      })

    case 'image':
    case 'file': {
      const url = data.content || ''
      if (!url) return m
      const kind = data.file_type || (data.type === 'image' ? 'image' : 'file')
      const att: Attachment = {
        file_path: url,
        file_name: data.file_name || 'file',
        file_type: kind === 'image' ? 'image' : kind === 'video' ? 'video' : 'file',
        preview_url: url,
        abs_path: data.abs_path,
      }
      return { ...m, attachments: [...(m.attachments || []), att] }
    }

    case 'artifact': {
      if (!data.abs_path || (m.artifacts || []).some((a) => a.abs_path === data.abs_path)) return m
      const artifact: Artifact = {
        abs_path: data.abs_path,
        rel_path: data.rel_path || data.file_name || '',
        file_name: data.file_name || '',
        kind: data.kind || 'file',
        previewable: !!data.previewable,
        size: data.size || 0,
        raw_url: data.raw_url || '',
        preview_url: data.preview_url || '',
      }
      return { ...m, artifacts: [...(m.artifacts || []), artifact] }
    }

    case 'cancelled':
      return { ...m, isCancelled: true }

    case 'done':
      return { ...m, content: stripCancelMarker(data.content || m.content), usage: data.usage ?? m.usage, isStreaming: false }

    case 'error':
      if (data.reason === 'unknown_request') return { ...m, isStreaming: false }
      return { ...m, error: data.message || 'stream error', isStreaming: false }

    default:
      return m
  }
}

/** A stream event changes what the reply shows (peer brackets and phases do not). */
export const isVisibleEvent = (data: StreamEvent): boolean =>
  !['peer_start', 'peer_end', 'phase', 'voice_attach'].includes(data.type)

export interface TaskStream {
  stop: () => void
}

/**
 * Follow a running round from `afterSeq`, reconnecting a few times when the
 * connection drops. `onEnd` fires once when the round is over or unreachable.
 */
export function followTaskStream(
  requestId: string,
  afterSeq: number,
  onEvent: (data: StreamEvent) => void,
  onEnd: () => void
): TaskStream {
  let lastSeq = afterSeq
  let retries = 0
  let es: EventSource | null = null
  let stopped = false
  let tailTimer: ReturnType<typeof setTimeout> | null = null
  let retryTimer: ReturnType<typeof setTimeout> | null = null

  const stop = () => {
    stopped = true
    if (tailTimer) clearTimeout(tailTimer)
    if (retryTimer) clearTimeout(retryTimer)
    if (es) es.close()
  }
  const finish = () => {
    if (stopped) return
    stop()
    onEnd()
  }
  const connect = () => {
    es = apiClient.createSSEStream(requestId, lastSeq)
    es.onmessage = (event) => {
      let data: StreamEvent & { seq?: number }
      try {
        data = JSON.parse(event.data)
      } catch {
        return
      }
      const seq = Number(data.seq || 0)
      if (seq && seq <= lastSeq) return
      if (seq) lastSeq = seq
      retries = 0
      onEvent(data)
      const type = data.type as string
      if (type === 'stream_end' || type === 'resync_required' || type === 'error') {
        finish()
      } else if (type === 'done') {
        // The backend may keep the stream open for a short tail.
        if (tailTimer) clearTimeout(tailTimer)
        tailTimer = setTimeout(finish, 1500)
      }
    }
    es.onerror = () => {
      es?.close()
      if (stopped) return
      retries += 1
      if (retries > 5) {
        finish()
        return
      }
      retryTimer = setTimeout(() => {
        if (!stopped) connect()
      }, 1000 * retries)
    }
  }
  connect()
  return { stop }
}
