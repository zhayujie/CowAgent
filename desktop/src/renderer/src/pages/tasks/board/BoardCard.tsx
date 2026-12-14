import React from 'react'
import { CircleAlert, GitCompareArrows, Hand, Loader2, RefreshCw, ShieldAlert, Trash2, X } from 'lucide-react'
import { getLang, t, tf } from '../../../i18n'
import AgentAvatar from '../../../components/AgentAvatar'
import { useAgentStore } from '../../../store/agentStore'
import { duration, relTime, statusDotClass, taskSource } from '../taskFormat'
import type { BoardApproval, BoardTask, BoardTaskStatus } from '../../../taskTypes'

// The theme's status colours carry no alpha channel, so tints are mixed.
export const WARN_SOFT = 'bg-[color-mix(in_srgb,var(--warning)_14%,transparent)]'

export const isOpenStatus = (status: BoardTaskStatus): boolean =>
  status === 'queued' || status === 'running' || status === 'waiting' || status === 'stopping'

/** A dot in the status colour; a running task pulses. */
export const TaskMarker: React.FC<{ status: BoardTaskStatus; inline?: boolean }> = ({ status, inline }) =>
  status === 'running' ? (
    <span className={`relative flex w-2 h-2 flex-shrink-0 ${inline ? '' : 'mt-[5px]'}`}>
      <span className="absolute inset-0 rounded-full bg-info opacity-60 animate-ping" />
      <span className="relative w-2 h-2 rounded-full bg-info" />
    </span>
  ) : (
    <span className={`w-1.5 h-1.5 rounded-full flex-shrink-0 ${inline ? '' : 'mt-[7px]'} ${statusDotClass(status)}`} />
  )

/** "#12 · source · round 2 · stopped" */
export const TaskSub: React.FC<{ task: BoardTask; className?: string }> = ({ task, className = '' }) => {
  const source = taskSource(task)
  const Icon = source.icon
  const parts: React.ReactNode[] = [
    <span key="id" className="font-mono">
      #{task.id}
    </span>,
    <span key="src" className="inline-flex items-center gap-1 min-w-0">
      <Icon size={10} className="flex-shrink-0" />
      <span className="truncate">{t(source.labelKey)}</span>
    </span>,
  ]
  if (task.run_count > 1) parts.push(<span key="round">{tf('board_round', { n: task.run_count })}</span>)
  if (task.status === 'cancelled') parts.push(<span key="st">{t('board_status_cancelled')}</span>)
  return (
    <div className={`flex items-center gap-1.5 min-w-0 text-[11px] text-content-tertiary whitespace-nowrap ${className}`}>
      {parts.map((p, i) => (
        <React.Fragment key={i}>
          {i > 0 && <span className="text-content-disabled">·</span>}
          {p}
        </React.Fragment>
      ))}
    </div>
  )
}

/** Who does the work, shown on every card (single-Agent installs included). */
export const TaskOwner: React.FC<{ agentId: string }> = ({ agentId }) => {
  const agent = useAgentStore(
    (s) => s.agents.find((a) => a.id === agentId) || s.agents.find((a) => a.id === s.defaultAgentId)
  )
  const name = agent ? agent.name || agent.id : agentId
  return (
    <span className="inline-flex items-center gap-1.5 min-w-0 text-content-secondary">
      <AgentAvatar agent={agent || null} size={20} />
      <span className="truncate">{name}</span>
    </span>
  )
}

interface BoardCardProps {
  task: BoardTask
  approvals: BoardApproval[]
  onOpen: () => void
  /** Stop what is open, delete what is finished. */
  onAction: (action: 'cancel' | 'delete') => void
}

