import React from 'react'
import { Ban, CheckCircle2, Hand, Hourglass, Loader2, XCircle, type LucideIcon } from 'lucide-react'
import { t } from '../../../i18n'
import type { BoardTask, BoardTaskRef, BoardTaskStatus } from '../../../taskTypes'

// The theme's colour tokens are plain CSS variables, which Tailwind's opacity
// modifier cannot tint, so tints are mixed in place.
export const tint = {
  info: 'bg-[color-mix(in_srgb,var(--info)_12%,transparent)]',
  warning: 'bg-[color-mix(in_srgb,var(--warning)_14%,transparent)]',
  success: 'bg-[color-mix(in_srgb,var(--success)_14%,transparent)]',
}

interface StatusMeta {
  Icon: LucideIcon
  spin?: boolean
  tile: string
  color: string
  label: string
}

export const STATUS_META: Record<BoardTaskStatus, StatusMeta> = {
  queued: { Icon: Hourglass, tile: 'bg-surface-2', color: 'text-content-tertiary', label: 'board_lane_queued' },
  running: { Icon: Loader2, spin: true, tile: tint.info, color: 'text-info', label: 'board_lane_running' },
  waiting: { Icon: Hand, tile: tint.warning, color: 'text-warning', label: 'board_lane_waiting' },
  done: { Icon: CheckCircle2, tile: tint.success, color: 'text-success', label: 'board_lane_done' },
  failed: { Icon: XCircle, tile: 'bg-danger-soft', color: 'text-danger', label: 'board_status_failed' },
  cancelled: { Icon: Ban, tile: 'bg-surface-2', color: 'text-content-disabled', label: 'board_status_cancelled' },
  stopping: { Icon: Loader2, spin: true, tile: 'bg-surface-2', color: 'text-content-tertiary', label: 'board_status_stopping' },
}

/** Waiting with no approval open: the user stopped its reply, and it waits for them to carry on. */
export function taskStopped(task: Pick<BoardTask, 'status' | 'awaiting_approval'>): boolean {
  return task.status === 'waiting' && task.awaiting_approval === false
}

export function statusText(task: Pick<BoardTask, 'status' | 'awaiting_approval'>): string {
  if (task.status === 'waiting') return t(taskStopped(task) ? 'board_status_stopped' : 'board_wait_approval')
  return t((STATUS_META[task.status] || STATUS_META.queued).label)
}

const PILL: Partial<Record<BoardTaskStatus, string>> = {
  running: `${tint.info} text-info`,
  waiting: `${tint.warning} text-warning`,
  done: `${tint.success} text-success`,
  failed: 'bg-danger-soft text-danger',
}

export const StatusPill: React.FC<{ task: Pick<BoardTask, 'status' | 'awaiting_approval'> }> = ({ task }) => (
  <span
    className={`inline-flex items-center shrink-0 px-2 py-px rounded-full text-xs font-medium ${
      PILL[task.status] || 'bg-surface-2 text-content-tertiary'
    }`}
  >
    {statusText(task)}
  </span>
)

/** A related task as a link to its page, with where it stands. */
export const TaskRefLink: React.FC<{ task: BoardTaskRef; onOpen: (id: number) => void }> = ({ task, onOpen }) => (
  <button
    type="button"
    onClick={() => onOpen(task.id)}
    className="group flex items-center justify-between gap-2 w-full py-0.5 text-left cursor-pointer"
  >
    <span className="min-w-0 truncate group-hover:text-accent group-hover:underline">
      #{task.id} {task.title}
    </span>
    <StatusPill task={task} />
  </button>
)
