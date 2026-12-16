import React, { useEffect, useRef, useState } from 'react'
import { Loader2 } from 'lucide-react'
import apiClient from '../../../api/client'
import { t, tf } from '../../../i18n'
import { Modal } from '../../settings/primitives'
import { TASK_SOURCES, duration, relTime } from '../taskFormat'
import type { BoardTask, BoardTaskSource } from '../../../taskTypes'
import { TaskMarker, TaskOwner, TaskSub, isOpenStatus } from './BoardCard'

const HISTORY_STATUSES = [
  { key: '', labelKey: 'board_filter_all' },
  { key: 'done', labelKey: 'board_lane_done' },
  { key: 'failed,cancelled', labelKey: 'board_lane_failed' },
]
const HISTORY_SOURCES = [
  { key: '', labelKey: 'board_filter_all_sources' },
  ...(Object.keys(TASK_SOURCES) as BoardTaskSource[]).map((key) => ({ key, labelKey: TASK_SOURCES[key].labelKey })),
]
const PAGE = 50

const Seg: React.FC<{
  options: { key: string; labelKey: string }[]
  value: string
  onChange: (key: string) => void
}> = ({ options, value, onChange }) => (
  <div className="inline-flex p-0.5 rounded-lg bg-surface-2">
    {options.map((o) => (
      <button
        key={o.key}
        type="button"
        onClick={() => o.key !== value && onChange(o.key)}
        className={`px-2.5 py-[3px] rounded-md text-xs whitespace-nowrap cursor-pointer transition-colors ${
          o.key === value
            ? 'bg-elevated text-content font-medium shadow-sm'
            : 'text-content-tertiary hover:text-content-secondary'
        }`}
      >
        {t(o.labelKey)}
      </button>
    ))}
  </div>
)

interface BoardHistoryModalProps {
  open: boolean
  /** Comma-separated statuses to start filtered on; '' is every task. */
  initialStatus: string
  onClose: () => void
  onOpenTask: (id: number) => void
}

const BoardHistoryModal: React.FC<BoardHistoryModalProps> = ({ open, initialStatus, onClose, onOpenTask }) => {
  const [status, setStatus] = useState(initialStatus)
  const [source, setSource] = useState('')
  const [items, setItems] = useState<BoardTask[]>([])
  const [total, setTotal] = useState(0)
  const [loading, setLoading] = useState(false)
  const [loaded, setLoaded] = useState(false)
  const [error, setError] = useState('')
  const seq = useRef(0)

  const load = (reset: boolean, filters = { status, source }, offset = reset ? 0 : items.length) => {
    const mine = ++seq.current
    setLoading(true)
    apiClient
      .listBoardTasks({ limit: PAGE, offset, status: filters.status, source: filters.source })
      .then((data) => {
        if (mine !== seq.current) return
        setItems((prev) => (reset ? [] : prev).concat(data.tasks || []))
        setTotal(data.total || 0)
        setError('')
        setLoaded(true)
      })
      .catch((err) => {
        if (mine !== seq.current) return
        setError((err instanceof Error && err.message) || t('board_load_failed'))
        setLoaded(true)
      })
      .finally(() => {
        if (mine === seq.current) setLoading(false)
      })
  }

  useEffect(() => {
    if (!open) return
    setStatus(initialStatus)
    setSource('')
    setItems([])
    setTotal(0)
    setLoaded(false)
    setError('')
    load(true, { status: initialStatus, source: '' }, 0)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, initialStatus])

  const pick = (next: { status: string; source: string }) => {
    setStatus(next.status)
    setSource(next.source)
    load(true, next, 0)
  }

  return (
    <Modal open={open} title={t('board_all_tasks')} onClose={onClose} size="xl">
      <div className="sticky -top-4 -mt-4 pt-4 pb-1 z-10 bg-elevated">
        <p className="text-xs text-content-tertiary mb-3">{t('board_history_desc')}</p>
        <div className="flex items-center gap-3 flex-wrap">
          <Seg options={HISTORY_STATUSES} value={status} onChange={(key) => pick({ status: key, source })} />
          <Seg options={HISTORY_SOURCES} value={source} onChange={(key) => pick({ status, source: key })} />
          {loaded && !error && (
            <span className="ml-auto text-xs text-content-tertiary">{tf('board_history_count', { n: total })}</span>
          )}
        </div>
      </div>
      {!loaded ? (
        <div className="flex items-center justify-center py-10 text-sm text-content-tertiary">
          <Loader2 size={15} className="animate-spin mr-2" />
          {t('board_loading')}
        </div>
      ) : error ? (
        <div className="rounded-btn border border-danger-border bg-danger-soft px-3 py-2 text-sm text-danger">{error}</div>
      ) : items.length === 0 ? (
        <div className="px-2 py-7 rounded-xl border border-dashed border-default text-center text-xs text-content-disabled">
          {t('board_history_empty')}
        </div>
      ) : (
        <div>
          {items.map((task, i) => {
            const active = isOpenStatus(task.status)
            const when = active ? task.started_at || task.created_at : task.finished_at || task.updated_at
            const took = !active && task.started_at ? duration(task.started_at, task.finished_at || task.updated_at) : ''
            return (
              <div
                key={task.id}
                onClick={() => onOpenTask(task.id)}
                className={`flex items-center gap-3 px-3 py-2.5 -mx-3 rounded-[10px] cursor-pointer transition-colors hover:bg-surface-2 ${
                  i > 0 ? 'border-t border-subtle' : ''
                }`}
              >
                <TaskMarker status={task.status} inline />
                <div className="flex-1 min-w-0">
                  <div className="text-[13px] font-medium text-content truncate">{task.title}</div>
                  <TaskSub task={task} className="mt-[3px]" />
                </div>
                <div className="flex-shrink-0 w-[120px] text-xs min-w-0">
                  <TaskOwner agentId={task.agent_id} />
                </div>
                <div className="flex-shrink-0 w-[76px] text-right text-[11px] leading-normal text-content-tertiary tabular-nums">
                  <div>{relTime(when)}</div>
                  {took && <div>{took}</div>}
                </div>
              </div>
            )
          })}
          {items.length < total && (
            <div className="flex justify-center pt-3">
              <button
                type="button"
                disabled={loading}
                onClick={() => load(false)}
                className="inline-flex items-center gap-1.5 px-1 py-[3px] text-xs text-content-tertiary hover:text-content-secondary cursor-pointer transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
              >
                {loading && <Loader2 size={11} className="animate-spin" />}
                {t('board_load_more')}
              </button>
            </div>
          )}
        </div>
      )}
    </Modal>
  )
}

export default BoardHistoryModal
