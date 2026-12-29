import {http} from '../src/api/http';
import {subscribeChat} from '../src/realtime/chatStream';

interface Opened {
  url: string;
  onEvent: (event: unknown) => void;
  onClose: (error?: Error) => void;
}
const mockOpened: Opened[] = [];
jest.mock('../src/api/sse', () => ({
  openEventStream: (opts: Opened) => {
    mockOpened.push(opts);
    return {close: () => undefined};
  },
}));

let reachable = true;

beforeEach(() => {
  jest.useFakeTimers();
  mockOpened.length = 0;
  reachable = true;
  http.setBaseUrl('https://home.example');
  http.setToken('t');
  http.setIdentityCheck(async () => (reachable ? 'ok' : 'unreachable'));
});

afterEach(() => {
  http.setIdentityCheck(null);
  jest.useRealTimers();
});

async function advance(ms: number) {
  for (let left = ms; left > 0; left -= 500) {
    await jest.advanceTimersByTimeAsync(500);
  }
}

it('waits out a long outage and goes on from the last event', async () => {
  const onEnd = jest.fn();
  subscribeChat('r1', {onEvent: jest.fn(), onEnd});
  mockOpened[0].onEvent({type: 'delta', seq: 4});
  reachable = false;
  mockOpened[0].onClose(new Error('Network error'));

  await advance(10 * 60_000);
  expect(onEnd).not.toHaveBeenCalled();
  expect(mockOpened).toHaveLength(1);

  reachable = true;
  await advance(10_000);
  expect(mockOpened).toHaveLength(2);
  expect(mockOpened[1].url).toContain('after_seq=4');
  mockOpened[1].onEvent({type: 'stream_end', seq: 5});
  expect(onEnd).toHaveBeenCalledWith({kind: 'complete'});
});

it('gives up when the server is there but keeps failing', async () => {
  const onEnd = jest.fn();
  subscribeChat('r1', {onEvent: jest.fn(), onEnd});
  for (let i = 0; i < 6; i++) {
    mockOpened[mockOpened.length - 1].onClose(new Error('HTTP 500'));
    await advance(10_000);
  }
  expect(onEnd).toHaveBeenCalledWith({kind: 'failed', error: 'HTTP 500'});
});

it('stops waiting once let go', async () => {
  const stop = subscribeChat('r1', {onEvent: jest.fn(), onEnd: jest.fn()});
  reachable = false;
  mockOpened[0].onClose(new Error('Network error'));
  await advance(5_000);
  stop();
  reachable = true;
  await advance(30_000);
  expect(mockOpened).toHaveLength(1);
});
