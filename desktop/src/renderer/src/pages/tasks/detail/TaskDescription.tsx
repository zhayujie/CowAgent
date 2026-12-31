// What was asked, as the body under the title (an issue's description), apart
// from the activity below it. A long brief is folded to a screenful.
import React, { useLayoutEffect, useRef, useState } from 'react'
import { ArrowDown, CheckCircle2, ChevronDown, Hand } from 'lucide-react'
import { t, tf } from '../../../i18n'
import Markdown from '../../../components/Markdown'
import { fullTime } from '../taskFormat'
import { taskStopped, tint } from './status'
import { speakerName, type Speaker } from './TranscriptItems'
import type { BoardTaskDetail } from '../../../taskTypes'

const FOLD_PX = 320

function origin(task: BoardTaskDetail, agent: Speaker): string {
  if (task.source === 'chat') return tf('task_desc_from_chat', { agent: speakerName(agent) })
  if (task.source === 'task' && task.parent_id) return tf('task_desc_from_task', { id: task.parent_id })
  return t(task.source === 'schedule' ? 'task_desc_from_schedule' : 'task_desc_from_manual')
}

function jumpTo(selector: string) {
  document.querySelector(selector)?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}

const TaskDescription: React.FC<{ task: BoardTaskDetail; agent: Speaker }> = ({ task, agent }) => {
  const bodyRef = useRef<HTMLDivElement>(null)
  const [foldable, setFoldable] = useState(false)
  const [folded, setFolded] = useState(true)

  useLayoutEffect(() => {
    const el = bodyRef.current
    setFoldable(!!el && el.scrollHeight > FOLD_PX + 80)
    setFolded(true)
  }, [task.id, task.prompt])

  const isFolded = foldable && folded
  return (
    <>
      <section className="mb-6 rounded-xl border border-default bg-surface">
        <div className="flex items-center flex-wrap gap-2 px-4 py-2.5 border-b border-subtle text-[12.5px]">
          <span className="font-semibold text-content">{t('task_desc_title')}</span>
          <span className="text-content-tertiary">
            {origin(task, agent)} · {fullTime(task.created_at)}
          </span>
        </div>
        <div
          ref={bodyRef}
          className={`relative px-4 py-3.5 [&_.msg-content]:leading-[1.7] ${isFolded ? 'max-h-[320px] overflow-hidden' : ''}`}
        >
          <Markdown content={task.prompt || ''} />
          {isFolded && (
            <div className="absolute inset-x-0 bottom-0 h-[72px] bg-gradient-to-b from-transparent to-[color:var(--bg-surface)] pointer-events-none" />
          )}
        </div>
        {foldable && (
          <button
            type="button"
            onClick={() => setFolded((v) => !v)}
            className="flex items-center justify-center gap-1.5 w-full p-2 border-t border-subtle text-[12.5px] text-content-secondary hover:text-accent cursor-pointer"
          >
            <span>{t(folded ? 'task_desc_more' : 'task_desc_less')}</span>
            <ChevronDown size={11} className={`transition-transform ${folded ? '' : 'rotate-180'}`} />
          </button>
        )}
        {task.status === 'done' && task.result ? (
          <div className="px-4 pb-3">
            <button
              type="button"
              onClick={() => jumpTo('#td-result')}
              className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-[12.5px] text-success cursor-pointer ${tint.success}`}
            >
              <CheckCircle2 size={12} />
              <span>{t('task_done_jump')}</span>
              <ArrowDown size={12} />
            </button>
          </div>
        ) : task.status === 'waiting' && !taskStopped(task) ? (
          <div className="px-4 pb-3">
            <button
              type="button"
              onClick={() => jumpTo('[data-pending-approval]')}
              className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-[12.5px] text-warning cursor-pointer ${tint.warning}`}
            >
              <Hand size={12} />
              <span>{t(task.can_approve === false ? 'task_wait_other' : 'task_wait_jump')}</span>
              <ArrowDown size={12} />
            </button>
          </div>
        ) : null}
      </section>
      <div className="mb-3 text-[13px] font-semibold text-content-secondary">{t('task_activity')}</div>
    </>
  )
}

export default TaskDescription
