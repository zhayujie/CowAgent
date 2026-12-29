import {AppState} from 'react-native';
import {create} from 'zustand';
import {http, isGatewayError} from '../api/http';
import {activeServer, useServerStore} from './serverStore';

const PROBE_TIMEOUT_MS = 5000;
/** How often a device that answers is checked on, while the app is open. */
const HEARTBEAT_MS = 30_000;
/** Checks after a failure; it takes two failures in a row to call the device unreachable. */
const RETRY_MS = [2000, 4000, 8000, 15_000];

/**
 * How long to wait after each search for a device that moved to another
 * address. Away from home it is nowhere to be found, so they grow rarer.
 */
const SEARCH_GAP_MS = [60_000, 120_000, 300_000, 600_000];

interface LinkState {
  /** The device in use has stopped answering. */
  down: boolean;
  /** A check asked for from the screen is under way. */
  checking: boolean;
  /** Looking for the device at other addresses. */
  searching: boolean;
  /** Bumped when the device answers again after failing, for screens to reload what failed meanwhile. */
  recovered: number;
}

export const useLinkStore = create<LinkState>(() => ({
  down: false,
  checking: false,
  searching: false,
  recovered: 0,
}));

let failing = false;
let attempts = 0;
let timer: ReturnType<typeof setTimeout> | null = null;

let searches = 0;
let nextSearchAt = 0;
/** The search under way; one overtaken by a switch or an answer no longer counts. */
let search: object | null = null;

function searchSoon() {
  searches = 0;
  nextSearchAt = 0;
}

function endSearch() {
  search = null;
  if (useLinkStore.getState().searching) {
    useLinkStore.setState({searching: false});
  }
}

async function searchElsewhere() {
  if (search || Date.now() < nextSearchAt) {
    return;
  }
  const own = {};
  search = own;
  useLinkStore.setState({searching: true});
  const wanted = () => search === own && AppState.currentState === 'active';
  const moved = await useServerStore
    .getState()
    .relocate(wanted)
    .catch(() => false);
  if (search !== own) {
    return;
  }
  nextSearchAt = Date.now() + SEARCH_GAP_MS[Math.min(searches, SEARCH_GAP_MS.length - 1)];
  searches += 1;
  endSearch();
  if (moved) {
    probe();
  }
}

/** The address to watch: that of the device signed in to. */
function watched(): string | null {
  return useServerStore.getState().authed ? (activeServer()?.baseUrl ?? null) : null;
}

function schedule(ms: number) {
  if (timer) {
    clearTimeout(timer);
  }
  timer = setTimeout(probe, ms);
}

function report(baseUrl: string, answered: boolean) {
  if (baseUrl !== watched()) {
    return;
  }
  if (answered) {
    const wasFailing = failing;
    searchSoon();
    endSearch();
    failing = false;
    attempts = 0;
    useLinkStore.setState(s => ({down: false, recovered: wasFailing ? s.recovered + 1 : s.recovered}));
    schedule(HEARTBEAT_MS);
    return;
  }
  if (failing) {
    useLinkStore.setState({down: true});
    if (activeServer()?.local) {
      // Nobody else can bring the kernel on this phone back.
      useServerStore.getState().reviveLocal();
    } else {
      searchElsewhere();
    }
  }
  failing = true;
  schedule(RETRY_MS[Math.min(attempts, RETRY_MS.length - 1)]);
  attempts += 1;
}

async function probe(): Promise<void> {
  const baseUrl = watched();
  if (!baseUrl || AppState.currentState !== 'active') {
    return;
  }
  const controller = new AbortController();
  const cut = setTimeout(() => controller.abort(), PROBE_TIMEOUT_MS);
  try {
    const res = await fetch(`${baseUrl}/api/health`, {credentials: 'omit', signal: controller.signal});
    // Whatever answers has to be the device itself, or requests would go on failing.
    report(baseUrl, !isGatewayError(res.status) && (await http.confirmIdentity()) === 'ok');
  } catch {
    report(baseUrl, false);
  } finally {
    clearTimeout(cut);
  }
}

/** Checks right away instead of waiting for the next try. */
export async function checkLinkNow(): Promise<void> {
  attempts = 0;
  searchSoon();
  useLinkStore.setState({checking: true});
  await probe();
  useLinkStore.setState({checking: false});
}

function restart() {
  failing = false;
  attempts = 0;
  searchSoon();
  endSearch();
  useLinkStore.setState({down: false});
  if (timer) {
    clearTimeout(timer);
    timer = null;
  }
  probe();
}

http.onReach = report;

useServerStore.subscribe((s, prev) => {
  if (s.activeId !== prev.activeId || s.authed !== prev.authed) {
    restart();
  }
});

AppState.addEventListener('change', state => {
  if (state === 'active') {
    attempts = 0;
    searchSoon();
    probe();
  } else if (timer) {
    clearTimeout(timer);
    timer = null;
  }
});
