import React, { useEffect, useState } from 'react'
import { createPortal } from 'react-dom'
import { Check, GitCompareArrows, Loader2, X } from 'lucide-react'
import { t } from '../../i18n'
import apiClient from '../../api/client'
import type { AssetCompare } from '../../assetsTypes'
import type { BoardApproval } from '../../taskTypes'
import { useAssetsStore } from '../../store/assetsStore'
import { useConfirmStore } from '../../store/confirmStore'
import { useTaskStore } from '../../store/taskStore'
import Markdown from '../Markdown'
import { DiffCounts, DiffNote, DiffTable, Spinner } from './parts'

interface Choice {
  label: string
  /** The version this choice switches the file to; empty for keeping it as it is. */
  blob: string
  view: AssetCompare | null
  failed: boolean
}

function choicesOf(appr: BoardApproval): Choice[] {
  const payload = appr.payload || {}
  const versions = Array.isArray(payload.versions) ? (payload.versions as { sha?: string }[]) : null
  const blobs = versions ? versions.map((v) => v.sha || '') : [String(payload.other_sha || '')]
  return (appr.options || []).map((label, i) => ({ label, blob: i ? blobs[i - 1] || '' : '', view: null, failed: false }))
}

/** A sync conflict from the inbox: every choice with what it does to the file,
 *  so the user picks from the diff rather than from the card's summary. */
