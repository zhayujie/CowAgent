import {Platform} from 'react-native';

interface Textarea {
  style: {height: string};
  scrollHeight: number;
}

/**
 * On the web, how tall a changed textarea's text is, padding included; null elsewhere.
 * Its scrollHeight never reports less than the height it is held at, so that is let go
 * of while it is read, or a field grown by typing would never shrink back.
 */
export function webContentHeight(e: {target?: unknown}): number | null {
  const el = e.target as Partial<Textarea> | undefined;
  if (Platform.OS !== 'web' || !el?.style || typeof el.scrollHeight !== 'number') {
    return null;
  }
  const held = el.style.height;
  el.style.height = 'auto';
  const height = el.scrollHeight;
  el.style.height = held;
  return height;
}
