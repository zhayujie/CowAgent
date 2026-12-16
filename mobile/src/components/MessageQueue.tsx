import {
  faArrowTurnDown,
  faChevronDown,
  faChevronUp,
  faHourglassHalf,
  faPaperclip,
  faPause,
  faPen,
  faTrashCan,
  type IconDefinition,
} from '@fortawesome/free-solid-svg-icons';
import React from 'react';
import {Pressable, ScrollView, Text, View, type LayoutChangeEvent, type StyleProp, type ViewStyle} from 'react-native';
import {tr} from '../i18n';
import {useMessageQueueStore, type QueuedMessage} from '../store/messageQueueStore';
import {radius} from '../theme/palette';
import {makeStyles, useTheme} from '../theme/theme';
import {Icon} from './Icon';

const EMPTY: QueuedMessage[] = [];

interface Props {
  sessionId: string;
  onEdit: (item: QueuedMessage) => void;
  /** Where the list floats; it covers the conversation instead of pushing it up. */
  style?: StyleProp<ViewStyle>;
  onLayout?: (e: LayoutChangeEvent) => void;
}

/** The messages waiting for the running reply to end, above the composer. */
export function MessageQueue({sessionId, onEdit, style, onLayout}: Props) {
  const t = useTheme();
  const styles = useStyles();
  const items = useMessageQueueStore(s => s.queues[sessionId]?.items ?? EMPTY);
  const paused = useMessageQueueStore(s => !!s.queues[sessionId]?.paused);
  const collapsed = useMessageQueueStore(s => s.collapsed);
  if (!items.length) {
    return null;
  }
  const store = useMessageQueueStore.getState();

  return (
    <View style={[styles.wrap, style]} onLayout={onLayout}>
      <View style={styles.head}>
        <Pressable
          accessibilityRole="button"
          accessibilityLabel={collapsed ? tr('queue_expand') : tr('queue_collapse')}
          accessibilityState={{expanded: !collapsed}}
          onPress={store.toggleCollapsed}
          hitSlop={4}
          style={styles.toggle}>
          <Icon icon={collapsed ? faChevronUp : faChevronDown} size={9} color={t.t3} />
          <Icon icon={paused ? faPause : faHourglassHalf} size={11} color={paused ? t.warn : t.accent} />
          <Text style={styles.title} numberOfLines={1}>
            {tr(paused ? 'queue_paused' : 'queue_waiting')}
          </Text>
        </Pressable>
        <Pressable
          accessibilityRole="button"
          onPress={() => (paused ? store.resume(sessionId) : store.pause(sessionId))}
          hitSlop={6}
          style={({pressed}) => [styles.headBtn, pressed && styles.pressed]}>
          <Text style={[styles.headBtnText, paused && {color: t.accent}]}>
            {paused ? tr('queue_resume') : tr('queue_pause')}
          </Text>
        </Pressable>
        <Pressable
          accessibilityRole="button"
          onPress={() => store.clear(sessionId)}
          hitSlop={6}
          style={({pressed}) => [styles.headBtn, pressed && styles.pressed]}>
          <Text style={styles.headBtnText}>{tr('queue_clear')}</Text>
        </Pressable>
      </View>
      {!collapsed && (
        <ScrollView style={styles.list} keyboardShouldPersistTaps="handled" nestedScrollEnabled bounces={false}>
          {items.map((item, i) => (
            <View key={item.id} style={styles.row}>
              <Text style={styles.index}>{i + 1}</Text>
              <Text style={[styles.text, !item.text && styles.textMuted]} numberOfLines={1}>
                {item.text ? item.text.replace(/\s+/g, ' ') : tr('queue_attach_only')}
              </Text>
              {item.attachments.length > 0 && (
                <View style={styles.files}>
                  <Icon icon={faPaperclip} size={10} color={t.t3} />
                  <Text style={styles.filesText}>{item.attachments.length}</Text>
                </View>
              )}
              <RowButton
                icon={faArrowTurnDown}
                rotate={90}
                label={tr('queue_send_now')}
                onPress={() => store.sendNow(sessionId, item.id).catch(() => undefined)}
              />
              <RowButton icon={faPen} label={tr('queue_edit')} onPress={() => onEdit(item)} />
              <RowButton icon={faTrashCan} label={tr('queue_remove')} onPress={() => store.remove(sessionId, item.id)} />
            </View>
          ))}
        </ScrollView>
      )}
    </View>
  );
}

function RowButton({
  icon,
  rotate,
  label,
  onPress,
}: {
  icon: IconDefinition;
  rotate?: number;
  label: string;
  onPress: () => void;
}) {
  const t = useTheme();
  const styles = useStyles();
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={label}
      onPress={onPress}
      hitSlop={4}
      style={({pressed}) => [styles.rowBtn, pressed && styles.rowBtnPressed]}>
      <Icon icon={icon} size={12} color={t.t2} rotate={rotate} />
    </Pressable>
  );
}

const useStyles = makeStyles(t => {
  const surface = t.isDark ? t.bg2 : t.card;
  return {
    wrap: {
      paddingVertical: 6,
      borderRadius: radius.lg,
      backgroundColor: surface,
      borderWidth: 1,
      borderColor: t.line2,
      shadowColor: '#000',
      shadowOpacity: t.isDark ? 0 : 0.08,
      shadowRadius: 16,
      shadowOffset: {width: 0, height: 4},
      elevation: t.isDark ? 0 : 4,
    },
    head: {flexDirection: 'row', alignItems: 'center', gap: 4, paddingLeft: 12, paddingRight: 6},
    toggle: {flex: 1, minWidth: 0, flexDirection: 'row', alignItems: 'center', gap: 7, paddingVertical: 6},
    title: {flexShrink: 1, fontSize: 13, fontWeight: '500', color: t.t2},
    headBtn: {paddingHorizontal: 8, paddingVertical: 5, borderRadius: radius.sm},
    headBtnText: {fontSize: 13, color: t.t2},
    pressed: {backgroundColor: t.bg3},
    // Shrinks first when the space above the composer is short, e.g. with the keyboard up.
    list: {maxHeight: 196, flexShrink: 1},
    row: {
      flexDirection: 'row',
      alignItems: 'center',
      gap: 6,
      marginHorizontal: 6,
      marginTop: 4,
      paddingLeft: 8,
      paddingRight: 2,
      paddingVertical: 2,
      borderRadius: radius.sm,
      backgroundColor: t.isDark ? t.bg3 : t.bg1,
    },
    index: {minWidth: 14, fontSize: 11, fontWeight: '600', color: t.t4, textAlign: 'center'},
    text: {flex: 1, minWidth: 0, fontSize: 14, color: t.t1},
    textMuted: {color: t.t3},
    files: {flexDirection: 'row', alignItems: 'center', gap: 3},
    filesText: {fontSize: 11, color: t.t3},
    rowBtn: {width: 34, height: 34, borderRadius: 17, alignItems: 'center', justifyContent: 'center'},
    rowBtnPressed: {backgroundColor: t.line2},
  };
});
