/// <reference lib="dom" />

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

export async function stopClip(): Promise<void> {
  const el = audio;
  audio = null;
  if (el) {
    el.pause();
    el.removeAttribute('src');
  }
  settle();
}
