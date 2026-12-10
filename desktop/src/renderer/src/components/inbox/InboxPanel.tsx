import React, { useCallback, useEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { ArrowRight, CircleCheck, CircleX, Loader2 } from 'lucide-react'
import apiClient from '../../api/client'
import { t } from '../../i18n'
import { useTaskStore } from '../../store/taskStore'
import { useAgentStore, selectMultiAgent, findAgent } from '../../store/agentStore'
import { relTime } from '../../pages/tasks/taskFormat'
import type { BoardApproval, InboxResult } from '../../taskTypes'
import AgentAvatar from '../AgentAvatar'
import ApprovalCard from './ApprovalCard'

interface InboxPanelProps {
  onClose: () => void
  onOpenBoard: () => void
}

const RESULT_LIMIT = 30

const SectionHead: React.FC<{ label: string; children?: React.ReactNode }> = ({ label, children }) => (
  <div className="flex items-center justify-between px-0.5 pt-1 -mb-0.5 text-xs font-medium text-content-tertiary">
    <span>{label}</span>
    {children}
  </div>
)

const linkClass = 'inline-flex items-center gap-1.5 text-xs text-accent hover:text-accent-hover cursor-pointer'

const InboxPanel: React.FC<InboxPanelProps> = ({ onClose, onOpenBoard }) => {
  const navigate = useNavigate()
  const version = useTaskStore((s) => s.version)
  const multiAgent = useAgentStore(selectMultiAgent)
  const [approvals, setApprovals] = useState<BoardApproval[]>([])
  const [results, setResults] = useState<InboxResult[]>([])
  const [loaded, setLoaded] = useState(false)
  const seq = useRef(0)

  const load = useCallback(async () => {
    const id = ++seq.current
    const [appr, inbox] = await Promise.all([
      apiClient.listApprovals('pending').catch(() => null),
      apiClient.getTaskInbox(RESULT_LIMIT).catch(() => null),
    ])
    if (id !== seq.current) return
    const store = useTaskStore.getState()
    if (appr) {
      setApprovals(appr.approvals || [])
      // A full page may not be all of them; the summary's count stands then.
      if (!appr.cursor) store.setPendingApprovals((appr.approvals || []).length)
    }
    if (inbox) {
      setResults(inbox.results || [])
      store.setUnread(inbox.unread || 0)
    }
    setLoaded(true)
  }, [])

  // Reload on open and whenever the summary (or a change made here) moves.
  useEffect(() => {
    void load()
  }, [load, version])

  const changed = () => useTaskStore.getState().bump()

  const openResult = (res: InboxResult) => {
    const store = useTaskStore.getState()
    store.setUnread(store.unreadResults - 1)
    apiClient
      .readBoardTask(res.id)
      .catch(() => {})
      .finally(changed)
    onClose()
    navigate(`/task/${res.id}`)
  }

  const markAllRead = async () => {
    try {
      await apiClient.markTaskInboxRead()
      useTaskStore.getState().setUnread(0)
    } catch {
      /* the next summary corrects the count */
    }
    changed()
  }

  const onDecided = (decided: BoardApproval) => {
    setApprovals((list) => list.filter((a) => a.id !== decided.id))
    const store = useTaskStore.getState()
    store.setPendingApprovals(store.pendingApprovals - 1)
    changed()
  }

  const empty = !approvals.length && !results.length

  return (
    <>
      <div className="flex items-center justify-between px-3.5 py-3 border-b border-default">
        <span className="font-semibold text-sm text-content">{t('inbox_title')}</span>
        <button type="button" onClick={onOpenBoard} className={linkClass}>
          <span>{t('inbox_open_board')}</span>
          <ArrowRight size={11} />
        </button>
      </div>
      <div className="flex-1 min-h-0 overflow-y-auto p-2.5 flex flex-col gap-2">
        {!loaded ? (
          <div className="flex justify-center py-8 text-content-tertiary">
            <Loader2 size={18} className="animate-spin" />
          </div>
        ) : empty ? (
          <div className="py-8 px-3 text-center text-[13px] text-content-tertiary">
            <CircleCheck size={22} className="mx-auto mb-2 text-accent opacity-70" />
            {t('inbox_empty')}
          </div>
        ) : (
          <>
            {/* Headings only matter once both kinds are there. */}
            {approvals.length > 0 && results.length > 0 && <SectionHead label={t('inbox_approvals')} />}
            {approvals.map((appr) => (
              <ApprovalCard key={appr.id} approval={appr} compact onDecided={onDecided} onLeave={onClose} />
            ))}
            {results.length > 0 && (
              <SectionHead label={t('inbox_results')}>
                <button type="button" onClick={markAllRead} className={linkClass}>
                  {t('inbox_mark_all_read')}
                </button>
              </SectionHead>
            )}
            {results.map((res) => {
              const failed = res.status === 'failed'
              const agent = multiAgent ? findAgent(res.agent_id) : undefined
              return (
                <button
                  key={res.id}
                  type="button"
                  onClick={() => openResult(res)}
                  className="flex gap-2.5 w-full px-2.5 py-2 rounded-[10px] border border-subtle text-left cursor-pointer transition-colors hover:bg-surface-2 focus-visible:bg-surface-2 outline-none"
                >
                  {failed ? (
                    <CircleX size={13} className="mt-[3px] flex-shrink-0 text-danger" />
                  ) : (
                    <CircleCheck size={13} className="mt-[3px] flex-shrink-0 text-accent" />
                  )}
                  <div className="flex-1 min-w-0">
                    <div className="flex items-baseline gap-2">
                      <span className="flex-1 min-w-0 truncate text-[13px] font-medium text-content">
                        #{res.id} {res.title}
                      </span>
                      <span className="flex-shrink-0 text-[11px] text-content-tertiary">{relTime(res.finished_at)}</span>
                    </div>
                    {res.preview && (
                      <div
                        className={`mt-0.5 text-xs leading-normal line-clamp-2 break-words ${
                          failed ? 'text-danger' : 'text-content-secondary'
                        }`}
                      >
                        {res.preview}
                      </div>
                    )}
                    {agent && (
                      <div className="mt-1 flex items-center gap-1 text-[11px] text-content-tertiary min-w-0">
                        <AgentAvatar agent={agent} size={12} />
                        <span className="truncate">{agent.name || agent.id}</span>
                      </div>
                    )}
                  </div>
                </button>
              )
            })}
          </>
        )}
      </div>
    </>
  )
}

export default InboxPanel
