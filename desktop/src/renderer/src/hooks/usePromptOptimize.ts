// Rewrites the text of the chat composer into a clearer prompt, on request.
import { useEffect, useRef, useState } from 'react'
import { t } from '../i18n'
import apiClient from '../api/client'
import type { AgentBadge, ChatMessage } from '../types'
import { isSlashCommand, promptContext, splitAddress } from '../lib/promptOptimize'

interface PromptOptimizeHost {
  textareaRef: React.RefObject<HTMLTextAreaElement>
  sessionId: string
  text: string
  setText: (text: string) => void
  /** Agents a leading @mention can address. */
  roster: AgentBadge[]
  /** The conversation so far, read when a request starts. */
  getMessages: () => ChatMessage[]
  flash: (msg: string) => void
}

export function usePromptOptimize({
  textareaRef,
  sessionId,
  text,
  setText,
  roster,
  getMessages,
  flash,
}: PromptOptimizeHost) {
  const [busy, setBusy] = useState(false)
  const requestRef = useRef<AbortController | null>(null)

  // An answer only fits the text it was asked for: editing, sending, switching
  // conversations or leaving the page drops the request.
  useEffect(() => () => requestRef.current?.abort(), [text, sessionId])

  // Typed in rather than set, so that undo brings the original back.
  const replaceText = (next: string) => {
    const el = textareaRef.current
    if (!el) return
    el.focus()
    el.select()
    if (!document.execCommand('insertText', false, next)) setText(next)
  }

  const optimize = async () => {
    if (requestRef.current) return
    const { address, body } = splitAddress(text, roster)
    if (!body.trim()) {
      flash(t('optimize_empty'))
      return
    }
    if (isSlashCommand(text)) {
      flash(t('optimize_command'))
      return
    }
    const request = new AbortController()
    requestRef.current = request
    setBusy(true)
    try {
      const res = await apiClient.optimizePrompt(body.trim(), promptContext(getMessages()), request.signal)
      if (request.signal.aborted) return
      if (res.status !== 'success') throw new Error(res.message)
      const optimized = res.optimized?.trim()
      // The backend also answers with the input when the model call failed.
      if (!optimized || optimized === body.trim()) flash(t('optimize_unchanged'))
      else replaceText(address + optimized)
    } catch (e) {
      if (request.signal.aborted) return
      const reason = (e as Error).message
      flash(reason ? `${t('optimize_error')}: ${reason}` : t('optimize_error'))
    } finally {
      requestRef.current = null
      setBusy(false)
    }
  }

  return { busy, optimize }
}
