import {AppState} from 'react-native';
import {create} from 'zustand';
import {readJSON, removeKey, writeJSON} from '../storage/kv';
import {useAgentStore} from './agentStore';
import {MAX_REPLYING, onTurnEnd, useChatStore, type MessageAttachment} from './chatStore';
import {onServerDataReset} from './reset';
import {useServerStore} from './serverStore';

/**
 * Waiting list for messages written while a reply is still running. They are
 * not posted: each waits here, per session, and goes out as an ordinary turn
 * once the reply before it has finished. One at a time, in order.
 *
 * Only a reply that finished normally, in the session on screen with the app
 * in front, lets the next message go. After a stop or a failure the user
 * decides, and a reply that ended out of sight holds its list until resumed.
 *
 * Lists are saved per server, so an app the system ended in the background
 * loses nothing. What was running before is unknown then, so a restored list
 * stays paused until the user resumes it.
 */

export const MESSAGE_QUEUE_MAX = 5;

export interface QueuedMessage {
  id: string;
  text: string;
  attachments: MessageAttachment[];
}

interface SessionQueue {
  items: QueuedMessage[];
  paused: boolean;
}

interface MessageQueueState {
  queues: Record<string, SessionQueue>;
  collapsed: boolean;
  /** The session the chat screen shows while focused, or null. */
  viewing: string | null;
  setViewing: (sessionId: string | null) => void;
  isFull: (sessionId: string) => boolean;
  /** False when the list is already full. */
  enqueue: (sessionId: string, text: string, attachments: MessageAttachment[]) => boolean;
  remove: (sessionId: string, id: string) => void;
  /** Takes a waiting message out of the list, to edit it in the composer. */
  take: (sessionId: string, id: string) => QueuedMessage | null;
  clear: (sessionId: string) => void;
  pause: (sessionId: string) => void;
  resume: (sessionId: string) => void;
  /** Sends one waiting message now, stopping the running reply first. */
  sendNow: (sessionId: string, id: string) => Promise<void>;
  toggleCollapsed: () => void;
}

const sent = new Set<(sessionId: string) => void>();

/** Told each time a waiting message goes out, so the screen can follow it. */
export function onQueuedSend(fn: (sessionId: string) => void): () => void {
  sent.add(fn);
  return () => sent.delete(fn);
}

let seq = 0;
// The session whose reply "send now" is stopping: that stop must not pause the
// list, the chosen message goes out once the stop has landed.
let sendingNow: string | null = null;

const isBusy = (sessionId: string) => !!useChatStore.getState().active[sessionId];

const savedKey = (serverId: string) => `chat:queues:${serverId}`;
// The server whose saved lists are loaded. Nothing is written before that, so
// a list added while they still load cannot overwrite them.
let savedFor: string | null = null;
let loading: string | null = null;

function saveQueues(queues: Record<string, SessionQueue>) {
  if (!savedFor) {
    return;
  }
  const done = Object.keys(queues).length
    ? writeJSON(savedKey(savedFor), queues)
    : removeKey(savedKey(savedFor));
  done.catch(() => undefined);
}

function restoredQueues(stored: unknown): Record<string, SessionQueue> {
  const queues: Record<string, SessionQueue> = {};
  if (!stored || typeof stored !== 'object') {
    return queues;
  }
  for (const [sessionId, q] of Object.entries(stored as Record<string, SessionQueue>)) {
    const items = (Array.isArray(q?.items) ? q.items : [])
      .filter(i => i && typeof i.id === 'string' && typeof i.text === 'string')
      .map(i => ({id: i.id, text: i.text, attachments: Array.isArray(i.attachments) ? i.attachments : []}));
    if (items.length) {
      queues[sessionId] = {items, paused: true};
    }
  }
  return queues;
}

