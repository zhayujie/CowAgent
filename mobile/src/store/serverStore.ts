import {create} from 'zustand';
import {checkAuth, login, probeServer, updateConfig} from '../api/cowApi';
import {ApiError, http, isPublicCleartext, normalizeBaseUrl} from '../api/http';
import {locate, neighbours} from '../api/locate';
import {
  discover,
  isDeviceToken,
  MIN_SERVER_VERSION,
  redeem,
  revokeToken,
  sameDevice,
  type DiscoverFailure,
  type PairResult,
  type PairTarget,
} from '../api/pairing';
import {DEFAULT_SERVER_NAME, DEFAULT_SERVER_URL} from '../config/defaults';
import {getLang, tr, trf, useLangStore, type MessageKey} from '../i18n';
import {loadLocalDeviceName, LOCAL_SERVER_ID, startLocalKernel} from '../kernel/localKernel';
import type {ServerEnvelope, ServerInfo} from '../protocol/envelope';
import {realtime, type RealtimeStatus} from '../realtime/RealtimeClient';
import {readJSON, removeKey, writeJSON} from '../storage/kv';
import {secureStore} from '../storage/secureStore';
import {describeConnectError} from '../utils/errors';
import {loadChatResume} from './chatResume';
import {resetServerData} from './reset';

export interface ServerProfile {
  id: string;
  name: string;
  baseUrl: string;
  wsUrl: string | null;
  /** The kernel embedded in this app; its address may change between launches. */
  local?: boolean;
  /** How this device signed in; profiles saved before pairing existed have none. */
  via?: 'pairing' | 'password';
  /** The id the server answers discovery with; its token goes nowhere else. */
  instanceId?: string;
  /** Other addresses the device was known at; profiles saved by older versions have none. */
  urls?: string[];
}

interface PersistedServers {
  servers: ServerProfile[];
  activeId: string | null;
}

interface ServerState {
  hydrated: boolean;
  servers: ServerProfile[];
  activeId: string | null;
  authed: boolean;
  realtimeStatus: RealtimeStatus;
  /** What is wrong with the active server beyond being out of reach, while it lasts. */
  problem: string | null;
  hydrate: () => Promise<void>;
  /** Redeem a pairing code for a token of this device's own and switch to that server. */
  pair: (target: PairTarget) => Promise<void>;
  /** Redeem a pairing code and keep that server among the saved ones, staying on the current one. */
  addPaired: (target: PairTarget) => Promise<ServerProfile>;
  /**
   * Tokens are signed with the password, so changing it needs a fresh one.
   * `issued` is the token the password change itself returned; older servers
   * send none, so the new password logs in again.
   */
  relogin: (password: string, issued?: string) => Promise<void>;
  /**
   * Make a saved server active; one without a stored token lands on the login screen.
   * `LOCAL_SERVER_ID` starts the embedded kernel and signs in to it.
   */
  switchTo: (id: string) => Promise<void>;
  removeServer: (id: string) => Promise<void>;
  logout: () => Promise<void>;
  /**
   * After a 401: step out only once the server itself says it no longer takes the token.
   * The token is kept all the same, for the server may take it again (a data folder put back).
   */
  expireIfSignedOut: () => Promise<void>;
  /** Get the built-in agent answering again where it stopped, leaving what is on screen alone. */
  reviveLocal: () => Promise<void>;
  /**
   * Look for the active device at its other known addresses and, on a local
   * network, at the ones its router may have given it since. Follows it there
   * and returns true once found; gives up as soon as `wanted` says so.
   */
  relocate: (wanted: () => boolean) => Promise<boolean>;
}

const SERVERS_KEY = 'servers';
const tokenKey = (serverId: string) => `token:${serverId}`;
const seqKey = (serverId: string) => `seq:${serverId}`;

type EnvelopeHandler = (envelope: ServerEnvelope) => void;
const envelopeHandlers = new Set<EnvelopeHandler>();

