import React, { useCallback, useEffect, useRef, useState } from 'react'
import {
  Loader2,
  Clock,
  CalendarClock,
  Play,
  Plus,
  Check,
  TriangleAlert,
  ChevronLeft,
  ChevronRight,
  LayoutGrid,
  List,
  Monitor,
} from 'lucide-react'
import { useNavigate } from 'react-router-dom'
import { t } from '../../../i18n'
import apiClient from '../../../api/client'
import type { SchedulerTask } from '../../../types'
import { Toggle } from '../../settings/primitives'
import AgentAvatar from '../../../components/AgentAvatar'
import { useAgentStore, selectMultiAgent, findAgent } from '../../../store/agentStore'
import { useTaskStore } from '../../../store/taskStore'
import { TaskCreateModal, TaskEditModal, confirmRunNow } from './TaskFormModal'
import { useRunOpener } from './RunDetailModal'
import WeekCalendar, { weekDays, weekRangeLabel, weekStart } from './WeekCalendar'
import { formatNextRun, isConsoleOnly, scheduleSummary } from './scheduleFormat'

export interface ScheduledTabHandle {
  reload: () => void
  openCreate: () => void
}

type ViewMode = 'week' | 'list'

const VIEW_KEY = 'cow.tasks.view'
const CARDS_KEY = 'cow.tasks.week_cards'

const readKey = (key: string): string | null => {
  try {
    return localStorage.getItem(key)
  } catch {
    return null
  }
}

const writeKey = (key: string, value: string) => {
  try {
    localStorage.setItem(key, value)
  } catch {
    /* storage unavailable */
  }
}

// One scheduled task in the list, matching the web console's card.
const TaskCard: React.FC<{
  task: SchedulerTask
  onOpen: () => void
  onToggle: (enabled: boolean) => void
}> = ({ task, onOpen, onToggle }) => {
  const multiAgent = useAgentStore(selectMultiAgent)
  const bump = useTaskStore((s) => s.bump)
  const [runState, setRunState] = useState<'' | 'running' | 'started' | 'failed'>('')
  const enabled = task.enabled !== false
  const content = task.action?.content || task.action?.task_description || ''
  const owner = multiAgent && task.agent_id ? findAgent(task.agent_id) : null
  const consoleOnly = isConsoleOnly(task.action)

  const runNow = async () => {
    if (!(await confirmRunNow(task))) return
    setRunState('running')
    let ok = false
    try {
      const res = await apiClient.runTask(task.id, task.agent_id || '')
      ok = res.status === 'success'
    } catch {
      ok = false
    }
    if (ok) bump()
    setRunState(ok ? 'started' : 'failed')
    setTimeout(() => setRunState(''), ok ? 1500 : 2000)
  }

  return (
    <div
      onClick={onOpen}
      className={`rounded-card border border-default bg-surface p-4 cursor-pointer hover:border-strong transition-colors ${
        enabled ? '' : 'opacity-50'
      }`}
    >
      <div className="flex items-center gap-2 mb-2 min-w-0">
        <span className={`w-2 h-2 rounded-full flex-shrink-0 ${enabled ? 'bg-accent' : 'bg-content-disabled'}`} />
        <span className="font-medium text-sm text-content truncate">{task.name || task.id || '--'}</span>
        {owner && (
          <span
            className="inline-flex items-center gap-1 pl-1 pr-1.5 py-0.5 rounded-full bg-inset-2 text-content-tertiary flex-shrink-0"
            title={owner.name || owner.id}
          >
            <AgentAvatar agent={owner} size={15} />
            <span className="text-[10px] leading-none max-w-[80px] truncate">{owner.name || owner.id}</span>
          </span>
        )}
        {consoleOnly && (
          <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded-full bg-inset-2 text-content-tertiary flex-shrink-0">
            <Monitor size={10} />
            <span className="text-[10px] leading-none">{t('task_console_only')}</span>
          </span>
        )}
        <div className="flex-1" />
        <span
          className={`text-xs text-content-tertiary flex-shrink-0 ${task.schedule?.type === 'cron' ? 'font-mono' : ''}`}
        >
          {scheduleSummary(task.schedule || { type: 'once' })}
        </span>
      </div>
      <p className="text-xs text-content-secondary mb-2 line-clamp-2">{content}</p>
      <div className="flex items-center gap-4 text-xs text-content-tertiary">
        <span className="inline-flex items-center gap-1">
          <Clock size={12} />
          {t('tasks_next_run')}: {formatNextRun(task.next_run_at)}
        </span>
        <div className="flex-1" />
        <button
          type="button"
          onClick={(e) => {
            e.stopPropagation()
            if (!runState) void runNow()
          }}
          disabled={!!runState}
          className="inline-flex items-center gap-1 px-2 py-1 rounded-btn text-accent hover:bg-accent-soft cursor-pointer transition-colors disabled:cursor-default"
        >
          {runState === 'running' ? (
            <Loader2 size={11} className="animate-spin" />
          ) : runState === 'started' ? (
            <Check size={11} />
          ) : runState === 'failed' ? (
            <TriangleAlert size={11} />
          ) : (
            <Play size={11} />
          )}
          {runState === 'started'
            ? t('task_run_started')
            : runState === 'failed'
              ? t('task_run_failed')
              : t('task_run_now')}
        </button>
        <span onClick={(e) => e.stopPropagation()}>
          <Toggle checked={enabled} onChange={onToggle} />
        </span>
      </div>
    </div>
  )
}

