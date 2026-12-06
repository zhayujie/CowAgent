import {tr} from '../i18n';
import {pickAvatar} from '../media/picker';
import type {PickedFile} from '../media/types';

const AVATAR_EXTS = ['png', 'jpg', 'jpeg', 'webp', 'gif'];
const AVATAR_MAX_BYTES = 2 * 1024 * 1024;

/**
 * A picture the avatar endpoint will take, or null when the user cancels.
 * Throws with a message ready to show when the pick fails or the file won't do.
 */
export async function pickAgentAvatar(): Promise<PickedFile | null> {
  const file = await pickAvatar();
  if (!file) {
    return null;
  }
  if (!AVATAR_EXTS.includes(file.name.split('.').pop()?.toLowerCase() ?? '')) {
    throw new Error(tr('agent_avatar_unsupported'));
  }
  if ((file.size ?? 0) > AVATAR_MAX_BYTES) {
    throw new Error(tr('agent_avatar_too_large'));
  }
  return file;
}
