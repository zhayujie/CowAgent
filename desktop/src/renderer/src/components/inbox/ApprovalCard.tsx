import React, { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { Check, ChevronDown, CircleCheck, CircleMinus, CircleX, ExternalLink, GitCompareArrows, Hand } from 'lucide-react'
import apiClient from '../../api/client'
import { useAssetsStore } from '../../store/assetsStore'
import { t } from '../../i18n'
import Markdown from '../Markdown'
import { Btn, Modal } from '../../pages/settings/primitives'
import { relTime } from '../../pages/tasks/taskFormat'
import type { BoardApproval } from '../../taskTypes'
import { trackShownApproval } from './taskEventNotify'

interface ApprovalCardProps {
  approval: BoardApproval
  /** Called with the approval as decided, once the decision is saved. */
  onDecided?: (approval: BoardApproval) => void
  /** The inbox's tighter layout. */
  compact?: boolean
  /** Called before the card opens a dialog of its own, so a popover holding it can close. */
  onLeave?: () => void
}

const NOTE_MAX_HEIGHT = 160

const SETTLED: Record<string, { icon: typeof CircleCheck; cls: string; key: string }> = {
  approved: { icon: CircleCheck, cls: 'text-accent', key: 'approval_state_approved' },
  rejected: { icon: CircleX, cls: 'text-danger', key: 'approval_state_rejected' },
  expired: { icon: CircleMinus, cls: 'text-content-tertiary', key: 'approval_state_expired' },
  handled: { icon: CircleCheck, cls: 'text-content-tertiary', key: 'approval_state_handled' },
}

const chipBtn =
  'inline-flex items-center justify-center gap-1 px-2.5 py-[3px] rounded-[7px] border text-xs font-medium leading-[18px] cursor-pointer transition-colors disabled:opacity-50 disabled:cursor-not-allowed'
const primaryBtn = `${chipBtn} border-transparent bg-accent text-accent-contrast hover:bg-accent-hover`
const ghostBtn = `${chipBtn} border-strong text-content-secondary bg-surface hover:bg-surface-2`

const ApprovalCard: React.FC<ApprovalCardProps> = ({ approval, onDecided, compact = false, onLeave }) => {
  const navigate = useNavigate()
  const [decided, setDecided] = useState<BoardApproval | null>(null)
  const [note, setNote] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [open, setOpen] = useState(false)
  const [overflows, setOverflows] = useState(false)
  const [rejecting, setRejecting] = useState(false)
  const [rejectNote, setRejectNote] = useState('')
  const [rejectError, setRejectError] = useState('')
  const detailsRef = useRef<HTMLDivElement>(null)
  const noteRef = useRef<HTMLTextAreaElement>(null)

  // A newer copy from the parent (say, after a reload) wins over what was decided here.
  const view = approval.status !== 'pending' ? approval : decided || approval
  const pending = view.status === 'pending'

  useEffect(() => {
    if (!pending) return
    return trackShownApproval(approval.id)
  }, [pending, approval.id])

  // Whether the details are clipped can only be measured once they are laid out.
  useLayoutEffect(() => {
    const el = detailsRef.current
    if (!el) return
    const fit = () => {
      if (!open) setOverflows(el.scrollHeight > el.clientHeight + 4)
    }
    fit()
    if (typeof ResizeObserver !== 'function') return
    const ro = new ResizeObserver(fit)
    ro.observe(el)
    return () => ro.disconnect()
  }, [open, view.summary, compact])

  const decide = async (decision: 'approve' | 'reject', text: string, choice?: number) => {
    setBusy(true)
    setError('')
    try {
      const result = await apiClient.decideApproval(approval.id, decision, { note: text, choice })
      setDecided(result)
      setRejecting(false)
      onDecided?.(result)
      return true
    } catch (e) {
      const message = e instanceof Error ? e.message : String(e)
      if (rejecting) setRejectError(message)
      else setError(message)
      return false
    } finally {
      setBusy(false)
    }
  }

  const onApprove = (choice?: number) => void decide('approve', note.trim(), choice)
  const onReject = () => {
    const text = note.trim()
    if (text) {
      void decide('reject', text)
      return
    }
    setRejectNote('')
    setRejectError('')
    setRejecting(true)
  }
  const submitReject = () => {
    if (!busy) void decide('reject', rejectNote.trim())
  }

  const growNote = () => {
    const el = noteRef.current
    if (!el) return
    el.style.height = 'auto'
    el.style.height = `${Math.min(el.scrollHeight, NOTE_MAX_HEIGHT)}px`
  }

  const options = Array.isArray(view.options) ? view.options : []
  const settled = SETTLED[view.status] || SETTLED.handled

  return (
    <div>
      <div className="rounded-[9px] border border-[color-mix(in_srgb,var(--warning)_35%,transparent)] bg-[color-mix(in_srgb,var(--warning)_7%,transparent)] px-2.5 py-2">
        <div className="flex items-center gap-1.5 text-xs font-semibold text-warning">
          <Hand size={12} className="flex-shrink-0" />
          <span className="truncate">{view.label}</span>
          <span className="ml-auto flex-shrink-0 font-medium opacity-70">#{view.task_id || `A${view.id}`}</span>
        </div>

        {view.summary && (
          <div
            ref={detailsRef}
            className={`mt-1.5 rounded-lg bg-[color-mix(in_srgb,var(--bg-surface)_70%,transparent)] px-2.5 py-2 overflow-y-auto [&_.msg-content]:text-content-secondary ${
              compact ? '[&_.msg-content]:text-[12.5px]' : '[&_.msg-content]:text-[13px]'
            } ${open ? '' : compact ? 'max-h-[140px]' : 'max-h-[320px]'}`}
          >
            <Markdown content={view.summary} />
          </div>
        )}

        {pending && view.can_decide !== false && (
          <textarea
            ref={noteRef}
            rows={1}
            value={note}
            disabled={busy}
            placeholder={view.note_hint || t('approval_note_placeholder')}
            onChange={(e) => {
              setNote(e.target.value)
              growNote()
            }}
            className="block w-full mt-2 px-2.5 py-1.5 rounded-lg border border-default bg-[color-mix(in_srgb,var(--bg-surface)_85%,transparent)] text-[13px] leading-normal text-content placeholder:text-content-tertiary resize-none outline-none focus:border-accent"
          />
        )}

        <div className="flex items-center gap-2 mt-2">
          {pending && view.can_decide === false ? (
            <span className="text-xs text-content-tertiary">
              {t('approval_approvers')}: {(view.approvers || []).map((p) => p.name).join(', ')}
            </span>
          ) : pending ? (
            <div className="flex items-center flex-wrap gap-1.5">
              {/* A sync conflict is decided from its diff, which the card has no room for. */}
              {view.kind === 'asset_conflict' && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => {
                    onLeave?.()
                    useAssetsStore.getState().openConflict(view)
                  }}
                  className={ghostBtn}
                >
                  <GitCompareArrows size={12} />
                  {t('assets_conflict_view')}
                </button>
              )}
              {options.length ? (
                options.map((label, i) => (
                  <button
                    key={i}
                    type="button"
                    disabled={busy}
                    onClick={() => onApprove(i)}
                    className={i === 0 ? primaryBtn : ghostBtn}
                  >
                    {i === 0 && <Check size={12} />}
                    {label}
                  </button>
                ))
              ) : (
                <button type="button" disabled={busy} onClick={() => onApprove()} className={primaryBtn}>
                  <Check size={12} />
                  {t('approval_approve')}
                </button>
              )}
              <button type="button" disabled={busy} onClick={onReject} className={ghostBtn}>
                {t('approval_reject')}
              </button>
            </div>
          ) : (
            <span className={`inline-flex items-center gap-1.5 text-xs font-medium ${settled.cls}`}>
              <settled.icon size={13} />
              {t(settled.key) + (view.choice ? ` · ${view.choice}` : '')}
            </span>
          )}
          {view.summary && (overflows || open) && (
            <button
              type="button"
              onClick={() => setOpen((v) => !v)}
              className="ml-auto flex items-center gap-1.5 whitespace-nowrap text-[12.5px] text-content-tertiary hover:text-accent cursor-pointer"
            >
              <span>{t(open ? 'approval_less' : 'approval_more')}</span>
              <ChevronDown size={11} className={`transition-transform ${open ? 'rotate-180' : ''}`} />
            </button>
          )}
        </div>

        {error && <div className="mt-1.5 text-xs text-danger">{error}</div>}
      </div>

      {compact && view.task_id > 0 && (
        <button
          type="button"
          onClick={() => navigate(`/task/${view.task_id}`)}
          className="mt-1 flex items-center gap-1 max-w-full text-[11px] text-content-tertiary hover:text-accent cursor-pointer text-left"
        >
          <ExternalLink size={9} className="flex-shrink-0" />
          <span className="truncate">
            {`${t('inbox_from_task')} #${view.task_id}${view.task_title ? ` · ${view.task_title}` : ''}`}
            {view.created_at ? ` · ${relTime(view.created_at)}` : ''}
          </span>
        </button>
      )}

      <Modal
        open={rejecting}
        title={t('approval_reject_title')}
        onClose={() => setRejecting(false)}
        footer={
          <>
            <Btn onClick={() => setRejecting(false)}>{t('cancel')}</Btn>
            <Btn variant="danger" disabled={busy} onClick={submitReject}>
              {t('approval_reject')}
            </Btn>
          </>
        }
      >
        <p className="-mt-1 text-xs text-content-tertiary truncate">{`#${view.task_id || `A${view.id}`} · ${view.label || ''}`}</p>
        <div>
          <label className="block text-sm font-medium text-content-secondary mb-1.5">{t('approval_reject_note')}</label>
          <textarea
            autoFocus
            rows={3}
            value={rejectNote}
            placeholder={t('approval_reject_placeholder')}
            onChange={(e) => setRejectNote(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
                e.preventDefault()
                submitReject()
              } else if (e.key === 'Escape') {
                // Keep an enclosing popover (the inbox) open.
                e.stopPropagation()
                setRejecting(false)
              }
            }}
            className="w-full px-3 py-2 rounded-btn border border-default bg-surface text-sm text-content placeholder:text-content-tertiary resize-none outline-none focus:border-accent"
          />
          {rejectError && <p className="mt-2 text-xs text-danger">{rejectError}</p>}
        </div>
      </Modal>
    </div>
  )
}

export default ApprovalCard
