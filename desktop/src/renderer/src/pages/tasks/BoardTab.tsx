import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { ArrowRight, List, Loader2 } from 'lucide-react'
import { useNavigate } from 'react-router-dom'
import apiClient from '../../api/client'
import { t, tf } from '../../i18n'
import { useTaskStore } from '../../store/taskStore'
import { askConfirm } from '../../store/confirmStore'
import type { BoardApproval, BoardTask, BoardTaskStatus, TaskSettings } from '../../taskTypes'
import { BOARD_FINISHED_LIMIT, BOARD_LANES, type BoardLane } from './taskFormat'
import BoardCard, { ConflictCard, isBoardConflict, WARN_SOFT } from './board/BoardCard'
import { useAssetsStore } from '../../store/assetsStore'
import CreateTaskModal from './board/CreateTaskModal'
import BoardSettingsModal from './board/BoardSettingsModal'
import BoardHistoryModal from './board/BoardHistoryModal'

export interface BoardTabHandle {
  reload: () => void
  openCreate: () => void
  openSettings: () => void
}

interface BoardTabProps {
  /** Lets the page header's refresh / new / settings buttons drive the board. */
  registerHandle: (handle: BoardTabHandle | null) => void
  onLoadingChange: (loading: boolean) => void
}

const BUSY_REFRESH_MS = 4000
const IDLE_REFRESH_MS = 15000

const LANE_BG = 'bg-[color-mix(in_srgb,var(--bg-surface-2)_70%,transparent)]'

const Lane: React.FC<{
  lane: BoardLane
  tasks: BoardTask[]
  counts: Partial<Record<BoardTaskStatus, number>>
  approvalsByTask: Map<number, BoardApproval[]>
  conflicts: BoardApproval[]
  onOpen: (id: number) => void
  onAction: (task: BoardTask, action: 'cancel' | 'delete') => void
  onViewAll: (statuses: string) => void
}> = ({ lane, tasks, counts, approvalsByTask, conflicts, onOpen, onAction, onViewAll }) => {
  let items = tasks.filter((task) => lane.statuses.includes(task.status))
  if (lane.key === 'queued') items = items.slice().reverse() // oldest runs first
  if (lane.days) {
    const since = Date.now() / 1000 - lane.days * 86400
    items = items.filter((task) => (task.finished_at || task.updated_at) >= since)
  }
  const extra = lane.key === 'waiting' ? conflicts : []
  const total = items.length + extra.length
  const shown = lane.days ? items.slice(0, BOARD_FINISHED_LIMIT) : items
  const allTime = lane.days ? lane.statuses.reduce((n, st) => n + (counts[st] || 0), 0) : 0
  const alert = lane.key === 'waiting' && total > 0

  return (
    <section className={`min-w-0 min-h-0 flex flex-col p-2 rounded-[14px] ${LANE_BG}`}>
      <header className="flex-shrink-0 flex items-center gap-2 px-1.5 pt-1 pb-2.5">
        <span className={`w-1.5 h-1.5 rounded-full flex-shrink-0 ${lane.dot}`} />
        <span className="text-[13px] font-semibold text-content truncate">{t(lane.labelKey)}</span>
        <span
          className={`ml-auto min-w-[22px] px-1.5 py-px rounded-md text-[11px] text-center tabular-nums ${
            alert ? `${WARN_SOFT} text-warning font-semibold` : 'bg-surface text-content-tertiary'
          }`}
        >
          {total}
        </span>
      </header>
      <div className="flex-1 min-h-0 flex flex-col gap-2 overflow-y-auto [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
        {total === 0 ? (
          <div className="px-2 py-7 rounded-xl border border-dashed border-default text-center text-xs text-content-disabled">
            {t(`board_lane_empty_${lane.key}`)}
          </div>
        ) : (
          <>
            {extra.map((appr) => (
              <ConflictCard
                key={`conflict-${appr.id}`}
                approval={appr}
                onOpen={() => useAssetsStore.getState().openConflict(appr)}
              />
            ))}
            {shown.map((task) => (
              <BoardCard
                key={task.id}
                task={task}
                approvals={approvalsByTask.get(task.id) || []}
                onOpen={() => onOpen(task.id)}
                onAction={(action) => onAction(task, action)}
              />
            ))}
          </>
        )}
        {lane.days && allTime > shown.length && (
          <button
            type="button"
            onClick={() => onViewAll(lane.statuses.join(','))}
            className="flex-shrink-0 inline-flex items-center justify-center gap-1.5 px-1 py-2 rounded-lg text-[11.5px] text-content-tertiary hover:text-content hover:bg-surface cursor-pointer transition-colors"
          >
            {tf('board_view_all', { n: allTime })}
            <ArrowRight size={10} />
          </button>
        )}
      </div>
    </section>
  )
}

