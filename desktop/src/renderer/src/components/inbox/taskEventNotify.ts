// OS notifications for background-task events, mirroring the web console's
// notifyTaskEvent (chat/approvals.js).
import { useUIStore } from '../../store/uiStore'
import { t, tf } from '../../i18n'
import type { TaskSummaryEvent } from '../../taskTypes'

const BODY_LIMIT = 120

// Pending approval cards on screen, by approval id -> how many are mounted.
const shownApprovals = new Map<number, number>()

/** Note that a pending approval card is on screen; returns the undo. */
export function trackShownApproval(id: number): () => void {
  shownApprovals.set(id, (shownApprovals.get(id) || 0) + 1)
  return () => {
    const n = (shownApprovals.get(id) || 0) - 1
    if (n > 0) shownApprovals.set(id, n)
    else shownApprovals.delete(id)
  }
}

/** The task whose detail page is open (HashRouter: `#/task/<id>`), or 0. */
function viewedTaskId(): number {
  const m = /^#\/task\/(\d+)/.exec(window.location.hash || '')
  return m ? Number(m[1]) : 0
}

function inView(taskId: number): boolean {
  return !document.hidden && !!taskId && viewedTaskId() === taskId
}

function show(taskId: number, title: string, body: string): void {
  const { taskNotify, taskNotifySound } = useUIStore.getState()
  if (!taskNotify) return
  // The main process drops a notification without a body.
  window.electronAPI
    ?.notify?.({
      title,
      body: (body || title).slice(0, BODY_LIMIT),
      route: taskId ? `/task/${taskId}` : undefined,
      silent: !taskNotifySound,
      force: true,
    })
    .catch(() => {})
}

export function notifyTaskEvent(ev: TaskSummaryEvent): void {
  if (ev.type === 'approval') {
    // Already in front of the user as a card.
    if (!document.hidden && shownApprovals.has(ev.id)) return
    if (inView(ev.task_id)) return
    show(ev.task_id, t('notify_approval_title'), [ev.label, ev.summary].filter(Boolean).join(' · '))
  } else if (ev.type === 'task_done') {
    // Scheduled runs announce themselves through the schedule's delivery
    // (useSchedulerNotifyPoll), and a console conversation's result arrives
    // there as a pushed reply.
    if (ev.source === 'schedule' || ev.notify_level !== 'all' || ev.origin_channel === 'web') return
    if (inView(ev.id)) return
    show(ev.id, tf('notify_task_done_title', { id: ev.id }), ev.title || '')
  } else if (ev.type === 'task_failed') {
    if (ev.notify_level === 'silent' || inView(ev.id)) return
    show(ev.id, tf('notify_task_failed_title', { id: ev.id }), ev.title || '')
  }
}
