import { create } from 'zustand'
import { askConfirm } from './confirmStore'
import type { DocWriteResult } from './docEditorStore'

/** A Markdown file opened in the fullscreen editor, already read by the caller. */
export interface MdEditorTarget {
  /** File name shown in the header. */
  name: string
  /** Path shown under the name. */
  path?: string
  /** Text as read, with CRLF already folded to LF. */
  content: string
  /** mtime the edit starts from; a stale one is rejected by the backend. */
  mtime: number
  /** Saves against an expected mtime; `null` overwrites a conflict. */
  write: (content: string, expectedMtime: number | null) => Promise<DocWriteResult>
  /** Called after every successful save, so the caller can redraw the file. */
  onSaved?: (result: { size?: number; mtime?: number }) => void
}

interface MdEditorState {
  target: MdEditorTarget | null
  /** Bumped on every open, so the editor remounts with fresh text. */
  seq: number
  /** Mirrored from the editor's text area for the unsaved-changes guard. */
  dirty: boolean
  open: (target: MdEditorTarget) => void
  setDirty: (dirty: boolean) => void
  /** Leave without asking. */
  close: () => void
  /** Leave, asking first when there are unsaved edits. */
  exit: () => Promise<void>
}

/**
 * The fullscreen Markdown editor: source beside a live preview, covering
 * everything but the nav rail. Mounted once at the app level.
 */
export const useMdEditorStore = create<MdEditorState>((set, get) => ({
  target: null,
  seq: 0,
  dirty: false,

  open: (target) => {
    if (get().target) return
    set((s) => ({ target, seq: s.seq + 1, dirty: false }))
  },

  setDirty: (dirty) => {
    if (get().dirty !== dirty) set({ dirty })
  },

  close: () => set({ target: null, dirty: false }),

  exit: async () => {
    await guardMdEditor()
  },
}))

/**
 * Settle the open editor before an action that would leave it (navigating,
 * switching sessions).
 *
 * @returns true when the caller may go ahead; the editor is then closed.
 */
export async function guardMdEditor(): Promise<boolean> {
  const { target, dirty, close } = useMdEditorStore.getState()
  if (!target) return true
  if (dirty) {
    const ok = await askConfirm({
      titleKey: 'ws_edit_discard_title',
      msgKey: 'ws_edit_discard_msg',
      okKey: 'ws_edit_discard_ok',
    })
    if (!ok) return false
  }
  close()
  return true
}
