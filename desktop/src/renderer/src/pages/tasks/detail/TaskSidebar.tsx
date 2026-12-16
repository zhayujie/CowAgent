// The task's properties alongside its activity: facts, then where it reports
// and where it stops to ask, changed in place and saved as they change.
import React, { useEffect, useRef, useState } from 'react'
import { Check, Loader2 } from 'lucide-react'
import { t } from '../../../i18n'
import apiClient from '../../../api/client'
import AgentAvatar from '../../../components/AgentAvatar'
import { FieldTip } from '../../settings/primitives'
import TargetPicker from '../shared/TargetPicker'
import CheckpointEditor from '../shared/CheckpointEditor'
import { useTaskStore } from '../../../store/taskStore'
import { duration, fullTime, taskSource } from '../taskFormat'
import { StatusPill, TaskRefLink } from './status'
import { speakerName, type Speaker } from './TranscriptItems'
import type { BoardTask, BoardTaskDetail, TaskTargetRef } from '../../../taskTypes'

// A new task reports where the last one did (read by the create dialog).
const TARGET_STORE = 'cow_task_target'

const targetKey = (target: TaskTargetRef | null): string =>
  target && target.receiver ? `${target.instance_id || ''}\n${target.receiver}` : ''

const Fact: React.FC<{ label: string; children: React.ReactNode }> = ({ label, children }) => (
  <div>
    <div className="text-xs text-content-tertiary mb-0.5">{label}</div>
    <div className="text-content">{children}</div>
  </div>
)

const SECTION = 'pb-4 mb-4 border-b border-subtle last:pb-0 last:mb-0 last:border-0'

type SaveState = { kind: 'idle' } | { kind: 'saving' } | { kind: 'saved' } | { kind: 'error'; message: string }

const SavedFlag: React.FC<{ state: SaveState }> = ({ state }) => {
  if (state.kind === 'saving') return <Loader2 size={10} className="animate-spin text-accent" />
  if (state.kind === 'saved') {
    return (
      <span className="inline-flex items-center gap-1 font-normal text-[11.5px] text-accent">
        <Check size={10} />
        {t('board_saved')}
      </span>
    )
  }
  if (state.kind === 'error') return <span className="font-normal text-[11.5px] text-danger truncate">{state.message}</span>
  return null
}

function useSave(taskId: number, onSaved: (task: BoardTask) => void) {
  const [state, setState] = useState<SaveState>({ kind: 'idle' })
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null)
  useEffect(() => () => {
    if (timer.current) clearTimeout(timer.current)
  }, [])
  const save = async (changes: { target?: TaskTargetRef | null; checkpoints?: string[] }) => {
    if (timer.current) clearTimeout(timer.current)
    setState({ kind: 'saving' })
    try {
      const task = await apiClient.updateBoardTask(taskId, changes)
      onSaved(task)
      setState({ kind: 'saved' })
      timer.current = setTimeout(() => setState({ kind: 'idle' }), 1500)
      useTaskStore.getState().bump()
      return true
    } catch (err) {
      setState({ kind: 'error', message: (err as Error).message || t('board_action_failed') })
      return false
    }
  }
  return { state, save }
}

/**
 * Built once per task: the settings keep their own state (an open picker, a
 * half-typed approval point) across polls, so only the facts follow them.
 */
const TaskSettings: React.FC<{ task: BoardTaskDetail; onSaved: (task: BoardTask) => void }> = ({ task, onSaved }) => {
  const [target, setTarget] = useState<TaskTargetRef | null>(
    task.target && task.target.receiver ? { instance_id: task.target.instance_id || '', receiver: task.target.receiver } : null
  )
  const [checkpoints, setCheckpoints] = useState<string[]>(task.checkpoints || [])
  const targetSave = useSave(task.id, onSaved)
  const checkpointSave = useSave(task.id, onSaved)
  // A scheduled run reports wherever its schedule says.
  const showTarget = task.source !== 'schedule'

  const changeTarget = async (next: TaskTargetRef | null) => {
    setTarget(next)
    if (await targetSave.save({ target: next })) {
      try {
        localStorage.setItem(TARGET_STORE, targetKey(next))
      } catch {
        /* storage unavailable */
      }
    }
  }

  const changeCheckpoints = (next: string[]) => {
    setCheckpoints(next)
    void checkpointSave.save({ checkpoints: next })
  }

  const head = (label: string, tip: string, state: SaveState) => (
    <div className="flex items-center gap-2 mb-2 text-xs font-medium text-content-secondary">
      {label}
      <FieldTip tip={tip} />
      <SavedFlag state={state} />
    </div>
  )

  return (
    <>
      {showTarget && (
        <div className={SECTION}>
          {head(t('board_field_target'), t('board_target_tip'), targetSave.state)}
          <TargetPicker value={target} onChange={changeTarget} />
        </div>
      )}
      <div className={SECTION}>
        {head(t('board_field_checkpoints'), t('board_checkpoints_tip'), checkpointSave.state)}
        <CheckpointEditor value={checkpoints} onChange={changeCheckpoints} />
      </div>
    </>
  )
}

interface TaskSidebarProps {
  task: BoardTaskDetail
  agent: Speaker
  onOpenTask: (id: number) => void
  onSaved: (task: BoardTask) => void
  className?: string
}

const TaskSidebar: React.FC<TaskSidebarProps> = ({ task, agent, onOpenTask, onSaved, className = '' }) => {
  const source = taskSource(task)
  const SourceIcon = source.icon
  return (
    <aside className={`p-4 rounded-xl border border-default bg-surface ${className}`}>
      <div className={SECTION}>
        <div className="flex flex-col gap-3 text-[13px]">
          <Fact label={t('board_meta_status')}>
            <StatusPill task={task} />
          </Fact>
          <Fact label={t('record_detail_agent')}>
            <span className="inline-flex items-center gap-1.5 min-w-0 text-content-secondary">
              <AgentAvatar agent={agent} size={20} />
              <span className="truncate">{speakerName(agent)}</span>
            </span>
          </Fact>
          {task.model && <Fact label={t('board_field_model')}>{task.model}</Fact>}
          <Fact label={t('board_meta_source')}>
            <span className="inline-flex items-center gap-1 px-2 rounded-full bg-surface-2 text-content-tertiary text-[10.5px] leading-4 whitespace-nowrap">
              <SourceIcon size={9} />
              {t(source.labelKey)}
            </span>
          </Fact>
          <Fact label={t('board_meta_created')}>{fullTime(task.created_at)}</Fact>
          {!!task.started_at && (
            <Fact label={t('board_meta_duration')}>
              {duration(
                task.started_at,
                task.status === 'running' || task.status === 'stopping' ? 0 : task.finished_at || task.updated_at
              )}
            </Fact>
          )}
          {task.run_count > 1 && <Fact label={t('board_meta_rounds')}>{task.run_count}</Fact>}
          {task.parent && (
            <Fact label={t('board_meta_parent')}>
              <TaskRefLink task={task.parent} onOpen={onOpenTask} />
            </Fact>
          )}
          {task.children && task.children.length > 0 && (
            <Fact label={`${t('board_meta_children')} (${task.children.length})`}>
              <div className="flex flex-col gap-1 max-h-60 overflow-y-auto">
                {task.children.map((child) => (
                  <TaskRefLink key={child.id} task={child} onOpen={onOpenTask} />
                ))}
              </div>
            </Fact>
          )}
        </div>
      </div>
      <TaskSettings key={task.id} task={task} onSaved={onSaved} />
    </aside>
  )
}

export default TaskSidebar
