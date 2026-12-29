import {NativeEventEmitter, Platform, type EmitterSubscription} from 'react-native';
import {tr} from '../i18n';
import {pcmModule} from './cowNative';
import {ensurePermission, MicPermissionError} from './recorder';

/** Base64 of 16 kHz mono 16-bit PCM, and its loudness 0..1. Pieces can be joined as text. */
export type PcmListener = (data: string, level: number) => void;

interface CowPcm {
  start(): Promise<void>;
  /** What was recorded since the last event. */
  stop(): Promise<string>;
  addListener(event: string): void;
  removeListeners(count: number): void;
}

const native = pcmModule<CowPcm>();
// The Android and HarmonyOS modules take no part in counting listeners.
const events = native && new NativeEventEmitter(Platform.OS === 'ios' ? native : undefined);
let subscription: EmitterSubscription | null = null;

/** False on builds without the module, which record to a file instead. */
export const pcmAvailable = !!native;

export async function startPcm(onPiece: PcmListener): Promise<void> {
  // iOS asks on its own when the module starts.
  await ensurePermission();
  subscription?.remove();
  subscription = events!.addListener('cowPcm', (e: {data: string; level: number}) => onPiece(e.data, e.level));
  try {
    await native!.start();
  } catch (e) {
    subscription.remove();
    subscription = null;
    throw (e as {code?: string}).code === 'permission'
      ? new MicPermissionError(tr('media_mic_denied'))
      : new Error(tr('voice_start_failed'));
  }
}

/** Resolves with the last, shorter piece. */
export async function stopPcm(): Promise<string> {
  const rest = await native!.stop().catch(() => '');
  subscription?.remove();
  subscription = null;
  return rest;
}
