import React, { useEffect, useState } from 'react'
import { create } from 'zustand'
import { Clock, Loader2, Pause, Play } from 'lucide-react'
import { t, tf } from '../i18n'
import apiClient from '../api/client'
import { TaskEditModal } from '../pages/tasks/schedule/TaskFormModal'
import { dateLocale, describeCron, scheduleSummary } from '../pages/tasks/schedule/scheduleFormat'
import type { SchedulerTask } from '../types'

// A task read this long ago is read again when another card for it mounts,
// so an edit made elsewhere shows up without a reload.
const TTL_MS = 30000

interface ScheduleCardStore {
  /** The task, or null once it no longer exists. */
  tasks: Record<string, { task: SchedulerTask | null; at: number }>
  set: (id: string, task: SchedulerTask | null) => void
  load: (id: string, force?: boolean) => Promise<void>
}

const loads: Record<string, Promise<void> | undefined> = {}

const useScheduleCards = create<ScheduleCardStore>((set, get) => ({
  tasks: {},
  set: (id, task) => set((s) => ({ tasks: { ...s.tasks, [id]: { task, at: Date.now() } } })),
  load: (id, force = false) => {
    const cur = get().tasks[id]
    if (!force && cur && Date.now() - cur.at < TTL_MS) return Promise.resolve()
    if (!loads[id]) {
      loads[id] = apiClient
        .getSchedulerTask(id)
        .then((task) => get().set(id, task))
        .catch(() => {})
        .finally(() => {
          loads[id] = undefined
        })
    }
    return loads[id]!
  },
}))

const describeSchedule = (task: SchedulerTask): string => {
  const s = task.schedule || { type: 'once' }
  if (s.type === 'cron') return describeCron(s.expression || '') || scheduleSummary(s)
  if (s.type === 'interval') return tf('schedule_card_every', { n: scheduleSummary(s) })
  return t('schedule_card_once')
}

const describeNext = (iso?: string): string => {
  const d = iso ? new Date(iso) : null
  if (!d || isNaN(d.getTime())) return ''
  const time = d.toLocaleString(dateLocale(), { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' })
  return tf('schedule_card_next', { time })
}

/** A scheduled task under the reply that created it or that it sent. Pausing is
 *  on the card; opening it edits or deletes the task. Under a message the task
 *  sent (`sent`) there is nothing to show once the task is gone. */
const ScheduleCard: React.FC<{ taskId: string; name?: string; sent?: boolean }> = ({
  taskId,
  name = '',
  sent = false,
}) => {
  const entry = useScheduleCards((s) => s.tasks[taskId])
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState(false)
  const [editing, setEditing] = useState<SchedulerTask | null>(null)

  useEffect(() => {
    void useScheduleCards.getState().load(taskId)
  }, [taskId])

  const task = entry?.task || null
  const gone = !!entry && !task
  const enabled = task?.enabled !== false
  const title = task?.name || name || taskId

  const toggle = async (e: React.MouseEvent) => {
    e.stopPropagation()
    if (!task) return
    setBusy(true)
    try {
      const res = await apiClient.toggleTask(task.id, !enabled, task.agent_id || '')
      if (res.status !== 'success') throw new Error('toggle failed')
      useScheduleCards.getState().set(task.id, res.task || { ...task, enabled: !enabled })
    } catch {
      setFailed(true)
      setTimeout(() => setFailed(false), 3000)
    } finally {
      setBusy(false)
    }
  }

  const afterEdit = () => {
    setEditing(null)
    void useScheduleCards.getState().load(taskId, true)
  }

  const meta = failed
    ? t('schedule_card_failed')
    : gone
      ? t('schedule_card_ended')
      : task
        ? [describeSchedule(task), enabled ? describeNext(task.next_run_at) : t('schedule_card_paused')]
            .filter(Boolean)
            .join(' · ')
        : ''

  if (sent && gone) return null

  return (
    <>
      <div
        onClick={() => task && !busy && setEditing(task)}
        title={task ? t('schedule_card_edit_tip') : undefined}
        className={`inline-flex items-center gap-2.5 max-w-full mt-2 pl-3 pr-1.5 py-1.5 rounded-xl border border-default bg-surface-2 transition-colors ${
          task ? 'cursor-pointer hover:border-accent' : ''
        } ${busy ? 'opacity-60' : ''}`}
      >
        <Clock size={15} className={`shrink-0 ${task && enabled ? 'text-accent' : 'text-content-tertiary'}`} />
        <div className="min-w-0 flex-1">
          <div
            className={`text-[13px] font-medium truncate ${gone ? 'text-content-tertiary' : 'text-content'}`}
          >
            {title}
          </div>
          <div className="text-[11px] text-content-tertiary truncate">
            {entry ? meta : <Loader2 size={10} className="inline animate-spin" />}
          </div>
        </div>
        {task && (
          <button
            type="button"
            onClick={(e) => void toggle(e)}
            disabled={busy}
            className="shrink-0 inline-flex items-center gap-1 px-2 py-1 rounded-md text-[12px] text-content-tertiary hover:bg-surface hover:text-content transition-colors cursor-pointer disabled:cursor-default"
          >
            {enabled ? <Pause size={11} /> : <Play size={11} />}
            {t(enabled ? 'schedule_card_pause' : 'schedule_card_resume')}
          </button>
        )}
      </div>
      {/* Outside the card: clicks inside the dialog would otherwise bubble up and reopen it. */}
      {editing && (
        <TaskEditModal task={editing} onClose={() => setEditing(null)} onSaved={afterEdit} onDeleted={afterEdit} />
      )}
    </>
  )
}

export default ScheduleCard
