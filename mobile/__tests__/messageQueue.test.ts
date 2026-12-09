import AsyncStorage from '@react-native-async-storage/async-storage';
import {cancelRequest, sendMessage} from '../src/api/cowApi';
import {subscribeChat, type ChatStreamHandlers} from '../src/realtime/chatStream';
import {useChatStore} from '../src/store/chatStore';
import {MESSAGE_QUEUE_MAX, useMessageQueueStore} from '../src/store/messageQueueStore';
import {resetServerData} from '../src/store/reset';
import {useServerStore} from '../src/store/serverStore';

jest.mock('@react-native-async-storage/async-storage', () =>
  require('@react-native-async-storage/async-storage/jest/async-storage-mock'),
);
jest.mock('react-native-keychain', () => ({}));
jest.mock('../src/api/cowApi', () => ({
  getHistory: jest.fn(),
  cancelRequest: jest.fn(() => Promise.resolve({status: 'success'})),
  sendMessage: jest.fn(),
  serverFileUrl: jest.fn(),
}));
jest.mock('../src/realtime/chatStream', () => ({subscribeChat: jest.fn()}));

let handlers: ChatStreamHandlers;
let requests = 0;

const queue = () => useMessageQueueStore.getState();
const tick = () => new Promise(resolve => setTimeout(resolve, 0));
const sentTexts = () => jest.mocked(sendMessage).mock.calls.map(c => c[1]);
const waiting = (sid = 's1') => (queue().queues[sid]?.items ?? []).map(i => i.text);

/** Starts a reply in s1 that is still streaming. */
const startReply = async (text = 'hi') => {
  await useChatStore.getState().send('s1', text);
};

beforeEach(() => {
  jest.clearAllMocks();
  requests = 0;
  useChatStore.setState({messages: {}, active: {}});
  useMessageQueueStore.setState({queues: {}, viewing: 's1', collapsed: false});
  jest.mocked(sendMessage).mockImplementation(async () => ({request_id: `r${++requests}`}) as never);
  jest.mocked(subscribeChat).mockImplementation((_id, h) => {
    handlers = h;
    return jest.fn();
  });
});

it('a finished reply sends the waiting messages one at a time, in order', async () => {
  await startReply();
  const file = {name: 'a.png', path: '/tmp/a.png', kind: 'image' as const};
  expect(queue().enqueue('s1', 'first', [file])).toBe(true);
  expect(queue().enqueue('s1', 'second', [])).toBe(true);

  handlers.onEvent({type: 'done', content: 'ok'} as never);
  await tick();
  expect(sentTexts()).toEqual(['hi', 'first']);
  expect(jest.mocked(sendMessage).mock.calls[1][3]?.attachments).toEqual([
    {file_path: '/tmp/a.png', file_name: 'a.png', file_type: 'image'},
  ]);
  expect(waiting()).toEqual(['second']);

  handlers.onEvent({type: 'done', content: 'ok'} as never);
  await tick();
  expect(sentTexts()).toEqual(['hi', 'first', 'second']);
  expect(queue().queues.s1).toBeUndefined();
});

it('stopping the reply pauses the list until it is resumed', async () => {
  await startReply();
  queue().enqueue('s1', 'next', []);

  await useChatStore.getState().cancel('s1');
  await tick();
  expect(sentTexts()).toEqual(['hi']);
  expect(queue().queues.s1.paused).toBe(true);

  queue().resume('s1');
  expect(sentTexts()).toEqual(['hi', 'next']);
});

it.each([
  ['an error event', () => {
    handlers.onEvent({type: 'error', message: 'boom'} as never);
    handlers.onEnd({kind: 'complete'} as never);
  }],
  ['a stream that ends without its answer', () => handlers.onEnd({kind: 'complete'} as never)],
  ['a dropped stream', () => handlers.onEnd({kind: 'failed', error: 'lost'} as never)],
  ['a reply stopped elsewhere', () => {
    handlers.onEvent({type: 'cancelled'} as never);
    handlers.onEvent({type: 'done', content: ''} as never);
  }],
])('%s pauses the list', async (_name, end) => {
  await startReply();
  queue().enqueue('s1', 'next', []);
  end();
  await tick();
  expect(sentTexts()).toEqual(['hi']);
  expect(queue().queues.s1.paused).toBe(true);
});

it('a failed send pauses the list', async () => {
  jest.mocked(sendMessage).mockRejectedValueOnce(new Error('offline'));
  const sending = useChatStore.getState().send('s1', 'hi');
  queue().enqueue('s1', 'next', []);
  await sending;
  await tick();
  expect(queue().queues.s1.paused).toBe(true);
});

