import {sendMessage, synthesizeSpeech} from '../src/api/cowApi';
import {ApiError} from '../src/api/http';
import {showToast} from '../src/components/Toast';
import {tr} from '../src/i18n';
import {playClip} from '../src/media/speech';
import {subscribeChat, type ChatStreamHandlers} from '../src/realtime/chatStream';
import {useChatStore, type ChatMessage} from '../src/store/chatStore';
import {useSpeechStore} from '../src/store/speechStore';

jest.mock('@react-native-async-storage/async-storage', () =>
  require('@react-native-async-storage/async-storage/jest/async-storage-mock'),
);
jest.mock('react-native-keychain', () => ({}));
jest.mock('../src/api/cowApi', () => ({
  synthesizeSpeech: jest.fn(),
  sendMessage: jest.fn(),
  getHistory: jest.fn(),
  cancelRequest: jest.fn(() => Promise.resolve({status: 'success'})),
  authedUrl: (path: string) => `http://host${path}`,
  serverFileUrl: jest.fn(),
}));
jest.mock('../src/realtime/chatStream', () => ({subscribeChat: jest.fn()}));
jest.mock('../src/media/speech', () => ({
  playClip: jest.fn(() => Promise.resolve()),
  stopClip: jest.fn(() => Promise.resolve()),
}));
jest.mock('../src/components/Toast', () => ({showToast: jest.fn()}));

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
});

const flush = () => new Promise(resolve => setTimeout(resolve, 0));

it('plays the speech made for a reply', async () => {
  jest.mocked(synthesizeSpeech).mockResolvedValue({status: 'success', audio_url: '/uploads/v.mp3'});

  await useSpeechStore.getState().speak('s1', reply);

  expect(synthesizeSpeech).toHaveBeenCalledWith('hello', expect.objectContaining({sessionId: 's1', messageSeq: 4}));
  expect(playClip).toHaveBeenCalledWith('http://host/uploads/v.mp3', expect.any(Function));
  expect(useSpeechStore.getState().playingId).toBe('a1');
});

it('replays saved audio without new speech', async () => {
  await useSpeechStore.getState().speak('s1', {...reply, audioUrl: '/uploads/old.mp3'});

  expect(synthesizeSpeech).not.toHaveBeenCalled();
  expect(playClip).toHaveBeenCalledWith('http://host/uploads/old.mp3', expect.any(Function));
});

it('points to the speech model setting when the server has none', async () => {
  jest.mocked(synthesizeSpeech).mockRejectedValue(new ApiError('server', 'tts not configured'));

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

  expect(synthesizeSpeech).not.toHaveBeenCalled();
  expect(playClip).toHaveBeenCalledWith('http://host/uploads/v.mp3', expect.any(Function));
});

it('leaves a reply in another chat silent', async () => {
  await useChatStore.getState().send('s1', 'hi');
  useChatStore.setState({currentSessionId: 's2'});
  handlers.onEvent({type: 'done', content: 'hello'} as never);
  handlers.onEvent({type: 'voice_attach', url: '/uploads/v.mp3'} as never);
  handlers.onEnd({kind: 'complete'});
  await flush();

  expect(playClip).not.toHaveBeenCalled();
});
