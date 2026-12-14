// Shared presentation helpers for background tasks: lanes, status markers,
// sources and times. Mirrors the web console's task-board.js.
import { Clock, MessageSquareText, MousePointerClick, Network, type LucideIcon } from 'lucide-react'
import { t, tf } from '../../i18n'
import type { BoardTask, BoardTaskSource, BoardTaskStatus } from '../../taskTypes'

export interface BoardLane {
  key: 'queued' | 'running' | 'waiting' | 'done' | 'failed'
  statuses: BoardTaskStatus[]
  labelKey: string
  dot: string
  /** Finished lanes keep only this many recent days; the history holds the rest. */
  days?: number
}

export const BOARD_LANES: BoardLane[] = [
  { key: 'queued', statuses: ['queued'], labelKey: 'board_lane_queued', dot: 'bg-content-tertiary' },
  { key: 'running', statuses: ['running', 'stopping'], labelKey: 'board_lane_running', dot: 'bg-info' },
  { key: 'waiting', statuses: ['waiting'], labelKey: 'board_lane_waiting', dot: 'bg-warning' },
  { key: 'done', statuses: ['done'], labelKey: 'board_lane_done', dot: 'bg-success', days: 7 },
  { key: 'failed', statuses: ['failed', 'cancelled'], labelKey: 'board_lane_failed', dot: 'bg-danger', days: 30 },
]

/** Finished lanes show at most this many cards. */
export const BOARD_FINISHED_LIMIT = 30
/** Same limits as agent/task/checkpoints.py. */
export const MAX_CHECKPOINTS = 10
export const CHECKPOINT_LIMIT = 200

/** The dot colour for a status; a running task pulses instead (see `animate-pulse`). */
export function statusDotClass(status: BoardTaskStatus): string {
  if (status === 'cancelled') return 'bg-content-disabled'
  const lane = BOARD_LANES.find((l) => l.statuses.includes(status)) || BOARD_LANES[0]
  return lane.dot
}

export const isActiveStatus = (status: BoardTaskStatus): boolean => status === 'queued' || status === 'running'

export const TASK_SOURCES: Record<BoardTaskSource, { icon: LucideIcon; labelKey: string }> = {
  manual: { icon: MousePointerClick, labelKey: 'board_source_manual' },
  chat: { icon: MessageSquareText, labelKey: 'board_source_chat' },
  schedule: { icon: Clock, labelKey: 'board_source_schedule' },
  task: { icon: Network, labelKey: 'board_source_task' },
}

export const taskSource = (task: Pick<BoardTask, 'source'>) => TASK_SOURCES[task.source] || TASK_SOURCES.manual

/** "just now" / "5m ago" / "3h ago", then the date. `sec` is epoch seconds. */
export function relTime(sec: number): string {
  if (!sec) return ''
  const diff = Math.max(0, Date.now() / 1000 - sec)
  if (diff < 60) return t('board_time_now')
  if (diff < 3600) return tf('board_time_min', { n: Math.floor(diff / 60) })
  if (diff < 86400) return tf('board_time_hour', { n: Math.floor(diff / 3600) })
  return new Date(sec * 1000).toLocaleDateString()
}

/** How long from `start` to `end` (or now), e.g. "42s", "3m 5s", "1h 2m". */
export function duration(start: number, end?: number): string {
  if (!start) return ''
  const s = Math.max(0, Math.round((end || Date.now() / 1000) - start))
  if (s < 60) return `${s}s`
  const m = Math.floor(s / 60)
  if (m < 60) return `${m}m ${s % 60}s`
  return `${Math.floor(m / 60)}h ${m % 60}m`
}

export const fullTime = (sec: number): string => (sec ? new Date(sec * 1000).toLocaleString() : '')
