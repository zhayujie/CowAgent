import {synthesizeSpeech} from '../src/api/cowApi';
import {ApiError} from '../src/api/http';
import {showToast} from '../src/components/Toast';
import {playClip} from '../src/media/speech';
import type {ChatMessage} from '../src/store/chatStore';
import {useSpeechStore} from '../src/store/speechStore';

jest.mock('@react-native-async-storage/async-storage', () =>
  require('@react-native-async-storage/async-storage/jest/async-storage-mock'),
);
jest.mock('react-native-keychain', () => ({}));
jest.mock('../src/api/cowApi', () => ({
  synthesizeSpeech: jest.fn(),
  authedUrl: (path: string) => `http://host${path}`,
  serverFileUrl: jest.fn(),
}));
jest.mock('../src/media/speech', () => ({
  playClip: jest.fn(() => Promise.resolve()),
  stopClip: jest.fn(() => Promise.resolve()),
}));
jest.mock('../src/components/Toast', () => ({showToast: jest.fn()}));

const reply: ChatMessage = {id: 'a1', role: 'assistant', content: 'hello', botSeq: 4};

beforeEach(() => {
  jest.clearAllMocks();
  useSpeechStore.setState({autoSpeak: false, loadingId: null, playingId: null});
});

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

it('turns auto read aloud off once when the server has no speech model', async () => {
  jest.mocked(synthesizeSpeech).mockRejectedValue(new ApiError('server', 'tts not configured'));
  useSpeechStore.setState({autoSpeak: true});

  await useSpeechStore.getState().speak('s1', reply);

  expect(useSpeechStore.getState().autoSpeak).toBe(false);
  expect(showToast).toHaveBeenCalledTimes(1);
  expect(playClip).not.toHaveBeenCalled();
});

it('keeps auto read aloud on for other failures', async () => {
  jest.mocked(synthesizeSpeech).mockRejectedValue(new ApiError('timeout', 'Request timed out'));
  useSpeechStore.setState({autoSpeak: true});

  await useSpeechStore.getState().speak('s1', reply);

  expect(useSpeechStore.getState().autoSpeak).toBe(true);
  expect(showToast).toHaveBeenCalledTimes(1);
});
