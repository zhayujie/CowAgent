import AsyncStorage from '@react-native-async-storage/async-storage';
import {AppState} from 'react-native';
import {http} from '../src/api/http';
import {startLocalKernel} from '../src/kernel/localKernel';
import {secureStore} from '../src/storage/secureStore';
import {checkLinkNow, useLinkStore} from '../src/store/linkStore';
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

const LOCAL_URL = 'http://127.0.0.1:4000';
const TOKEN = 'cowd.d_1.secret';
const home: ServerProfile = {
  id: 'http://192.168.1.20:9899',
  name: 'Home PC',
  baseUrl: 'http://192.168.1.20:9899',
  wsUrl: null,
  via: 'pairing',
  instanceId: 'dev_home',
};

/** Where the phone is: at home, on a network without that address, or on one where a stranger has it. */
let network: 'home' | 'elsewhere' | 'stranger' = 'home';
let leaked = false;
const answer = (status: number, body: unknown) => ({ok: status < 400, status, json: async () => body}) as Response;

beforeEach(async () => {
  network = 'home';
  leaked = false;
  Object.defineProperty(AppState, 'currentState', {value: 'active', configurable: true});
  jest.mocked(startLocalKernel).mockResolvedValue({baseUrl: LOCAL_URL, password: 'pw'});
  globalThis.fetch = jest.fn(async (url: string, init?: RequestInit) => {
    const auth = (init?.headers as Record<string, string> | undefined)?.Authorization;
    const local = url.startsWith(LOCAL_URL);
    if (!local && (network === 'elsewhere' || !url.startsWith(home.baseUrl))) {
      throw new TypeError('Network request failed');
    }
    const stranger = !local && network === 'stranger';
    leaked ||= stranger && !!auth;
    if (url.endsWith('/.well-known/cowagent')) {
      return stranger ? answer(404, {}) : answer(200, {type: 'instance', protocol: 1, id: 'dev_home'});
    }
    if (url.endsWith('/api/health')) {
      return answer(200, {status: 'ok'});
    }
    if (url.endsWith('/api/info')) {
      return answer(200, {name: 'Phone', auth_required: true, ws_url: null});
    }
    if (url.endsWith('/auth/login')) {
      return answer(200, {status: 'success', token: 'local-token'});
    }
    const good = auth === `Bearer ${local ? 'local-token' : TOKEN}`;
    return good ? answer(200, {status: 'success', sessions: [], total: 0, authenticated: true}) : answer(401, {});
  }) as unknown as typeof fetch;
  await secureStore.set(`token:${home.id}`, TOKEN);
  await AsyncStorage.setItem('cow:servers', JSON.stringify({servers: [home], activeId: home.id}));
  await useServerStore.getState().hydrate();
});

afterEach(() => useServerStore.setState({authed: false}));

const signedIn = () => {
  const {activeId, authed} = useServerStore.getState();
  return authed ? activeId : null;
};

it.each(['elsewhere', 'stranger'] as const)('stays paired while away (%s) and works again at home', async away => {
  await http.request('/api/sessions');
  network = away;
  // Leaving the network breaks the connection, so the device is confirmed anew.
  await http.confirmIdentity(true);

  await useSessionStore.getState().refresh();
  await checkLinkNow();
  await checkLinkNow();
  expect(signedIn()).toBe(home.id);
  expect(useLinkStore.getState().down).toBe(true);

  // The app is closed and opened again out there.
  useServerStore.setState({hydrated: false, servers: [], activeId: null, authed: false});
  await useServerStore.getState().hydrate();
  await useSessionStore.getState().refresh();
  expect(signedIn()).toBe(home.id);

  // The built-in agent is used meanwhile, and the computer tried again too early.
  await useServerStore.getState().switchTo('local');
  expect(signedIn()).toBe('local');
  await useServerStore.getState().switchTo(home.id);
  await useSessionStore.getState().refresh();
  expect(signedIn()).toBe(home.id);

  network = 'home';
  await checkLinkNow();
  expect(useLinkStore.getState().down).toBe(false);
  await expect(http.request('/api/sessions')).resolves.toMatchObject({status: 'success'});
  expect(signedIn()).toBe(home.id);
  expect(await secureStore.get(`token:${home.id}`)).toBe(TOKEN);
  expect(leaked).toBe(false);
});
