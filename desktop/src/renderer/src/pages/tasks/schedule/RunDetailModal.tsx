import React, { useCallback, useEffect, useState } from 'react'
import { Loader2, CheckCircle2, XCircle } from 'lucide-react'
import { useNavigate } from 'react-router-dom'
import { t } from '../../../i18n'
import apiClient from '../../../api/client'
import type { SchedulerRun, SchedulerRunDetail, SchedulerInstance } from '../../../types'
import { Modal, Btn } from '../../settings/primitives'
import AgentAvatar from '../../../components/AgentAvatar'
import Markdown from '../../../components/Markdown'
import { useAgentStore, selectMultiAgent, findAgent } from '../../../store/agentStore'
import { useTaskStore } from '../../../store/taskStore'
import { formatRunTime, formatDuration } from './scheduleFormat'

export const RunStatusBadge: React.FC<{ status: string }> = ({ status }) => {
  if (status === 'done') {
    return (
      <span className="inline-flex items-center gap-1 text-success">
        <CheckCircle2 size={13} />
        <span className="text-xs font-medium">{t('records_status_done')}</span>
      </span>
    )
  }
  if (status === 'error') {
    return (
      <span className="inline-flex items-center gap-1 text-danger">
        <XCircle size={13} />
        <span className="text-xs font-medium">{t('records_status_error')}</span>
      </span>
    )
  }
  return (
    <span className="inline-flex items-center gap-1 text-content-tertiary">
      <Loader2 size={13} className="animate-spin" />
      <span className="text-xs font-medium">{t('records_status_running')}</span>
    </span>
  )
}

/**
 * Opens a run: on its background task's page while the board is on and still
 * has that task, else in the run detail dialog. Render `modal` somewhere.
 * `returnTab` is the Tasks tab the task page's Back leads to.
 */
export const useRunOpener = (returnTab: 'tasks' | 'records') => {
  const navigate = useNavigate()
  const boardEnabled = useTaskStore((s) => s.enabled)
  const [detailRun, setDetailRun] = useState<SchedulerRun | null>(null)
  const openRun = useCallback(
    (run: SchedulerRun) => {
      if (run.background_task_exists && run.background_task_id && boardEnabled) {
        navigate(`/task/${run.background_task_id}`, { state: { returnTab } })
      } else {
        setDetailRun(run)
      }
    },
    [boardEnabled, navigate, returnTab]
  )
  const modal = detailRun ? <RunDetailModal run={detailRun} onClose={() => setDetailRun(null)} /> : null
  return { openRun, modal }
}

