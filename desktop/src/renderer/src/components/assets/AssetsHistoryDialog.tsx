import React, { useCallback, useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { ChevronRight, FileText, History, RotateCcw, X } from 'lucide-react'
import { t, tf } from '../../i18n'
import apiClient from '../../api/client'
import type { AssetDiff, AssetVersion, AssetVersionDetail } from '../../assetsTypes'
import { askConfirm, useConfirmStore } from '../../store/confirmStore'
import { useAssetsStore } from '../../store/assetsStore'
import Tooltip from '../Tooltip'
import { Btn } from '../../pages/settings/primitives'
import {
  GRAPH_COLORS,
  GRAPH_LANE,
  GRAPH_NODE_Y,
  assetsTime,
  isFirstVersion,
  versionGraph,
  versionBy,
  versionTitle,
  type GraphRow,
  type VersionGraph,
} from './assetsFormat'
import { DiffCounts, DiffTable, FileStatus, KindIcon, Spinner } from './parts'

const PAGE = 40
const BTN = '!h-7 !px-2.5 !py-0 !text-xs inline-flex items-center justify-center gap-1 whitespace-nowrap'

// ---------------------------------------------------------------------------
// The devices' lines beside the list
// ---------------------------------------------------------------------------

const laneX = (i: number) => 8 + i * GRAPH_LANE
const stroke = (c: number) => GRAPH_COLORS[c % GRAPH_COLORS.length]

function GraphCell({ graph, row, between }: { graph: VersionGraph; row?: GraphRow; between?: GraphRow['after'] }) {
  const y = GRAPH_NODE_Y
  const line = (key: string, x1: number, y1: number | string, x2: number, y2: number | string, c: number) => (
    <line key={key} x1={x1} y1={y1} x2={x2} y2={y2} stroke={stroke(c)} />
  )
  let body: React.ReactNode
  if (!row) {
    body = (between || []).map((l, i) => (l ? line(`b${i}`, laneX(i), 0, laneX(i), '100%', l.color) : null))
  } else {
    body = (
      <>
        {row.through.map(([i, c]) => line(`t${i}`, laneX(i), 0, laneX(i), '100%', c))}
        {row.into.map(([i, c]) => line(`i${i}`, laneX(i), 0, laneX(row.col), y, c))}
        {row.down && line('d', laneX(row.col), y, laneX(row.col), '100%', row.color)}
        {row.joins.map(([j, c]) => line(`j${j}`, laneX(row.col), y, laneX(j), '100%', c))}
        <circle
          cx={laneX(row.col)}
          cy={y}
          r={row.merge ? 4 : 3.5}
          fill={stroke(row.color)}
          stroke={stroke(row.color)}
          className={row.merge ? 'is-merge' : ''}
        />
      </>
    )
  }
  return (
    <svg className="assets-graph" width={graph.width} height="100%">
      {body}
    </svg>
  )
}

// ---------------------------------------------------------------------------
// The dialog
// ---------------------------------------------------------------------------

/** Every version of the user's assets with its diff; undoing one, or putting a file back as it was. */
const AssetsHistoryDialog: React.FC = () => {
  const path = useAssetsStore((s) => s.historyPath)
  const close = useAssetsStore((s) => s.closeHistory)
  const openHistory = useAssetsStore((s) => s.openHistory)
  const self = useAssetsStore((s) => s.sync?.self)
  const reloadSync = useAssetsStore((s) => s.load)

  const [versions, setVersions] = useState<AssetVersion[]>([])
  const [more, setMore] = useState(false)
  const [loading, setLoading] = useState(false)
  const [failed, setFailed] = useState(false)
  const [selected, setSelected] = useState('')
  const [detail, setDetail] = useState<AssetVersionDetail | null>(null)
  const [detailState, setDetailState] = useState<'idle' | 'loading' | 'failed'>('idle')
  const [detailError, setDetailError] = useState('')
  const [toast, setToast] = useState('')
  const loadingRef = useRef(false)
  const selectedRef = useRef('')
  // The list a page belongs to; a page for an older one is dropped.
  const listRef = useRef(0)

  const open = path !== null

  const select = useCallback(async (id: string) => {
    selectedRef.current = id
    setSelected(id)
    setDetailError('')
    setDetailState('loading')
    try {
      const data = await apiClient.getAssetsVersion(id)
      if (selectedRef.current !== id) return
      if (data.status !== 'success' || !data.version) throw new Error(data.message)
      setDetail(data.version)
      setDetailState('idle')
    } catch {
      if (selectedRef.current === id) setDetailState('failed')
    }
  }, [])

  const loadPage = useCallback(
    async (offset: number, filter: string) => {
      if (loadingRef.current && offset) return
      loadingRef.current = true
      const list = offset ? listRef.current : ++listRef.current
      setLoading(true)
      if (!offset) setFailed(false)
      try {
        const data = await apiClient.getAssetsLog(PAGE, offset, filter)
        if (list !== listRef.current) return
        if (data.status !== 'success') throw new Error(data.message)
        const page = data.versions || []
        setVersions((v) => (offset ? v.concat(page) : page))
        setMore(!!data.more)
        if (!offset) {
          if (page.length) void select(page[0].id)
          else {
            selectedRef.current = ''
            setSelected('')
            setDetail(null)
          }
        }
      } catch {
        if (list === listRef.current && !offset) setFailed(true)
      } finally {
        if (list === listRef.current) {
          loadingRef.current = false
          setLoading(false)
        }
      }
    },
    [select],
  )

  useEffect(() => {
    if (path === null) return
    setVersions([])
    setMore(false)
    setDetail(null)
    setDetailState('idle')
    setDetailError('')
    selectedRef.current = ''
    setSelected('')
    void loadPage(0, path)
  }, [path, loadPage])

  useEffect(() => {
    if (!open) return
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !useConfirmStore.getState().pending) close()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open, close])

  useEffect(() => {
    if (!toast) return
    const timer = setTimeout(() => setToast(''), 2400)
    return () => clearTimeout(timer)
  }, [toast])

  if (!open) return null

  const afterChange = () => {
    setToast(t('assets_done'))
    void loadPage(0, path)
    void reloadSync()
    useAssetsStore.getState().noteChange()
  }

  const revert = async (id: string) => {
    const ok = await askConfirm({ titleKey: 'assets_revert', msgKey: 'assets_revert_confirm', okKey: 'assets_revert', tone: 'primary' })
    if (!ok) return
    try {
      const data = await apiClient.revertAssetsVersion(id)
      if (data.status === 'success') return afterChange()
      setDetailError(
        data.reason === 'changed_since'
          ? tf('assets_err_changed_since', { files: (data.paths || []).join(', ') })
          : data.message || t('assets_err_generic'),
      )
    } catch {
      setDetailError(t('assets_err_generic'))
    }
  }

  const restore = async (file: string, version: string, key: 'assets_restore' | 'assets_restore_deleted') => {
    const ok = await askConfirm({
      titleKey: key,
      msgKey: key === 'assets_restore_deleted' ? 'assets_restore_deleted_confirm' : 'assets_restore_confirm',
      okKey: key,
      tone: 'primary',
      vars: { path: file },
    })
    if (!ok) return
    try {
      const data = await apiClient.restoreAsset(file, version)
      if (data.status === 'success') return afterChange()
      setDetailError(data.message || t('assets_err_generic'))
    } catch {
      setDetailError(t('assets_err_generic'))
    }
  }

  const graph = versionGraph(versions, !!path, self)
  const pad = graph ? { paddingLeft: graph.width + 4 } : undefined

  let lastDay = ''
  const rows = versions.map((v, n) => {
    const day = new Date(v.time * 1000).toLocaleDateString()
    const head =
      day !== lastDay ? (
        <div
          key={`d${v.id}`}
          className="relative px-2 pt-3 pb-1 text-[10.5px] font-medium tracking-[0.02em] text-content-tertiary"
          style={pad}
        >
          {graph && <GraphCell graph={graph} between={n ? graph.rows[n - 1].after : []} />}
          {day}
        </div>
      ) : null
    lastDay = day
    const active = v.id === selected
    return (
      <React.Fragment key={v.id}>
        {head}
        <button
          type="button"
          onClick={() => void select(v.id)}
          style={pad}
          className={`relative w-full flex items-start gap-2 px-2 py-[7px] rounded-[7px] text-left cursor-pointer transition-colors ${
            active ? 'bg-[color-mix(in_srgb,var(--accent)_10%,transparent)]' : 'hover:bg-surface-2'
          }`}
        >
          {graph && <GraphCell graph={graph} row={graph.rows[n]} />}
          <span className="mt-px">
            <KindIcon version={v} />
          </span>
          <div className="min-w-0 flex-1">
            <div className={`flex items-center gap-1.5 min-w-0 text-[12.5px] leading-normal text-content ${active ? 'font-medium' : ''}`}>
              <span className="truncate">{versionTitle(v)}</span>
              {!!(v.conflicts || []).length && (
                <span className="flex-shrink-0 inline-flex items-center h-[18px] px-1.5 rounded-full text-[10.5px] font-medium text-warning bg-[color-mix(in_srgb,var(--warning)_14%,transparent)]">
                  {t('assets_conflict_chip')}
                </span>
              )}
            </div>
            <div className="mt-px text-[11px] text-content-tertiary truncate">
              {versionBy(v)} · {assetsTime(v.time)}
            </div>
          </div>
        </button>
      </React.Fragment>
    )
  })

  let list: React.ReactNode
  if (!versions.length && loading) list = <Spinner />
  else if (!versions.length && failed) list = <Empty>{t('assets_history_failed')}</Empty>
  else {
    list = (
      <>
        {graph && (
          <div className="flex flex-wrap gap-x-3 gap-y-1 px-2 pt-2.5 pb-0.5 text-[11px] text-content-tertiary">
            {graph.devices.map((d) => (
              <span key={`${d.color}-${d.name}`} className="inline-flex items-center gap-1.5 min-w-0">
                <i className="w-[7px] h-[7px] rounded-full flex-shrink-0" style={{ background: stroke(d.color) }} />
                {d.name}
              </span>
            ))}
          </div>
        )}
        {rows}
        {more && (
          <button
            type="button"
            disabled={loading}
            onClick={() => void loadPage(versions.length, path)}
            className="w-full py-3 text-xs text-accent hover:underline cursor-pointer disabled:opacity-50"
          >
            {t('assets_more')}
          </button>
        )}
      </>
    )
  }

  let body: React.ReactNode
  if (!versions.length && !loading && !failed) body = <Empty full>{t('assets_history_empty')}</Empty>
  else if (detailState === 'loading' && (!detail || detail.id !== selected)) body = <Spinner />
  else if (detailState === 'failed') body = <Empty>{t('assets_history_failed')}</Empty>
  else if (detail) body = <Detail v={detail} error={detailError} onRevert={revert} onRestore={restore} onFilter={openHistory} />

  return createPortal(
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/40 p-4"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) close()
      }}
    >
      <div className="w-[min(1180px,calc(100vw-32px))] h-[min(820px,calc(100vh-48px))] flex flex-col rounded-card border border-default bg-elevated shadow-xl overflow-hidden">
        <div className="flex items-center gap-3 px-5 py-3.5 border-b border-default flex-shrink-0">
          <History size={16} className="text-content-tertiary" />
          <h3 className="font-semibold text-content">{t('assets_history')}</h3>
          {path && (
            <span className="inline-flex items-center gap-1.5 h-6 pl-2 pr-1 min-w-0 rounded-full text-xs bg-accent-soft text-accent">
              <FileText size={11} className="flex-shrink-0" />
              <span className="font-mono truncate max-w-[420px]">{path}</span>
              <button
                type="button"
                onClick={() => openHistory('')}
                className="p-0.5 rounded-full hover:bg-[color-mix(in_srgb,var(--accent)_15%,transparent)] cursor-pointer"
              >
                <X size={11} />
              </button>
            </span>
          )}
          <button
            type="button"
            onClick={close}
            className="ml-auto p-1 -mr-1 rounded-md text-content-tertiary hover:text-content hover:bg-surface-2 cursor-pointer"
          >
            <X size={16} />
          </button>
        </div>
        <div className="flex-1 min-h-0 flex">
          <div className="w-[288px] max-w-[44%] flex-shrink-0 overflow-y-auto px-2 pt-1 pb-3 border-r border-default">{list}</div>
          <div className="flex-1 min-w-0 overflow-y-auto px-[22px] pt-[18px] pb-6">{body}</div>
        </div>
      </div>
      {toast && (
        <div className="art-toast show" style={{ position: 'fixed', zIndex: 70 }}>
          {toast}
        </div>
      )}
    </div>,
    document.body,
  )
}