/** Route server pushes (scheduler runs, proactive messages...) to stores. */
export function onServerEnvelope(handler: EnvelopeHandler): () => void {
  envelopeHandlers.add(handler);
  return () => envelopeHandlers.delete(handler);
}

export function resolveWsUrl(baseUrl: string, wsUrl: string | null | undefined): string | null {
  if (!wsUrl) {
    return null;
  }
  if (/^wss?:\/\//i.test(wsUrl)) {
    return wsUrl;
  }
  const origin = baseUrl.replace(/^http/i, 'ws').replace(/\/+$/, '');
  return `${origin}${wsUrl.startsWith('/') ? '' : '/'}${wsUrl}`;
}

function serverIdFor(baseUrl: string): string {
  return baseUrl.toLowerCase();
}

/** How many addresses on local networks are remembered per device; routers keep handing out new ones. */
const LAN_URLS_MAX = 4;

/** `urls` without repeats and without those a token should not travel to, the older local ones dropped. */
function knownUrls(urls: string[]): string[] {
  let lan = 0;
  return [...new Set(urls)].filter(u => !isPublicCleartext(u) && (!neighbours(u).length || ++lan <= LAN_URLS_MAX));
}

/** The profile a device just paired is saved as, taking over from the one it had before it moved. */
function pairedProfile(result: PairResult): ServerProfile {
  const {servers} = useServerStore.getState();
  const {baseUrl, instanceId} = result;
  const urls = [baseUrl, ...result.urls];
  const known = instanceId
    ? servers.find(
        s =>
          !s.local &&
          s.instanceId === instanceId &&
          (urls.includes(s.baseUrl) || neighbours(s.baseUrl).includes(baseUrl)),
      )
    : undefined;
  let id = known?.id ?? serverIdFor(baseUrl);
  const holder = servers.find(s => s.id === id);
  if (instanceId && holder?.instanceId && holder.instanceId !== instanceId) {
    // The address used to be another device's, which may have moved and is still paired.
    id = `${id}#${instanceId}`;
  }
  const before = servers.find(s => s.id === id);
  return {
    id,
    name: result.name,
    baseUrl,
    wsUrl: before?.wsUrl ?? null,
    via: 'pairing',
    instanceId: instanceId || undefined,
    urls: knownUrls([...urls, ...(before ? [before.baseUrl, ...(before.urls ?? [])] : [])]),
  };
}

export {describeConnectError};

const DISCOVER_FAILURES: Record<DiscoverFailure, MessageKey> = {
  unreachable: 'connect_err_unreachable_host',
  timeout: 'connect_err_timeout',
  login: 'connect_err_login',
  outdated: 'connect_err_outdated',
  not_cowagent: 'connect_err_not_cowagent',
};

export function describePairError(e: unknown): string {
  if (e instanceof ApiError) {
    const reason = String(e.body?.reason ?? '');
    if (reason === 'invalid_code') {
      return tr('connect_err_invalid_code');
    }
    if (reason === 'locked') {
      return trf('connect_err_locked', {s: Number(e.body?.retry_after) || 60});
    }
    const key = DISCOVER_FAILURES[reason as DiscoverFailure];
    if (key) {
      return trf(key, {host: String(e.body?.host ?? ''), status: e.status ?? '?', min: MIN_SERVER_VERSION});
    }
    if (e.kind === 'network' || e.kind === 'timeout') {
      return tr('connect_err_unreachable');
    }
  }
  return describeConnectError(e);
}

/** Saves the list as it is now, so that overlapping saves all write the latest. */
async function persist() {
  const {servers, activeId} = useServerStore.getState();
  await writeJSON(SERVERS_KEY, {servers, activeId} satisfies PersistedServers);
}

let lastMove = 0;

/**
 * Changing servers takes time, and the user may pick another meanwhile: the
 * last pick wins. Returns whether the move begun here is still that one.
 */
