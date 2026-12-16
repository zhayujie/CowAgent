import { create } from 'zustand'
import apiClient from '../api/client'
import type { AssetsSync, AssetVersion } from '../assetsTypes'
import { syncFailureText } from '../components/assets/assetsFormat'
import { t } from '../i18n'
import type { BoardApproval } from '../taskTypes'
import { useTaskStore } from './taskStore'

interface AssetsState {
  /** /api/assets/status; null until it answers. */
  sync: AssetsSync | null
  /** False once the backend answers that it has no /api/assets at all (an older CowAgent). */
  supported: boolean
  /** Latest versions, for the card where no transfers are known (git, or a member without the group). */
  recent: AssetVersion[]
  /** The change history dialog: null while closed, else the file it is narrowed to ('' for all). */
  historyPath: string | null
  /** The sync conflict being decided from its diff. */
  conflict: BoardApproval | null
  /** Bumped to ask the titlebar inbox to open. */
  inboxRequest: number
  /** Bumped after a revert or restore, so open pages can re-read the files. */
  changeSeq: number
  load: () => Promise<void>
  loadRecent: () => Promise<void>
  syncNow: () => Promise<void>
  leave: () => Promise<void>
  /** The main device turns one device away; the failure in words, or '' when it is gone. */
  removeDevice: (deviceId: string) => Promise<string>
  openHistory: (path?: string) => void
  closeHistory: () => void
  /** A version was undone or a file put back; pages watching this re-read. */
  noteChange: () => void
  openConflict: (approval: BoardApproval) => void
  closeConflict: () => void
  openInbox: () => void
}

/** Whether this device syncs with others, beyond keeping its own history. */
export const syncOn = (sync: AssetsSync | null): boolean => !!sync?.enabled && !!sync.mode && sync.mode !== 'local'

// Bumped by every status read and every finished change, so a read that answers late
// never puts back an older state.
let statusSeq = 0

export const useAssetsStore = create<AssetsState>((set, get) => {
  const applyChange = (sync?: AssetsSync) => {
    statusSeq++
    if (sync) set({ sync })
  }
  const stopSyncing = () => set((s) => (s.sync ? { sync: { ...s.sync, syncing: false } } : {}))

  return {
    sync: null,
    supported: true,
    recent: [],
    historyPath: null,
    conflict: null,
    inboxRequest: 0,
    changeSeq: 0,

    load: async () => {
      const mine = ++statusSeq
      try {
        const data = await apiClient.getAssetsStatus()
        if (mine === statusSeq && data.status === 'success' && data.sync) set({ sync: data.sync, supported: true })
      } catch (e) {
        // Otherwise keep what was shown; the next refresh tries again.
        if (mine === statusSeq && e instanceof Error && e.message.startsWith('HTTP 404')) set({ supported: false })
      }
      const sync = get().sync
      if (sync?.mode === 'git' || (sync?.mode === 'kernel' && !sync.group)) void get().loadRecent()
    },

    loadRecent: async () => {
      try {
        const data = await apiClient.getAssetsLog(5)
        if (data.status === 'success') set({ recent: data.versions || [] })
      } catch {
        // the feed keeps its last list
      }
    },

    syncNow: async () => {
      set((s) => (s.sync ? { sync: { ...s.sync, syncing: true } } : {}))
      try {
        const data = await apiClient.assetsSync({ action: 'now' })
        if (data.status === 'success' && data.sync) applyChange(data.sync)
        else stopSyncing()
      } catch {
        stopSyncing()
      }
      if (get().sync?.mode === 'git') void get().loadRecent()
    },

    leave: async () => {
      try {
        const data = await apiClient.assetsSync({ action: 'leave' })
        if (data.status === 'success') applyChange(data.sync)
      } catch {
        // the switch stays on; the next refresh shows the truth
      }
    },

    removeDevice: async (deviceId) => {
      try {
        const data = await apiClient.assetsSync({ action: 'remove', device: deviceId })
        if (data.status !== 'success') return syncFailureText(data)
        applyChange(data.sync)
        return ''
      } catch {
        return t('assets_err_generic')
      }
    },

    openHistory: (path = '') => set({ historyPath: path }),
    closeHistory: () => set({ historyPath: null }),
    noteChange: () => set((s) => ({ changeSeq: s.changeSeq + 1 })),
    openConflict: (approval) => set({ conflict: approval }),
    closeConflict: () => set({ conflict: null }),
    openInbox: () => {
      if (useTaskStore.getState().enabled) {
        set((s) => ({ inboxRequest: s.inboxRequest + 1 }))
        return
      }
      // Without the task feature there is no inbox to open, so go to a conflict directly.
      apiClient
        .listApprovals('pending')
        .then((data) => {
          const first = (data.approvals || []).find((a) => a.kind === 'asset_conflict')
          if (first) set({ conflict: first })
        })
        .catch(() => undefined)
    },
  }
})
