import {create} from 'zustand';
import {authedUrl, speechRequest} from '../api/cowApi';
import {ApiError} from '../api/http';
import {showToast} from '../components/Toast';
import {tr, trf} from '../i18n';
import {playClip, playStream, stopClip} from '../media/speech';
import {markdownText} from '../utils/markdownText';
import {agentParam, useAgentStore} from './agentStore';
import {onReplyVoiced, useChatStore, type ChatMessage} from './chatStore';
import {onServerDataReset} from './reset';

interface SpeechState {
  /** The reply whose speech is being made. */
  loadingId: string | null;
  /** The reply being read aloud. */
  playingId: string | null;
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
  loadingId: null,
  playingId: null,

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
      const request = speechRequest(
        text,
        sessionId
          ? {sessionId, messageSeq: message.botSeq, agentId: agentParam(useAgentStore.getState().currentId)}
          : {},
      );
      try {
        // The speech starts on its first samples; the clip is kept for replay as it plays.
        set({loadingId: null, playingId: message.id});
        const heard = await playStream(request, () => {
          if (own === ticket) {
            set({playingId: null});
          }
        });
        url = heard.audio_url;
        if (sessionId) {
          useChatStore.getState().setAudio(sessionId, message.id, url);
        }
        // A server that cannot stream answered a whole clip instead, not yet heard.
        if (own !== ticket || heard.streamed) {
          return;
        }
      } catch (e) {
        if (own === ticket) {
          set({loadingId: null, playingId: null});
          showToast(failure(e));
        }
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

onServerDataReset(() => useSpeechStore.getState().stop());

onReplyVoiced((sessionId, messageId, audioUrl) => {
  if (useChatStore.getState().currentSessionId !== sessionId) {
    return;
  }
  const messages = useChatStore.getState().messages[sessionId] ?? [];
  const at = messages.findIndex(m => m.id === messageId);
  // Speech plays by itself only while nothing has been asked since: speech
  // that finishes after a newer question would cut into its answer.
  if (at < 0 || messages.slice(at + 1).some(m => m.role === 'user')) {
    return;
  }
  const message = messages[at];
  useSpeechStore
    .getState()
    .speak(sessionId, {...message, audioUrl})
    .catch(() => undefined);
});