function beginMove(): () => boolean {
  const move = ++lastMove;
  return () => move === lastMove;
}

/**
 * Hold the token back unless the server's address still leads to the device
 * that issued it. Pairings from before devices had ids take the first id seen.
 *
 * Something else answering is often passing (a Wi-Fi sign-in page, a proxy, a
 * lent-out address), so the app stays on the server and carries on by itself
 * once the device is back.
 */
function guardIdentity(profile: ServerProfile, confirmed = false) {
  if (profile.local) {
    http.setIdentityCheck(null);
    return;
  }
  http.setIdentityCheck(async () => {
    let info;
    try {
      info = await discover(profile.baseUrl, 8000);
    } catch (e) {
      const reason = e instanceof ApiError ? e.body?.reason : undefined;
      // A gateway error comes from the proxy in front while the server restarts, not from another device.
      const gateway = e instanceof ApiError && (e.status ?? 0) >= 500;
      if (reason === 'unreachable' || reason === 'timeout' || gateway) {
        return 'unreachable';
      }
      // Something answers there, but not as a CowAgent this app works with.
      setProblem(profile.id, describePairError(e));
      return 'wrong_device';
    }
    const known = currentProfile(profile.id)?.instanceId ?? profile.instanceId;
    if (!sameDevice(known, info)) {
      setProblem(profile.id, trf('connect_err_wrong_device', {name: profile.name}));
      return 'wrong_device';
    }
    setProblem(profile.id, null);
    if (!known && info.id) {
      adoptInstanceId(profile.id, info.id);
    }
    return 'ok';
  }, confirmed);
}

function currentProfile(id: string): ServerProfile | undefined {
  return useServerStore.getState().servers.find(s => s.id === id);
}

function adoptInstanceId(id: string, instanceId: string) {
  const next = useServerStore.getState().servers.map(s => (s.id === id ? {...s, instanceId} : s));
  useServerStore.setState({servers: next});
  persist().catch(() => undefined);
}

function setProblem(id: string, problem: string | null) {
  const s = useServerStore.getState();
  if (s.activeId === id && s.authed && s.problem !== problem) {
    useServerStore.setState({problem});
  }
}

/**
 * An older CowAgent accepts the password but has no discovery, so the identity
 * check would sign the app out a minute later: refuse it up front instead.
 */
async function requireCurrentServer(baseUrl: string) {
  try {
    await discover(baseUrl);
  } catch (e) {
    const reason = e instanceof ApiError ? e.body?.reason : undefined;
    if (reason === 'outdated' || reason === 'not_cowagent') {
      throw new ApiError('server', describePairError(e));
    }
  }
}

async function startRealtime(
  server: ServerProfile,
  token: string,
  setStatus: (s: RealtimeStatus) => void,
) {
  realtime.stop();
  const url = resolveWsUrl(server.baseUrl, server.wsUrl);
  if (!url) {
    // Server has no shared WebSocket yet: chat streams fall back to SSE.
    return;
  }
  const lastSeq = await readJSON<number>(seqKey(server.id), 0);
  if (http.getToken() !== token) {
    // Switched away while reading.
    return;
  }
  realtime.start({
    url,
    token,
    confirm: async () => (await http.confirmIdentity()) === 'ok',
    lastSeq,
    onEnvelope: envelope => envelopeHandlers.forEach(h => h(envelope)),
    onSeqCommitted: seq => {
      writeJSON(seqKey(server.id), seq).catch(() => undefined);
    },
    onStatus: setStatus,
  });
}

