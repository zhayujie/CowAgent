import {speechRequest, sendMessage} from '../src/api/cowApi';
import {ApiError} from '../src/api/http';
import {showToast} from '../src/components/Toast';
import {tr} from '../src/i18n';
import {playClip, playStream} from '../src/media/speech';
import {subscribeChat, type ChatStreamHandlers} from '../src/realtime/chatStream';
import {useChatStore, type ChatMessage} from '../src/store/chatStore';
import {useSpeechStore} from '../src/store/speechStore';

jest.mock('@react-native-async-storage/async-storage', () =>
  require('@react-native-async-storage/async-storage/jest/async-storage-mock'),
);
jest.mock('react-native-keychain', () => ({}));
jest.mock('../src/api/cowApi', () => ({
  speechRequest: jest.fn(() => request),
  sendMessage: jest.fn(),
  getHistory: jest.fn(),
  cancelRequest: jest.fn(() => Promise.resolve({status: 'success'})),
  authedUrl: (path: string) => `http://host${path}`,
  serverFileUrl: jest.fn(),
}));
jest.mock('../src/realtime/chatStream', () => ({subscribeChat: jest.fn()}));
jest.mock('../src/media/speech', () => ({
  playClip: jest.fn(() => Promise.resolve()),
  playStream: jest.fn(() => Promise.resolve({audio_url: '/uploads/v.wav', streamed: true})),
  stopClip: jest.fn(() => Promise.resolve()),
  stopStream: jest.fn(),
}));
jest.mock('../src/components/Toast', () => ({showToast: jest.fn()}));

const request = {url: 'http://host/api/voice/tts/stream', headers: {}, body: '{"text":"hello"}'};
const reply: ChatMessage = {id: 'a1', role: 'assistant', content: 'hello', botSeq: 4};

let handlers: ChatStreamHandlers;

beforeEach(() => {
  jest.clearAllMocks();
  useSpeechStore.setState({loadingId: null, playingId: null});
  useChatStore.setState({messages: {}, active: {}, currentSessionId: 's1'});
  jest.mocked(subscribeChat).mockImplementation((_id, h) => {
    handlers = h;
    return jest.fn();
  });
  jest.mocked(sendMessage).mockResolvedValue({request_id: 'r1'} as never);
  jest.mocked(speechRequest).mockReturnValue(request);
  jest.mocked(playStream).mockResolvedValue({audio_url: '/uploads/v.wav', streamed: true});
});

// The speech is fetched and played over several ticks.
const flush = async (done: () => boolean = () => true) => {
  for (let i = 0; i < 200 && !done(); i++) {
    await new Promise(resolve => setTimeout(resolve, 5));
  }
};
it('plays a reply as the server speaks it, and keeps the clip for replay', async () => {
  await useSpeechStore.getState().speak('s1', reply);

  expect(speechRequest).toHaveBeenCalledWith('hello', {sessionId: 's1', messageSeq: 4, agentId: undefined});
  expect(playStream).toHaveBeenCalledWith(request, expect.any(Function));
  expect(playClip).not.toHaveBeenCalled();
  expect(useSpeechStore.getState().playingId).toBe('a1');
});

it('plays the whole clip a server that cannot stream answers', async () => {
  jest.mocked(playStream).mockResolvedValue({audio_url: '/uploads/v.mp3', streamed: false});

  await useSpeechStore.getState().speak('s1', reply);

  expect(playClip).toHaveBeenCalledWith('http://host/uploads/v.mp3', expect.any(Function));
});

it('replays saved audio without new speech', async () => {
  await useSpeechStore.getState().speak('s1', {...reply, audioUrl: '/uploads/old.mp3'});

  expect(playStream).not.toHaveBeenCalled();
  expect(playClip).toHaveBeenCalledWith('http://host/uploads/old.mp3', expect.any(Function));
});

it('points to the speech model setting when the server has none', async () => {
  jest.mocked(playStream).mockRejectedValue(new ApiError('server', 'tts not configured'));

  await useSpeechStore.getState().speak('s1', reply);

  expect(showToast).toHaveBeenCalledWith(tr('chat_speak_not_configured'));
  expect(playClip).not.toHaveBeenCalled();
});

it('plays the speech the server attaches to a reply in the open chat', async () => {
  await useChatStore.getState().send('s1', 'hi');
  handlers.onEvent({type: 'done', content: 'hello'} as never);
  handlers.onEvent({type: 'voice_attach', url: '/uploads/v.mp3'} as never);
  handlers.onEnd({kind: 'complete'});
  await flush();

  expect(playStream).not.toHaveBeenCalled();
  expect(playClip).toHaveBeenCalledWith('http://host/uploads/v.mp3', expect.any(Function));
});

it('fetches the speech itself when the server leaves it to the app', async () => {
  await useChatStore.getState().send('s1', 'hi');
  handlers.onEvent({type: 'done', content: 'hello'} as never);
  handlers.onEvent({type: 'voice_stream', content: 'hello'} as never);
  handlers.onEnd({kind: 'complete'});
  const voiced = () => useChatStore.getState().messages.s1.some(m => m.audioUrl);
  await flush(voiced);

  expect(voiced()).toBe(true);
  expect(playStream).toHaveBeenCalledWith(request, expect.any(Function));
  expect(useChatStore.getState().messages.s1.find(m => m.role === 'assistant')?.audioUrl).toBe('/uploads/v.wav');
});

it('leaves a reply in another chat silent', async () => {
  await useChatStore.getState().send('s1', 'hi');
  useChatStore.setState({currentSessionId: 's2'});
  handlers.onEvent({type: 'done', content: 'hello'} as never);
  handlers.onEvent({type: 'voice_stream', content: 'hello'} as never);
  handlers.onEnd({kind: 'complete'});
  await flush();

  expect(playStream).not.toHaveBeenCalled();
});
