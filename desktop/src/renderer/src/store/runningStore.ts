import { create } from 'zustand'
import apiClient from '../api/client'
import { useChatStore, wasStopped } from './chatStore'
import { useSessionStore } from './sessionStore'
import { useUnreadStore } from './unreadStore'

// Conversations with a reply in flight that this window neither streams nor
// follows: it was reloaded mid-reply, or another client asked. Only their rows
// need them, as opening one picks its stream up (chatStore.loadHistory).
const POLL_INTERVAL_MS = 5000
// A backend without the endpoint, or one that is down, is left alone after this.
const MAX_FAILURES = 3

interface RunningState {
  running: Record<string, true>
  /** Ask the backend what is running; asks again for as long as anything listed is. */
  sync: () => Promise<void>
}

/** Whether the chat store itself shows this conversation running, and sees it end. */
export function isTracked(sid: string): boolean {
  const s = useChatStore.getState().sessions[sid]
  return !!s && (s.isStreaming || s.messages[s.messages.length - 1]?.runState === 'running')
}

let timer: ReturnType<typeof setTimeout> | undefined
let latest = 0
let failures = 0

export const useRunningStore = create<RunningState>((set, get) => ({
  running: {},

  sync: async () => {
    clearTimeout(timer)
    const turn = ++latest
    const listed = useSessionStore.getState().sessions.map((s) => s.session_id)
    // A reply tracked when asked may be over by the time the answer is in.
    const tracked = new Set(listed.filter(isTracked))
    const before = Object.keys(get().running)
    let running: Record<string, true> = {}
    try {
      const live = await apiClient.getRunningSessions()
      if (turn !== latest) return
      failures = 0
      for (const { session_id: sid, request_id } of live) {
        if (listed.includes(sid) && !tracked.has(sid) && !isTracked(sid) && !wasStopped(request_id)) running[sid] = true
      }
      for (const sid of before) {
        if (!running[sid] && !tracked.has(sid) && !isTracked(sid) && listed.includes(sid)) useUnreadStore.getState().mark(sid)
      }
    } catch {
      if (turn !== latest) return
      running = ++failures < MAX_FAILURES ? get().running : {}
    }
    const ids = Object.keys(running)
    if (ids.join() !== before.join()) set({ running })
    if (ids.length) timer = setTimeout(() => void get().sync(), POLL_INTERVAL_MS)
  },
}))

// Opened, and so streamed or followed here: the chat store sees it end itself.
useChatStore.subscribe(() => {
  const ids = Object.keys(useRunningStore.getState().running)
  const left = ids.filter((sid) => !isTracked(sid))
  if (left.length < ids.length) {
    useRunningStore.setState({ running: Object.fromEntries(left.map((sid) => [sid, true as const])) })
  }
})
