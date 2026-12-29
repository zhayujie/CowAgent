import {http} from '../src/api/http';
import {startLocalKernel} from '../src/kernel/localKernel';
import {secureStore} from '../src/storage/secureStore';
import {useAgentStore} from '../src/store/agentStore';
import {useChatStore} from '../src/store/chatStore';
import {useServerStore, type ServerProfile} from '../src/store/serverStore';
import {useSessionStore} from '../src/store/sessionStore';

jest.mock('@react-native-async-storage/async-storage', () =>
  require('@react-native-async-storage/async-storage/jest/async-storage-mock'),
);
jest.mock('react-native-keychain', () => ({}));
jest.mock('../src/kernel/localKernel', () => ({
  ...jest.requireActual('../src/kernel/localKernel'),
  startLocalKernel: jest.fn(),
}));

const mockFollow = jest.fn((..._args: unknown[]) => ({close: () => undefined}));
jest.mock('../src/api/sse', () => ({
  ...jest.requireActual('../src/api/sse'),
  openEventStream: (opts: unknown) => mockFollow(opts),
}));

const LOCAL_URL = 'http://127.0.0.1:4000';
const remote: ServerProfile = {
  id: 'https://blog.example',
  name: 'Blog',
  baseUrl: 'https://blog.example',
  wsUrl: null,
  instanceId: 'dev_blog',
};
const REMOTE_TOKEN = 'cowd.d_1.secret';
const LOCAL_TOKEN = 'local-token';

const fetchMock = jest.fn();
const answer = (status: number, body: unknown) => ({ok: status < 400, status, json: async () => body}) as Response;
const tick = (ms = 0) => new Promise(resolve => setTimeout(resolve, ms));

/** Every request made, with the token it carried. */
let sent: {url: string; token: string | undefined}[] = [];
let discoveryStatus = 200;
let loginStatus = 200;

beforeEach(async () => {
  sent = [];
  discoveryStatus = 200;
  loginStatus = 200;
  globalThis.fetch = fetchMock;
  fetchMock.mockReset();
  fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
    const local = url.startsWith(LOCAL_URL);
    const path = url.slice((local ? LOCAL_URL : remote.baseUrl).length).split('?')[0];
    const token = (init?.headers as Record<string, string> | undefined)?.Authorization?.replace('Bearer ', '');
    sent.push({url, token});
    // The phone's kernel takes its time to answer, as the real one does.
    await tick(local ? 20 : 1);
    if (path === '/.well-known/cowagent') {
      return answer(discoveryStatus, {type: 'instance', protocol: 1, id: remote.instanceId});
    }
    if (path === '/api/info') {
      return answer(200, {name: 'Phone', auth_required: true, ws_url: null});
    }
    if (path === '/auth/login') {
      return answer(loginStatus, {status: 'success', token: LOCAL_TOKEN});
    }
    const authenticated = token === (local ? LOCAL_TOKEN : REMOTE_TOKEN);
    if (path === '/auth/check') {
      return answer(200, {status: 'success', auth_required: true, authenticated});
    }
    return authenticated ? answer(200, {status: 'success', sessions: [], total: 0}) : answer(401, {});
  });
  jest.mocked(startLocalKernel).mockReset().mockResolvedValue({baseUrl: LOCAL_URL, password: 'pw'});
  await secureStore.set(`token:${remote.id}`, REMOTE_TOKEN);
  http.setBaseUrl(remote.baseUrl);
  http.setToken(REMOTE_TOKEN);
  http.setIdentityCheck(null);
  useServerStore.setState({servers: [remote], activeId: remote.id, authed: true, problem: null});
  useChatStore.setState({active: {s1: {requestId: 'r1', unsubscribe: null}}});
});

/** The chat screen: a reply leaving the screen reloads the session list. */
function chatScreen() {
  const reloads: Promise<void>[] = [];
  const stop = useChatStore.subscribe((s, prev) => {
    if (Object.keys(prev.active).some(id => !s.active[id])) {
      // React runs effects just after the update, not inside it.
      reloads.push(Promise.resolve().then(() => useSessionStore.getState().refresh()));
    }
  });
  return {stop, settled: () => Promise.all(reloads)};
}

it('keeps the remote sign-in when switching to the built-in agent while a task runs', async () => {
  const screen = chatScreen();
  await useServerStore.getState().switchTo('local');
  await screen.settled();
  screen.stop();

  expect(useServerStore.getState()).toMatchObject({activeId: 'local', authed: true});
  expect(await secureStore.get(`token:${remote.id}`)).toBe(REMOTE_TOKEN);

  await useServerStore.getState().switchTo(remote.id);
  expect(useServerStore.getState()).toMatchObject({activeId: remote.id, authed: true});
  expect(http.getToken()).toBe(REMOTE_TOKEN);
});

