import {useEffect, useState} from 'react';
import {AppState} from 'react-native';
import {create} from 'zustand';
import {decideApproval, getApprovals, getTaskInbox, getTaskSummary, markInboxRead} from '../api/cowApi';
import {ApiError, http} from '../api/http';
import {showToast} from '../components/Toast';
import {tr, trf} from '../i18n';
import {notice} from '../notify/notice';
import type {InboxPage, InboxResult, TaskApproval, TaskEvent} from '../protocol/resources';
import {resetOnSignOut} from './reset';
import {useServerStore} from './serverStore';

/**
 * Background tasks report through one cheap summary: what waits on the user and what
 * finished unseen, plus the events since the last look. The chat's bell shows the
 * count; an event the user should hear of becomes a toast, or a notification while
 * the app is away.
 */

const POLL_MS = 10_000;
/** While a task page is on screen, so what it shows keeps up, on a server that cannot hold the request. */
const LIVE_POLL_MS = 5_000;
/** How long a server that can is asked to hold it, and the pause between two such asks. */
const LIVE_WAIT_S = 20;
const LIVE_GAP_MS = 1_000;
const NOTICE_MAX = 160;
const INBOX_PAGE = 30;
/** `/api/tasks/inbox` returns at most this many at once. */
const INBOX_CAP = 100;

interface TaskInboxState {
  /** null until the server has answered; false on one without background tasks. */
  enabled: boolean | null;
  pending: number;
  unread: number;
  approvals: TaskApproval[];
  results: InboxResult[];
  /** Where the next page of results starts; null when there is none. */
  resultsCursor: string | null;
  /** The same for approvals, past the first hundred. */
  approvalsCursor: string | null;
  /** Goes up whenever the summary says a task or approval moved; task pages reload on it instead of polling. */
  version: number;
  /** The full lists, for the inbox page. */
  load: () => Promise<void>;
  /** The next page of results, for the inbox scrolled to its end. */
  loadMoreResults: () => Promise<void>;
  loadMoreApprovals: () => Promise<void>;
  decide: (approval: TaskApproval, decision: 'approve' | 'reject', note?: string, choice?: number) => Promise<void>;
  markAllRead: () => Promise<void>;
  /** A result opened elsewhere no longer counts as new. */
  forget: (taskId: number) => void;
}

const featureOff = (e: unknown) => e instanceof ApiError && e.status === 404;
/** A page of `/api/approvals`; a reload asks for as many as are listed, up to the max. */
const APPROVALS_CAP = 100;
const APPROVALS_MAX = 500;
let loadSeq = 0;
/** Approvals answered from this app, told apart from ones answered elsewhere that just went missing. */
const answered = new Set<number>();

export const answeredHere = (approvalId: number) => answered.has(approvalId);