export const useMessageQueueStore = create<MessageQueueState>((set, get) => {
  const setQueue = (sessionId: string, queue: SessionQueue | null) => {
    const queues = {...get().queues};
    if (queue && queue.items.length) {
      queues[sessionId] = queue;
    } else {
      delete queues[sessionId];
    }
    set({queues});
    saveQueues(queues);
  };

  const patchQueue = (sessionId: string, fn: (q: SessionQueue) => SessionQueue) => {
    const q = get().queues[sessionId];
    if (q) {
      setQueue(sessionId, fn(q));
    }
  };

  const pauseQueue = (sessionId: string) => patchQueue(sessionId, q => ({...q, paused: true}));

  const drain = (sessionId: string) => {
    const {queues, viewing} = get();
    const q = queues[sessionId];
    if (!q || q.paused || !q.items.length || viewing !== sessionId || isBusy(sessionId)) {
      return;
    }
    // The chat store drops a message silently while every reply slot is taken.
    if (Object.keys(useChatStore.getState().active).length >= MAX_REPLYING) {
      pauseQueue(sessionId);
      return;
    }
    const [next, ...rest] = q.items;
    setQueue(sessionId, {...q, items: rest});
    useChatStore
      .getState()
      .send(sessionId, next.text, useAgentStore.getState().currentId, {attachments: next.attachments})
      .catch(() => undefined);
    sent.forEach(fn => fn(sessionId));
  };

  const onScreen = (sessionId: string) =>
    get().viewing === sessionId && AppState.currentState !== 'background';

  onTurnEnd((sessionId, outcome) => {
    if (sessionId === sendingNow || !get().queues[sessionId]?.items.length) {
      return;
    }
    if (outcome !== 'done' || !onScreen(sessionId)) {
      pauseQueue(sessionId);
      return;
    }
    // Deferred so the turn that just ended finishes its own bookkeeping first.
    setTimeout(() => {
      if (onScreen(sessionId)) {
        drain(sessionId);
      } else {
        pauseQueue(sessionId);
      }
    }, 0);
  });

  return {
    queues: {},
    collapsed: false,
    viewing: null,

    setViewing: sessionId => set({viewing: sessionId}),

    isFull: sessionId => (get().queues[sessionId]?.items.length ?? 0) >= MESSAGE_QUEUE_MAX,

    enqueue: (sessionId, text, attachments) => {
      if (get().isFull(sessionId)) {
        return false;
      }
      const q = get().queues[sessionId] ?? {items: [], paused: false};
      const item: QueuedMessage = {id: `q-${Date.now()}-${++seq}`, text, attachments};
      setQueue(sessionId, {...q, items: [...q.items, item]});
      return true;
    },

    remove: (sessionId, id) => patchQueue(sessionId, q => ({...q, items: q.items.filter(i => i.id !== id)})),

    take: (sessionId, id) => {
      const item = get().queues[sessionId]?.items.find(i => i.id === id) ?? null;
      if (item) {
        get().remove(sessionId, id);
      }
      return item;
    },

    clear: sessionId => setQueue(sessionId, null),

    pause: pauseQueue,

    resume: sessionId => {
      patchQueue(sessionId, q => ({...q, paused: false}));
      drain(sessionId);
    },

    sendNow: async (sessionId, id) => {
      const q = get().queues[sessionId];
      const item = q?.items.find(i => i.id === id);
      if (!q || !item) {
        return;
      }
      setQueue(sessionId, {paused: false, items: [item, ...q.items.filter(i => i.id !== id)]});
      if (isBusy(sessionId)) {
        sendingNow = sessionId;
        try {
          await useChatStore.getState().cancel(sessionId);
        } catch {
          // The reply is already off the screen; the server stops it on its own time.
        } finally {
          if (sendingNow === sessionId) {
            sendingNow = null;
          }
        }
      }
      drain(sessionId);
    },

    toggleCollapsed: () => set(s => ({collapsed: !s.collapsed})),
  };
});

const signedInServer = () => {
  const {activeId, authed} = useServerStore.getState();
  return authed ? activeId : null;
};

async function loadSaved(serverId: string) {
  loading = serverId;
  const stored = await readJSON<unknown>(savedKey(serverId), null);
  if (loading !== serverId) {
    return;
  }
  loading = null;
  if (signedInServer() !== serverId) {
    return;
  }
  // A list added while loading is newer than its saved copy.
  const queues = {...restoredQueues(stored), ...useMessageQueueStore.getState().queues};
  savedFor = serverId;
  useMessageQueueStore.setState({queues});
  saveQueues(queues);
}

function followServer() {
  const serverId = signedInServer();
  if (serverId && serverId !== savedFor && serverId !== loading) {
    loadSaved(serverId).catch(() => undefined);
  }
}

// Sessions belong to the server they were written on: leaving it drops its
// lists from memory, and they come back when it is signed in to again.
onServerDataReset(() => {
  savedFor = null;
  loading = null;
  useMessageQueueStore.setState({queues: {}});
});

useServerStore.subscribe((s, prev) => {
  prev.servers
    .filter(old => !s.servers.some(x => x.id === old.id))
    .forEach(gone => removeKey(savedKey(gone.id)).catch(() => undefined));
  // Only a change of server or sign-in: leaving a server resets the data
  // before it switches, and reloading on that would bring its lists back.
  if (s.activeId !== prev.activeId || s.authed !== prev.authed) {
    followServer();
  }
});
followServer();
