import { create } from 'zustand'

const NAV_KEY = 'cow_nav_collapsed'
const SESSIONS_KEY = 'cow_sessions_collapsed'
const SESSIONS_WIDTH_KEY = 'cow_session_panel_width'
export const SESSIONS_MIN_WIDTH = 240
const SESSIONS_MAX_WIDTH = 600
const TASK_NOTIFY_KEY = 'cow_task_notify'
const TASK_NOTIFY_SOUND_KEY = 'cow_task_notify_sound'

interface UIState {
  /** Navigation rail collapsed (icon-only) vs expanded (icon + label). */
  navCollapsed: boolean
  toggleNav: () => void
  setNavCollapsed: (v: boolean) => void

  /** Session list panel collapsed (hidden) vs expanded. */
  sessionsCollapsed: boolean
  toggleSessions: () => void
  setSessionsCollapsed: (v: boolean) => void
  /** Session list width in px, set by dragging its right edge. */
  sessionsWidth: number
  setSessionsWidth: (w: number) => void

  /** OS notification when an agent run finishes (done or error). */
  taskNotify: boolean
  setTaskNotify: (v: boolean) => void
  /** Play the notification sound; only effective while taskNotify is on. */
  taskNotifySound: boolean
  setTaskNotifySound: (v: boolean) => void

  /** Currently active session id (Chat page). */
  activeSessionId: string | null
  setActiveSessionId: (id: string | null) => void
}

function readBool(key: string, fallback = false): boolean {
  const v = localStorage.getItem(key)
  return v === null ? fallback : v === '1'
}

function clampSessionsWidth(w: number): number {
  return Math.round(Math.max(SESSIONS_MIN_WIDTH, Math.min(SESSIONS_MAX_WIDTH, w)))
}

function readSessionsWidth(): number {
  const raw = parseInt(localStorage.getItem(SESSIONS_WIDTH_KEY) || '', 10)
  return Number.isFinite(raw) ? clampSessionsWidth(raw) : SESSIONS_MIN_WIDTH
}

export const useUIStore = create<UIState>((set) => ({
  navCollapsed: readBool(NAV_KEY),
  toggleNav: () =>
    set((s) => {
      const next = !s.navCollapsed
      localStorage.setItem(NAV_KEY, next ? '1' : '0')
      return { navCollapsed: next }
    }),
  setNavCollapsed: (v) => {
    localStorage.setItem(NAV_KEY, v ? '1' : '0')
    set({ navCollapsed: v })
  },

  sessionsCollapsed: readBool(SESSIONS_KEY),
  toggleSessions: () =>
    set((s) => {
      const next = !s.sessionsCollapsed
      localStorage.setItem(SESSIONS_KEY, next ? '1' : '0')
      return { sessionsCollapsed: next }
    }),
  setSessionsCollapsed: (v) => {
    localStorage.setItem(SESSIONS_KEY, v ? '1' : '0')
    set({ sessionsCollapsed: v })
  },
  sessionsWidth: readSessionsWidth(),
  setSessionsWidth: (w) => {
    const next = clampSessionsWidth(w)
    localStorage.setItem(SESSIONS_WIDTH_KEY, String(next))
    set({ sessionsWidth: next })
  },

  taskNotify: readBool(TASK_NOTIFY_KEY, true),
  setTaskNotify: (v) => {
    localStorage.setItem(TASK_NOTIFY_KEY, v ? '1' : '0')
    set({ taskNotify: v })
  },
  taskNotifySound: readBool(TASK_NOTIFY_SOUND_KEY, true),
  setTaskNotifySound: (v) => {
    localStorage.setItem(TASK_NOTIFY_SOUND_KEY, v ? '1' : '0')
    set({ taskNotifySound: v })
  },

  activeSessionId: null,
  setActiveSessionId: (id) => set({ activeSessionId: id }),
}))