export const useTaskInboxStore = create<TaskInboxState>((set, get) => ({
  enabled: null,
  pending: 0,
  unread: 0,
  approvals: [],
  results: [],
  resultsCursor: null,
  approvalsCursor: null,
  version: 0,

  load: async () => {
    const server = http.getBaseUrl();
    const mine = ++loadSeq;
    // As many as are listed already, so reloading does not cut short a list scrolled down.
    const limit = Math.min(INBOX_CAP, Math.max(INBOX_PAGE, get().results.length));
    const approvalsLimit = Math.min(APPROVALS_MAX, Math.max(APPROVALS_CAP, get().approvals.length));
    try {
      const [ap, inbox] = await Promise.all([
        getApprovals('pending', {limit: approvalsLimit}),
        // A server from before the inbox still has approvals.
        getTaskInbox({limit}).catch(
          (e): Promise<InboxPage> => (featureOff(e) ? Promise.resolve({results: [], unread: 0}) : Promise.reject(e)),
        ),
      ]);
      if (http.getBaseUrl() !== server || mine !== loadSeq) {
        return;
      }
      const approvals = ap.approvals ?? [];
      // Past the last page the list is the count; short of it, the summary's count is the real one.
      const more = ap.cursor !== undefined ? !!ap.cursor : approvals.length >= approvalsLimit;
      set({
        enabled: true,
        approvals,
        approvalsCursor: ap.cursor ?? null,
        results: inbox.results ?? [],
        resultsCursor: inbox.cursor ?? null,
        pending: more ? Math.max(get().pending, approvals.length) : approvals.length,
        unread: inbox.unread ?? 0,
      });
    } catch (e) {
      if (featureOff(e)) {
        set({enabled: false, approvals: [], approvalsCursor: null, results: [], resultsCursor: null, pending: 0, unread: 0});
        return;
      }
      throw e;
    }
  },

  loadMoreResults: async () => {
    const cursor = get().resultsCursor;
    if (!cursor) {
      return;
    }
    const server = http.getBaseUrl();
    const mine = loadSeq;
    const page = await getTaskInbox({before: cursor, limit: INBOX_PAGE});
    if (http.getBaseUrl() !== server || mine !== loadSeq || get().resultsCursor !== cursor) {
      return;
    }
    set(s => {
      const seen = new Set(s.results.map(r => r.id));
      return {
        results: [...s.results, ...(page.results ?? []).filter(r => !seen.has(r.id))],
        resultsCursor: page.cursor ?? null,
        unread: page.unread ?? s.unread,
      };
    });
  },

  loadMoreApprovals: async () => {
    const cursor = get().approvalsCursor;
    if (!cursor) {
      return;
    }
    const server = http.getBaseUrl();
    const mine = loadSeq;
    const page = await getApprovals('pending', {before: cursor, limit: APPROVALS_CAP});
    if (http.getBaseUrl() !== server || mine !== loadSeq || get().approvalsCursor !== cursor) {
      return;
    }
    set(s => {
      const seen = new Set(s.approvals.map(a => a.id));
      return {
        approvals: [...s.approvals, ...(page.approvals ?? []).filter(a => !seen.has(a.id))],
        approvalsCursor: page.cursor ?? null,
      };
    });
  },

  decide: async (approval, decision, note, choice) => {
    await decideApproval(approval.id, decision, note, choice);
    answered.add(approval.id);
    set(s => ({
      approvals: s.approvals.filter(a => a.id !== approval.id),
      pending: Math.max(0, s.pending - 1),
    }));
    get()
      .load()
      .catch(() => undefined);
  },

  markAllRead: async () => {
    await markInboxRead();
    set({results: [], resultsCursor: null, unread: 0});
  },

  forget: taskId =>
    set(s => {
      if (!s.results.some(r => r.id === taskId)) {
        return s;
      }
      return {results: s.results.filter(r => r.id !== taskId), unread: Math.max(0, s.unread - 1)};
    }),
}));

let since = 0;
let checking = false;
/** The last look failed: the server or the network was out of reach. */
let failing = false;
/** Something moved while the app was away; the lists reload once it shows again. */
let stale = false;
/** The tasks per status at the last look; a task starting or ending changes them. */
let countsSig = '';
/** The task page being looked at says what happens there itself. */
let watchedTask: number | null = null;
/** Task pages on screen; while any is, the summary is asked more often. */
let watchers = 0;
/** The last summary's, for the server to hold the next one until it changes; empty on a server that cannot. */
let etag = '';
/** Asks again now rather than when the slow timer says, for a task page just opened. */
let wake: (() => void) | null = null;

resetOnSignOut(useTaskInboxStore, () => {
  since = 0;
  stale = false;
  countsSig = '';
  etag = '';
  failing = false;
  answered.clear();
});

export function watchingTask(taskId: number | null) {
  watchedTask = taskId;
}

/** Marks a task page as on screen while `active`. */
export function useTaskLive(active: boolean) {
  useEffect(() => {
    if (!active) {
      return;
    }
    if (watchers++ === 0) {
      wake?.();
    }
    return () => {
      watchers--;
    };
  }, [active]);
}

const signOf = (counts: Partial<Record<string, number>> | undefined) =>
  Object.entries(counts ?? {})
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([k, n]) => `${k}:${n}`)
    .join(',');

const clip = (text: string | undefined) => {
  const flat = (text ?? '').replace(/\s+/g, ' ').trim();
  return flat.length > NOTICE_MAX ? `${flat.slice(0, NOTICE_MAX)}…` : flat;
};

/** What an event says, or null when the user needn't hear of it. */
function describe(ev: TaskEvent): {title: string; body: string; taskId: number; link?: string} | null {
  if (ev.type === 'approval') {
    // An Agent's own request or a sync conflict has no task (task_id 0); the tap opens the approval.
    const taskId = ev.task_id || 0;
    return {
      title: tr('board_notify_approval'),
      body: clip(ev.label || ev.summary),
      taskId,
      link: taskId ? undefined : `approval:${ev.id}`,
    };
  }
  // A schedule's run reports through the schedule's own delivery.
  if (ev.source === 'schedule') {
    return null;
  }
  // A web conversation's result arrives there as a pushed reply.
  if (ev.type === 'task_done' && (ev.notify_level ?? 'all') === 'all' && ev.origin_channel !== 'web') {
    return {title: trf('board_notify_done', {id: ev.id}), body: clip(ev.title), taskId: ev.id};
  }
  if (ev.type === 'task_failed') {
    return {title: trf('board_notify_failed', {id: ev.id}), body: clip(ev.title), taskId: ev.id};
  }
  return null;
}

