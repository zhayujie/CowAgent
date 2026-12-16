import { create } from 'zustand'
import type { BoardTaskStatus, TaskSummaryEvent } from '../taskTypes'

const ENABLED_KEY = 'cow_task_enabled'

// Whether the backend has background tasks; one too old for them answers 404.
// Cached so a reload draws the board tab and the inbox before the first
// summary arrives.
const cachedEnabled = (): boolean => {
  try {
    return localStorage.getItem(ENABLED_KEY) !== '0'
  } catch {
    return true
  }
}

interface TaskState {
  enabled: boolean
  pendingApprovals: number
  unreadResults: number
  counts: Partial<Record<BoardTaskStatus, number>>
  /** Bumped whenever the summary reports a change, so open views reload. */
  version: number
  /** The last batch of events the summary poll delivered. */
  lastEvents: TaskSummaryEvent[]
  setEnabled: (enabled: boolean) => void
  applySummary: (s: {
    pending_approvals: number
    unread_results: number
    counts: Partial<Record<BoardTaskStatus, number>>
    events: TaskSummaryEvent[]
  }) => void
  setUnread: (n: number) => void
  setPendingApprovals: (n: number) => void
  /** Ask open task views to reload, after a change made here. */
  bump: () => void
}

export const useTaskStore = create<TaskState>((set) => ({
  enabled: cachedEnabled(),
  pendingApprovals: 0,
  unreadResults: 0,
  counts: {},
  version: 0,
  lastEvents: [],
  setEnabled: (enabled) => {
    try {
      localStorage.setItem(ENABLED_KEY, enabled ? '1' : '0')
    } catch {
      /* storage unavailable */
    }
    set({ enabled })
  },
  applySummary: (s) =>
    set((prev) => ({
      pendingApprovals: s.pending_approvals || 0,
      unreadResults: s.unread_results || 0,
      counts: s.counts || {},
      lastEvents: s.events || [],
      version: prev.version + 1,
    })),
  setUnread: (n) => set({ unreadResults: Math.max(0, n) }),
  setPendingApprovals: (n) => set({ pendingApprovals: Math.max(0, n) }),
  bump: () => set((prev) => ({ version: prev.version + 1 })),
}))

export const isTaskFeatureEnabled = (): boolean => useTaskStore.getState().enabled
