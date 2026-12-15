import React, { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { AlertTriangle, Columns2, Eye, Loader2, PenLine, X } from 'lucide-react'
import { t } from '../i18n'
import Markdown from './Markdown'
import Tooltip from './Tooltip'
import { useLightboxStore } from './Lightbox'
import WindowControls from '../layout/WindowControls'
import { usePlatform } from '../hooks/usePlatform'
import { askConfirm, useConfirmStore } from '../store/confirmStore'
import { useMdEditorStore, type MdEditorTarget } from '../store/mdEditorStore'
import { useUIStore } from '../store/uiStore'

type Mode = 'edit' | 'split' | 'preview'

const MODE_KEY = 'cow_md_editor_mode'
const MODES: Mode[] = ['edit', 'split', 'preview']
// Below this width two panes are too narrow to read; split shows the source.
const SPLIT_MIN_WIDTH = 760
// The source pane's share of the width in split mode, set by the divider.
const SPLIT_KEY = 'cow_md_editor_split'
const SPLIT_RANGE = [0.2, 0.8] as const

function readMode(): Mode {
  try {
    const mode = localStorage.getItem(MODE_KEY) as Mode
    return MODES.includes(mode) ? mode : 'split'
  } catch {
    return 'split'
  }
}

function clampSplit(ratio: number): number {
  return Number.isFinite(ratio) ? Math.min(SPLIT_RANGE[1], Math.max(SPLIT_RANGE[0], ratio)) : 0.5
}

function readSplit(): number {
  try {
    return clampSplit(parseFloat(localStorage.getItem(SPLIT_KEY) || ''))
  } catch {
    return 0.5
  }
}

function scrollRatioOf(el: HTMLElement): number {
  const max = el.scrollHeight - el.clientHeight
  return max > 0 ? el.scrollTop / max : 0
}

/**
 * Fullscreen Markdown editor: source on the left, live preview on the right.
 *
 * Covers everything right of the nav rail, so the document gets the whole width
 * while the navigation stays in reach; leaving through the rail goes past the
 * same unsaved-edit guard as the editor's own exit. Saving (the button or
 * Ctrl/Cmd+S) stays in the editor.
 */
const MarkdownEditor: React.FC = () => {
  const target = useMdEditorStore((s) => s.target)
  const seq = useMdEditorStore((s) => s.seq)
  if (!target) return null
  return <EditorBody key={seq} target={target} />
}

const EditorBody: React.FC<{ target: MdEditorTarget }> = ({ target }) => {
  const { isMac, isWin } = usePlatform()
  const navCollapsed = useUIStore((s) => s.navCollapsed)
  const dirty = useMdEditorStore((s) => s.dirty)
  const setDirty = useMdEditorStore((s) => s.setDirty)
  const exit = useMdEditorStore((s) => s.exit)
  const pendingConfirm = useConfirmStore((s) => s.pending)

  const [mode, setModeState] = useState<Mode>(readMode)
  const [narrow, setNarrow] = useState(false)
  const [split, setSplit] = useState(readSplit)
  const [dragging, setDragging] = useState(false)
  const [previewText, setPreviewText] = useState(target.content)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const rootRef = useRef<HTMLDivElement>(null)
  const bodyRef = useRef<HTMLDivElement>(null)
  const taRef = useRef<HTMLTextAreaElement>(null)
  const previewRef = useRef<HTMLDivElement>(null)
  const baseline = useRef(target.content)
  const baseMtime = useRef(target.mtime)
  const savingRef = useRef(false)
  const renderTimer = useRef<ReturnType<typeof setTimeout>>()
  // The pane we last scrolled ourselves, and where to, so its echo is not
  // taken for the user's scroll. Matched by position too: a scroll that fires
  // no event would otherwise leave the flag set and swallow the next real one.
  const scrollIgnore = useRef<{ el: HTMLElement; top: number } | null>(null)

  const shown: Mode = mode === 'split' && narrow ? 'edit' : mode
  const shownRef = useRef(shown)
  shownRef.current = shown

  const flushRender = useCallback(() => {
    clearTimeout(renderTimer.current)
    if (taRef.current) setPreviewText(taRef.current.value)
  }, [])

  const scheduleRender = () => {
    clearTimeout(renderTimer.current)
    if (shownRef.current === 'edit') return
    // Rendering a long document on every keystroke would lag the typing.
    const length = taRef.current?.value.length || 0
    renderTimer.current = setTimeout(flushRender, Math.min(600, 120 + Math.floor(length / 2000)))
  }

  useEffect(() => () => clearTimeout(renderTimer.current), [])

  const scrollTo = (el: HTMLElement, ratio: number) => {
    const max = el.scrollHeight - el.clientHeight
    const top = Math.round(ratio * max)
    if (max <= 0 || Math.abs(el.scrollTop - top) < 2) return
    el.scrollTop = top
    scrollIgnore.current = { el, top: el.scrollTop }
  }

  // Each pane follows the other by how far through the document it is.
  const followScroll = (from: HTMLElement | null, to: HTMLElement | null) => {
    if (!from || !to) return
    const ignore = scrollIgnore.current
    if (ignore?.el === from) {
      scrollIgnore.current = null
      if (Math.abs(from.scrollTop - ignore.top) < 2) return
    }
    if (shownRef.current === 'split') scrollTo(to, scrollRatioOf(from))
  }

  // A fresh render replaces the preview's contents; line it up with the source again.
  useLayoutEffect(() => {
    const ta = taRef.current
    const preview = previewRef.current
    if (ta && preview && shownRef.current === 'split') scrollTo(preview, scrollRatioOf(ta))
  }, [previewText])

  // Showing a preview that was not kept current while hidden.
  useEffect(() => {
    if (shown !== 'edit') flushRender()
  }, [shown, flushRender])

  useEffect(() => {
    const root = rootRef.current
    if (!root) return
    const check = () => setNarrow(root.clientWidth < SPLIT_MIN_WIDTH)
    check()
    const ro = new ResizeObserver(check)
    ro.observe(root)
    return () => ro.disconnect()
  }, [])

  useLayoutEffect(() => {
    const ta = taRef.current
    if (!ta) return
    ta.setSelectionRange(0, 0)
    ta.scrollTop = 0
  }, [])

  // Hand focus back to the text once a dialog that took it has closed.
  useLayoutEffect(() => {
    const ta = taRef.current
    if (!pendingConfirm && ta && shownRef.current !== 'preview' && document.activeElement !== ta) ta.focus()
  }, [pendingConfirm])

  const setMode = (next: Mode) => {
    try {
      localStorage.setItem(MODE_KEY, next)
    } catch {
      /* private mode */
    }
    setModeState(next)
    requestAnimationFrame(() => {
      if (next !== 'preview') taRef.current?.focus()
    })
  }

  const syncDirty = () => setDirty((taRef.current?.value ?? '') !== baseline.current)

  const save = async (force = false) => {
    const ta = taRef.current
    // A second save sent before the first reply carries a stale mtime, which
    // would come back as a conflict against our own write.
    if (!ta || savingRef.current) return
    const content = ta.value
    // Writing an untouched file would bump its mtime for nothing.
    if (!force && content === baseline.current) return
    savingRef.current = true
    setSaving(true)
    setError(null)
    try {
      const res = await target.write(content, force ? null : baseMtime.current)
      if (useMdEditorStore.getState().target !== target) return
      if (res.code === 'conflict') {
        savingRef.current = false
        setSaving(false)
        const overwrite = await askConfirm({
          titleKey: 'ws_edit_conflict_title',
          msgKey: 'ws_edit_conflict_msg',
          okKey: 'ws_edit_overwrite',
        })
        if (overwrite) await save(true)
        return
      }
      if (res.status !== 'success') throw new Error(res.message || 'save failed')
      baseline.current = content
      if (res.mtime != null) baseMtime.current = res.mtime
      // The user may have kept typing while the write was in flight.
      syncDirty()
      target.onSaved?.({ size: res.size, mtime: res.mtime })
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    } finally {
      savingRef.current = false
      setSaving(false)
    }
  }
  const saveRef = useRef(save)
  saveRef.current = save

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      // A dialog or image viewer on top answers its own keys.
      if (useConfirmStore.getState().pending || useLightboxStore.getState().src) return
      // Neither are keys typed into something opened from the nav rail, which
      // stays usable beside the editor.
      const target = e.target
      if (target instanceof Node && target !== document.body && !rootRef.current?.contains(target)) return
      if ((e.ctrlKey || e.metaKey) && (e.key || '').toLowerCase() === 's') {
        e.preventDefault()
        e.stopPropagation()
        void saveRef.current()
      } else if (e.key === 'Escape') {
        // Escape also ends an IME composition; that one is not meant for us.
        if (e.isComposing || e.keyCode === 229) return
        e.preventDefault()
        // Otherwise it would also close whatever the page underneath shows.
        e.stopPropagation()
        void useMdEditorStore.getState().exit()
      }
    }
    document.addEventListener('keydown', onKey, true)
    return () => document.removeEventListener('keydown', onKey, true)
  }, [])

  const onTextKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key !== 'Tab' || e.nativeEvent.isComposing) return
    // Otherwise Tab leaves the text area, which is never what indenting a list
    // item is meant to do. insertText keeps the edit undoable.
    e.preventDefault()
    const ta = e.currentTarget
    if (!document.execCommand('insertText', false, '    ')) {
      const { selectionStart: from, selectionEnd: to } = ta
      ta.value = `${ta.value.slice(0, from)}    ${ta.value.slice(to)}`
      ta.selectionStart = ta.selectionEnd = from + 4
      syncDirty()
      scheduleRender()
    }
  }

  // Drag the divider to share the width between the panes; double-click puts
  // it back in the middle. Kept as a ratio so a window resize keeps the layout.
  const storeSplit = (ratio: number) => {
    try {
      localStorage.setItem(SPLIT_KEY, ratio.toFixed(4))
    } catch {
      /* private mode */
    }
    // Resizing reflows the source, so the preview lines up with it again.
    requestAnimationFrame(() => {
      if (taRef.current && previewRef.current) scrollTo(previewRef.current, scrollRatioOf(taRef.current))
    })
  }

  const onDividerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    if (e.button !== 0 || !bodyRef.current) return
    e.preventDefault()
    const divider = e.currentTarget
    divider.setPointerCapture(e.pointerId)
    setDragging(true)
    // Follow the pointer's travel, so grabbing anywhere on the handle does not
    // make the line jump to the pointer.
    const width = bodyRef.current.clientWidth
    const startX = e.clientX
    const startRatio = split
    let ratio = startRatio
    const onMove = (ev: PointerEvent) => {
      ratio = clampSplit(startRatio + (ev.clientX - startX) / width)
      setSplit(ratio)
    }
    const onUp = () => {
      setDragging(false)
      divider.removeEventListener('pointermove', onMove)
      divider.removeEventListener('pointerup', onUp)
      divider.removeEventListener('pointercancel', onUp)
      storeSplit(ratio)
    }
    divider.addEventListener('pointermove', onMove)
    divider.addEventListener('pointerup', onUp)
    divider.addEventListener('pointercancel', onUp)
  }

  const resetSplit = () => {
    setSplit(0.5)
    storeSplit(0.5)
  }

  const modeButton = (id: Mode, Icon: typeof Eye, labelKey: string) => {
    const on = shown === id
    return (
      <button
        type="button"
        role="tab"
        aria-selected={on}
        onClick={() => setMode(id)}
        className={`titlebar-no-drag flex items-center gap-1.5 px-3 py-1 rounded-[7px] text-[12.5px] font-medium cursor-pointer transition-colors ${
          on ? 'bg-base text-content shadow-sm' : 'text-content-tertiary hover:text-content'
        }`}
      >
        <Icon size={12} />
        <span>{t(labelKey)}</span>
      </button>
    )
  }

  const splitOn = shown === 'split'

  return (
    <div
      ref={rootRef}
      role="dialog"
      aria-modal="true"
      style={{ left: navCollapsed ? 56 : 208 }}
      className="fixed top-0 right-0 bottom-0 z-[45] flex flex-col bg-base transition-[left] duration-200"
    >
      <div className="h-[44px] shrink-0 flex items-center gap-4 border-b border-default titlebar-drag">
        <div className={`flex-1 min-w-0 pl-4 ${isMac ? 'mt-1' : ''} ${isMac && navCollapsed ? 'ml-4' : ''}`}>
          <div className="flex items-center gap-1.5 text-[13px] font-semibold text-content">
            <span className="truncate">{target.name}</span>
            {dirty && (
              <span className="text-accent" title={t('ws_edit_unsaved')}>
                •
              </span>
            )}
          </div>
          {target.path && (
            <div className="text-[11px] font-mono text-content-tertiary truncate" title={target.path}>
              {target.path}
            </div>
          )}
        </div>
        <div role="tablist" className={`flex gap-0.5 p-[3px] rounded-[10px] bg-surface-2 ${isMac ? 'mt-1' : ''}`}>
          {modeButton('edit', PenLine, 'doc_edit')}
          {!narrow && modeButton('split', Columns2, 'md_edit_split')}
          {modeButton('preview', Eye, 'ws_preview')}
        </div>
        <div className="flex-1 flex items-center justify-end gap-1.5 h-full">
          <div className={`flex items-center gap-1.5 ${isWin ? '' : 'pr-3'} ${isMac ? 'mt-1' : ''}`}>
            <button
              type="button"
              onClick={() => void save()}
              disabled={saving}
              title="Ctrl+S"
              className="titlebar-no-drag inline-flex items-center gap-1.5 h-[30px] px-3.5 rounded-btn text-[13px] font-medium bg-accent text-white hover:opacity-90 cursor-pointer transition-opacity disabled:opacity-60 disabled:cursor-default"
            >
              {saving && <Loader2 size={13} className="animate-spin" />}
              {t('doc_edit_save')}
            </button>
            <Tooltip label={t('ws_close')} placement="bottom">
              <button
                type="button"
                onClick={() => void exit()}
                aria-label={t('ws_close')}
                className="titlebar-no-drag w-7 h-7 flex items-center justify-center rounded-btn text-content-tertiary hover:text-content hover:bg-surface-2 cursor-pointer transition-colors"
              >
                <X size={15} />
              </button>
            </Tooltip>
          </div>
          {isWin && (
            <div className="h-full pl-1">
              <WindowControls />
            </div>
          )}
        </div>
      </div>

      {error && (
        <div className="shrink-0 flex items-start gap-1.5 px-4 py-2 text-[12px] text-red-500 bg-red-500/10 border-b border-default">
          <AlertTriangle size={13} className="mt-0.5 shrink-0" />
          <span className="flex-1 break-all">{error}</span>
          <button onClick={() => setError(null)} className="shrink-0 opacity-60 hover:opacity-100 cursor-pointer">
            <X size={13} />
          </button>
        </div>
      )}

      <div
        ref={bodyRef}
        className={`flex-1 min-h-0 flex relative ${dragging ? 'cursor-col-resize select-none' : ''}`}
      >
        <textarea
          ref={taRef}
          // Uncontrolled: typing never round-trips through a re-render.
          defaultValue={target.content}
          autoFocus={shown !== 'preview'}
          spellCheck={false}
          onChange={() => {
            syncDirty()
            scheduleRender()
          }}
          onKeyDown={onTextKeyDown}
          onScroll={() => followScroll(taRef.current, previewRef.current)}
          style={{
            tabSize: 4,
            overflowWrap: 'anywhere',
            flex: splitOn ? `0 0 ${(split * 100).toFixed(2)}%` : '1 1 0',
            pointerEvents: dragging ? 'none' : undefined,
          }}
          className={`${shown === 'preview' ? 'hidden' : 'block'} min-w-0 h-full px-6 py-5 bg-surface text-content font-mono text-[13px] leading-[1.7] border-0 outline-none resize-none whitespace-pre-wrap overflow-auto`}
        />
        {splitOn && (
          <div
            role="separator"
            aria-orientation="vertical"
            onPointerDown={onDividerDown}
            onDoubleClick={resetSplit}
            // A 9px grab area that takes 1px of the row, drawn as a hairline. It
            // reaches into the preview's padding only, clear of the source pane's
            // scrollbar.
            className="group relative z-[1] shrink-0 w-[9px] -mr-2 cursor-col-resize touch-none"
          >
            <div
              className={`absolute inset-y-0 left-0 w-px transition-colors ${
                dragging ? 'bg-accent shadow-[1px_0_0_var(--accent)]' : 'bg-[var(--border-default)] group-hover:bg-accent'
              }`}
            />
          </div>
        )}
        <div
          ref={previewRef}
          onScroll={() => followScroll(previewRef.current, taRef.current)}
          style={dragging ? { pointerEvents: 'none' } : undefined}
          className={`${shown === 'edit' ? 'hidden' : 'block'} flex-1 min-w-0 h-full overflow-auto bg-base`}
        >
          <div className="max-w-[860px] mx-auto px-7 pt-5 pb-12">
            <Markdown content={previewText} />
          </div>
        </div>
      </div>
    </div>
  )
}

export default MarkdownEditor
