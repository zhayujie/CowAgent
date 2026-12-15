import {cowNative} from '../media/cowNative';

/** Core Clipboard is deprecated but still ships on iOS and Android; read it lazily so the warning fires only on use. RNOH has none. */
export async function copyText(text: string): Promise<boolean> {
  try {
    if (cowNative) {
      return await cowNative.copyText(text);
    }
    const {Clipboard} = require('react-native') as typeof import('react-native');
    Clipboard.setString(text);
    return true;
  } catch {
    return false;
  }
}
