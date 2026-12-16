import React from 'react'
import { useNavigate } from 'react-router-dom'
import { ChevronRight, ListChecks } from 'lucide-react'
import { t } from '../i18n'

/** A background task under the reply that started it; opening it shows its progress. */
const TaskLinkCard: React.FC<{ taskId: number; name?: string }> = ({ taskId, name }) => {
  const navigate = useNavigate()
  return (
    <div
      role="button"
      tabIndex={0}
      onClick={() => navigate(`/task/${taskId}`)}
      onKeyDown={(e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault()
          navigate(`/task/${taskId}`)
        }
      }}
      title={t('bg_task_card_tip')}
      className="inline-flex items-center gap-2.5 max-w-full mt-2 pl-3 pr-2 py-2 rounded-xl border border-default bg-surface-2 cursor-pointer hover:border-accent transition-colors"
    >
      <ListChecks size={15} className="shrink-0 text-accent" />
      <span className="min-w-0 truncate text-[13px] font-medium text-content">{name || t('bg_task_card_name')}</span>
      <span className="shrink-0 text-[11px] text-content-tertiary">#{taskId}</span>
      <ChevronRight size={13} className="shrink-0 text-content-tertiary" />
    </div>
  )
}

export default TaskLinkCard
