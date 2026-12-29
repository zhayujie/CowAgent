import {postLiveVoice, transcribeVoice} from '../src/api/cowApi';
import {ApiError, http} from '../src/api/http';
import {joinSentences, LiveVoice, liveVoiceAvailable} from '../src/media/liveVoice';
import type {PcmListener} from '../src/media/pcm';

jest.mock('../src/api/cowApi', () => ({postLiveVoice: jest.fn(), transcribeVoice: jest.fn()}));
let speak: PcmListener;
const mockStart = (listener: PcmListener) => {
  speak = listener;
};
jest.mock('../src/media/pcm', () => ({
  pcmAvailable: true,
  startPcm: jest.fn(async listener => mockStart(listener)),
  stopPcm: jest.fn(async () => 'AAAAAA=='),
}));

const post = jest.mocked(postLiveVoice);
const upload = jest.mocked(transcribeVoice);
const settle = (ms = 0) => new Promise<void>(resolve => setTimeout(() => resolve(), ms));
/** 75 ms of silence. */
const PIECE = btoa('\0'.repeat(2400));

async function record(onText = jest.fn()) {
  const voice = new LiveVoice('a1', onText);
  await voice.start(jest.fn());
  await settle();
  return voice;
}

beforeEach(() => {
  jest.clearAllMocks();
  http.setBaseUrl(`http://${expect.getState().currentTestName?.length}`);
  upload.mockResolvedValue({text: 'from the file', audio_url: '/f.wav'});
});

test('the text is shown while speech goes on, and the end needs no upload', async () => {
  const onText = jest.fn();
  post.mockImplementation(async (path, body) => {
    if (!path) {
      return {id: 'x'};
    }
    return body.end
      ? {sentences: [{text: 'Hello there.', final: true}, {text: 'Bye.', final: true}], audio_url: '/v.wav'}
      : {sentences: [{text: 'hello', final: false}]};
  });
  const voice = await record(onText);
  speak(PIECE, 0.5);
  await settle();
  expect(post).toHaveBeenCalledTimes(1);
  speak(PIECE, 0.5);
  await settle();
  expect(onText).toHaveBeenLastCalledWith('hello');
  await voice.stop();
  await expect(voice.result()).resolves.toEqual({text: 'Hello there. Bye.', audio_url: '/v.wav'});
  expect(post.mock.calls.slice(1).map(([, body]) => [body.offset, body.end])).toEqual([[0, false], [4800, true]]);
  expect(upload).not.toHaveBeenCalled();
});

test('a server without it gets the whole recording as a file, and is not asked again', async () => {
  post.mockRejectedValue(new ApiError('http', 'not found', 404));
  const voice = await record();
  speak(PIECE, 0.5);
  speak(PIECE, 0.5);
  await voice.stop();
  await expect(voice.result()).resolves.toEqual({text: 'from the file', audio_url: '/f.wav'});
  const wav = atob(upload.mock.calls[0][0].uri.split(',')[1]);
  const size = (at: number) => [0, 1, 2, 3].reduce((n, i) => n + wav.charCodeAt(at + i) * 256 ** i, 0);
  expect(wav.length).toBe(60 + 4804);
  expect([wav.slice(0, 4), size(4)]).toEqual(['RIFF', wav.length - 8]);
  expect([wav.slice(52, 56), size(56)]).toEqual(['data', 4804]);
  expect(liveVoiceAvailable()).toBe(false);
  http.setBaseUrl('http://two');
  expect(liveVoiceAvailable()).toBe(true);
});

test('a lost answer is asked for again with the same audio', async () => {
  let lost = true;
  post.mockImplementation(async (path, body) => {
    if (path && lost) {
      lost = false;
      throw new ApiError('network', 'gone');
    }
    return path ? {sentences: [{text: body.end ? 'done' : '', final: true}]} : {id: 'x'};
  });
  const voice = await record();
  speak(PIECE, 0.5);
  speak(PIECE, 0.5);
  await settle(350);
  await voice.stop();
  expect((await voice.result()).text).toBe('done');
  expect(post.mock.calls.slice(1).map(([, body]) => body.offset)).toEqual([0, 0, 4800]);
});

test('a session lost on the way falls back to the file', async () => {
  post.mockImplementation(async path => {
    if (path) {
      throw new ApiError('server', 'no such recording', 200);
    }
    return {id: 'x'};
  });
  const voice = await record();
  speak(PIECE, 0.5);
  speak(PIECE, 0.5);
  await voice.stop();
  expect((await voice.result()).text).toBe('from the file');
  expect(liveVoiceAvailable()).toBe(true);
});

test('cancelling tells the server and sends nothing', async () => {
  post.mockImplementation(async path => (path ? {sentences: []} : {id: 'x'}));
  const voice = await record();
  await voice.cancel();
  await settle();
  expect(post).toHaveBeenLastCalledWith('/x', {cancel: true}, expect.any(Number));
  expect(upload).not.toHaveBeenCalled();
});

test('sentences are joined with a space between words only', () => {
  expect(joinSentences([{text: '你好。'}, {text: '走吧'}])).toBe('你好。走吧');
  expect(joinSentences([{text: 'Hi.'}, {text: 'Go'}])).toBe('Hi. Go');
});
