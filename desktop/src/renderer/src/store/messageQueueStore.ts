import { create } from 'zustand'
import type { Attachment } from '../types'
import { useChatStore, onTurnEnd } from './chatStore'

/**
 * Waiting list for messages written while a reply is still running. They are
 * not posted: each waits here, per conversation, and goes out as an ordinary
 * turn once the reply before it has finished. One at a time, in order.
 *
 * Only a reply that finished normally, in the conversation on screen, lets the
 * next message go. After a stop or a failure the user decides, and a reply that
 * ended out of sight holds its list until the user resumes it.
 *
 * Lists are saved like the drafts, so a reload or a restart loses nothing. What
 * was running before is unknown then, so a restored list stays paused until the
 * user resumes it.
 */

export const MESSAGE_QUEUE_MAX = 5
const COLLAPSED_KEY = 'cow_message_queue_collapsed'
const QUEUES_KEY = 'cow_message_queues'

export interface QueuedMessage {
  id: string
  text: string
  attachments: Attachment[]
  /** Dictated, so its reply may be read out. */
  spoken?: boolean
}

interface SessionQueue {
  items: QueuedMessage[]
  paused: boolean
}

interface MessageQueueState {
  queues: Record<string, SessionQueue>
  collapsed: boolean
  /** Conversation the chat page shows, or null while it is not on screen. */
  viewing: string | null

  setViewing: (sid: string | null) => void
  /** False when the list is already full. */
  enqueue: (sid: string, text: string, attachments: Attachment[], spoken?: boolean) => boolean
  remove: (sid: string, id: string) => void
  /** Remove a waiting message and hand it back, e.g. to edit it in the composer. */
  take: (sid: string, id: string) => QueuedMessage | null
  clear: (sid: string) => void
  pause: (sid: string) => void
  resume: (sid: string) => void
  /** Send one waiting message now, stopping the running reply first. */
  sendNow: (sid: string, id: string) => Promise<void>
  toggleCollapsed: () => void
}

let seq = 0
// Conversation whose reply is being stopped by "send now": its stop must not
// pause the list, the waiting message goes out once the stop has landed.
let sendingNow: string | null = null

function readCollapsed(): boolean {
  try {
    return localStorage.getItem(COLLAPSED_KEY) === '1'
  } catch {
    return false
  }
}

function readQueues(): Record<string, SessionQueue> {
  const queues: Record<string, SessionQueue> = {}
  try {
    const stored = JSON.parse(localStorage.getItem(QUEUES_KEY) || '{}')
    for (const [sid, q] of Object.entries(stored && typeof stored === 'object' ? stored : {})) {
      const items = (Array.isArray((q as SessionQueue)?.items) ? (q as SessionQueue).items : [])
        .filter((i) => i && typeof i.id === 'string' && typeof i.text === 'string')
        .map((i) => ({ id: i.id, text: i.text, attachments: Array.isArray(i.attachments) ? i.attachments : [], ...(i.spoken ? { spoken: true } : {}) }))
      if (items.length) queues[sid] = { items, paused: true }
    }
  } catch {
    /* unreadable: start with no lists */
  }
  return queues
}

function writeQueues(queues: Record<string, SessionQueue>): void {
  try {
    if (Object.keys(queues).length) localStorage.setItem(QUEUES_KEY, JSON.stringify(queues))
    else localStorage.removeItem(QUEUES_KEY)
  } catch {
    /* quota exceeded or storage unavailable: lists stay in memory */
  }
}

const isBusy = (sid: string) => !!useChatStore.getState().sessions[sid]?.isStreaming

export const useMessageQueueStore = create<MessageQueueState>((set, get) => {
  const setQueue = (sid: string, queue: SessionQueue | null) => {
    const queues = { ...get().queues }
    if (queue && queue.items.length) queues[sid] = queue
    else delete queues[sid]
    set({ queues })
    writeQueues(queues)
  }

  const patchQueue = (sid: string, fn: (q: SessionQueue) => SessionQueue) => {
    const q = get().queues[sid]
    if (q) setQueue(sid, fn(q))
  }

  const drain = (sid: string) => {
    const { queues, viewing } = get()
    const q = queues[sid]
    if (!q || q.paused || !q.items.length || viewing !== sid || isBusy(sid)) return
    const [next, ...rest] = q.items
    setQueue(sid, { ...q, items: rest })
    void useChatStore.getState().send(sid, next.text, next.attachments, undefined, undefined, next.spoken)
  }

  onTurnEnd((sid, outcome) => {
    if (sid === sendingNow) return
    const { queues, viewing } = get()
    if (!queues[sid]?.items.length) return
    if (outcome !== 'done' || viewing !== sid) {
      patchQueue(sid, (q) => ({ ...q, paused: true }))
      return
    }
    // Deferred so the turn that just ended finishes its own bookkeeping first.
    setTimeout(() => {
      if (get().viewing === sid) drain(sid)
      else patchQueue(sid, (q) => ({ ...q, paused: true }))
    }, 0)
  })

  return {
    queues: readQueues(),
    collapsed: readCollapsed(),
    viewing: null,

    setViewing: (sid) => set({ viewing: sid }),

    enqueue: (sid, text, attachments, spoken) => {
      const q = get().queues[sid] || { items: [], paused: false }
      if (q.items.length >= MESSAGE_QUEUE_MAX) return false
      const item: QueuedMessage = { id: `q${Date.now().toString(36)}_${++seq}`, text, attachments, ...(spoken ? { spoken } : {}) }
      setQueue(sid, { ...q, items: [...q.items, item] })
      return true
    },

    remove: (sid, id) => patchQueue(sid, (q) => ({ ...q, items: q.items.filter((i) => i.id !== id) })),

    take: (sid, id) => {
      const item = get().queues[sid]?.items.find((i) => i.id === id) || null
      if (item) get().remove(sid, id)
      return item
    },

    clear: (sid) => setQueue(sid, null),

    pause: (sid) => patchQueue(sid, (q) => ({ ...q, paused: true })),

    resume: (sid) => {
      patchQueue(sid, (q) => ({ ...q, paused: false }))
      drain(sid)
    },

    sendNow: async (sid, id) => {
      const q = get().queues[sid]
      const item = q?.items.find((i) => i.id === id)
      if (!q || !item) return
      setQueue(sid, { paused: false, items: [item, ...q.items.filter((i) => i.id !== id)] })
      if (isBusy(sid)) {
        sendingNow = sid
        try {
          await useChatStore.getState().cancel(sid)
        } finally {
          if (sendingNow === sid) sendingNow = null
        }
      }
      drain(sid)
    },

    toggleCollapsed: () => {
      const collapsed = !get().collapsed
      try {
        localStorage.setItem(COLLAPSED_KEY, collapsed ? '1' : '0')
      } catch {
        /* ignore */
      }
      set({ collapsed })
    },
  }
})
