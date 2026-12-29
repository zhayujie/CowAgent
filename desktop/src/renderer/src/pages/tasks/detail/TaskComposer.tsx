// Adding to a task: what a message does depends on where the run is.
import React, { useLayoutEffect, useRef, useState } from 'react'
import { File as FileIcon, Loader2, Paperclip, Square, X } from 'lucide-react'
import { t } from '../../../i18n'
import apiClient from '../../../api/client'
import Tooltip from '../../../components/Tooltip'
import MicButton, { ComposerTip } from '../../../components/MicButton'
import { useDictation } from '../../../hooks/useDictation'
import { PaperPlaneIcon } from '../../../components/icons'
import type { Attachment } from '../../../types'
import type { BoardTaskDetail } from '../../../taskTypes'
import { taskStopped } from './status'

function composerMode(task: BoardTaskDetail): { hint: string; placeholder: string } {
  const { status } = task
  if (status === 'running') return { hint: 'board_reply_hint_running', placeholder: 'board_reply_ph_running' }
  if (status === 'queued') return { hint: 'board_reply_hint_queued', placeholder: 'board_reply_ph_more' }
  if (status === 'stopping') return { hint: 'board_reply_hint_stopping', placeholder: 'board_reply_ph_finished' }
  if (taskStopped(task)) return { hint: 'board_reply_hint_stopped', placeholder: 'board_reply_ph_finished' }
  if (status === 'waiting') return { hint: 'board_reply_hint_waiting', placeholder: 'board_reply_ph_more' }
  return { hint: '', placeholder: 'board_reply_ph_finished' }
}

interface TaskComposerProps {
  task: BoardTaskDetail
  sending: boolean
  /** Shown in place of the hint, e.g. why the last send failed. */
  error: string
  /** Resolves true once sent, which clears the input. */
  onSend: (message: string, files: Attachment[]) => Promise<boolean>
  /** A reply is streaming in: an empty input offers Stop, which ends that reply, not the task. */
  canStop: boolean
  onStop: () => void
}

const TaskComposer: React.FC<TaskComposerProps> = ({ task, sending, error, onSend, canStop, onStop }) => {
  const [text, setText] = useState('')
  const [files, setFiles] = useState<Attachment[]>([])
  const [uploading, setUploading] = useState(0)
  const [uploadError, setUploadError] = useState('')
  const inputRef = useRef<HTMLTextAreaElement>(null)
  const fileInputRef = useRef<HTMLInputElement>(null)
  const composing = useRef(false)
  const mode = composerMode(task)
  const dictation = useDictation({
    textareaRef: inputRef,
    key: () => String(task.id),
    isComposing: () => composing.current,
    setText,
    send: () => void send(),
  })

  useLayoutEffect(() => {
    const el = inputRef.current
    if (!el) return
    el.style.height = 'auto'
    el.style.height = `${Math.min(el.scrollHeight, 200)}px`
  }, [text])

  const upload = async (picked: File[]) => {
    if (!picked.length) return
    setUploadError('')
    setUploading((n) => n + picked.length)
    for (const file of picked) {
      try {
        const res = await apiClient.uploadFile(file, task.session_id)
        if (res.status !== 'success') throw new Error(res.message || 'unknown error')
        const att: Attachment = {
          file_path: res.file_path,
          file_name: res.file_name,
          file_type: res.file_type as Attachment['file_type'],
          preview_url: res.preview_url,
        }
        setFiles((prev) => [...prev, att])
      } catch (err) {
        setUploadError(`${t('upload_failed')} — ${file.name}: ${(err as Error).message}`)
      } finally {
        setUploading((n) => n - 1)
      }
    }
  }

  const onPaste = (e: React.ClipboardEvent) => {
    const pasted = Array.from(e.clipboardData?.items || [])
      .filter((item) => item.kind === 'file')
      .map((item) => item.getAsFile())
      .filter((f): f is File => !!f)
    if (!pasted.length) return
    e.preventDefault()
    void upload(pasted)
  }

  const hasContent = !!text.trim() || files.length > 0
  const showStop = canStop && !hasContent
  const canSend = !sending && !uploading && task.status !== 'stopping' && hasContent
  const send = async () => {
    // Sending mid-dictation waits for the words still being recognised.
    if (dictation.deferSend()) return
    const message = text.trim()
    if (!canSend) return
    if (await onSend(message, files)) {
      setText('')
      setFiles([])
    }
  }

  const shownError = error || uploadError

  return (
    <div className="flex-shrink-0 pl-11 pr-1.5 pt-2 pb-6">
      <div className="rounded-2xl border border-strong focus-within:border-accent bg-inset transition-colors">
        {files.length > 0 && (
          <div className="flex items-center gap-2 px-3 pt-2.5 overflow-x-auto">
            {files.map((att, i) => (
              <div key={`${att.file_path}-${i}`} className="relative shrink-0">
                {att.file_type === 'image' && att.preview_url ? (
                  <img
                    src={apiClient.getFileUrl(att.preview_url)}
                    alt={att.file_name}
                    className="w-8 h-8 rounded-lg object-cover border border-default"
                  />
                ) : (
                  <div className="flex items-center gap-1.5 pl-2 pr-5 py-1 bg-surface border border-default rounded-lg text-[11px] text-content-secondary max-w-[160px]">
                    <FileIcon size={11} className="shrink-0" />
                    <span className="truncate" title={att.file_path}>{att.file_name}</span>
                  </div>
                )}
                <button
                  type="button"
                  onClick={() => setFiles((prev) => prev.filter((_, j) => j !== i))}
                  className="absolute top-0 right-0 w-3.5 h-3.5 rounded-full bg-danger text-white flex items-center justify-center cursor-pointer ring-1 ring-surface leading-none"
                >
                  <X size={8} strokeWidth={2.5} />
                </button>
              </div>
            ))}
          </div>
        )}
        <div className="relative">
          <textarea
            ref={inputRef}
            rows={1}
            value={text}
            placeholder={t(mode.placeholder)}
            onChange={(e) => {
              setText(e.target.value)
              dictation.onEdit(e.target.value)
            }}
            onPaste={onPaste}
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
          <ComposerTip text={dictation.error} />
        </div>
        <input
          ref={fileInputRef}
          type="file"
          className="hidden"
          multiple
          onChange={(e) => {
            void upload(Array.from(e.target.files || []))
            e.target.value = ''
          }}
        />
        <div className="flex items-center gap-2 px-2 pb-1 pt-2 min-w-0">
          <Tooltip label={t('chat_attach')}>
            <button
              type="button"
              onClick={() => fileInputRef.current?.click()}
              disabled={!!uploading}
              className="shrink-0 w-8 h-8 flex items-center justify-center rounded-btn text-content-secondary hover:text-accent hover:bg-accent-soft cursor-pointer transition-colors disabled:opacity-50"
            >
              {uploading ? <Loader2 size={16} className="animate-spin" /> : <Paperclip size={16} />}
            </button>
          </Tooltip>
          <span className={`flex-1 min-w-0 text-xs truncate ${shownError ? 'text-danger' : 'text-content-tertiary'}`}>
            {shownError || (mode.hint ? t(mode.hint) : '')}
          </span>
          <MicButton dictation={dictation} />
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