const navBtn =
  'w-7 h-7 inline-flex items-center justify-center rounded-btn text-content-tertiary hover:bg-surface-2 hover:text-content cursor-pointer transition-colors'

// The scheduled-tasks tab: a week calendar or the card list, with the
// create/edit modals they share.
const ScheduledTab: React.FC<{
  registerHandle: (h: ScheduledTabHandle) => void
  onLoadingChange: (loading: boolean) => void
  onShowRecords: () => void
}> = ({ registerHandle, onLoadingChange, onShowRecords }) => {
  const navigate = useNavigate()
  const boardEnabled = useTaskStore((s) => s.enabled)
  const [pickedMode, setMode] = useState<ViewMode>(() => (readKey(VIEW_KEY) === 'list' ? 'list' : 'week'))
  // An older backend has no calendar endpoint; it gets the list without
  // overwriting the remembered choice.
  const [weekSupported, setWeekSupported] = useState(true)
  const mode: ViewMode = weekSupported ? pickedMode : 'list'
  const [cards, setCards] = useState(() => readKey(CARDS_KEY) === '1')
  const [weekOffset, setWeekOffset] = useState(0)
  const [tasks, setTasks] = useState<SchedulerTask[]>([])
  const [listLoading, setListLoading] = useState(true)
  const [editing, setEditing] = useState<SchedulerTask | null>(null)
  const [creating, setCreating] = useState<{ cron?: string } | null>(null)
  const calendarReload = useRef<(() => void) | null>(null)
  const { openRun, modal: runModal } = useRunOpener('tasks')

  const loadTasks = async () => {
    try {
      setListLoading(true)
      onLoadingChange(true)
      setTasks((await apiClient.getSchedulerTasks()) || [])
    } catch (err) {
      console.error('Failed to load tasks:', err)
      setTasks([])
    } finally {
      setListLoading(false)
      onLoadingChange(false)
    }
  }

  const reload = () => {
    if (mode === 'week') calendarReload.current?.()
    else void loadTasks()
  }

  useEffect(() => {
    registerHandle({ reload, openCreate: () => setCreating({}) })
  })

  useEffect(() => {
    if (mode === 'list') void loadTasks()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mode])

  const switchMode = (next: ViewMode) => {
    writeKey(VIEW_KEY, next)
    setMode(next)
  }

  const toggleCards = () => {
    writeKey(CARDS_KEY, cards ? '0' : '1')
    setCards(!cards)
  }

  const toggle = async (task: SchedulerTask, enabled: boolean) => {
    // Optimistic flip; revert on failure.
    setTasks((prev) => prev.map((x) => (x.id === task.id ? { ...x, enabled } : x)))
    try {
      const res = await apiClient.toggleTask(task.id, enabled, task.agent_id || '')
      if (res.status !== 'success') throw new Error('toggle failed')
    } catch {
      setTasks((prev) => prev.map((x) => (x.id === task.id ? { ...x, enabled: !enabled } : x)))
    }
  }

  const afterChange = () => {
    setEditing(null)
    setCreating(null)
    if (mode === 'week') calendarReload.current?.()
    else void loadTasks()
  }

  const registerCalendarReload = useCallback((fn: () => void) => {
    calendarReload.current = fn
  }, [])

  const week = mode === 'week'
  // Seven day columns, or a board's worth of lanes, want the wider page.
  const maxW = week || boardEnabled ? 'max-w-7xl' : 'max-w-3xl'
  const days = weekDays(weekStart(weekOffset))

  const toolbar = (
    <div className="flex flex-wrap items-center gap-2">
      <div className="inline-flex p-0.5 rounded-btn bg-inset">
        {(['week', 'list'] as ViewMode[]).map((m) => (
          <button
            key={m}
            onClick={() => switchMode(m)}
            className={`px-3 py-1 rounded-btn text-xs cursor-pointer transition-colors ${
              mode === m
                ? 'bg-surface text-content font-medium shadow-sm'
                : 'text-content-tertiary hover:text-content-secondary'
            }`}
          >
            {t(m === 'week' ? 'tasks_view_week' : 'tasks_view_list')}
          </button>
        ))}
      </div>
      {week && (
        <div className="ml-auto flex items-center gap-1">
          {weekOffset !== 0 && (
            <button
              onClick={() => setWeekOffset(0)}
              className="px-2.5 h-7 mr-1 rounded-btn border border-strong text-xs text-content-secondary hover:bg-surface-2 cursor-pointer transition-colors"
            >
              {t('cal_today')}
            </button>
          )}
          <button onClick={() => setWeekOffset((o) => o - 1)} className={navBtn} title={t('cal_prev_week')}>
            <ChevronLeft size={15} />
          </button>
          <span className="min-w-[168px] text-center text-[15px] font-medium text-content tabular-nums">
            {weekRangeLabel(days)}
          </span>
          <button onClick={() => setWeekOffset((o) => o + 1)} className={navBtn} title={t('cal_next_week')}>
            <ChevronRight size={15} />
          </button>
          <button
            onClick={toggleCards}
            className={`${navBtn} ml-1.5`}
            title={t(cards ? 'cal_show_compact' : 'cal_show_cards')}
          >
            {cards ? <List size={15} /> : <LayoutGrid size={15} />}
          </button>
        </div>
      )}
    </div>
  )

  return (
    <div className="flex-1 min-h-0 flex flex-col">
      {weekSupported ? (
        <div className={`w-full ${maxW} mx-auto px-6 pt-4 pb-3 flex-shrink-0`}>{toolbar}</div>
      ) : (
        <div className="pt-4 flex-shrink-0" />
      )}

      {week ? (
        <div className={`flex-1 min-h-0 w-full ${maxW} mx-auto px-6 pb-4 flex flex-col`}>
          <WeekCalendar
            weekOffset={weekOffset}
            cards={cards}
            registerReload={registerCalendarReload}
            onLoadingChange={onLoadingChange}
            onEdit={setEditing}
            onCreate={(cron) => setCreating({ cron })}
            onOpenRun={openRun}
            onShowRecords={onShowRecords}
            onUnsupported={() => setWeekSupported(false)}
          />
        </div>
      ) : (
        <div className="flex-1 overflow-y-auto">
          <div className={`${maxW} mx-auto px-6 pb-5`}>
            {listLoading && !tasks.length ? (
              <div className="flex items-center justify-center py-20 text-content-tertiary">
                <Loader2 size={18} className="animate-spin mr-2" />
                {t('tasks_loading')}
              </div>
            ) : tasks.length === 0 ? (
              <div className="flex flex-col items-center justify-center py-20 text-center">
                <CalendarClock size={32} className="mb-3 text-content-tertiary opacity-60" />
                <p className="text-content font-medium mb-1">{t('tasks_empty')}</p>
                <p className="text-sm text-content-tertiary max-w-sm mb-5">{t('tasks_empty_guide')}</p>
                <div className="flex items-center gap-2">
                  <button
                    onClick={() => setCreating({})}
                    className="inline-flex items-center gap-1.5 px-4 py-2 rounded-btn bg-accent text-accent-contrast hover:bg-accent-hover text-sm font-medium cursor-pointer transition-colors"
                  >
                    <Plus size={15} />
                    {t('tasks_new')}
                  </button>
                  <button
                    onClick={() => navigate('/')}
                    className="px-4 py-2 rounded-btn border border-strong text-content-secondary hover:bg-surface-2 text-sm font-medium cursor-pointer transition-colors"
                  >
                    {t('tasks_go_chat')}
                  </button>
                </div>
              </div>
            ) : (
              <div className={`grid gap-3 ${boardEnabled ? 'xl:grid-cols-2' : ''}`}>
                {tasks.map((task) => (
                  <TaskCard
                    key={task.id}
                    task={task}
                    onOpen={() => setEditing(task)}
                    onToggle={(v) => void toggle(task, v)}
                  />
                ))}
              </div>
            )}
          </div>
        </div>
      )}

      {editing && (
        <TaskEditModal
          task={editing}
          onClose={() => setEditing(null)}
          onSaved={afterChange}
          onDeleted={afterChange}
        />
      )}
      {creating && (
        <TaskCreateModal presetCron={creating.cron} onClose={() => setCreating(null)} onCreated={afterChange} />
      )}
      {runModal}
    </div>
  )
}

export default ScheduledTab
