import React, {createContext, useContext, useMemo, type ReactNode} from 'react';
import {ScrollView, type ScrollViewProps, type StyleProp, type ViewStyle} from 'react-native';
import {Gesture, GestureDetector, type GestureType} from 'react-native-gesture-handler';

/**
 * The chat's drawer pull, as the ref the drawer gesture fills in. A row read through
 * it is one that scrolls sideways, and the drawer waits for that row to give up first.
 */
export const DrawerSwipeContext = createContext<React.RefObject<GestureType | undefined> | null>(null);

/**
 * A row that scrolls sideways inside the chat, and which the drawer's whole-screen
 * pull gives way to. The row's native gesture tells the drawer to wait for it, so a
 * drag that begins here scrolls this content and leaves the drawer shut, while a drag
 * that begins anywhere else still pulls the drawer out. The two gestures settle that
 * per touch through a handler relation, so the decision travels with the row as the
 * list recycles it and as it moves; nothing on screen is measured or kept up to date.
 *
 * Interruption is disallowed, as on the library's own wrapped scrollers, so the drawer
 * cannot take a drag this row already owns. The row likewise stays alive when the
 * finger leaves it: letting go there would hand the drag to the drawer midway through
 * a scroll, and a code block is wide enough that this happens on any long drag.
 */
export function HorizontalScroll({
  children,
  style,
  contentContainerStyle,
  keyboardShouldPersistTaps,
}: {
  children: ReactNode;
  style?: StyleProp<ViewStyle>;
  contentContainerStyle?: StyleProp<ViewStyle>;
  keyboardShouldPersistTaps?: ScrollViewProps['keyboardShouldPersistTaps'];
}) {
  const drawerSwipe = useContext(DrawerSwipeContext);
  const row = useMemo(
    () =>
      drawerSwipe
        ? Gesture.Native()
            .disallowInterruption(true)
            .shouldCancelWhenOutside(false)
            .blocksExternalGesture(drawerSwipe)
        : null,
    [drawerSwipe],
  );
  const scroller = (
    <ScrollView
      horizontal
      showsHorizontalScrollIndicator={false}
      keyboardShouldPersistTaps={keyboardShouldPersistTaps}
      style={style}
      contentContainerStyle={contentContainerStyle}>
      {children}
    </ScrollView>
  );
  return row ? <GestureDetector gesture={row}>{scroller}</GestureDetector> : scroller;
}