async function signIn(
  baseUrl: string,
  password: string,
  identity: {id: string; name?: string; local?: boolean},
  current = beginMove(),
) {
  if (!identity.local) {
    await requireCurrentServer(baseUrl);
  }
  const info: ServerInfo = await probeServer(baseUrl);
  if (!info.auth_required) {
    throw new ApiError('server', tr('login_err_no_password'));
  }
  const token = await login(password, baseUrl);
  if (!token) {
    throw new ApiError('server', tr('login_err_no_token'));
  }
  if (!current()) {
    return;
  }
  await activate(
    {
      id: identity.id,
      name: identity.name ?? info.name ?? baseUrl,
      baseUrl,
      wsUrl: info.ws_url ?? null,
      ...(identity.local ? {local: true} : {via: 'password' as const}),
    },
    token,
    current,
  );
}

/** Save a server with the token just issued for it and make it the active one. */
async function activate(profile: ServerProfile, token: string, current = beginMove()) {
  await secureStore.set(tokenKey(profile.id), token);
  if (!current()) {
    return;
  }
  const servers = [profile, ...useServerStore.getState().servers.filter(s => s.id !== profile.id)];
  // Just paired or signed in there.
  enter(profile, token, {servers, confirmed: true});
  await persist();
  await startRealtime(profile, token, s => useServerStore.setState({realtimeStatus: s}));
}

/**
 * This app is the embedded kernel's only client, so the kernel's replies and
 * logs follow the app's language, which only Settings pushes to other servers.
 */
async function syncKernelLanguage() {
  const langs = useLangStore.getState();
  if (!langs.hydrated) {
    await langs.hydrate();
  }
  await updateConfig({cow_lang: getLang()}).catch(() => undefined);
}

/**
 * Move to a server in one step, with nothing awaited in between. Leaving drops
 * the stores' data, which makes screens reload; a request made while the old
 * server was still active but its token already gone would come back as a 401
 * and sign the app out of it for good.
 */
function enter(
  profile: ServerProfile,
  token: string | null,
  {servers = useServerStore.getState().servers, confirmed = false} = {},
) {
  if (useServerStore.getState().authed) {
    leaveActive();
  }
  http.setBaseUrl(profile.baseUrl);
  http.setToken(token);
  guardIdentity(profile, confirmed);
  useServerStore.setState({servers, activeId: profile.id, authed: !!token, problem: null});
}

/** Drop the active server's live state; its token stays, so switching back needs no password. */
function leaveActive() {
  realtime.stop();
  http.setToken(null);
  resetServerData();
  useServerStore.setState({realtimeStatus: 'idle'});
}

