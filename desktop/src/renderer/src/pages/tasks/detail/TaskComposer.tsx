// Adding to a task: what a message does depends on where the run is.
import React, { useLayoutEffect, useRef, useState } from 'react'
import { Square } from 'lucide-react'
import { t } from '../../../i18n'
import Tooltip from '../../../components/Tooltip'
import { PaperPlaneIcon } from '../../../components/icons'
import type { BoardTaskDetail } from '../../../taskTypes'
import { taskStopped } from './status'

function composerMode(task: BoardTaskDetail): { hint: string; placeholder: string } {
  const { status } = task
  if (status === 'running') return { hint: 'board_reply_hint_running', placeholder: 'board_reply_ph_running' }
  if (status === 'queued') return { hint: 'board_reply_hint_queued', placeholder: 'board_reply_ph_more' }
  if (status === 'stopping') return { hint: 'board_reply_hint_stopping', placeholder: 'board_reply_ph_finished' }
  if (taskStopped(task)) return { hint: 'board_reply_hint_stopped', placeholder: 'board_reply_ph_finished' }
  if (status === 'waiting') return { hint: 'board_reply_hint_waiting', placeholder: 'board_reply_ph_more' }
  return { hint: 'board_reply_hint_finished', placeholder: 'board_reply_ph_finished' }
}

interface TaskComposerProps {
  task: BoardTaskDetail
  sending: boolean
  /** Shown in place of the hint, e.g. why the last send failed. */
  error: string
  /** Resolves true once sent, which clears the input. */
  onSend: (message: string) => Promise<boolean>
  /** A reply is streaming in: an empty input offers Stop, which ends that reply, not the task. */
  canStop: boolean
  onStop: () => void
}

const TaskComposer: React.FC<TaskComposerProps> = ({ task, sending, error, onSend, canStop, onStop }) => {
  const [text, setText] = useState('')
  const inputRef = useRef<HTMLTextAreaElement>(null)
  const composing = useRef(false)
  const mode = composerMode(task)

  useLayoutEffect(() => {
    const el = inputRef.current
    if (!el) return
    el.style.height = 'auto'
    el.style.height = `${Math.min(el.scrollHeight, 200)}px`
  }, [text])

  const showStop = canStop && !text.trim()
  const canSend = !sending && task.status !== 'stopping' && !!text.trim()
  const send = async () => {
    const message = text.trim()
    if (!message || !canSend) return
    if (await onSend(message)) setText('')
  }

  return (
    <div className="flex-shrink-0 pl-11 pr-1.5 pt-2 pb-6">
      <div className="rounded-2xl border border-strong focus-within:border-accent bg-inset transition-colors">
        <textarea
          ref={inputRef}
          rows={1}
          value={text}
          placeholder={t(mode.placeholder)}
          onChange={(e) => setText(e.target.value)}
          onCompositionStart={() => (composing.current = true)}
          onCompositionEnd={() => (composing.current = false)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && !e.shiftKey && !composing.current && !e.nativeEvent.isComposing) {
              e.preventDefault()
              void send()
            }
          }}
          className="block w-full px-4 pt-3 pb-0 bg-transparent text-content placeholder:text-content-tertiary focus:outline-none text-sm leading-relaxed resize-none overflow-y-auto"
        />
        <div className="flex items-center gap-2 px-2 pb-1 pt-2 min-w-0">
          <span className={`flex-1 min-w-0 pl-2 text-xs truncate ${error ? 'text-danger' : 'text-content-tertiary'}`}>
            {error || t(mode.hint)}
          </span>
          {showStop ? (
            <Tooltip label={t('msg_stop')}>
              <button
                type="button"
                onClick={onStop}
                className="flex-shrink-0 w-9 h-9 flex items-center justify-center rounded-btn bg-surface-2 text-content hover:bg-inset-2 cursor-pointer transition-colors relative -top-px"
              >
                <Square size={14} className="fill-current" />
              </button>
            </Tooltip>
          ) : (
            <Tooltip label={t('chat_send')}>
              <button
                type="button"
                onClick={() => void send()}
                disabled={!canSend}
                className="flex-shrink-0 w-9 h-9 flex items-center justify-center rounded-btn bg-accent text-white hover:bg-accent-hover disabled:bg-surface-2 disabled:text-content-disabled disabled:cursor-not-allowed cursor-pointer transition-none [&_*]:transition-none relative -top-px"
              >
                <PaperPlaneIcon size={14} />
              </button>
            </Tooltip>
          )}
        </div>
      </div>
    </div>
  )
}

export default TaskComposer