const BoardTab: React.FC<BoardTabProps> = ({ registerHandle, onLoadingChange }) => {
  const navigate = useNavigate()
  const version = useTaskStore((s) => s.version)
  const [tasks, setTasks] = useState<BoardTask[]>([])
  const [counts, setCounts] = useState<Partial<Record<BoardTaskStatus, number>>>({})
  const [approvals, setApprovals] = useState<BoardApproval[]>([])
  const [settings, setSettings] = useState<TaskSettings | null>(null)
  const [loaded, setLoaded] = useState(false)
  const [loadFailed, setLoadFailed] = useState(false)
  const [actionError, setActionError] = useState('')
  const [createOpen, setCreateOpen] = useState(false)
  const [settingsOpen, setSettingsOpen] = useState(false)
  // null: closed; otherwise the statuses the history opens filtered on.
  const [historyStatus, setHistoryStatus] = useState<string | null>(null)

  const loadingRef = useRef(false)
  const againRef = useRef(false)
  const aliveRef = useRef(true)
  const timerRef = useRef<ReturnType<typeof setTimeout> | null>(null)
  const settingsRef = useRef<TaskSettings | null>(null)
  const onLoadingRef = useRef(onLoadingChange)
  onLoadingRef.current = onLoadingChange

  const load = useCallback(() => {
    if (loadingRef.current) {
      againRef.current = true
      return
    }
    loadingRef.current = true
    if (timerRef.current) clearTimeout(timerRef.current)
    onLoadingRef.current(true)
    let busy = false
    Promise.all([
      apiClient.listBoardTasks({ limit: 300 }),
      apiClient.listApprovals('pending'),
      settingsRef.current ? Promise.resolve(settingsRef.current) : apiClient.getTaskSettings().catch(() => null),
    ])
      .then(([taskData, apprData, fresh]) => {
        if (!aliveRef.current) return
        if (!taskData.enabled) {
          useTaskStore.getState().setEnabled(false)
          return
        }
        useTaskStore.getState().setEnabled(true)
        const list = taskData.tasks || []
        busy = list.some((task) => ['running', 'queued', 'stopping'].includes(task.status))
        setTasks(list)
        setCounts(taskData.counts || {})
        setApprovals(apprData.approvals || [])
        if (fresh) {
          settingsRef.current = fresh
          setSettings(fresh)
        }
        setLoaded(true)
        setLoadFailed(false)
      })
      .catch((err) => {
        if (!aliveRef.current) return
        if (err instanceof Error && /^HTTP 404\b/.test(err.message)) {
          useTaskStore.getState().setEnabled(false)
          return
        }
        setLoadFailed(true)
      })
      .finally(() => {
        loadingRef.current = false
        if (!aliveRef.current) return
        onLoadingRef.current(false)
        if (againRef.current) {
          againRef.current = false
          load()
          return
        }
        const tick = () => {
          if (!aliveRef.current) return
          if (document.hidden) timerRef.current = setTimeout(tick, busy ? BUSY_REFRESH_MS : IDLE_REFRESH_MS)
          else load()
        }
        timerRef.current = setTimeout(tick, busy ? BUSY_REFRESH_MS : IDLE_REFRESH_MS)
      })
  }, [])

  useEffect(() => {
    aliveRef.current = true
    load()
    registerHandle({
      reload: load,
      openCreate: () => setCreateOpen(true),
      openSettings: () => setSettingsOpen(true),
    })
    return () => {
      aliveRef.current = false
      if (timerRef.current) clearTimeout(timerRef.current)
      registerHandle(null)
      onLoadingRef.current(false)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const seenVersion = useRef(version)
  useEffect(() => {
    if (version === seenVersion.current) return
    seenVersion.current = version
    load()
  }, [version, load])

  useEffect(() => {
    if (!actionError) return
    const timer = setTimeout(() => setActionError(''), 5000)
    return () => clearTimeout(timer)
  }, [actionError])

  const approvalsByTask = useMemo(() => {
    const map = new Map<number, BoardApproval[]>()
    for (const appr of approvals) {
      if (!appr.task_id) continue
      const list = map.get(appr.task_id)
      if (list) list.push(appr)
      else map.set(appr.task_id, [appr])
    }
    return map
  }, [approvals])
  const conflicts = useMemo(() => approvals.filter(isBoardConflict), [approvals])

  const openTask = (id: number) => navigate(`/task/${id}`, { state: { returnTab: 'board' } })

  const runAction = async (task: BoardTask, action: 'cancel' | 'delete') => {
    const del = action === 'delete'
    const ok = await askConfirm({
      titleKey: del ? 'board_delete_confirm_title' : 'board_cancel_confirm_title',
      msgKey: del ? 'board_delete_confirm_msg' : 'board_cancel_confirm_msg',
      okKey: del ? 'board_delete' : 'board_cancel_task',
    })
    if (!ok) return
    try {
      if (del) await apiClient.deleteBoardTask(task.id)
      else await apiClient.cancelBoardTask(task.id)
      setActionError('')
    } catch (err) {
      setActionError((err instanceof Error && err.message) || t('board_action_failed'))
    }
    useTaskStore.getState().bump()
  }

  const running = tasks.filter((task) => task.status === 'running').length

  return (
    <div className="flex-1 min-h-0 flex flex-col">
      {(settings || actionError) && (
        <div className="flex-shrink-0 flex items-center flex-wrap gap-x-[18px] gap-y-2 px-6 pt-4 text-xs text-content-tertiary">
          {settings && (
            <span className="inline-flex items-center gap-1.5">
              <span className="w-1.5 h-1.5 rounded-full bg-info" />
              {t('board_summary_running')}
              <b className="font-semibold text-content-secondary tabular-nums">
                {running} / {settings.max_concurrency}
              </b>
            </span>
          )}
          {actionError && <span className="text-danger truncate">{actionError}</span>}
          <button
            type="button"
            onClick={() => setHistoryStatus('')}
            className="ml-auto inline-flex items-center gap-1 text-content-tertiary hover:text-content cursor-pointer transition-colors"
          >
            <List size={11} />
            {t('board_all_tasks')}
          </button>
        </div>
      )}
      {!loaded ? (
        <div className="flex-1 flex items-center justify-center gap-2 pb-16 text-[13px] text-content-tertiary">
          {loadFailed ? (
            t('board_load_failed')
          ) : (
            <>
              <Loader2 size={15} className="animate-spin" />
              {t('board_loading')}
            </>
          )}
        </div>
      ) : (
        <div className="flex-1 min-h-0 overflow-x-auto px-6 pt-3 pb-5">
          <div className="grid grid-cols-[repeat(5,minmax(220px,1fr))] gap-3 h-full min-h-[360px]">
            {BOARD_LANES.map((lane) => (
              <Lane
                key={lane.key}
                lane={lane}
                tasks={tasks}
                counts={counts}
                approvalsByTask={approvalsByTask}
                conflicts={conflicts}
                onOpen={openTask}
                onAction={(task, action) => void runAction(task, action)}
                onViewAll={setHistoryStatus}
              />
            ))}
          </div>
        </div>
      )}

      <CreateTaskModal
        open={createOpen}
        onClose={() => setCreateOpen(false)}
        onCreated={() => {
          setCreateOpen(false)
          useTaskStore.getState().bump()
        }}
      />
      <BoardSettingsModal
        open={settingsOpen}
        settings={settings}
        onClose={() => setSettingsOpen(false)}
        onSaved={(next) => {
          settingsRef.current = next
          setSettings(next)
          setSettingsOpen(false)
          load()
        }}
      />
      <BoardHistoryModal
        open={historyStatus !== null}
        initialStatus={historyStatus || ''}
        onClose={() => setHistoryStatus(null)}
        onOpenTask={(id) => {
          setHistoryStatus(null)
          openTask(id)
        }}
      />
    </div>
  )
}

export default BoardTab
