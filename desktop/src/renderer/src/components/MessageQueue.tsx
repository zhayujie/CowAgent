import React, { useEffect, useRef } from 'react'
import { ChevronDown, ChevronRight, CornerDownLeft, Paperclip, Pencil, X } from 'lucide-react'
import { t } from '../i18n'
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
 * The composer's waiting list. Sits on the composer's top edge like a tray,
 * over the bottom of the conversation, so showing it never moves the layout.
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
      className="absolute bottom-full left-3.5 right-3.5 z-0 max-h-[min(40vh,240px)] overflow-y-auto overflow-x-hidden rounded-t-xl border border-b-0 border-default bg-inset px-1.5 py-1 text-[12.5px]"
    >
      <div className="flex items-center justify-between gap-2 px-1 py-0.5 text-[11.5px] text-content-tertiary">
        <button
          type="button"
          onClick={toggleCollapsed}
          aria-expanded={!collapsed}
          aria-label={toggleLabel}
          title={toggleLabel}
          className={`flex min-w-0 cursor-pointer items-center gap-1.5 text-left hover:text-content-secondary ${paused ? 'text-warning' : ''}`}
        >
          {collapsed ? (
            <ChevronRight size={11} className="shrink-0 text-content-tertiary" />
          ) : (
            <ChevronDown size={11} className="shrink-0 text-content-tertiary" />
          )}
          <span className="truncate">
            {t(paused ? 'queue_paused_count' : 'queue_count').replace('{count}', String(items.length))}
          </span>
        </button>
        <span className="flex shrink-0 gap-2.5">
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
        <ol className="flex flex-col pb-0.5">
          {items.map((item) => {
            const preview = item.text.replace(/\s+/g, ' ').trim()
            return (
              <li key={item.id} className="group flex min-h-7 items-center gap-1.5 rounded-md pl-1 pr-0.5 text-content-secondary hover:bg-surface-2 hover:text-content">
                <span className="min-w-0 flex-1 truncate" title={item.text}>
                  {preview || t('queue_attach_only')}
                </span>
                {item.attachments.length > 0 && (
                  <span className="flex shrink-0 items-center gap-0.5 text-[11px] text-content-tertiary">
                    <Paperclip size={11} />
                    {item.attachments.length}
                  </span>
                )}
                <span className="flex shrink-0 opacity-0 transition-opacity group-hover:opacity-100 group-focus-within:opacity-100">
                  <ItemButton label={t('queue_send_now')} onClick={() => void sendNow(sessionId, item.id)}>
                    <CornerDownLeft size={12} />
                  </ItemButton>
                  <ItemButton label={t('queue_edit')} onClick={() => onEdit(item)}>
                    <Pencil size={12} />
                  </ItemButton>
                  <ItemButton label={t('queue_remove')} onClick={() => remove(sessionId, item.id)}>
                    <X size={12} />
                  </ItemButton>
                </span>
              </li>
            )
          })}
        </ol>
      )}
    </div>
  )
}

export default MessageQueue