it('a reply that ends while its session is off screen pauses the list', async () => {
  await startReply();
  queue().enqueue('s1', 'later', []);
  queue().setViewing(null);
  handlers.onEvent({type: 'done', content: 'ok'} as never);
  await tick();
  expect(sentTexts()).toEqual(['hi']);
  expect(queue().queues.s1.paused).toBe(true);
});

it('send now stops the reply and sends the chosen message first', async () => {
  await startReply();
  queue().enqueue('s1', 'one', []);
  queue().enqueue('s1', 'two', []);

  await queue().sendNow('s1', queue().queues.s1.items[1].id);
  expect(cancelRequest).toHaveBeenCalledWith('r1', 's1');
  expect(sentTexts()).toEqual(['hi', 'two']);
  expect(waiting()).toEqual(['one']);
  expect(queue().queues.s1.paused).toBe(false);
});

it('holds the list instead of losing a message while every reply slot is taken', () => {
  useChatStore.setState({
    active: {s2: {requestId: 'x', unsubscribe: null}, s3: {requestId: 'y', unsubscribe: null}},
  });
  queue().enqueue('s1', 'wait', []);
  queue().resume('s1');
  expect(sendMessage).not.toHaveBeenCalled();
  expect(waiting()).toEqual(['wait']);
  expect(queue().queues.s1.paused).toBe(true);
});

it('caps each list; take, remove and clear empty it', () => {
  for (let i = 0; i < MESSAGE_QUEUE_MAX; i++) {
    expect(queue().enqueue('s1', `m${i}`, [])).toBe(true);
  }
  expect(queue().isFull('s1')).toBe(true);
  expect(queue().enqueue('s1', 'overflow', [])).toBe(false);
  expect(queue().take('s1', queue().queues.s1.items[0].id)?.text).toBe('m0');
  queue().remove('s1', queue().queues.s1.items[0].id);
  expect(waiting()).toEqual(['m2', 'm3', 'm4']);
  queue().clear('s1');
  expect(queue().queues.s1).toBeUndefined();
});

it('drops every list along with the server data', () => {
  queue().enqueue('s1', 'a', []);
  queue().enqueue('s2', 'b', []);
  resetServerData();
  expect(queue().queues).toEqual({});
});

describe('saved lists', () => {
  const server = (id: string) => ({id, name: id, baseUrl: `http://${id}`, wsUrl: null}) as never;
  const flush = async () => {
    for (let i = 0; i < 5; i++) {
      await tick();
    }
  };
  const signIn = async (activeId: string | null, authed = true) => {
    useServerStore.setState({activeId, authed});
    await flush();
  };
  const saved = async (id: string) => JSON.parse((await AsyncStorage.getItem(`cow:chat:queues:${id}`)) ?? 'null');

  beforeEach(async () => {
    await AsyncStorage.clear();
    useServerStore.setState({servers: [server('A'), server('B')]});
    await signIn('A');
  });

  afterEach(async () => {
    resetServerData();
    useServerStore.setState({servers: [], activeId: null, authed: false});
    await flush();
  });

  it('come back paused, without sending, after the app is ended', async () => {
    await startReply();
    queue().enqueue('s1', 'first', []);
    queue().enqueue('s1', 'second', []);
    await flush();
    expect((await saved('A')).s1.items.map((i: {text: string}) => i.text)).toEqual(['first', 'second']);

    // The app ends: memory is gone, the saved copy is read on the next sign-in.
    resetServerData();
    await signIn('A', false);
    useChatStore.setState({messages: {}, active: {}});
    await signIn('A');
    expect(waiting()).toEqual(['first', 'second']);
    expect(queue().queues.s1.paused).toBe(true);
    expect(sentTexts()).toEqual(['hi']);

    queue().resume('s1');
    expect(sentTexts()).toEqual(['hi', 'first']);
  });

  it('are kept per server and dropped with it', async () => {
    queue().enqueue('s1', 'on A', []);
    await flush();

    resetServerData();
    await signIn('B');
    expect(queue().queues).toEqual({});
    queue().enqueue('s9', 'on B', []);
    await flush();
    expect(Object.keys(await saved('A'))).toEqual(['s1']);
    expect(Object.keys(await saved('B'))).toEqual(['s9']);

    useServerStore.setState({servers: [server('B')]});
    await flush();
    expect(await saved('A')).toBeNull();
  });

  it('leave nothing saved once emptied', async () => {
    queue().enqueue('s1', 'only', []);
    await flush();
    queue().clear('s1');
    await flush();
    expect(await saved('A')).toBeNull();
  });
});
