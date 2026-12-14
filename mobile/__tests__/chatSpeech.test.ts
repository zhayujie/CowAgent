import {sendMessage} from '../src/api/cowApi';
import {subscribeChat, type ChatStreamHandlers} from '../src/realtime/chatStream';
import {fromHistoryMessage, onReplyVoiced, useChatStore} from '../src/store/chatStore';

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
const voiced = jest.fn();
let off: () => void;

beforeEach(() => {
  jest.clearAllMocks();
  useChatStore.setState({messages: {}, active: {}});
  jest.mocked(subscribeChat).mockImplementation((_id, h) => {
    handlers = h;
    return jest.fn();
  });
  jest.mocked(sendMessage).mockResolvedValue({request_id: 'r1'} as never);
  off = onReplyVoiced(voiced);
});

afterEach(() => off());

const reply = () => useChatStore.getState().messages.s1.find(m => m.role === 'assistant')!;

it('replays the audio a stored reply was read aloud with', () => {
  const [bubble] = fromHistoryMessage(
    {role: 'assistant', content: 'hello', created_at: 1, _seq: 9, extras: {audio: {url: '/uploads/a.mp3', kind: 'tts'}}},
    0,
  );
  expect(bubble.botSeq).toBe(9);
  expect(bubble.audioUrl).toBe('/uploads/a.mp3');
});

it('keeps the server speech that follows the answer and reports it once the stream ends', async () => {
  await useChatStore.getState().send('s1', 'hi');
  handlers.onEvent({type: 'done', content: 'hello', user_seq: 3, bot_seq: 4} as never);
  handlers.onEvent({type: 'voice_attach', url: '/uploads/v.mp3'} as never);
  expect(voiced).not.toHaveBeenCalled();

  handlers.onEnd({kind: 'complete'});

  expect(reply().botSeq).toBe(4);
  expect(reply().audioUrl).toBe('/uploads/v.mp3');
  expect(voiced).toHaveBeenCalledWith('s1', reply().id, '/uploads/v.mp3');
});

it('shows speech on the way while the stream stays open after the answer', async () => {
  jest.useFakeTimers();
  try {
    await useChatStore.getState().send('s1', 'hi');
    handlers.onEvent({type: 'done', content: 'hello'} as never);
    expect(reply().voicing).toBeFalsy();

    jest.advanceTimersByTime(500);
    expect(reply().voicing).toBe(true);

    handlers.onEvent({type: 'voice_attach', url: '/uploads/v.mp3'} as never);
    expect(reply().voicing).toBe(false);
  } finally {
    jest.useRealTimers();
  }
});

it('shows nothing on the way when the stream ends right after the answer', async () => {
  jest.useFakeTimers();
  try {
    await useChatStore.getState().send('s1', 'hi');
    handlers.onEvent({type: 'done', content: 'hello'} as never);
    handlers.onEnd({kind: 'complete'});
    jest.advanceTimersByTime(500);
    expect(reply().voicing).toBeFalsy();
  } finally {
    jest.useRealTimers();
  }
});

it('stops showing speech on the way when the server ends without audio', async () => {
  jest.useFakeTimers();
  try {
    await useChatStore.getState().send('s1', 'hi');
    handlers.onEvent({type: 'done', content: 'hello'} as never);
    jest.advanceTimersByTime(500);
    handlers.onEnd({kind: 'complete'});
    expect(reply().voicing).toBe(false);
    expect(reply().audioUrl).toBeUndefined();
  } finally {
    jest.useRealTimers();
  }
});

it('gives up showing speech on the way when the stream never ends', async () => {
  jest.useFakeTimers();
  try {
    await useChatStore.getState().send('s1', 'hi');
    handlers.onEvent({type: 'done', content: 'hello'} as never);
    jest.advanceTimersByTime(500);
    expect(reply().voicing).toBe(true);
    jest.advanceTimersByTime(120_000);
    expect(reply().voicing).toBe(false);
  } finally {
    jest.useRealTimers();
  }
});

it('stays quiet for a reply the server made no speech for', async () => {
  await useChatStore.getState().send('s1', 'hi');
  handlers.onEvent({type: 'done', content: 'hello'} as never);
  handlers.onEnd({kind: 'complete'});

  expect(voiced).not.toHaveBeenCalled();
});

it('stays quiet for a reply that failed', async () => {
  await useChatStore.getState().send('s1', 'hi');
  handlers.onEvent({type: 'error', message: 'boom'} as never);
  handlers.onEvent({type: 'done', content: ''} as never);
  handlers.onEvent({type: 'voice_attach', url: '/uploads/v.mp3'} as never);
  handlers.onEnd({kind: 'complete'});

  expect(voiced).not.toHaveBeenCalled();
});