it('never sends one server the token of another', async () => {
  const screen = chatScreen();
  const polling = setInterval(() => http.request('/api/sessions').catch(() => undefined), 3);
  await useServerStore.getState().switchTo('local');
  await tick(30);
  await useServerStore.getState().switchTo(remote.id);
  await tick(30);
  clearInterval(polling);
  await screen.settled();
  screen.stop();

  const crossed = sent.filter(
    r => r.token && r.token !== (r.url.startsWith(LOCAL_URL) ? LOCAL_TOKEN : REMOTE_TOKEN),
  );
  expect(crossed).toEqual([]);
});

it('stays on the remote server when signing in to the built-in agent fails', async () => {
  loginStatus = 500;
  await expect(useServerStore.getState().switchTo('local')).rejects.toThrow();

  expect(useServerStore.getState()).toMatchObject({activeId: remote.id, authed: true});
  expect(http.getBaseUrl()).toBe(remote.baseUrl);
  expect(http.getToken()).toBe(REMOTE_TOKEN);
});

it('does not take a gateway error for another device at the address', async () => {
  await useServerStore.getState().switchTo('local');
  await useServerStore.getState().switchTo(remote.id);
  discoveryStatus = 502;

  await expect(http.request('/api/sessions')).rejects.toMatchObject({kind: 'network'});
  expect(useServerStore.getState().authed).toBe(true);

  discoveryStatus = 200;
  await expect(http.request('/api/sessions')).resolves.toMatchObject({status: 'success'});
});

it('picks up the running reply, from the right agent, after switching back', async () => {
  const base = fetchMock.getMockImplementation()!;
  fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
    if (url.includes('/api/agents')) {
      const agents = [{id: 'default'}, {id: 'writer'}];
      return answer(200, {status: 'success', agents, default_agent_id: 'default'});
    }
    if (url.includes('/api/history')) {
      return answer(200, {
        status: 'success',
        messages: [{role: 'user', content: 'long task', created_at: 1}],
        active_request: {request_id: 'r1', after_seq: 7},
      });
    }
    return base(url, init);
  });
  await useAgentStore.getState().load();
  useAgentStore.getState().select('writer');
  await useServerStore.getState().switchTo('local');
  await useAgentStore.getState().load();
  useAgentStore.getState().select('default');

  await useServerStore.getState().switchTo(remote.id);
  await useAgentStore.getState().load();
  expect(useAgentStore.getState().currentId).toBe('writer');
  await useChatStore.getState().loadHistory('s1', useAgentStore.getState().currentId);

  expect(useChatStore.getState().active.s1?.requestId).toBe('r1');
  expect(mockFollow).toHaveBeenCalledTimes(1);
  const list = useChatStore.getState().messages.s1;
  expect(list[list.length - 1]).toMatchObject({role: 'assistant', streaming: true});
  useChatStore.getState().active.s1?.unsubscribe?.();
});

it('ends on the last server picked, however fast they are switched', async () => {
  const {switchTo} = useServerStore.getState();
  // The built-in agent is slow to sign in to: the picks after it must not be undone by it.
  await Promise.all([switchTo('local'), switchTo(remote.id)]);
  expect(useServerStore.getState()).toMatchObject({activeId: remote.id, authed: true});

  for (let i = 0; i < 10; i++) {
    const last = i % 2 ? remote.id : 'local';
    const moves = [switchTo('local'), switchTo(remote.id), switchTo(last)];
    await tick(i * 3);
    await Promise.all(moves);
    await tick(30);
    const {activeId, authed} = useServerStore.getState();
    expect({activeId, authed}).toEqual({activeId: last, authed: true});
    expect(http.getToken()).toBe(last === 'local' ? LOCAL_TOKEN : REMOTE_TOKEN);
  }
  expect(await secureStore.get(`token:${remote.id}`)).toBe(REMOTE_TOKEN);
  const crossed = sent.filter(r => r.token && r.token !== (r.url.startsWith(LOCAL_URL) ? LOCAL_TOKEN : REMOTE_TOKEN));
  expect(crossed).toEqual([]);
});

it('signs in to the built-in agent again after it restarted, keeping the screen', async () => {
  await useServerStore.getState().switchTo('local');
  useChatStore.setState({currentSessionId: 's9'});
  http.setToken('forgotten-by-the-kernel');

  await useSessionStore.getState().refresh();

  expect(useServerStore.getState()).toMatchObject({activeId: 'local', authed: true});
  expect(http.getToken()).toBe(LOCAL_TOKEN);
  expect(useChatStore.getState().currentSessionId).toBe('s9');
});