const BoardCard: React.FC<BoardCardProps> = ({ task, approvals, onOpen, onAction }) => {
  const { status } = task
  const open = isOpenStatus(status)

  let callout: React.ReactNode = null
  if (status === 'stopping') {
    callout = (
      <div className="flex items-start gap-1.5 mt-2 px-2 py-1.5 rounded-lg text-[11.5px] leading-normal text-content-secondary bg-surface-2">
        <Loader2 size={11} className="mt-[3px] flex-shrink-0 animate-spin" />
        <span className="min-w-0 line-clamp-2 break-words">{t('board_status_stopping')}</span>
      </div>
    )
  } else if (status === 'waiting' && !(task.awaiting_approval ?? approvals.length > 0)) {
    callout = (
      <div className={`flex items-start gap-1.5 mt-2 px-2 py-1.5 rounded-lg text-[11.5px] leading-normal text-warning ${WARN_SOFT}`}>
        <Hand size={11} className="mt-[3px] flex-shrink-0" />
        <span className="min-w-0 line-clamp-2 break-words">{t('board_status_stopped')}</span>
      </div>
    )
  } else if (status === 'waiting' || approvals.length > 0) {
    const what = approvals
      .map((a) => a.label)
      .filter(Boolean)
      .join(getLang() === 'zh' ? '、' : ', ')
    callout = (
      <div className={`flex items-start gap-1.5 mt-2 px-2 py-1.5 rounded-lg text-[11.5px] leading-normal text-warning ${WARN_SOFT}`}>
        <ShieldAlert size={11} className="mt-[3px] flex-shrink-0" />
        <span className="min-w-0 line-clamp-2 break-words">
          {t('board_wait_approval') + (what ? ` · ${what}` : '')}
        </span>
      </div>
    )
  } else if (status === 'failed' && task.error) {
    callout = (
      <div className="flex items-start gap-1.5 mt-2 px-2 py-1.5 rounded-lg text-[11.5px] leading-normal text-danger bg-danger-soft">
        <CircleAlert size={11} className="mt-[3px] flex-shrink-0" />
        <span className="min-w-0 line-clamp-2 break-words">{task.error}</span>
      </div>
    )
  }

  let right: React.ReactNode
  if (status === 'running') {
    right = <span className="flex-shrink-0 tabular-nums text-info">{duration(task.started_at)}</span>
  } else if (status === 'waiting' && approvals.length > 1) {
    right = (
      <span className={`flex-shrink-0 px-[7px] py-px rounded-md text-[10.5px] font-medium text-warning ${WARN_SOFT}`}>
        {tf('board_pending_n', { n: approvals.length })}
      </span>
    )
  } else {
    const when = open ? task.started_at || task.created_at : task.finished_at || task.updated_at
    right = <span className="flex-shrink-0 tabular-nums">{relTime(when)}</span>
  }

  return (
    <article
      onClick={onOpen}
      className="group relative flex-shrink-0 px-3.5 py-3 rounded-xl border border-default bg-surface cursor-pointer transition-[border-color,box-shadow] hover:border-strong hover:shadow-sm"
    >
      {status === 'running' && <span className="absolute left-0 top-3 bottom-3 w-[3px] rounded-full bg-info" />}
      {status !== 'stopping' && (
        <button
          type="button"
          title={t(open ? 'board_cancel_task' : 'board_delete')}
          onClick={(e) => {
            e.stopPropagation()
            onAction(open ? 'cancel' : 'delete')
          }}
          className="absolute top-2 right-2 w-[22px] h-[22px] flex items-center justify-center rounded-md text-content-tertiary opacity-0 group-hover:opacity-100 focus-visible:opacity-100 hover:bg-danger-soft hover:text-danger cursor-pointer transition-[opacity,background-color,color]"
        >
          {open ? <X size={12} /> : <Trash2 size={11} />}
        </button>
      )}
      <div className="flex items-start gap-2 pr-3.5">
        <TaskMarker status={status} />
        <div
          className={`flex-1 min-w-0 text-[13px] font-medium leading-[1.45] line-clamp-2 break-words ${
            status === 'cancelled' ? 'text-content-tertiary' : 'text-content'
          }`}
        >
          {task.title}
        </div>
      </div>
      <TaskSub task={task} className="mt-1.5" />
      {callout}
      <div className="flex items-center justify-between gap-2 mt-2.5 text-[11px] text-content-tertiary">
        <TaskOwner agentId={task.agent_id} />
        {right}
      </div>
    </article>
  )
}

/** A sync conflict belongs to no task, yet waits on the user like one. */
export const isBoardConflict = (appr: BoardApproval): boolean => appr.kind === 'asset_conflict' && !appr.task_id

export const ConflictCard: React.FC<{ approval: BoardApproval; onOpen: () => void }> = ({ approval, onOpen }) => {
  const path = String(approval.payload?.path || approval.label || '')
  const summary = (approval.summary || '').replace(/`/g, '')
  return (
    <article
      onClick={onOpen}
      className="relative flex-shrink-0 px-3.5 py-3 rounded-xl border border-default bg-surface cursor-pointer transition-[border-color,box-shadow] hover:border-strong hover:shadow-sm"
    >
      <div className="flex items-start gap-2">
        <TaskMarker status="waiting" />
        <div className="flex-1 min-w-0 text-[13px] font-medium leading-[1.45] line-clamp-2 break-words text-content">
          {path}
        </div>
      </div>
      <div className="flex items-center gap-1.5 min-w-0 mt-1.5 text-[11px] text-content-tertiary whitespace-nowrap">
        <RefreshCw size={10} className="flex-shrink-0" />
        <span className="truncate">{t('sync_title')}</span>
        <span className="text-content-disabled">·</span>
        <span className="tabular-nums">{relTime(approval.created_at)}</span>
      </div>
      <div className={`flex items-start gap-1.5 mt-2 px-2 py-1.5 rounded-lg text-[11.5px] leading-normal text-warning ${WARN_SOFT}`}>
        <GitCompareArrows size={11} className="mt-[3px] flex-shrink-0" />
        <span className="min-w-0 line-clamp-2 break-words">
          {t('assets_conflict_title') + (summary ? ` · ${summary}` : '')}
        </span>
      </div>
    </article>
  )
}

export default BoardCard
