import {Platform} from 'react-native';
import {postLiveVoice, transcribeVoice} from '../api/cowApi';
import {ApiError, http} from '../api/http';
import {pcmAvailable, startPcm, stopPcm} from './pcm';
import type {Recording} from './types';

/*
 * A voice message that is transcribed while it is spoken. The audio goes to the
 * server piece by piece and each answer brings the text so far. When that fails
 * on the way, the whole recording is uploaded at the end as before.
 */

const BYTES_PER_MS = 32;
const POST_MS = 8000;
/** The end may have to recognise all of it from a file. */
const END_MS = 60_000;
const RETRIES = 3;
/** Requests go out with at least this much, to spare the radio. */
const PIECES_PER_POST = 2;

/** Servers too old to take live audio, until the app starts again. */
const refused = new Set<string>();

export const liveVoiceAvailable = () => pcmAvailable && !refused.has(http.getBaseUrl());

const base64Bytes = (data: string) => (data.length / 4) * 3 - (data.endsWith('==') ? 2 : data.endsWith('=') ? 1 : 0);

const sleep = (ms: number) => new Promise<void>(resolve => setTimeout(() => resolve(), ms));

/** Sentences in one line; words need a space between them, CJK does not. */
export function joinSentences(sentences: {text: string}[]): string {
  return sentences.reduce(
    (all, {text}) => all + (/[!-~]$/.test(all) && /^[!-~]/.test(text) ? ' ' : '') + text,
    '',
  );
}

/** Base64 of a WAV header; its length is a multiple of 3, so audio can follow as text. */
function wavHeader(bytes: number): string {
  const le = (n: number, size: number) =>
    Array.from({length: size}, (_, i) => String.fromCharCode(Math.floor(n / 256 ** i) % 256)).join('');
  // The empty filler chunk brings the usual 44 bytes to 60.
  return btoa(
    `RIFF${le(52 + bytes, 4)}WAVEfmt ${le(16, 4)}${le(1, 2)}${le(1, 2)}${le(16000, 4)}${le(32000, 4)}${le(2, 2)}${le(16, 2)}` +
      `JUNK${le(8, 4)}${le(0, 8)}data${le(bytes, 4)}`,
  );
}

export interface VoiceResult {
  text: string;
  audio_url?: string;
}

export class LiveVoice {
  private readonly pieces: string[] = [];
  private bytes = 0;
  private ended = false;
  private cancelled = false;
  private wake: () => void = () => undefined;
  private sending: Promise<VoiceResult | null> = Promise.resolve(null);

  constructor(
    private readonly agentId: string | undefined,
    private readonly onText: (text: string) => void,
  ) {}

  get durationMs(): number {
    return this.bytes / BYTES_PER_MS;
  }

  async start(onTick: (elapsedMs: number, level: number) => void): Promise<void> {
    await startPcm((data, level) => {
      this.add(data);
      onTick(this.durationMs, level);
    });
    this.sending = this.send();
  }

  async stop(): Promise<void> {
    this.add(await stopPcm());
    this.ended = true;
    this.wake();
  }

  async cancel(): Promise<void> {
    this.cancelled = true;
    this.wake();
    await stopPcm();
  }

  /** The text of all that was said, once stopped. */
  async result(): Promise<VoiceResult> {
    return (await this.sending) ?? transcribeVoice(await this.file(), this.agentId);
  }

  private async file(): Promise<Recording> {
    const uri = `data:audio/wav;base64,${wavHeader(this.bytes)}${this.pieces.join('')}`;
    const blob = Platform.OS === 'web' ? await (await fetch(uri)).blob() : undefined;
    return {uri, name: 'recording.wav', type: 'audio/wav', durationMs: this.durationMs, blob};
  }

  private add(data: string) {
    if (data) {
      this.pieces.push(data);
      this.bytes += base64Bytes(data);
      this.wake();
    }
  }

  /** Null when the server could not do it. */
  private async send(): Promise<VoiceResult | null> {
    let id = '';
    let sent = 0;
    let offset = 0;
    try {
      id = (await postLiveVoice('', {keep: true, agent_id: this.agentId}, POST_MS)).id ?? '';
      while (!this.cancelled) {
        if (!this.ended && this.pieces.length - sent < PIECES_PER_POST) {
          await new Promise<void>(resolve => {
            this.wake = resolve;
          });
          continue;
        }
        const end = this.ended;
        const audio = this.pieces.slice(sent).join('');
        sent = this.pieces.length;
        const answer = await this.deliver(id, {offset, audio, end, agent_id: this.agentId}, end);
        offset += base64Bytes(audio);
        const text = joinSentences(answer.sentences ?? []);
        if (end) {
          return {text, audio_url: answer.audio_url || undefined};
        }
        if (!this.cancelled) {
          this.onText(text);
        }
      }
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) {
        refused.add(http.getBaseUrl());
      }
    }
    if (id && this.cancelled) {
      postLiveVoice(`/${id}`, {cancel: true}, POST_MS).catch(() => undefined);
    }
    return null;
  }

  private async deliver(id: string, body: Record<string, unknown>, end: boolean) {
    for (let attempt = 1; ; attempt++) {
      try {
        return await postLiveVoice(`/${id}`, body, end ? END_MS : POST_MS);
      } catch (e) {
        const passing = e instanceof ApiError && (e.kind === 'network' || e.kind === 'timeout');
        if (!passing || attempt > RETRIES || this.cancelled) {
          throw e;
        }
        await sleep(300 * attempt);
      }
    }
  }
}
