import {create} from 'zustand';
import {authedUrl, synthesizeSpeech} from '../api/cowApi';
import {ApiError} from '../api/http';
import {showToast} from '../components/Toast';
import {tr, trf} from '../i18n';
import {playClip, stopClip} from '../media/speech';
import {readJSON, writeJSON} from '../storage/kv';
import {markdownText} from '../utils/markdownText';
import {agentParam, useAgentStore} from './agentStore';
import {onReplySettled, useChatStore, type ChatMessage} from './chatStore';
import {onServerDataReset} from './reset';

const AUTO_KEY = 'speech:auto';

interface SpeechState {
  /** Read each new reply aloud as soon as it is answered. */
  autoSpeak: boolean;
  /** The reply whose speech is being made. */
  loadingId: string | null;
  /** The reply being read aloud. */
  playingId: string | null;
  setAutoSpeak: (on: boolean) => void;
  /**
   * Reads a reply aloud, or stops it when it is the one playing. Without its
   * chat session (a task's reply) the speech is made but not kept on the reply.
   */
  toggle: (sessionId: string | null, message: ChatMessage) => void;
  speak: (sessionId: string | null, message: ChatMessage) => Promise<void>;
  stop: () => void;
}

/** Bumped by every new request to play, so a slow one that lost the race stays quiet. */
let ticket = 0;

const notConfigured = (e: unknown) =>
  e instanceof ApiError && e.kind === 'server' && /not configured/i.test(e.message);

function failure(e: unknown): string {
  if (notConfigured(e)) {
    return tr('chat_speak_not_configured');
  }
  return trf('chat_speak_failed', {error: e instanceof Error ? e.message : String(e)});
}

export const useSpeechStore = create<SpeechState>((set, get) => ({
  autoSpeak: false,
  loadingId: null,
  playingId: null,

  setAutoSpeak: on => {
    set({autoSpeak: on});
    writeJSON(AUTO_KEY, on).catch(() => undefined);
    if (!on) {
      get().stop();
    }
  },

  toggle: (sessionId, message) => {
    const {loadingId, playingId} = get();
    if (loadingId === message.id || playingId === message.id) {
      get().stop();
      return;
    }
    get().speak(sessionId, message).catch(() => undefined);
  },

  speak: async (sessionId, message) => {
    const own = ++ticket;
    await stopClip();
    if (own !== ticket) {
      return;
    }
    let url = message.audioUrl;
    if (!url) {
      const text = markdownText(message.content);
      if (!text) {
        return;
      }
      set({loadingId: message.id, playingId: null});
      try {
        const res = await synthesizeSpeech(
          text,
          sessionId
            ? {sessionId, messageSeq: message.botSeq, agentId: agentParam(useAgentStore.getState().currentId)}
            : {},
        );
        url = res.audio_url;
      } catch (e) {
        if (own === ticket) {
          set({loadingId: null});
          // Without a speech model every reply would fail the same way; say so once and stop trying.
          if (notConfigured(e) && get().autoSpeak) {
            get().setAutoSpeak(false);
            showToast(tr('chat_auto_speak_not_configured'));
          } else {
            showToast(failure(e));
          }
        }
        return;
      }
      if (sessionId) {
        useChatStore.getState().setAudio(sessionId, message.id, url);
      }
      if (own !== ticket) {
        return;
      }
    }
    set({loadingId: null, playingId: message.id});
    try {
      await playClip(authedUrl(url), () => {
        if (own === ticket) {
          set({playingId: null});
        }
      });
    } catch (e) {
      if (own === ticket) {
        set({playingId: null});
        showToast(failure(e));
      }
    }
  },

  stop: () => {
    ticket++;
    set({loadingId: null, playingId: null});
    stopClip().catch(() => undefined);
  },
}));

readJSON<boolean>(AUTO_KEY, false).then(on => useSpeechStore.setState({autoSpeak: on}));

onServerDataReset(() => useSpeechStore.getState().stop());

onReplySettled((sessionId, messageId, audioUrl) => {
  if (!useSpeechStore.getState().autoSpeak || useChatStore.getState().currentSessionId !== sessionId) {
    return;
  }
  const message = (useChatStore.getState().messages[sessionId] ?? []).find(m => m.id === messageId);
  if (!message || (!message.content.trim() && !audioUrl)) {
    return;
  }
  useSpeechStore
    .getState()
    .speak(sessionId, audioUrl ? {...message, audioUrl} : message)
    .catch(() => undefined);
});