// The history detail dialog. Opens with the list row's data shown immediately,
// then fetches the full delivered body (recovered from the receiver's session)
// and swaps it in. Read-only.
const RunDetailModal: React.FC<{ run: SchedulerRun; onClose: () => void }> = ({ run, onClose }) => {
  const [detail, setDetail] = useState<SchedulerRunDetail | null>(null)
  const [loading, setLoading] = useState(true)
  const [instances, setInstances] = useState<SchedulerInstance[]>([])
  const [outputView, setOutputView] = useState<'preview' | 'text'>('preview')
  const multiAgent = useAgentStore(selectMultiAgent)

  useEffect(() => {
    let cancelled = false
    ;(async () => {
      setLoading(true)
      // The instance directory only names the channel; it never blocks the body.
      const [d, insts] = await Promise.all([
        apiClient.getSchedulerRunDetail(run.run_id).catch(() => null),
        apiClient.getSchedulerInstances().catch(() => []),
      ])
      if (cancelled) return
      setDetail(d)
      setInstances(insts)
      setLoading(false)
    })()
    return () => {
      cancelled = true
    }
  }, [run.run_id])

  const trigger = run.trigger === 'manual' ? t('records_trigger_manual') : t('records_trigger_scheduled')
  const duration = formatDuration(run.started_at, run.ended_at)
  const body = detail?.full_output || run.output_preview || ''

  // A web task is delivered to a chat session, not a bound IM instance, so it
  // reads as the desktop client rather than a bare type and an empty name.
  const rawChannelType = run.channel_type || detail?.channel_type || ''
  const instanceId = run.instance_id || detail?.instance_id || ''
  const instance = instances.find((i) => i.instance_id === instanceId) || null
  const isWebTask = rawChannelType === 'web' || (!rawChannelType && !instanceId)
  const channelType = isWebTask ? t('record_channel_web_type') : rawChannelType
  const channelName = isWebTask ? t('record_channel_web_name') : instance?.name || instanceId || ''
  const owner = run.agent_id ? findAgent(run.agent_id) : null

  const viewBtn = (view: 'preview' | 'text', label: string) => (
    <button
      onClick={() => setOutputView(view)}
      className={`px-2 py-0.5 cursor-pointer transition-colors ${
        outputView === view ? 'bg-content text-surface' : 'text-content-tertiary hover:text-content-secondary'
      }`}
    >
      {label}
    </button>
  )

  return (
    <Modal
      open
      size="lg"
      title={run.task_name || run.task_id || t('record_detail_title')}
      onClose={onClose}
      footer={
        <Btn variant="ghost" onClick={onClose}>
          {t('record_detail_close')}
        </Btn>
      }
    >
      <div className="grid grid-cols-2 gap-x-4 gap-y-3 text-sm">
        <div>
          <div className="text-xs text-content-tertiary mb-0.5">{t('record_detail_status')}</div>
          <RunStatusBadge status={run.status} />
        </div>
        <div>
          <div className="text-xs text-content-tertiary mb-0.5">{t('record_detail_trigger')}</div>
          <span className="text-content">{trigger}</span>
        </div>
        <div>
          <div className="text-xs text-content-tertiary mb-0.5">{t('record_detail_started')}</div>
          <span className="text-content">{formatRunTime(run.started_at)}</span>
        </div>
        {duration && (
          <div>
            <div className="text-xs text-content-tertiary mb-0.5">{t('record_detail_duration')}</div>
            <span className="text-content">{duration}</span>
          </div>
        )}
        {channelType && (
          <div>
            <div className="text-xs text-content-tertiary mb-0.5">{t('record_detail_channel_type')}</div>
            <span className="text-content">{channelType}</span>
          </div>
        )}
        {channelName && (
          <div>
            <div className="text-xs text-content-tertiary mb-0.5">{t('record_detail_channel_name')}</div>
            <span className="text-content break-all">{channelName}</span>
          </div>
        )}
        {multiAgent && owner && (
          <div>
            <div className="text-xs text-content-tertiary mb-0.5">{t('record_detail_agent')}</div>
            <span className="inline-flex items-center gap-1.5 text-content">
              <AgentAvatar agent={owner} size={16} />
              <span className="truncate max-w-[140px]">{owner.name || owner.id}</span>
            </span>
          </div>
        )}
      </div>

      {run.status === 'error' && run.error && (
        <div className="mt-4">
          <div className="text-xs text-content-tertiary mb-1">{t('record_detail_error')}</div>
          <div className="rounded-btn border border-danger-border bg-danger-soft px-3 py-2 text-sm text-danger break-words whitespace-pre-wrap">
            {run.error}
          </div>
        </div>
      )}

      <div className="mt-4">
        <div className="flex items-center justify-between mb-1">
          <div className="text-xs text-content-tertiary">{t('record_detail_output')}</div>
          {!loading && body && (
            <div className="inline-flex rounded-md border border-default overflow-hidden text-[11px]">
              {viewBtn('preview', t('record_detail_view_preview'))}
              {viewBtn('text', t('record_detail_view_text'))}
            </div>
          )}
        </div>
        {loading ? (
          <div className="flex items-center gap-2 text-content-tertiary text-sm py-4">
            <Loader2 size={14} className="animate-spin" />
            {t('record_detail_loading')}
          </div>
        ) : body ? (
          <div className="rounded-btn border border-default bg-inset px-3 py-2 text-sm text-content break-words max-h-80 overflow-y-auto">
            {outputView === 'text' ? <div className="whitespace-pre-wrap">{body}</div> : <Markdown content={body} />}
          </div>
        ) : (
          <p className="text-sm text-content-tertiary italic py-2">{t('records_no_output')}</p>
        )}
      </div>
    </Modal>
  )
}

export default RunDetailModal