const Empty: React.FC<{ full?: boolean; children: React.ReactNode }> = ({ full, children }) => (
  <div className={`${full ? 'h-full flex items-center justify-center' : 'py-10 text-center'} text-sm text-content-tertiary`}>
    {children}
  </div>
)

function Detail({
  v,
  error,
  onRevert,
  onRestore,
  onFilter,
}: {
  v: AssetVersionDetail
  error: string
  onRevert: (id: string) => void
  onRestore: (path: string, version: string, key: 'assets_restore' | 'assets_restore_deleted') => void
  onFilter: (path: string) => void
}) {
  const first = isFirstVersion(v)
  const when = new Date(v.time * 1000).toLocaleString()
  return (
    <>
      <div className="flex items-start gap-3">
        <div className="min-w-0 flex-1">
          <div className="font-semibold text-content truncate">{versionTitle(v)}</div>
          <div className="mt-0.5 text-xs text-content-tertiary">
            {versionBy(v)} · {when} · <span className="font-mono">{v.id.slice(0, 8)}</span>
          </div>
        </div>
        {!first && !!v.files.length && (
          <Btn onClick={() => onRevert(v.id)} className="!h-8 !px-3 !py-0 !text-xs inline-flex items-center gap-1.5 whitespace-nowrap">
            <RotateCcw size={12} />
            {t('assets_revert')}
          </Btn>
        )}
      </div>
      {!!(v.conflicts || []).length && (
        <div className="mt-3 text-xs text-warning bg-[color-mix(in_srgb,var(--warning)_9%,transparent)] rounded-lg px-3 py-2">
          {tf('assets_detail_conflicts', { files: v.conflicts.join(', ') })}
        </div>
      )}
      {first && (
        <div className="mt-3 text-xs text-content-secondary bg-surface-2 rounded-lg px-3 py-2">
          {tf('assets_first_note', { name: v.device_name || '' })}
        </div>
      )}
      {error && <div className="mt-3 text-xs text-danger">{error}</div>}
      <div className="mt-4 grid gap-3">
        {!v.files.length ? (
          <div className="text-sm text-content-tertiary">{t('assets_diff_empty')}</div>
        ) : (
          v.files.map((f) => {
            // A deleted file comes back as it was just before; anything else as this version left it.
            const restoreTo = f.status === 'deleted' ? v.parents[0] || '' : v.id
            return (
              <FileCard
                key={`${v.id}:${f.path}`}
                versionId={v.id}
                file={f}
                restoreTo={restoreTo}
                startOpen={v.files.length <= OPEN_UP_TO}
                onRestore={onRestore}
                onFilter={onFilter}
              />
            )
          })
        )}
      </div>
    </>
  )
}

