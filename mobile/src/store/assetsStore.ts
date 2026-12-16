import {useEffect} from 'react';
import {AppState} from 'react-native';
import {create} from 'zustand';
import {assetsSync, getAssetsLog, getAssetsStatus} from '../api/cowApi';
import {ApiError} from '../api/http';
import {LOCAL_SERVER_ID} from '../kernel/localKernel';
import {holdBackground} from '../media/backgroundHold';
import type {AssetsSync, AssetVersion} from '../protocol/assets';
import {syncOn} from '../utils/assets';
import {resetOnSignOut} from './reset';
import {useServerStore} from './serverStore';

interface AssetsState {
  /** /api/assets/status of the server in use; null until it answers. */
  sync: AssetsSync | null;
  /** The server predates asset history: nothing here applies to it. */
  unsupported: boolean;
  /** Latest versions, for the card where no transfers are known (git, or a member without the group). */
  recent: AssetVersion[];
  load: () => Promise<void>;
  loadRecent: () => Promise<void>;
  syncNow: () => Promise<void>;
  /** Throws what the server refused with. */
  leave: () => Promise<void>;
  /** The main device turns one device away; throws what the server refused with. */
  removeDevice: (deviceId: string) => Promise<void>;
  applySync: (sync?: AssetsSync) => void;
}

const activeId = () => useServerStore.getState().activeId;

export const useAssetsStore = create<AssetsState>((set, get) => ({
  sync: null,
  unsupported: false,
  recent: [],

  load: async () => {
    const server = activeId();
    try {
      const data = await getAssetsStatus();
      // An answer from the server used before a switch belongs to it.
      if (server === activeId() && data.sync) {
        set({sync: data.sync, unsupported: false});
      }
    } catch (e) {
      if (server === activeId() && e instanceof ApiError && e.kind === 'http' && e.status === 404) {
        set({unsupported: true});
      }
      // Otherwise keeps what was shown; the next refresh tries again.
    }
    const sync = get().sync;
    if (sync?.mode === 'git' || (sync?.mode === 'kernel' && !sync.group)) {
      get().loadRecent();
    }
  },

  loadRecent: async () => {
    const server = activeId();
    try {
      const data = await getAssetsLog(5);
      if (server === activeId()) {
        set({recent: data.versions || []});
      }
    } catch {
      // The feed keeps its last list.
    }
  },

  syncNow: async () => {
    const server = activeId();
    const sync = get().sync;
    if (sync) {
      set({sync: {...sync, syncing: true}});
    }
    try {
      const res = await assetsSync({action: 'now'});
      if (server === activeId()) {
        get().applySync(res.sync);
      }
    } catch {
      const now = get().sync;
      if (now && server === activeId()) {
        set({sync: {...now, syncing: false}});
      }
    }
    if (get().sync?.mode === 'git') {
      get().loadRecent();
    }
  },

  leave: async () => {
    get().applySync((await assetsSync({action: 'leave'})).sync);
  },

  removeDevice: async deviceId => {
    get().applySync((await assetsSync({action: 'remove', device: deviceId})).sync);
  },

  applySync: sync => {
    if (sync) {
      set({sync});
    }
  },
}));

resetOnSignOut(useAssetsStore);

const RELISTEN_WAIT_MS = 1500;

const unreachable = (e: unknown) => e instanceof ApiError && (e.kind === 'network' || e.kind === 'timeout');

/**
 * The kernel inside the app is frozen with it in the background, its sync rounds too. A round
 * as the app leaves sends what was changed here; one on coming back takes what others did.
 * Without sync the same call only records local edits in the history.
 */
export function useKernelAssetSync(): void {
  const local = useServerStore(s => s.activeId === LOCAL_SERVER_ID && s.authed);
  useEffect(() => {
    if (!local) {
      return;
    }
    // Whether to hold the app on leaving is known before the Devices page is ever opened.
    useAssetsStore.getState().load();
    const round = () =>
      assetsSync({action: 'now'}).then(res => {
        if (activeId() === LOCAL_SERVER_ID) {
          useAssetsStore.getState().applySync(res.sync);
        }
      });
    const sub = AppState.addEventListener('change', state => {
      if (state === 'background') {
        const release = syncOn(useAssetsStore.getState().sync) ? holdBackground() : undefined;
        round()
          .catch(() => undefined)
          .finally(() => release?.());
      } else if (state === 'active') {
        // On iOS the kernel may first have to listen again after a suspension.
        round()
          .catch(e => {
            if (!unreachable(e)) {
              throw e;
            }
            return new Promise(done => setTimeout(done, RELISTEN_WAIT_MS)).then(round);
          })
          .catch(() => undefined);
      }
    });
    return () => sub.remove();
  }, [local]);
}