const AssetsConflictDialog: React.FC = () => {
  const appr = useAssetsStore((s) => s.conflict)
  const close = useAssetsStore((s) => s.closeConflict)
  const reloadSync = useAssetsStore((s) => s.load)
  const [choices, setChoices] = useState<Choice[]>([])
  const [selected, setSelected] = useState(0)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  const path = String(appr?.payload?.path || '')

  useEffect(() => {
    if (!appr) return
    const list = choicesOf(appr)
    setChoices(list)
    setSelected(list.length > 1 ? 1 : 0)
    setBusy(false)
    setError('')
    let alive = true
    list.forEach((choice, i) => {
      if (!choice.blob) return
      apiClient
        .compareAsset(path, choice.blob)
        .then((data) => {
          if (data.status !== 'success' || !data.compare) throw new Error(data.message)
          const view = data.compare
          if (alive) setChoices((cs) => cs.map((c, j) => (j === i ? { ...c, view } : c)))
        })
        .catch(() => {
          if (alive) setChoices((cs) => cs.map((c, j) => (j === i ? { ...c, failed: true } : c)))
        })
    })
    return () => {
      alive = false
    }
  }, [appr, path])

  useEffect(() => {
    if (!appr) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !busy && !useConfirmStore.getState().pending) close()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [appr, busy, close])

  if (!appr) return null

  const pick = async () => {
    if (busy) return
    setBusy(true)
    setError('')
    try {
      await apiClient.decideApproval(appr.id, 'approve', { choice: selected })
      const tasks = useTaskStore.getState()
      tasks.setPendingApprovals(Math.max(0, tasks.pendingApprovals - 1))
      tasks.bump()
      close()
      void reloadSync()
    } catch (e) {
      setBusy(false)
      setError((e as Error)?.message || t('assets_err_generic'))
    }
  }

  // The file as it is now, from whichever comparison came back first.
  const now = () => {
    const loaded = choices.find((c) => c.view)
    if (!loaded?.view) {
      return choices.some((c) => c.blob && !c.failed) ? <Spinner /> : <DiffNote>{t('assets_history_failed')}</DiffNote>
    }
    const view = loaded.view
    if (!view.exists) return <DiffNote>{t('assets_conflict_missing')}</DiffNote>
    if (typeof view.current !== 'string') {
      return <DiffNote>{t(view.binary ? 'assets_diff_binary' : 'assets_diff_large')}</DiffNote>
    }
    return (
      <pre className="m-0 px-3.5 py-2.5 font-mono text-xs leading-5 whitespace-pre-wrap break-words text-content">
        {view.current}
      </pre>
    )
  }

  const choice = choices[selected]
  let body: React.ReactNode = null
  if (choice) {
    if (!selected) body = now()
    else if (choice.view) body = <DiffTable file={choice.view} />
    else if (choice.failed) body = <DiffNote>{t('assets_history_failed')}</DiffNote>
    else body = <Spinner />
  }

  return createPortal(
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget && !busy) close()
      }}
    >
      <div className="w-[min(1080px,calc(100vw-32px))] h-[min(720px,calc(100vh-48px))] flex flex-col rounded-card border border-default bg-elevated shadow-xl overflow-hidden">
        <div className="flex items-center gap-3 px-5 py-3.5 border-b border-default flex-shrink-0">
          <GitCompareArrows size={16} className="text-warning" />
          <h3 className="font-semibold text-content flex-shrink-0">{t('assets_conflict_title')}</h3>
          <span className="font-mono text-xs text-content-tertiary truncate">{path}</span>
          <button
            type="button"
            onClick={close}
            disabled={busy}
            className="ml-auto p-1 -mr-1 rounded-md text-content-tertiary hover:text-content hover:bg-surface-2 cursor-pointer disabled:opacity-40"
          >
            <X size={16} />
          </button>
        </div>
        <div className="flex-1 min-h-0 flex">
          <div className="w-[288px] max-w-[44%] flex-shrink-0 overflow-y-auto p-2 border-r border-default">
            {choices.map((c, i) => (
              <button
                key={i}
                type="button"
                onClick={() => {
                  setSelected(i)
                  setError('')
                }}
                className={`w-full flex items-start gap-2 px-2 py-[7px] rounded-[7px] text-left cursor-pointer transition-colors ${
                  i === selected ? 'bg-[color-mix(in_srgb,var(--accent)_10%,transparent)]' : 'hover:bg-surface-2'
                }`}
              >
                <span className="mt-px w-[18px] h-[18px] flex-shrink-0 inline-flex items-center justify-center rounded-[5px] text-content-tertiary bg-surface-2">
                  {i ? <GitCompareArrows size={10} /> : <Check size={10} />}
                </span>
                <div className="min-w-0 flex-1">
                  <div className={`text-[12.5px] leading-normal text-content truncate ${i === selected ? 'font-medium' : ''}`}>
                    {c.label}
                  </div>
                  <div className="mt-px text-[11px] text-content-tertiary truncate">
                    {!i ? (
                      t('assets_conflict_keep')
                    ) : c.view ? (
                      <DiffCounts added={c.view.added} removed={c.view.removed} />
                    ) : c.failed ? (
                      t('assets_history_failed')
                    ) : (
                      '…'
                    )}
                  </div>
                </div>
              </button>
            ))}
          </div>
          <div className="flex-1 min-w-0 overflow-y-auto px-[22px] pt-[18px] pb-6">
            {choice && (
              <>
                <div className="flex items-start gap-3">
                  <div className="min-w-0 flex-1">
                    <div className="font-semibold text-content truncate">{choice.label}</div>
                    <div className="mt-0.5 text-xs text-content-tertiary">
                      {t(selected ? 'assets_conflict_change' : 'assets_conflict_keep')}
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={() => void pick()}
                    disabled={busy}
                    className="inline-flex items-center gap-1.5 h-8 px-3 rounded-btn text-xs font-medium bg-accent text-accent-contrast hover:bg-accent-hover cursor-pointer transition-colors disabled:opacity-50 disabled:cursor-not-allowed"
                  >
                    {busy ? <Loader2 size={12} className="animate-spin" /> : <Check size={12} />}
                    {t('assets_conflict_pick')}
                  </button>
                </div>
                {appr.summary && (
                  <div className="mt-3 rounded-lg bg-surface-2 px-3 py-2 [&_.msg-content]:text-xs [&_.msg-content]:text-content-secondary">
                    <Markdown content={appr.summary} />
                  </div>
                )}
                {error && <div className="mt-3 text-xs text-danger">{error}</div>}
                <div className="mt-4 rounded-[10px] border border-default overflow-hidden">{body}</div>
              </>
            )}
          </div>
        </div>
      </div>
    </div>,
    document.body,
  )
}

export default AssetsConflictDialog
