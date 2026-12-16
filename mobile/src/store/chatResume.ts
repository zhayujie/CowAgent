import {AppState} from 'react-native';
import {readJSON, writeJSON} from '../storage/kv';

/**
 * However the app was closed (swiped away, ended by the system for memory, or crashed),
 * it opens again on the chat it was showing, draft and all.
 */
const KEY = 'chat:resume';

export interface OpenChat {
  serverId: string;
  sessionId: string;
  /** Nothing sent yet: the server has no history for it. */
  isNew: boolean;
  draft: string;
}

let resumable: OpenChat | null = null;
let open: OpenChat | null = null;

function save() {
  if (open) {
    writeJSON(KEY, open).catch(() => undefined);
  }
}

export async function loadChatResume(): Promise<void> {
  resumable = await readJSON<OpenChat | null>(KEY, null);
}

/** The chat to come back to on `serverId`, until a chat screen has opened. */
export function chatToResume(serverId: string | null): OpenChat | null {
  return resumable && resumable.serverId === serverId ? resumable : null;
}

/** The chat on screen: saved when it changes, and with its draft as the app leaves for the background. */
export function trackOpenChat(chat: OpenChat): void {
  resumable = null;
  const moved =
    !open || open.serverId !== chat.serverId || open.sessionId !== chat.sessionId || open.isNew !== chat.isNew;
  open = chat;
  if (moved) {
    save();
  }
}

/**
 * The last chat shown on `serverId`, whose opened folder pages outside it should follow.
 * A chat not yet sent counts too: it may already be placed in a project.
 */
export function openChatSession(serverId: string | null): string | undefined {
  return open && open.serverId === serverId ? open.sessionId : undefined;
}

AppState.addEventListener('change', state => {
  if (state === 'background') {
    save();
  }
});
