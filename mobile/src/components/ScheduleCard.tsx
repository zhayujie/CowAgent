import {faClock, faPause, faPlay} from '@fortawesome/free-solid-svg-icons';
import {useIsFocused} from '@react-navigation/native';
import React, {useEffect, useState} from 'react';
import {ActivityIndicator, Pressable, StyleSheet, Text, View} from 'react-native';
import {create} from 'zustand';
import {getScheduledTask, toggleScheduledTask} from '../api/cowApi';
import {tr, trf} from '../i18n';
import {navigationRef} from '../navigation/ref';
import type {ScheduledTask} from '../protocol/resources';
import {syncReminders} from '../scheduler/reminders';
import {radius} from '../theme/palette';
import {makeStyles, useTheme} from '../theme/theme';
import {fullTime} from '../utils/format';
import {describeCron} from '../utils/schedule';
import {Icon} from './Icon';
import {showToast} from './Toast';

// A task read this long ago is read again when a card for it shows, so an edit
// made elsewhere turns up without reloading the conversation.
const TTL_MS = 30_000;

/** Per task: the task, or null once it no longer exists. */
const useCards = create<{tasks: Record<string, {task: ScheduledTask | null; at: number}>}>(() => ({tasks: {}}));
const loads = new Map<string, Promise<void>>();

const setCard = (id: string, task: ScheduledTask | null, at = Date.now()) =>
  useCards.setState(s => ({tasks: {...s.tasks, [id]: {task, at}}}));

function loadCard(id: string): Promise<void> {
  const cur = useCards.getState().tasks[id];
  if (cur && Date.now() - cur.at < TTL_MS) {
    return Promise.resolve();
  }
  let pending = loads.get(id);
  if (!pending) {
    pending = getScheduledTask(id)
      .then(task => setCard(id, task))
      .catch(() => undefined)
      .finally(() => loads.delete(id));
    loads.set(id, pending);
  }
  return pending;
}

function every(seconds = 0): string {
  const h = Math.floor(seconds / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = seconds % 60;
  const parts = [h && `${h}h`, m && `${m}m`, (s || (!h && !m)) && `${s}s`].filter(Boolean);
  return trf('task_card_every', {n: parts.join(' ')});
}

function describe(task: ScheduledTask): string {
  const s = task.schedule;
  const rule =
    s?.type === 'cron'
      ? describeCron(s.expression) || s.expression || ''
      : s?.type === 'interval'
        ? every(s.seconds)
        : tr('task_card_once');
  const next = fullTime(task.next_run_at ?? null);
  const when = task.enabled ? (next ? trf('task_card_next', {time: next}) : '') : tr('task_paused');
  return [rule, when].filter(Boolean).join(' · ');
}

/**
 * A scheduled task under the reply that created it or that it sent. Pausing is on
 * the card; opening it edits or deletes the task. Under a message the task sent
 * (`sent`) there is nothing to show once the task is gone.
 */
export function ScheduleCard({taskId, name, sent}: {taskId: string; name?: string; sent?: boolean}) {
  const t = useTheme();
  const styles = useStyles();
  const focused = useIsFocused();
  const entry = useCards(s => s.tasks[taskId]);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (focused) {
      loadCard(taskId);
    }
  }, [focused, taskId]);

  const task = entry?.task ?? null;
  const gone = !!entry && !task;
  const title = task?.name || name || taskId;

  const toggle = async () => {
    if (!task) {
      return;
    }
    setBusy(true);
    try {
      const res = await toggleScheduledTask(task.id, !task.enabled);
      setCard(task.id, res.task ?? {...task, enabled: !task.enabled});
      syncReminders(!task.enabled);
    } catch {
      showToast(tr('task_card_failed'));
    } finally {
      setBusy(false);
    }
  };

  const edit = () => {
    if (task && navigationRef.isReady()) {
      // Read again on the way back, whatever the editor changed.
      setCard(task.id, task, 0);
      navigationRef.navigate('TaskEdit', {task});
    }
  };

  if (sent && gone) {
    return null;
  }

  // On the web a button inside a button is invalid HTML: the card's press sits under
  // the text, and the pause button is its sibling on top.
  return (
    <View style={[styles.card, busy && styles.busy]}>
      <Pressable
        accessibilityRole="button"
        accessibilityLabel={title}
        disabled={!task}
        onPress={edit}
        style={({pressed}) => [StyleSheet.absoluteFill, styles.press, pressed && styles.pressed]}
      />
      <Icon icon={faClock} size={13} color={task?.enabled ? t.accent : t.t3} />
      <View style={styles.text} pointerEvents="none">
        <Text style={[styles.name, gone && styles.gone]} numberOfLines={1}>
          {title}
        </Text>
        {entry ? (
          <Text style={styles.sub} numberOfLines={1}>
            {task ? describe(task) : tr('task_card_ended')}
          </Text>
        ) : (
          <ActivityIndicator size="small" color={t.t3} style={styles.loading} />
        )}
      </View>
      {!!task && (
        <Pressable
          accessibilityRole="button"
          accessibilityLabel={tr(task.enabled ? 'task_card_pause' : 'task_card_resume')}
          disabled={busy}
          hitSlop={4}
          onPress={toggle}
          style={({pressed}) => [styles.action, pressed && styles.actionPressed]}>
          <Icon icon={task.enabled ? faPause : faPlay} size={11} color={t.t2} />
        </Pressable>
      )}
    </View>
  );
}

const useStyles = makeStyles(t => ({
  card: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 10,
    paddingVertical: 8,
    paddingLeft: 11,
    paddingRight: 8,
    borderRadius: radius.md,
    backgroundColor: t.isDark ? t.bg2 : t.bg1,
    borderWidth: 1,
    borderColor: t.line1,
    overflow: 'hidden',
  },
  busy: {opacity: 0.6},
  press: {borderRadius: radius.md},
  pressed: {backgroundColor: t.isDark ? t.bg3 : t.bg2},
  text: {flex: 1, minWidth: 0},
  name: {fontSize: 13.5, fontWeight: '500', color: t.t1},
  gone: {color: t.t3},
  sub: {fontSize: 11, color: t.t3, marginTop: 3},
  loading: {alignSelf: 'flex-start', marginTop: 3, transform: [{scale: 0.6}]},
  action: {
    width: 28,
    height: 28,
    borderRadius: 14,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: t.isDark ? t.bg1 : t.bg0,
    borderWidth: 1,
    borderColor: t.line1,
  },
  actionPressed: {opacity: 0.6},
}));
