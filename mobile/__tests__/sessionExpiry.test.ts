import {http} from '../src/api/http';
import {secureStore} from '../src/storage/secureStore';
import {useServerStore, type ServerProfile} from '../src/store/serverStore';
import {useSessionStore} from '../src/store/sessionStore';

jest.mock('@react-native-async-storage/async-storage', () =>
  require('@react-native-async-storage/async-storage/jest/async-storage-mock'),
);
jest.mock('react-native-keychain', () => ({}));

const other: ServerProfile = {id: 'https://other.example', name: 'Other', baseUrl: 'https://other.example', wsUrl: null};
const home: ServerProfile = {
  id: 'https://home.example',
  name: 'Home',
  baseUrl: 'https://home.example',
  wsUrl: null,
  instanceId: 'dev_home',
};
const TOKEN = 'cowd.d_1.secret';

const fetchMock = jest.fn();
let discoveryFailures = 0;
let tokenValid = true;
/** Paths requested without the token, discovery aside. */
let tokenless: string[] = [];

const answer = (status: number, body: unknown) => ({ok: status < 400, status, json: async () => body}) as Response;

beforeEach(async () => {
  discoveryFailures = 0;
  tokenValid = true;
  tokenless = [];
  globalThis.fetch = fetchMock;
  fetchMock.mockReset();
  fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
    const path = url.slice(home.baseUrl.length).split('?')[0];
    if (path === '/.well-known/cowagent') {
      if (discoveryFailures > 0) {
        discoveryFailures -= 1;
        throw new TypeError('Network request failed');
      }
      return answer(200, {type: 'instance', protocol: 1, id: home.instanceId});
    }
    const sent = (init?.headers as Record<string, string> | undefined)?.Authorization === `Bearer ${TOKEN}`;
    if (!sent) {
      tokenless.push(path);
    }
    const authenticated = sent && tokenValid;
    if (path === '/auth/check') {
      return answer(200, {status: 'success', auth_required: true, authenticated});
    }
    return authenticated ? answer(200, {status: 'success', sessions: []}) : answer(401, {});
  });
  await secureStore.set(`token:${home.id}`, TOKEN);
  useServerStore.setState({servers: [other, home], activeId: other.id, authed: true, problem: null});
  // Switching leaves the device unconfirmed, as after a minute without requests.
  await useServerStore.getState().switchTo(home.id);
});

afterEach(() => {
  http.onReach = null;
});

it('stays signed in when the device cannot be confirmed over a flaky network', async () => {
  const reach = jest.fn();
  http.onReach = reach;
  discoveryFailures = 2;

  await useSessionStore.getState().refresh();
  await useSessionStore.getState().refresh();

  expect(tokenless).toEqual([]);
  expect(reach).toHaveBeenCalledWith(home.baseUrl, false);
  expect(useServerStore.getState().authed).toBe(true);
  expect(await secureStore.get(`token:${home.id}`)).toBe(TOKEN);

  await expect(http.request('/api/sessions')).resolves.toMatchObject({status: 'success'});
});

it('steps out once the server rejects the token itself, keeping it to try again', async () => {
  tokenValid = false;

  await useSessionStore.getState().refresh();

  expect(useServerStore.getState().authed).toBe(false);
  expect(useServerStore.getState().problem).toContain('Home');
  expect(await secureStore.get(`token:${home.id}`)).toBe(TOKEN);

  tokenValid = true;
  await useServerStore.getState().switchTo(home.id);
  await expect(http.request('/api/sessions')).resolves.toMatchObject({status: 'success'});
});