function tell(ev: TaskEvent, away: boolean) {
  const said = describe(ev);
  if (!said) {
    return;
  }
  if (away) {
    notice('task', `board:${ev.type}:${ev.id}`, said.title, said.body, said.link ?? `task:${said.taskId}`).catch(
      () => undefined,
    );
  } else if (watchedTask !== said.taskId) {
    showToast(said.body ? `${said.title} · ${said.body}` : said.title);
  }
}

/**
 * One look at the summary; `away` tells its events by notification instead of toast.
 * `hold` lets the server keep the request until something moves. False when it failed.
 */
export async function checkTaskSummary(away = false, hold = false): Promise<boolean> {
  const store = useTaskInboxStore;
  if (checking || store.getState().enabled === false) {
    return true;
  }
  checking = true;
  const server = http.getBaseUrl();
  try {
    const res = await getTaskSummary(since, hold && etag ? {seconds: LIVE_WAIT_S, etag} : undefined);
    if (http.getBaseUrl() !== server) {
      return true;
    }
    // A held request can come back after the app went away.
    away ||= AppState.currentState !== 'active';
    const first = since === 0;
    since = res.now;
    etag = res.etag ?? '';
    const prev = store.getState();
    const unread = res.unread_results ?? 0;
    const events = res.events ?? [];
    store.setState({enabled: true, pending: res.pending_approvals, unread});
    if (!first) {
      events.forEach(ev => tell(ev, away));
    }
    const sig = signOf(res.counts);
    // Back from a dropped connection, pages reload whatever they missed meanwhile.
    const recovered = failing;
    failing = false;
    const moved =
      recovered || events.length > 0 || res.pending_approvals !== prev.pending || unread !== prev.unread || (!first && sig !== countsSig);
    countsSig = sig;
    if (away) {
      stale ||= moved;
    } else if (first || moved || stale) {
      const bump = moved || stale;
      stale = false;
      await store.getState().load();
      if (bump && !first) {
        store.setState(s => ({version: s.version + 1}));
      }
    }
    return true;
  } catch (e) {
    if (featureOff(e)) {
      store.setState({enabled: false, approvals: [], approvalsCursor: null, results: [], resultsCursor: null, pending: 0, unread: 0});
      return true;
    }
    failing = true;
    return false;
  } finally {
    checking = false;
  }
}

/** From sign-in on, while the app shows. */
export function useTaskInboxWatch(): void {
  const server = useServerStore(s => (s.authed ? s.activeId : null));
  const [shown, setShown] = useState(AppState.currentState === 'active');
  useEffect(() => {
    const sub = AppState.addEventListener('change', state => setShown(state === 'active'));
    return () => sub.remove();
  }, []);
  useEffect(() => {
    since = 0;
    stale = false;
    countsSig = '';
    etag = '';
    failing = false;
    useTaskInboxStore.setState({
      enabled: null,
      pending: 0,
      unread: 0,
      approvals: [],
      approvalsCursor: null,
      results: [],
      resultsCursor: null,
    });
  }, [server]);
  useEffect(() => {
    if (!server || !shown) {
      return;
    }
    // Turning the feature on restarts the server; coming back asks again.
    if (useTaskInboxStore.getState().enabled === false) {
      useTaskInboxStore.setState({enabled: null});
    }
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const tick = async () => {
      clearTimeout(timer);
      const ok = await checkTaskSummary(false, watchers > 0);
      if (stopped || useTaskInboxStore.getState().enabled === false) {
        return;
      }
      clearTimeout(timer);
      timer = setTimeout(tick, watchers === 0 ? POLL_MS : ok && etag ? LIVE_GAP_MS : LIVE_POLL_MS);
    };
    wake = () => {
      if (!checking) {
        tick();
      }
    };
    tick();
    return () => {
      stopped = true;
      wake = null;
      clearTimeout(timer);
    };
  }, [server, shown]);
}
