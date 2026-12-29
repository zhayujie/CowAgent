import {AppState, NativeModules, Platform, type TurboModule} from 'react-native';
import {create} from 'zustand';
import {tr} from '../i18n';
import {readJSON, writeJSON} from '../storage/kv';

/**
 * The agent kernel embedded in the app: the same CowAgent backend a server
 * runs, serving the usual console API on loopback. Builds without it (web
 * preview, HarmonyOS builds made without the Python runtime) only connect to
 * remote servers.
 */
interface NativeKernel extends TurboModule {
  start(): Promise<{port: number; password: string}>;
  deviceName?(): string;
  /** iOS: has the running kernel listen afresh; false when none is running. */
  relisten?(): Promise<boolean>;
}

// HarmonyOS's is an ArkTS TurboModule. Looked up lazily because react-native-web
// has no TurboModuleRegistry, and this file is part of the web preview.
const native: NativeKernel | null | undefined =
  (Platform.OS as string) === 'harmony'
    ? (require('react-native') as typeof import('react-native')).TurboModuleRegistry.get<NativeKernel>('CowKernel')
    : NativeModules.CowKernel;

export const LOCAL_SERVER_ID = 'local';

let deviceName: string | undefined;

/** What the owner calls this phone in its system settings; a generic "This phone" where unknown. */
export function systemDeviceName(): string {
  if (deviceName === undefined) {
    try {
      deviceName = native?.deviceName?.()?.trim() ?? '';
    } catch {
      deviceName = '';
    }
  }
  return deviceName || tr('server_local');
}

const NAME_KEY = 'local:name';
/** A name given in the app wins over the system one; it stays on the device. */
const useLocalName = create<{custom: string}>(() => ({custom: ''}));

export async function loadLocalDeviceName(): Promise<void> {
  const custom = await readJSON<string>(NAME_KEY, '');
  useLocalName.setState({custom: typeof custom === 'string' ? custom.trim() : ''});
}

/** Empty goes back to the system name. */
export function setLocalDeviceName(name: string): void {
  const custom = name.trim();
  useLocalName.setState({custom});
  writeJSON(NAME_KEY, custom).catch(() => undefined);
}

/** The name this phone goes by as a device. */
export function localDeviceName(): string {
  return useLocalName.getState().custom || systemDeviceName();
}

export function useLocalDeviceName(): string {
  const custom = useLocalName(s => s.custom);
  return custom || systemDeviceName();
}

/** First launch unpacks the sources and compiles them, which takes a while on slow phones. */
const READY_TIMEOUT_MS = 90_000;
/** Loopback answers at once; a stuck connection would otherwise hold out for iOS's 60 s default. */
const PROBE_TIMEOUT_MS = 2000;
/** How often a kernel that doesn't answer is started again, which does nothing while it still runs. */
const RESTART_MS = 10_000;

/** Where the kernel answered in this run, once it has. */
let answeredAt: string | null = null;
let watchingForeground = false;

export function isLocalKernelAvailable(): boolean {
  return !!native;
}

export interface LocalKernel {
  baseUrl: string;
  password: string;
}

/** Start the kernel if it isn't running and wait until its API answers. */
export async function startLocalKernel(): Promise<LocalKernel> {
  if (!native) {
    throw new Error('This build has no embedded kernel');
  }
  const launch = async (): Promise<LocalKernel> => {
    const {port, password} = await native.start();
    return {baseUrl: `http://127.0.0.1:${port}`, password};
  };
  const deadline = Date.now() + READY_TIMEOUT_MS;
  let kernel = await launch();
  let launchedAt = Date.now();
  // One that answered before is up already: only its listening socket can be gone.
  let relistened = answeredAt !== kernel.baseUrl;
  while (Date.now() < deadline) {
    if (await answers(kernel.baseUrl)) {
      answeredAt = kernel.baseUrl;
      watchForeground();
      return kernel;
    }
    if (!relistened) {
      relistened = true;
      await native.relisten?.().catch(() => false);
    }
    if (Date.now() - launchedAt >= RESTART_MS) {
      // It may have stopped while starting up; a new one can come up at another port.
      kernel = await launch();
      launchedAt = Date.now();
    }
    await new Promise<void>(resolve => setTimeout(resolve, 300));
  }
  throw new Error(tr('server_local_timeout'));
}

async function answers(baseUrl: string): Promise<boolean> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), PROBE_TIMEOUT_MS);
  try {
    const res = await fetch(`${baseUrl}/api/health`, {signal: controller.signal});
    return res.ok;
  } catch {
    return false;
  } finally {
    clearTimeout(timer);
  }
}

/** iOS may reclaim the kernel's listening socket while the app is suspended; restore it on return. */
function watchForeground() {
  if (watchingForeground || !native?.relisten) {
    return;
  }
  watchingForeground = true;
  AppState.addEventListener('change', async state => {
    if (state === 'active' && answeredAt && !(await answers(answeredAt))) {
      native.relisten?.().catch(() => false);
    }
  });
}
