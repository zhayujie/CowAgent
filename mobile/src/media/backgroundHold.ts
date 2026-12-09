import {deviceModule} from './cowNative';

/**
 * Work still under way when the app is left keeps it running a little longer: iOS gives
 * about half a minute and HarmonyOS a few minutes, Android lets it run on anyway. The
 * native hold is a single one, so it ends only once every holder here has let go.
 */

const native = deviceModule<{holdBackground?(): void; releaseBackground?(): void}>();

let holders = 0;

/** Returns the release; calling it again does nothing. */
export function holdBackground(): () => void {
  holders += 1;
  // Asked again even when held: the system may have ended an earlier hold that ran out.
  native?.holdBackground?.();
  let released = false;
  return () => {
    if (released) {
      return;
    }
    released = true;
    holders -= 1;
    if (holders === 0) {
      native?.releaseBackground?.();
    }
  };
}
