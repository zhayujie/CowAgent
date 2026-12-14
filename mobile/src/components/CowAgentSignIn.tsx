import {useCallback, useEffect, useRef, useState} from 'react';
import {Linking, Platform} from 'react-native';
import {cowagentLogin, type CowAgentLoginState} from '../api/cowApi';
import {ApiError} from '../api/http';
import {tr, type MessageKey} from '../i18n';
import {openWebPage} from '../navigation/openWeb';
import {navigationRef} from '../navigation/ref';
import {appVersion} from '../update/appUpdate';
import {SHEET_DISMISS_MS} from './Sheet';

const POLL_MS = 1500;

const SYSTEM: Record<string, string> = {ios: 'iOS', android: 'Android', harmony: 'HarmonyOS'};

const MESSAGES: Record<string, MessageKey> = {
  cowagent_login_failed: 'connect_signin_failed',
  cowagent_login_network: 'connect_signin_network',
  cowagent_login_unavailable: 'connect_signin_unavailable',
  cowagent_login_rate_limited: 'connect_signin_rate_limited',
  cowagent_login_quota: 'connect_signin_quota',
  models_codex_requires_password: 'connect_signin_requires_password',
};

/** The server reports failures by key; unknown ones read as a generic failure. */
const message = (key?: string) => tr(MESSAGES[key || ''] || 'connect_signin_failed');

const onApprovalPage = () => navigationRef.isReady() && navigationRef.getCurrentRoute()?.name === 'WebPage';

/**
 * CowAgent account sign-in on the connected server: it hands out a code, the
 * user approves it in the browser, and the server saves the key and points
 * chat at it. Polls while the browser step is pending.
 *
 * `inApp` opens the approval page in the app's own web page and leaves it once
 * approved. A sheet would cover that page, so a caller in one passes `dismiss`
 * to close it first. The sign-in state is the server's, shared by every client:
 * with `enabled` off it is only followed once started here.
 */
export function useCowAgentSignIn(
  onDone?: () => void,
  {inApp = false, enabled = true, dismiss}: {inApp?: boolean; enabled?: boolean; dismiss?: () => void} = {},
) {
  const [state, setState] = useState<CowAgentLoginState>({phase: 'idle'});
  const [error, setError] = useState('');
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const alive = useRef(true);
  const opened = useRef(false);
  const done = useRef(onDone);
  done.current = onDone;
  const dismissRef = useRef(dismiss);
  dismissRef.current = dismiss;

  const open = useCallback(
    (url?: string) => {
      if (!url) {
        return;
      }
      if (!inApp) {
        Linking.openURL(url).catch(() => undefined);
      } else if (dismissRef.current) {
        dismissRef.current();
        setTimeout(() => openWebPage(url), SHEET_DISMISS_MS);
      } else {
        openWebPage(url);
      }
    },
    [inApp],
  );

  const handle = useCallback((next: CowAgentLoginState) => {
    if (!alive.current) {
      return;
    }
    setState(next);
    if (next.phase === 'waiting' && !opened.current) {
      opened.current = true;
      open(next.verification_uri_complete);
    }
    if (next.phase === 'starting' || next.phase === 'waiting') {
      timer.current = setTimeout(poll, POLL_MS);
      return;
    }
    if (next.phase === 'done') {
      if (inApp && opened.current && onApprovalPage()) {
        navigationRef.goBack();
      }
      done.current?.();
    }
    if (next.phase !== 'idle') {
      setError(next.phase === 'error' ? message(next.message_key) : '');
      cowagentLogin('status', {ack: true}).catch(() => undefined);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const fail = useCallback((e: unknown) => {
    if (!alive.current) {
      return;
    }
    const key = e instanceof ApiError ? (e.body?.message_key as string | undefined) : undefined;
    setError(message(key || 'cowagent_login_network'));
    setState({phase: 'idle'});
  }, []);

  const poll = useCallback(() => {
    cowagentLogin('status').then(handle, fail);
  }, [handle, fail]);

  const following = enabled || state.phase === 'starting' || state.phase === 'waiting';
  useEffect(() => {
    if (!following) {
      return;
    }
    alive.current = true;
    poll();
    return () => {
      alive.current = false;
      clearTimeout(timer.current);
    };
  }, [poll, following]);

  const start = (apiBase?: string) => {
    clearTimeout(timer.current);
    setError('');
    opened.current = false;
    setState({phase: 'starting'});
    const system = SYSTEM[Platform.OS as string] || Platform.OS;
    cowagentLogin('start', {
      ...(apiBase ? {api_base: apiBase} : {}),
      use_for_chat: true,
      name: `CowAgent · ${system}`,
      platform: Platform.OS,
      app_version: appVersion,
    }).then(handle, fail);
  };

  const cancel = () => {
    clearTimeout(timer.current);
    cowagentLogin('cancel').then(handle, () => undefined);
  };

  const notice =
    state.phase === 'denied'
      ? tr('connect_signin_denied')
      : state.phase === 'expired'
        ? tr('connect_signin_expired')
        : error;
  const busy = state.phase === 'starting' || state.phase === 'waiting';
  return {state, notice, busy, start, cancel, reopen: () => open(state.verification_uri_complete)};
}
