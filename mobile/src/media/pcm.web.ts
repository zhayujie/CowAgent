/// <reference lib="dom" />
import {tr} from '../i18n';
import type {PcmListener} from './pcm';
import {MicPermissionError} from './recorder';

export const pcmAvailable = typeof AudioWorkletNode !== 'undefined';

const WORKLET = `registerProcessor('cow-pcm', class extends AudioWorkletProcessor {
  constructor() {
    super();
    this.out = new Int16Array(1200);
    this.size = 0;
  }
  process([input]) {
    for (const v of input[0] || []) {
      this.out[this.size++] = Math.max(-1, Math.min(1, v)) * 32767;
      if (this.size === this.out.length) {
        this.port.postMessage(this.out.slice());
        this.size = 0;
      }
    }
    return true;
  }
});`;

let current: {stream: MediaStream; audio: AudioContext} | null = null;

export async function startPcm(onPiece: PcmListener): Promise<void> {
  let stream: MediaStream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({audio: true});
  } catch {
    throw new MicPermissionError(tr('media_mic_denied'));
  }
  const audio = new AudioContext({sampleRate: 16000});
  current = {stream, audio};
  await audio.audioWorklet.addModule(URL.createObjectURL(new Blob([WORKLET], {type: 'text/javascript'})));
  const node = new AudioWorkletNode(audio, 'cow-pcm', {numberOfOutputs: 0, channelCount: 1, channelCountMode: 'explicit'});
  node.port.onmessage = (e: MessageEvent<Int16Array>) => {
    let peak = 0;
    for (const v of e.data) {
      peak = Math.max(peak, Math.abs(v));
    }
    onPiece(btoa(String.fromCharCode(...new Uint8Array(e.data.buffer))), Math.min(1, (peak / 32768) * 2.2));
  };
  audio.createMediaStreamSource(stream).connect(node);
}

export async function stopPcm(): Promise<string> {
  current?.stream.getTracks().forEach(track => track.stop());
  await current?.audio.close().catch(() => undefined);
  current = null;
  return '';
}
