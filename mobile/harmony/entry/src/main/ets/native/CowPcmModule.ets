import { TurboModule, TurboModuleContext } from '@rnoh/react-native-openharmony/ts';
import { audio } from '@kit.AudioKit';
import { util } from '@kit.ArkTS';

export const COW_PCM_MODULE = 'CowPcm';

/** 75 ms. A multiple of 3, so the base64 of the pieces can be joined as text. */
const PIECE_BYTES = 2400;

interface PcmEvent {
  data: string;
  level: number;
}

class StartError extends Error {
  code: string = 'start_failed';
}

function base64(bytes: Uint8Array): string {
  return bytes.length ? new util.Base64Helper().encodeToStringSync(bytes) : '';
}

/** Loudness on the scale the file recorder uses: -60 dB is 0, full scale is 1. */
function levelOf(pcm: Uint8Array): number {
  const samples = new Int16Array(pcm.buffer, 0, pcm.length / 2);
  let sum = 0;
  for (let i = 0; i < samples.length; i++) {
    const sample = samples[i] / 32768;
    sum += sample * sample;
  }
  const db = 20 * Math.log10(Math.max(Math.sqrt(sum / samples.length), 1e-6));
  return Math.max(0, Math.min(1, (db + 60) / 60));
}

/**
 * The microphone as raw audio while it records: 16 kHz mono 16-bit PCM, sent to
 * JS as `cowPcm` events of {data: base64, level: 0..1}.
 */
export class CowPcmModule extends TurboModule {
  private capturer: audio.AudioCapturer | null = null;
  private readonly piece: Uint8Array = new Uint8Array(PIECE_BYTES);
  private filled: number = 0;
  private stopping: boolean = false;
  /** Full pieces that arrived while stopping; they go back with the rest. */
  private tail: string = '';
  /** start and stop run one at a time, in the order they were called. */
  private queue: Promise<void> = Promise.resolve();

  private readonly onData = (buffer: ArrayBuffer): void => {
    const bytes = new Uint8Array(buffer);
    let taken = 0;
    while (taken < bytes.length) {
      const count = Math.min(PIECE_BYTES - this.filled, bytes.length - taken);
      this.piece.set(bytes.subarray(taken, taken + count), this.filled);
      this.filled += count;
      taken += count;
      if (this.filled === PIECE_BYTES) {
        this.flush();
      }
    }
  };

  constructor(ctx: TurboModuleContext) {
    super(ctx);
  }

  __onDestroy__(): void {
    this.stop();
  }

  /** The caller has asked for the microphone permission. */
  start(): Promise<void> {
    const started = this.queue.then(() => this.open());
    this.queue = started.catch(() => {
    });
    return started;
  }

  /** Resolves with the audio recorded since the last event. */
  stop(): Promise<string> {
    const stopped = this.queue.then(() => this.close());
    this.queue = stopped.then(() => {
    }).catch(() => {
    });
    return stopped;
  }

  private async open(): Promise<void> {
    await this.close();
    const options: audio.AudioCapturerOptions = {
      streamInfo: {
        samplingRate: audio.AudioSamplingRate.SAMPLE_RATE_16000,
        channels: audio.AudioChannel.CHANNEL_1,
        sampleFormat: audio.AudioSampleFormat.SAMPLE_FORMAT_S16LE,
        encodingType: audio.AudioEncodingType.ENCODING_TYPE_RAW,
      },
      capturerInfo: {
        source: audio.SourceType.SOURCE_TYPE_VOICE_RECOGNITION,
        capturerFlags: 0,
      },
    };
    try {
      const capturer = await audio.createAudioCapturer(options);
      this.capturer = capturer;
      capturer.on('readData', this.onData);
      await capturer.start();
    } catch (e) {
      await this.close();
      throw new StartError('The microphone is not available');
    }
  }

  private async close(): Promise<string> {
    const capturer = this.capturer;
    if (!capturer) {
      return '';
    }
    this.stopping = true;
    try {
      await capturer.stop();
    } catch (e) {
      // It never started, or the system stopped it already.
    }
    try {
      capturer.off('readData');
      await capturer.release();
    } catch (e) {
      // Nothing left to free.
    }
    const rest = this.tail + base64(this.piece.slice(0, this.filled - this.filled % 2));
    this.capturer = null;
    this.stopping = false;
    this.filled = 0;
    this.tail = '';
    return rest;
  }

  private flush(): void {
    const data = base64(this.piece);
    if (this.stopping) {
      this.tail += data;
    } else {
      const event: PcmEvent = { data: data, level: levelOf(this.piece) };
      this.ctx.rnInstance.emitDeviceEvent('cowPcm', event);
    }
    this.filled = 0;
  }
}
