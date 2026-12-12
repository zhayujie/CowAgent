import AudioRecorderPlayer from 'react-native-audio-recorder-player';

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
  settle();
  await release();
}