export const useServerStore = create<ServerState>((set, get) => ({
  hydrated: false,
  servers: [],
  activeId: null,
  authed: false,
  realtimeStatus: 'idle',
  problem: null,

  hydrate: async () => {
    const [saved] = await Promise.all([
      readJSON<PersistedServers>(SERVERS_KEY, {servers: [], activeId: null}),
      loadLocalDeviceName().catch(() => undefined),
      loadChatResume().catch(() => undefined),
    ]);
    let servers = saved.servers;
    if (servers.length === 0 && DEFAULT_SERVER_URL) {
      const baseUrl = normalizeBaseUrl(DEFAULT_SERVER_URL);
      servers = [
        {
          id: serverIdFor(baseUrl),
          // Resolved on read: the saved language may load after this, and a switch keeps the store.
          get name() {
            return DEFAULT_SERVER_NAME || tr('access_default_server_name');
          },
          baseUrl,
          wsUrl: null,
        },
      ];
    }
    const activeId = saved.activeId ?? servers[0]?.id;
    const active = servers.find(s => s.id === activeId) ?? servers[0];
    if (!active) {
      set({hydrated: true, servers, activeId: null, authed: false});
      return;
    }
    if (active.local) {
      // Signing in saves the list from the store, which must hold the saved servers by then.
      set({servers});
      // Signed in afresh on every launch: the native side keeps the password,
      // and a token from an earlier run may no longer verify.
      try {
        const {baseUrl, password} = await startLocalKernel();
        await signIn(baseUrl, password, {id: active.id, name: active.name, local: true});
        await syncKernelLanguage();
      } catch {
        set({hydrated: true, servers, activeId: active.id, authed: false});
        return;
      }
      set({hydrated: true});
      return;
    }
    http.setBaseUrl(active.baseUrl);
    const token = await secureStore.get(tokenKey(active.id));
    http.setToken(token);
    guardIdentity(active);
    set({hydrated: true, servers, activeId: active.id, authed: !!token});
    if (token) {
      await startRealtime(active, token, s => set({realtimeStatus: s}));
    }
  },

  pair: async target => {
    const result = await redeem(target);
    const profile = pairedProfile(result);
    const previous = await secureStore.get(tokenKey(profile.id));
    await activate(profile, result.token);
    // Paired again: the token this device held before is of no use to anyone now.
    if (isDeviceToken(previous) && previous !== result.token) {
      revokeToken(result.baseUrl, previous!, result.instanceId);
    }
  },

  addPaired: async target => {
    const result = await redeem(target);
    const profile = pairedProfile(result);
    const {id} = profile;
    const previous = await secureStore.get(tokenKey(id));
    const {servers, activeId} = get();
    const next = [...servers.filter(s => s.id !== id), profile];
    await secureStore.set(tokenKey(id), result.token);
    if (id === activeId) {
      http.setBaseUrl(profile.baseUrl);
      http.setToken(result.token);
      guardIdentity(profile, true);
    }
    set({servers: next});
    await persist();
    if (isDeviceToken(previous) && previous !== result.token && id !== activeId) {
      revokeToken(result.baseUrl, previous!, result.instanceId);
    }
    return profile;
  },

  relogin: async (password, issued) => {
    // The server keeps the device token that changed the password; only an
    // older server's password-signed token needs replacing.
    if (isDeviceToken(http.getToken())) {
      return;
    }
    const profile = activeServer();
    const token = issued || (await login(password));
    if (!profile || !token) {
      throw new ApiError('server', tr('login_err_relogin'));
    }
    await secureStore.set(tokenKey(profile.id), token);
    http.setToken(token);
    await startRealtime(profile, token, s => set({realtimeStatus: s}));
  },

  switchTo: async id => {
    const current = beginMove();
    const {activeId, authed, servers} = get();
    if (id === activeId && authed) {
      return;
    }
    if (id === LOCAL_SERVER_ID) {
      // Started and signed in to before leaving, so a kernel that fails to come up keeps the current server.
      try {
        const {baseUrl, password} = await startLocalKernel();
        if (!current()) {
          return;
        }
        await signIn(baseUrl, password, {id: LOCAL_SERVER_ID, local: true}, current);
      } catch (e) {
        if (current()) {
          throw e;
        }
        return;
      }
      if (current()) {
        // Wait so the first reply already follows the app language.
        await syncKernelLanguage();
      }
      return;
    }
    const target = servers.find(s => s.id === id);
    if (!target) {
      return;
    }
    const token = await secureStore.get(tokenKey(id));
    if (!current()) {
      return;
    }
    enter(target, token);
    await persist().catch(() => undefined);
    if (token) {
      await startRealtime(target, token, s => set({realtimeStatus: s}));
    }
  },

  removeServer: async id => {
    const {servers} = get();
    if (id === get().activeId) {
      return;
    }
    const target = servers.find(s => s.id === id);
    const token = await secureStore.get(tokenKey(id));
    if (target && token && !target.local) {
      revokeToken(target.baseUrl, token, target.instanceId);
    }
    await secureStore.remove(tokenKey(id));
    await removeKey(seqKey(id));
    set(s => ({servers: s.servers.filter(x => x.id !== id)}));
    await persist();
  },

  logout: async () => {
    const {activeId} = get();
    const server = activeServer();
    const token = http.getToken();
    realtime.stop();
    if (activeId) {
      await secureStore.remove(tokenKey(activeId));
    }
    http.setToken(null);
    set({authed: false, realtimeStatus: 'idle'});
    resetServerData();
    if (server && token && !server.local) {
      revokeToken(server.baseUrl, token, server.instanceId);
    }
  },

  expireIfSignedOut: async () => {
    const {activeId} = get();
    if (activeServer()?.local) {
      // This app holds its password, so there is never a need to ask.
      await get().reviveLocal();
      return;
    }
    const token = http.getToken();
    if (!token) {
      // Nothing was sent that the server could have rejected.
      return;
    }
    // A failed check is no proof the token is dead: offline, or a gateway in front refusing (the server answers 200).
    const dead = await checkAuth().then(
      r => r.auth_required && !r.authenticated,
      () => false,
    );
    // Only the sign-in that was checked: the app may have moved to another server meanwhile.
    if (dead && get().authed && get().activeId === activeId && http.getToken() === token) {
      const name = activeServer()?.name ?? '';
      leaveActive();
      set({authed: false, problem: trf('connect_err_signed_out', {name})});
    }
  },

  relocate: async wanted => {
    const profile = activeServer();
    if (!get().authed || !profile || profile.local || !profile.instanceId) {
      return false;
    }
    const {id, baseUrl, instanceId} = profile;
    const still = () => wanted() && get().authed && get().activeId === id && activeServer()?.baseUrl === baseUrl;
    const known = (profile.urls ?? []).filter(u => u !== baseUrl);
    const lans = [baseUrl, ...known].flatMap(neighbours);
    const candidates = [...new Set([...known, ...lans])].filter(u => u !== baseUrl);
    const found = await locate(candidates, instanceId, still);
    const token = http.getToken();
    if (!found || !token || !still()) {
      return false;
    }
    const moved = {...profile, baseUrl: found, urls: knownUrls([found, baseUrl, ...known])};
    http.setBaseUrl(found);
    guardIdentity(moved, true);
    set(s => ({servers: s.servers.map(x => (x.id === id ? moved : x)), problem: null}));
    await persist().catch(() => undefined);
    await startRealtime(moved, token, s => set({realtimeStatus: s}));
    return true;
  },

  reviveLocal: () =>
    (reviving ??= reviveKernel().finally(() => {
      reviving = null;
    })),
}));

