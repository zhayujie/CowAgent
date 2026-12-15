import {faChevronRight, faListCheck} from '@fortawesome/free-solid-svg-icons';
import React from 'react';
import {Pressable, Text} from 'react-native';
import {tr} from '../i18n';
import {navigationRef} from '../navigation/ref';
import {radius} from '../theme/palette';
import {makeStyles, useTheme} from '../theme/theme';
import {Icon} from './Icon';

/** A background task under the reply that started it; opening it shows its progress. */
export function TaskLinkCard({taskId, name}: {taskId: number; name?: string}) {
  const t = useTheme();
  const styles = useStyles();
  const title = name || tr('board_task_card_name');
  const open = () => {
    if (navigationRef.isReady()) {
      navigationRef.navigate('BoardTask', {taskId});
    }
  };
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={title}
      onPress={open}
      style={({pressed}) => [styles.card, pressed && styles.pressed]}>
      <Icon icon={faListCheck} size={13} color={t.accent} />
      <Text style={styles.name} numberOfLines={1}>
        {title}
      </Text>
      <Text style={styles.id}>#{taskId}</Text>
      <Icon icon={faChevronRight} size={10} color={t.t3} />
    </Pressable>
  );
}

const useStyles = makeStyles(t => ({
  card: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    paddingVertical: 10,
    paddingHorizontal: 11,
    borderRadius: radius.md,
    backgroundColor: t.isDark ? t.bg2 : t.bg1,
    borderWidth: 1,
    borderColor: t.line1,
  },
  pressed: {backgroundColor: t.isDark ? t.bg3 : t.bg2},
  name: {flex: 1, minWidth: 0, fontSize: 13.5, fontWeight: '500', color: t.t1},
  id: {fontSize: 11, color: t.t3},
}));
