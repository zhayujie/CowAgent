import AsyncStorage from '@react-native-async-storage/async-storage';
import {AppState} from 'react-native';
import {http} from '../src/api/http';
import {neighbours} from '../src/api/locate';
import {secureStore} from '../src/storage/secureStore';
import {checkLinkNow, useLinkStore} from '../src/store/linkStore';
import {useServerStore, type ServerProfile} from '../src/store/serverStore';

jest.mock('@react-native-async-storage/async-storage', () =>
  require('@react-native-async-storage/async-storage/jest/async-storage-mock'),
);
jest.mock('react-native-keychain', () => ({}));

const OLD = 'http://192.168.1.20:9899';
const NEW = 'http://192.168.1.35:9899';
const TOKEN = 'cowd.d_1.secret';
const pc: ServerProfile = {id: OLD, name: 'PC', baseUrl: OLD, wsUrl: null, via: 'pairing', instanceId: 'dev_pc'};

/** Which device answers at each address; nobody anywhere else. */
let hosts: Record<string, string> = {};
let calls: {url: string; token?: string}[] = [];
const answer = (status: number, body: unknown) => ({ok: status < 400, status, json: async () => body}) as Response;

async function use(profile: ServerProfile) {
  await secureStore.set(`token:${profile.id}`, TOKEN);
  await AsyncStorage.setItem('cow:servers', JSON.stringify({servers: [profile], activeId: profile.id}));
  await useServerStore.getState().hydrate();
}

/** Two failed checks in a row, then the time a search takes. */
async function goLooking() {
  await checkLinkNow();
  await checkLinkNow();
  for (let i = 0; i < 100 && useLinkStore.getState().searching; i++) {
    await new Promise(resolve => setTimeout(resolve, 5));
  }
  await new Promise(resolve => setTimeout(resolve, 20));
}

const active = () => {
  const {servers, activeId} = useServerStore.getState();
  return servers.find(s => s.id === activeId);
};

beforeEach(() => {
  calls = [];
  Object.defineProperty(AppState, 'currentState', {value: 'active', configurable: true});
  globalThis.fetch = jest.fn(async (url: string, init?: RequestInit) => {
    const token = (init?.headers as Record<string, string> | undefined)?.Authorization?.replace('Bearer ', '');
    calls.push({url, token});
    const [, base, path] = /^(https?:\/\/[^/]+)(.*)$/.exec(url)!;
    const id = hosts[base];
    if (!id) {
      throw new TypeError('Network request failed');
    }
    if (path === '/.well-known/cowagent') {
      return answer(200, {type: 'instance', protocol: 1, id});
    }
    if (path === '/auth/pair') {
      return answer(200, {status: 'success', token: `cowd.new.${id}`, instance: {id, name: id}});
    }
    return path === '/api/health' || token ? answer(200, {status: 'success'}) : answer(401, {});
  }) as unknown as typeof fetch;
});

afterEach(() => useServerStore.setState({authed: false}));

it('lists the rest of a private network, nearest first, and nothing of any other', () => {
  const near = neighbours(OLD);
  expect(near).toHaveLength(253);
  expect(near.slice(0, 2).sort()).toEqual(['http://192.168.1.19:9899', 'http://192.168.1.21:9899']);
  for (const url of ['https://agent.example.com', 'http://8.8.8.8:9899', 'http://172.32.0.4', 'http://mac.local:9899']) {
    expect(neighbours(url)).toEqual([]);
  }
});

it('follows a computer the router gave another address, asking for no new pairing', async () => {
  hosts = {[NEW]: 'dev_pc', 'http://192.168.1.21:9899': 'dev_other'};
  await use(pc);
  await goLooking();

  expect(active()).toMatchObject({id: OLD, baseUrl: NEW, instanceId: 'dev_pc'});
  expect(useServerStore.getState().authed).toBe(true);
  expect(useLinkStore.getState()).toMatchObject({down: false, searching: false});
  await expect(http.request('/api/sessions')).resolves.toMatchObject({status: 'success'});
  // The token went nowhere but to the computer itself.
  expect(calls.filter(c => c.token && !c.url.startsWith(NEW))).toEqual([]);

  // Remembered over a restart, under the same sign-in.
  useServerStore.setState({servers: [], activeId: null, authed: false});
  await useServerStore.getState().hydrate();
  expect(active()?.baseUrl).toBe(NEW);
  expect(http.getToken()).toBe(TOKEN);
});

it('tries the other addresses of the pairing first, so a public one works away from home', async () => {
  hosts = {'https://pc.example.com': 'dev_pc'};
  await use({...pc, urls: [OLD, 'https://pc.example.com']});
  await goLooking();
  expect(active()?.baseUrl).toBe('https://pc.example.com');

  // Back home, should the public address stop working.
  hosts = {[OLD]: 'dev_pc'};
  await goLooking();
  expect(active()?.baseUrl).toBe(OLD);
});

it('leaves everything as it was when the computer is nowhere, and does not keep searching', async () => {
  hosts = {};
  await use(pc);
  await goLooking();
  expect(active()).toEqual(pc);
  expect(useServerStore.getState().authed).toBe(true);
  expect(useLinkStore.getState().down).toBe(true);

  calls = [];
  http.onReach?.(OLD, false);
  await new Promise(resolve => setTimeout(resolve, 30));
  expect(calls).toEqual([]);
});

it('searches for nothing it could not recognise or that has no other address', async () => {
  hosts = {[NEW]: 'dev_pc'};
  for (const profile of [
    {...pc, instanceId: undefined},
    {...pc, id: 'https://agent.example.com', baseUrl: 'https://agent.example.com'},
  ]) {
    await use(profile);
    calls = [];
    await goLooking();
    expect(calls.every(c => c.url.startsWith(profile.baseUrl))).toBe(true);
    expect(active()?.baseUrl).toBe(profile.baseUrl);
    useServerStore.setState({authed: false});
  }
});

it('keeps one entry for a computer paired again after it moved, and two for two computers', async () => {
  hosts = {[NEW]: 'dev_pc', [OLD]: 'dev_laptop'};
  await use(pc);
  const {addPaired} = useServerStore.getState();

  // The laptop now has the address the computer was saved under.
  await addPaired({code: 'c', urls: [OLD]});
  expect(useServerStore.getState().servers.map(s => s.instanceId).sort()).toEqual(['dev_laptop', 'dev_pc']);
  expect(await secureStore.get(`token:${pc.id}`)).toBe(TOKEN);

  await addPaired({code: 'c', urls: [NEW]});
  const {servers} = useServerStore.getState();
  expect(servers).toHaveLength(2);
  expect(servers.find(s => s.instanceId === 'dev_pc')).toMatchObject({id: pc.id, baseUrl: NEW});
  expect(http.getBaseUrl()).toBe(NEW);
  expect(http.getToken()).toBe('cowd.new.dev_pc');
});
