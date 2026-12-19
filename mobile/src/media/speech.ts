import {NativeModules} from 'react-native';
import AudioRecorderPlayer from 'react-native-audio-recorder-player';
import type {SpeechRequest, SpeechResult} from '../api/cowApi';

/** Streams and plays raw PCM; resolves with the clip's URL for replay. */
export function playStream(request: SpeechRequest, onEnd: () => void): Promise<SpeechResult> {
  const native = NativeModules.CowAudio;
  if (!native) {
    return Promise.reject(new Error('Streaming speech needs a newer app'));
  }
  return native.play(request.url, request.headers, request.body).finally(onEnd);
}

export function stopStream(): void {
  NativeModules.CowAudio?.stop();
}

// A player of its own: the recorder's instance tracks recording state, not playback.
const player = new AudioRecorderPlayer();

let onDone: (() => void) | null = null;

function settle() {
  const done = onDone;
  onDone = null;
  player.removePlayBackListener();
  done?.();
}

// The library ignores startPlayer while its own flag says a clip is on, so every way out resets it.
const release = () => player.stopPlayer().catch(() => undefined);

/** Plays a clip from `url` until it ends or another clip takes over; `onEnd` runs either way. */
export async function playClip(url: string, onEnd: () => void): Promise<void> {
  await stopClip();
  onDone = onEnd;
  player.addPlayBackListener(e => {
    // Android reports the end with isFinished; some builds only stop the clock at the duration.
    if (e.isFinished || (e.duration > 0 && e.currentPosition >= e.duration)) {
      settle();
      release();
    }
  });
  try {
    await player.startPlayer(url);
  } catch (e) {
    onDone = null;
    player.removePlayBackListener();
    await release();
    throw e;
  }
}

export async function stopClip(): Promise<void> {
  stopStream();
  settle();
  await release();
}