let reviving: Promise<void> | null = null;

async function reviveKernel() {
  const inUse = () => useServerStore.getState().authed && !!activeServer()?.local;
  if (!inUse()) {
    return;
  }
  try {
    const {baseUrl, password} = await startLocalKernel();
    if (!inUse()) {
      return;
    }
    if (baseUrl === http.getBaseUrl() && (await checkAuth()).authenticated) {
      return;
    }
    const token = await login(password, baseUrl);
    if (!token || !inUse()) {
      return;
    }
    http.setBaseUrl(baseUrl);
    http.setToken(token);
    useServerStore.setState(s => ({servers: s.servers.map(x => (x.local ? {...x, baseUrl} : x))}));
    await secureStore.set(tokenKey(LOCAL_SERVER_ID), token);
    await persist();
  } catch {
    // Still not up; the next check tries again.
  }
}

/** Takes the name the active server goes by now, renamed there or from another client. */
export function noteServerName(name: string | undefined) {
  const profile = activeServer();
  if (!name || !profile || profile.local || profile.name === name) {
    return;
  }
  const next = useServerStore.getState().servers.map(s => (s.id === profile.id ? {...s, name} : s));
  useServerStore.setState({servers: next});
  persist().catch(() => undefined);
}

/** The token this app holds for a saved server, to drive it without switching to it. */
export function savedToken(id: string): Promise<string | null> {
  return secureStore.get(tokenKey(id));
}

export function activeServer(): ServerProfile | undefined {
  const {servers, activeId} = useServerStore.getState();
  return servers.find(s => s.id === activeId);
}

/** Whether the active server is the kernel embedded in this app, which lacks some server features. */
export function useLocalServer(): boolean {
  return useServerStore(s => !!s.servers.find(x => x.id === s.activeId)?.local);
}
