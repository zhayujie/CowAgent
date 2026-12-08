import React, { useEffect, useRef } from 'react'
import { ChevronDown, ChevronRight, Hourglass, Pause, Paperclip, Pencil, Trash2 } from 'lucide-react'
import { t, tf } from '../i18n'
import { PaperPlaneIcon } from './icons'
import Tooltip from './Tooltip'
import { useMessageQueueStore, type QueuedMessage } from '../store/messageQueueStore'

// Height the list takes over the conversation, read by the scroll-to-bottom
// button so it stays above the list. Unset while the list is hidden.
const SPACE_VAR = '--message-queue-space'

interface MessageQueueProps {
  sessionId: string
  /** Move a waiting message back into the composer. */
  onEdit: (item: QueuedMessage) => void
}

const ItemButton: React.FC<{ label: string; onClick: () => void; children: React.ReactNode }> = ({
  label,
  onClick,
  children,
}) => (
  <Tooltip label={label}>
    <button
      type="button"
      aria-label={label}
      onClick={onClick}
      className="flex h-[22px] w-[22px] shrink-0 cursor-pointer items-center justify-center rounded-md text-content-tertiary transition-colors hover:bg-surface-2 hover:text-content"
    >
      {children}
    </button>
  </Tooltip>
)

/**
 * The composer's waiting list. Floats just above the composer, over the bottom
 * of the conversation, so showing it never moves the layout around it.
 */
const MessageQueue: React.FC<MessageQueueProps> = ({ sessionId, onEdit }) => {
  const queue = useMessageQueueStore((s) => s.queues[sessionId])
  const collapsed = useMessageQueueStore((s) => s.collapsed)
  const { pause, resume, clear, remove, sendNow, toggleCollapsed } = useMessageQueueStore.getState()
  const ref = useRef<HTMLDivElement>(null)
  const visible = !!queue?.items.length

  useEffect(() => {
    const el = ref.current
    if (!visible || !el) return
    const root = document.documentElement
    const ro = new ResizeObserver(() => root.style.setProperty(SPACE_VAR, `${el.offsetHeight + 8}px`))
    ro.observe(el)
    return () => {
      ro.disconnect()
      root.style.removeProperty(SPACE_VAR)
    }
  }, [visible])

  if (!queue || !visible) return null
  const { items, paused } = queue
  const toggleLabel = t(collapsed ? 'queue_expand' : 'queue_collapse')

  return (
    <div
      ref={ref}
      aria-live="polite"
      className={`absolute bottom-[calc(100%+20px)] left-0 right-0 z-0 max-h-[min(40vh,280px)] overflow-y-auto overflow-x-hidden rounded-[14px] border border-default bg-elevated px-2 pt-1.5 shadow-lg text-[12.5px] ${
        collapsed ? 'pb-1.5' : 'pb-2'
      }`}
    >
      <div className={`flex items-center justify-between gap-2 px-0.5 text-content-secondary ${collapsed ? '' : 'pb-1.5'}`}>
        <button
          type="button"
          onClick={toggleCollapsed}
          aria-expanded={!collapsed}
          aria-label={toggleLabel}
          title={toggleLabel}
          className={`flex min-w-0 cursor-pointer items-center gap-1.5 text-left hover:text-content ${paused ? 'text-warning' : ''}`}
        >
          {collapsed ? <ChevronRight size={12} className="shrink-0" /> : <ChevronDown size={12} className="shrink-0" />}
          {paused ? (
            <Pause size={12} className="shrink-0 text-warning" />
          ) : (
            <Hourglass size={12} className="shrink-0 text-accent" />
          )}
          <span className="truncate">{tf(paused ? 'queue_paused' : 'queue_waiting', { count: items.length })}</span>
        </button>
        <span className="flex shrink-0 gap-2.5 text-xs">
          <button
            type="button"
            onClick={() => (paused ? resume(sessionId) : pause(sessionId))}
            className={`cursor-pointer hover:text-accent ${paused ? 'text-accent' : ''}`}
          >
            {t(paused ? 'queue_resume' : 'queue_pause')}
          </button>
          <button type="button" onClick={() => clear(sessionId)} className="cursor-pointer hover:text-accent">
            {t('queue_clear')}
          </button>
        </span>
      </div>
      {!collapsed && (
        <ol className="flex flex-col gap-1">
          {items.map((item, idx) => {
            const preview = item.text.replace(/\s+/g, ' ').trim()
            return (
              <li key={item.id} className="flex items-center gap-2 rounded-[9px] bg-surface-2 py-1 pl-2 pr-1.5 text-content">
                <span className="flex h-[18px] w-[18px] shrink-0 items-center justify-center rounded-full bg-accent-soft text-[11px] text-accent">
                  {idx + 1}
                </span>
                <span className="min-w-0 flex-1 truncate" title={item.text}>
                  {preview || t('queue_attach_only')}
                </span>
                {item.attachments.length > 0 && (
                  <span className="flex shrink-0 items-center gap-0.5 text-[11px] text-content-tertiary">
                    <Paperclip size={11} />
                    {item.attachments.length}
                  </span>
                )}
                <ItemButton label={t('queue_send_now')} onClick={() => void sendNow(sessionId, item.id)}>
                  <PaperPlaneIcon size={11} />
                </ItemButton>
                <ItemButton label={t('queue_edit')} onClick={() => onEdit(item)}>
                  <Pencil size={12} />
                </ItemButton>
                <ItemButton label={t('queue_remove')} onClick={() => remove(sessionId, item.id)}>
                  <Trash2 size={12} />
                </ItemButton>
              </li>
            )
          })}
        </ol>
      )}
    </div>
  )
}

export default MessageQueue
