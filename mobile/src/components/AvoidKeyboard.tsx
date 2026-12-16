import React, {useEffect, useRef, useState} from 'react';
import {
  Keyboard,
  KeyboardAvoidingView,
  Platform,
  ScrollView,
  TextInput,
  type HostInstance,
  type KeyboardAvoidingViewProps,
  type LayoutChangeEvent,
  type NativeScrollEvent,
  type NativeSyntheticEvent,
  type StyleProp,
  type ViewStyle,
} from 'react-native';
import Animated, {useAnimatedKeyboard, useAnimatedStyle} from 'react-native-reanimated';

/**
 * iOS, and Android 15+ where pages are drawn edge to edge, keep the window's
 * size for the keyboard, so the view pads itself; older Android and HarmonyOS
 * resize the window instead.
 */
const PADS = Platform.OS === 'ios' || (Platform.OS === 'android' && Number(Platform.Version) >= 35);

/**
 * A KeyboardAvoidingView that pads only while the keyboard is up on Android:
 * its hide event reports the visible area's height as the keyboard's top,
 * which edge to edge leaves the system bars' height of padding behind.
 */
export function AvoidKeyboard({children, ...props}: Omit<KeyboardAvoidingViewProps, 'behavior'>) {
  const [shown, setShown] = useState(false);
  useEffect(() => {
    if (!PADS || Platform.OS === 'ios') {
      return;
    }
    const show = Keyboard.addListener('keyboardDidShow', () => setShown(true));
    const hide = Keyboard.addListener('keyboardDidHide', () => setShown(false));
    return () => {
      show.remove();
      hide.remove();
    };
  }, []);
  const pads = PADS && (Platform.OS === 'ios' || shown);
  return (
    <KeyboardAvoidingView {...props} behavior={pads ? 'padding' : undefined}>
      {children}
    </KeyboardAvoidingView>
  );
}

/** The legacy typings leave out the ScrollView method that returns its content view. */
type ContentRef = {getInnerViewRef?: () => HostInstance | null};

/** Room kept between a revealed field and the edge of the view. */
const REVEAL_GAP = 16;

/**
 * iOS: once the keyboard is up, scrolls the focused field of a form back into
 * view. The system checks the field as the keyboard starts to rise, before
 * AvoidKeyboard has shrunk the page, so a field low on the form ends up behind
 * the footer. Spread the result onto the form's ScrollView; elsewhere it adds nothing.
 */
export function useRevealFocused() {
  const ref = useRef<ScrollView>(null);
  const view = useRef({offset: 0, height: 0});
  useEffect(() => {
    if (Platform.OS !== 'ios') {
      return;
    }
    const sub = Keyboard.addListener('keyboardDidShow', () => {
      const input = TextInput.State.currentlyFocusedInput();
      const content = (ref.current as ContentRef | null)?.getInnerViewRef?.();
      if (!input || !content) {
        return;
      }
      input.measureLayout(
        content,
        (_x, top, _w, h) => {
          const {offset, height} = view.current;
          let next = offset;
          if (top + h + REVEAL_GAP > offset + height) {
            next = top + h + REVEAL_GAP - height;
          }
          // A field taller than the view shows its top, where typing starts.
          next = Math.max(0, Math.min(next, top - REVEAL_GAP));
          if (Math.abs(next - offset) > 1) {
            ref.current?.scrollTo({y: next, animated: true});
          }
        },
        () => undefined,
      );
    });
    return () => sub.remove();
  }, []);
  if (Platform.OS !== 'ios') {
    return {};
  }
  return {
    ref,
    scrollEventThrottle: 16,
    onScroll: (e: NativeSyntheticEvent<NativeScrollEvent>) => {
      view.current.offset = e.nativeEvent.contentOffset.y;
    },
    onLayout: (e: LayoutChangeEvent) => {
      view.current.height = e.nativeEvent.layout.height;
    },
  };
}

/**
 * iOS: pads by the keyboard's height frame by frame, less the bottom inset the
 * caller already leaves. KeyboardAvoidingView tweens its padding with
 * LayoutAnimation, which on the new architecture slides the rows of an
 * inverted list away and back while the keyboard opens.
 */
export function TrackKeyboard({
  children,
  inset = 0,
  style,
}: {
  children: React.ReactNode;
  inset?: number;
  style?: StyleProp<ViewStyle>;
}) {
  const keyboard = useAnimatedKeyboard();
  const pad = useAnimatedStyle(() => ({paddingBottom: Math.max(0, keyboard.height.value - inset)}));
  return <Animated.View style={[style, pad]}>{children}</Animated.View>;
}
