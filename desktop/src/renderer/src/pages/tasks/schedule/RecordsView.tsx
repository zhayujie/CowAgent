import React, { useEffect, useState } from 'react'
import { Loader2, Clock, History, Trash2 } from 'lucide-react'
import { useNavigate } from 'react-router-dom'
import { t } from '../../../i18n'
import apiClient from '../../../api/client'
import AgentAvatar from '../../../components/AgentAvatar'
import { useAgentStore, selectMultiAgent, findAgent } from '../../../store/agentStore'
import { askConfirm } from '../../../store/confirmStore'
import { RunStatusBadge, useRunOpener } from './RunDetailModal'
import { formatRunTime, formatDuration } from './scheduleFormat'
import type { SchedulerRun } from '../../../types'

const PAGE_SIZE = 30

// Execution history: the runs the scheduler wrote to the global ledger, newest
// first. A run handed to the board opens on its task page.
const RecordsView: React.FC<{
  registerReload: (fn: () => void) => void
  onLoadingChange: (loading: boolean) => void
}> = ({ registerReload, onLoadingChange }) => {
  const navigate = useNavigate()
  const [runs, setRuns] = useState<SchedulerRun[]>([])
  const [loading, setLoading] = useState(true)
  const [loadingMore, setLoadingMore] = useState(false)
  const [hasMore, setHasMore] = useState(false)
  const multiAgent = useAgentStore(selectMultiAgent)
  const { openRun, modal } = useRunOpener('records')

  const loadRuns = async () => {
    try {
      setLoading(true)
      onLoadingChange(true)
      const data = (await apiClient.getSchedulerRuns('', PAGE_SIZE, 0))
      setRuns(data || [])
      setHasMore((data || []).length >= PAGE_SIZE)
    } catch (err) {
      console.error('Failed to load run history:', err)
      setRuns([])
      setHasMore(false)
    } finally {
      setLoading(false)
      onLoadingChange(false)
    }
  }

  // Append the next page. A full page implies there may be more.
  const loadMore = async () => {
    if (loadingMore || !hasMore) return
    try {
      setLoadingMore(true)
      const data = (await apiClient.getSchedulerRuns('', PAGE_SIZE, runs.length))
      setRuns((prev) => [...prev, ...(data || [])])
      setHasMore((data || []).length >= PAGE_SIZE)
    } catch (err) {
      console.error('Failed to load more run history:', err)
    } finally {
      setLoadingMore(false)
    }
  }

  const deleteRun = async (run: SchedulerRun) => {
    const ok = await askConfirm({
      titleKey: 'records_delete_confirm_title',
      msgKey: 'records_delete_confirm_msg',
      okKey: 'records_delete',
    })
    if (!ok) return
    try {
      await apiClient.deleteSchedulerRun(run.run_id)
      setRuns((prev) => prev.filter((r) => r.run_id !== run.run_id))
    } catch (err) {
      console.error('Failed to delete run record:', err)
    }
  }

  useEffect(() => {
    registerReload(() => void loadRuns())
    void loadRuns()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  return (
    <div className="flex-1 overflow-y-auto">
      <div className="max-w-3xl mx-auto px-6 py-5">
        {loading ? (
          <div className="flex items-center justify-center py-20 text-content-tertiary">
            <Loader2 size={18} className="animate-spin mr-2" />
            {t('records_loading')}
          </div>
        ) : runs.length === 0 ? (
          <div className="flex flex-col items-center justify-center py-20 text-center">
            <History size={32} className="mb-3 text-content-tertiary opacity-60" />
            <p className="text-content font-medium mb-1">{t('records_empty')}</p>
            <p className="text-sm text-content-tertiary max-w-sm mb-5">{t('records_empty_guide')}</p>
            <button
              onClick={() => navigate('/')}
              className="px-4 py-2 rounded-btn border border-strong text-content-secondary hover:bg-surface-2 text-sm font-medium cursor-pointer transition-colors"
            >
              {t('tasks_go_chat')}
            </button>
          </div>
        ) : (
          <div className="grid gap-2.5">
            {runs.map((run) => {
              const owner = multiAgent && run.agent_id ? findAgent(run.agent_id) : null
              const duration = formatDuration(run.started_at, run.ended_at)
              const trigger = run.trigger === 'manual' ? t('records_trigger_manual') : t('records_trigger_scheduled')
              return (
                <div
                  key={run.run_id}
                  onClick={() => openRun(run)}
                  className="rounded-card border border-default bg-surface p-4 cursor-pointer hover:border-strong transition-colors"
                >
                  <div className="flex items-center gap-2 mb-1.5">
                    <RunStatusBadge status={run.status} />
                    <span className="font-medium text-sm text-content truncate">
                      {run.task_name || run.task_id || t('records_col_task')}
                    </span>
                    {owner && (
                      <span
                        className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded-full bg-inset-2 text-content-secondary flex-shrink-0"
                        title={owner.name || owner.id}
                      >
                        <AgentAvatar agent={owner} size={14} />
                        <span className="text-[11px] max-w-[80px] truncate">{owner.name || owner.id}</span>
                      </span>
                    )}
                    <div className="flex-1" />
                    <span className="text-[11px] px-1.5 py-0.5 rounded-full bg-inset text-content-tertiary flex-shrink-0">
                      {trigger}
                    </span>
                    <button
                      onClick={(e) => {
                        e.stopPropagation()
                        void deleteRun(run)
                      }}
                      title={t('records_delete')}
                      className="text-content-tertiary hover:text-danger flex-shrink-0 p-0.5 cursor-pointer transition-colors"
                    >
                      <Trash2 size={13} />
                    </button>
                  </div>

                  {run.status === 'error' && run.error ? (
                    <p className="text-xs text-danger mb-2 line-clamp-2 break-words">{run.error}</p>
                  ) : (
                    <p className="text-xs text-content-secondary mb-2 line-clamp-2 break-words">
                      {run.output_preview || (
                        <span className="text-content-tertiary italic">{t('records_no_output')}</span>
                      )}
                    </p>
                  )}

                  <div className="flex items-center gap-2 text-xs text-content-tertiary">
                    <Clock size={12} />
                    <span>{formatRunTime(run.started_at)}</span>
                    {duration && (
                      <>
                        <span className="text-content-tertiary/50">·</span>
                        <span>
                          {t('records_duration')} {duration}
                        </span>
                      </>
                    )}
                  </div>
                </div>
              )
            })}
            {hasMore && (
              <div className="flex justify-center py-3">
                <button
                  onClick={() => void loadMore()}
                  disabled={loadingMore}
                  className="px-4 py-1.5 text-sm rounded-btn border border-strong text-content-secondary hover:bg-surface-2 cursor-pointer transition-colors disabled:opacity-60"
                >
                  {loadingMore ? (
                    <span className="inline-flex items-center gap-1.5">
                      <Loader2 size={14} className="animate-spin" />
                      {t('records_loading')}
                    </span>
                  ) : (
                    t('records_load_more')
                  )}
                </button>
              </div>
            )}
          </div>
        )}
      </div>
      {modal}
    </div>
  )
}

export default RecordsView
