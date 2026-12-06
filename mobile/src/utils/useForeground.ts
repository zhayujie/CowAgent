import {useEffect, useRef} from 'react';
import {AppState} from 'react-native';

/**
 * Calls `onBack` when the app comes back from the background, where the OS held its
 * timers and dropped its connections. A pass through `inactive` alone (a system
 * sheet, the notification shade) is not a return.
 */
export function useForeground(onBack: () => void, enabled = true) {
  const latest = useRef(onBack);
  latest.current = onBack;
  useEffect(() => {
    if (!enabled) {
      return;
    }
    let away = false;
    const sub = AppState.addEventListener('change', state => {
      if (state === 'background') {
        away = true;
      } else if (state === 'active' && away) {
        away = false;
        latest.current();
      }
    });
    return () => sub.remove();
  }, [enabled]);
}
