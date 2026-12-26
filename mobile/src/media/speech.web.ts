/// <reference lib="dom" />

import type {SpeechRequest, SpeechResult} from '../api/cowApi';

let audio: HTMLAudioElement | null = null;
let onDone: (() => void) | null = null;

function settle() {
  const done = onDone;
  onDone = null;
  done?.();
}

/** Plays a clip from `url` until it ends or another clip takes over; `onEnd` runs either way. */
export async function playClip(url: string, onEnd: () => void): Promise<void> {
  await stopClip();
  const el = new Audio(url);
  audio = el;
  onDone = onEnd;
  const finish = () => {
    if (audio === el) {
      audio = null;
      settle();
    }
  };
  el.addEventListener('ended', finish);
  el.addEventListener('error', finish);
  try {
    await el.play();
  } catch (e) {
    if (audio === el) {
      audio = null;
      // A reply read out on its own, with no tap behind it, is blocked by the browser; that is no error.
      if (e instanceof DOMException && e.name === 'NotAllowedError') {
        settle();
        return;
      }
      onDone = null;
    }
    throw e;
  }
}

/** Streams and plays raw PCM; resolves with where the clip was kept and whether it was heard as it arrived. */
export function playStream(request: SpeechRequest, onEnd: () => void): Promise<SpeechResult> {
  return hear(request).finally(onEnd);
}

export function stopStream(): void {
  while (streamed.length) {
    streamed.pop()?.stop();
  }
}

const streamed: AudioScheduledSourceNode[] = [];

/** The browser's own PCM player: fetch reads the chunks, Web Audio queues them. */
async function hear({url, headers, body}: SpeechRequest): Promise<SpeechResult> {
  const response = await fetch(url, {method: 'POST', headers, body});
  if (!response.ok || !response.body) {
    throw new Error(`HTTP ${response.status}`);
  }
  const audioUrl = response.headers.get('X-Audio-Url');
  if (!response.headers.get('Content-Type')?.startsWith('audio/pcm')) {
    const answer = await response.json();
    if (!answer.audio_url) {
      throw new Error(answer.message ?? `HTTP ${response.status}`);
    }
    return {audio_url: answer.audio_url, streamed: false};
  }
  const rate = Number(/rate=(\d+)/.exec(response.headers.get('X-Audio-Format') ?? '')?.[1] ?? 24000);
  const context = new AudioContext();
  const reader = response.body.getReader();
  // Samples are two bytes, and a chunk may end between them.
  let rest = new Uint8Array(0);
  let at = context.currentTime + 0.05;
  let last: AudioBufferSourceNode | undefined;
  const gain = context.createGain();
  gain.connect(context.destination);
  try {
    for (;;) {
      const {done, value} = await reader.read();
      if (done) {
        break;
      }
      const bytes = new Uint8Array(rest.length + value.length);
      bytes.set(rest);
      bytes.set(value, rest.length);
      const even = Math.floor(bytes.length / 2) * 2;
      rest = bytes.slice(even);
      const samples = new Int16Array(bytes.buffer, 0, even / 2);
      const buffer = context.createBuffer(1, samples.length / 2, rate);
      const data = buffer.getChannelData(0);
      for (let i = 0; i < samples.length; i++) {
        data[i] = samples[i] / 32768;
      }
      const source = context.createBufferSource();
      source.buffer = buffer;
      source.connect(gain);
      source.start(at);
      at += buffer.duration;
      streamed.push(source);
      last = source;
    }
    await new Promise<void>(resolve => (last ? last.addEventListener('ended', () => resolve()) : resolve()));
  } finally {
    reader.cancel().catch(() => undefined);
  }
  return {audio_url: audioUrl ?? '', streamed: true};
}

export async function stopClip(): Promise<void> {
  stopStream();
  const el = audio;
  audio = null;
  if (el) {
    el.pause();
    el.removeAttribute('src');
  }
  settle();
}