/** A version changing this few files shows their diffs straight away; a larger one only when asked. */
const OPEN_UP_TO = 3

/** One changed file; its diff is fetched the first time it is opened. */
function FileCard({
  versionId,
  file,
  restoreTo,
  startOpen,
  onRestore,
  onFilter,
}: {
  versionId: string
  file: AssetVersionDetail['files'][number]
  restoreTo: string
  startOpen: boolean
  onRestore: (path: string, version: string, key: 'assets_restore' | 'assets_restore_deleted') => void
  onFilter: (path: string) => void
}) {
  const [open, setOpen] = useState(startOpen)
  // An older server sends every diff with the version.
  const [diff, setDiff] = useState<AssetDiff | null>(Array.isArray(file.lines) ? (file as AssetDiff) : null)
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    if (!open || diff) return
    let live = true
    setFailed(false)
    apiClient
      .getAssetsFileDiff(versionId, file.path)
      .then((d) => live && setDiff(d))
      .catch(() => live && setFailed(true))
    return () => {
      live = false
    }
  }, [open, diff, versionId, file.path])

  const key = file.status === 'deleted' ? 'assets_restore_deleted' : 'assets_restore'
  const added = diff?.added ?? file.added ?? 0
  const removed = diff?.removed ?? file.removed ?? 0
  let body: React.ReactNode = null
  if (open) {
    if (diff) body = <DiffTable file={diff} />
    else if (failed) body = <div className="px-3 py-4 text-xs text-content-tertiary">{t('assets_history_failed')}</div>
    else body = <Spinner />
  }
  return (
    <div className="rounded-[10px] border border-default overflow-hidden">
      <div className={`flex flex-wrap items-center gap-2 px-2.5 py-2 bg-surface-2 ${open ? 'border-b border-default' : ''}`}>
        <button
          type="button"
          onClick={() => setOpen((o) => !o)}
          className="flex items-center gap-2 flex-1 min-w-[160px] text-left cursor-pointer"
        >
          <ChevronRight
            size={12}
            className={`flex-shrink-0 text-content-tertiary transition-transform ${open ? 'rotate-90' : ''}`}
          />
          <FileStatus status={file.status} />
          <span className="font-mono text-xs text-content truncate">{file.path}</span>
        </button>
        {(added > 0 || removed > 0) && <DiffCounts added={added} removed={removed} />}
        <Btn className={BTN} onClick={() => onFilter(file.path)}>
          {t('assets_file_history')}
        </Btn>
        {restoreTo && (
          <Tooltip label={t(`${key}_tip`)}>
            <Btn className={BTN} onClick={() => onRestore(file.path, restoreTo, key)}>
              {t(key)}
            </Btn>
          </Tooltip>
        )}
      </div>
      {body}
    </div>
  )
}

export default AssetsHistoryDialog
