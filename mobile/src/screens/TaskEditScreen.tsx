import {faClockRotateLeft, faDesktop, faPlay} from '@fortawesome/free-solid-svg-icons';
import type {StackScreenProps} from '@react-navigation/stack';
import React, {useEffect, useMemo, useState} from 'react';
import {Platform, ScrollView, StyleSheet, Text, TextInput, View} from 'react-native';
import {useSafeAreaInsets} from 'react-native-safe-area-context';
import {
  createScheduledTask,
  deleteScheduledTask,
  getTaskInstances,
  getTaskModels,
  getTaskRecipients,
  runTaskNow,
  type TaskDraft,
  updateScheduledTask,
} from '../api/cowApi';
import {AgentAvatar} from '../components/AgentAvatar';
import {ChannelIcon} from '../components/ChannelIcon';
import {ModelSheet} from '../components/ComposerSheets';
import {
  ActionButton,
  CardLabel,
  ChoiceSheet,
  ConfirmSheet,
  Footnote,
  MONO,
  SettingCard,
  SettingRow,
  SwitchRow,
} from '../components/settings';
import {Sheet} from '../components/Sheet';
import {showToast, ToastHost} from '../components/Toast';
import {IconButton, PageHeader} from '../components/ui';
import {WheelColumn, WheelGroup} from '../components/WheelPicker';
import {tr, trf, type MessageKey} from '../i18n';
import type {RootStackParamList} from '../navigation/types';
import type {ModelProvider, ScheduleType, TaskAction, TaskActionType, TaskInstance, TaskRecipient, TaskSchedule} from '../protocol/resources';
import {useAgentStore} from '../store/agentStore';
import {describeConnectError} from '../store/serverStore';
import {makeStyles, useTheme} from '../theme/theme';
import {dateVars, daysAgo, fullTime, pad, startOfDay, toDate} from '../utils/format';
import {AvoidKeyboard} from '../components/AvoidKeyboard';
import {syncReminders} from '../scheduler/reminders';
import {describeCron, formatOnce, onceInputValue, scheduleUpdate} from '../utils/schedule';
import {webContentHeight} from '../utils/webTextarea';

type Props = StackScreenProps<RootStackParamList, 'TaskEdit'>;
type OpenSheet = 'schedule' | 'action' | 'model' | 'instance' | 'recipient' | 'agent' | 'once' | 'delete' | 'run' | null;

/** The instance choice that keeps a task's result in the console. */
const CONSOLE = '__console__';

const WEEKDAY: MessageKey[] = [
  'task_weekday_0',
  'task_weekday_1',
  'task_weekday_2',
  'task_weekday_3',
  'task_weekday_4',
  'task_weekday_5',
  'task_weekday_6',
];
const HOUR_ITEMS = Array.from({length: 24}, (_, i) => pad(i));
const MINUTE_ITEMS = Array.from({length: 60}, (_, i) => pad(i));
const DAYS_AHEAD = 366;
const DAY_MS = 86_400_000;

const startOfToday = () => new Date(startOfDay(new Date()));

function addDays(d: Date, n: number): Date {
  const next = new Date(d);
  next.setDate(next.getDate() + n);
  return next;
}

function defaultOnce(): Date {
  const d = new Date();
  d.setDate(d.getDate() + 1);
  d.setHours(9, 0, 0, 0);
  return d;
}

function parseOnce(value: string): Date {
  return toDate(value) ?? defaultOnce();
}

function dayLabel(d: Date, today: Date): string {
  const ahead = -daysAgo(d, today);
  if (ahead === 0) {
    return tr('common_today');
  }
  if (ahead === 1) {
    return tr('common_tomorrow');
  }
  const vars = {...dateVars(d), weekday: tr(WEEKDAY[d.getDay()])};
  return trf(d.getFullYear() === today.getFullYear() ? 'task_once_day' : 'task_once_day_year', vars);
}

const schedTypes = (): {key: ScheduleType; label: string}[] => [
  {key: 'cron', label: tr('task_sched_cron')},
  {key: 'interval', label: tr('task_sched_interval')},
  {key: 'once', label: tr('task_sched_once')},
];
const actionTypes = (): {key: TaskActionType; label: string}[] => [
  {key: 'send_message', label: tr('task_action_send')},
  {key: 'agent_task', label: tr('task_action_agent')},
];

const recipientInstance = (r: TaskRecipient) => r.instance_id || r.channel_type;
const schedLabel = (type: ScheduleType) => schedTypes().find(x => x.key === type)?.label ?? type;
const actionLabel = (type: TaskActionType) => actionTypes().find(x => x.key === type)?.label ?? type;

function explain(e: unknown): string {
  const message = describeConnectError(e);
  if (/trusted directory/i.test(message)) {
    return tr('task_err_untrusted');
  }
  if (/next run time/i.test(message)) {
    return tr('task_err_next_run');
  }
  return message;
}

export function TaskEditScreen({navigation, route}: Props) {
  const t = useTheme();
  const styles = useStyles();
  const insets = useSafeAreaInsets();
  const task = route.params?.task;
  const original = task?.schedule ?? {};
  const origAction: TaskAction = task?.action ?? {};
  const webChannel = (origAction.channel_type || 'web') === 'web';
  // A task made in a chat goes back to that chat for good; one for the console alone can move.
  const isWebTask = !!task && webChannel && !!origAction.receiver;
  const agents = useAgentStore(s => s.agents);
  const defaultId = useAgentStore(s => s.defaultId);
  const currentId = useAgentStore(s => s.currentId);
  const [consoleAgent, setConsoleAgent] = useState(task?.agent_id || currentId || defaultId || '');

  const [multiHeight, setMultiHeight] = useState(0);
  const [name, setName] = useState(task?.name ?? '');
  const [enabled, setEnabled] = useState(task?.enabled ?? true);
  const [schedType, setSchedType] = useState<ScheduleType>(
    original.type === 'interval' ? 'interval' : original.type === 'once' ? 'once' : 'cron',
  );
  const [cron, setCron] = useState(original.expression ?? '');
  const [interval, setInterval] = useState(original.seconds ? String(original.seconds) : '');
  const [runAt, setRunAt] = useState(
    original.type === 'once' ? (original.run_at ? onceInputValue(original.run_at) : formatOnce(defaultOnce())) : '',
  );
  const [actionType, setActionType] = useState<TaskActionType>(
    !task || origAction.type === 'agent_task' ? 'agent_task' : 'send_message',
  );
  const [content, setContent] = useState(origAction.content || origAction.task_description || '');
  const [model, setModel] = useState<{provider: string; model: string} | null>(
    origAction.type === 'agent_task' && origAction.model
      ? {provider: origAction.provider || '', model: origAction.model}
      : null,
  );
  const [providers, setProviders] = useState<ModelProvider[] | null>(null);

  const [instances, setInstances] = useState<TaskInstance[] | null>(isWebTask ? [] : null);
  const [recipients, setRecipients] = useState<TaskRecipient[]>([]);
  const [instanceId, setInstanceId] = useState(
    task && webChannel && !origAction.receiver ? CONSOLE : origAction.instance_id || origAction.channel_type || '',
  );
  const consoleOnly = instanceId === CONSOLE;
  const [receiver, setReceiver] = useState(origAction.receiver ?? '');
  const [loadError, setLoadError] = useState<string | null>(null);
  const [sheet, setSheet] = useState<OpenSheet>(null);
  const [busy, setBusy] = useState<'save' | 'delete' | 'run' | null>(null);
  const [error, setError] = useState<string | null>(null);

  const loadDirectory = async () => {
    const [inst, rec] = await Promise.all([getTaskInstances(), getTaskRecipients()]);
    setInstances(inst.instances ?? []);
    setRecipients(rec.recipients ?? []);
    setLoadError(null);
    return rec.recipients ?? [];
  };

  useEffect(() => {
    if (isWebTask) {
      return;
    }
    let alive = true;
    loadDirectory().catch(e => {
      if (alive) {
        setInstances([]);
        setLoadError(explain(e));
      }
    });
    return () => {
      alive = false;
    };
  }, [isWebTask]);

  useEffect(() => {
    if (actionType === 'agent_task' && providers === null) {
      getTaskModels().then(
        res => setProviders(res.providers ?? []),
        () => setProviders([]),
      );
    }
  }, [actionType, providers]);

  const modelLabel = model
    ? providers?.find(p => p.id === model.provider)?.labels?.[model.model] || model.model
    : tr('board_model_agent');

  const scoped = useMemo(() => recipients.filter(r => recipientInstance(r) === instanceId), [recipients, instanceId]);
  const instance = instances?.find(i => i.instance_id === instanceId);
  const recipient = scoped.find(r => r.receiver === receiver);

  useEffect(() => {
    if (!instanceId || isWebTask || consoleOnly) {
      return;
    }
    if (!scoped.some(r => r.receiver === receiver)) {
      setReceiver(scoped[0]?.receiver ?? '');
    }
  }, [instanceId, scoped, receiver, isWebTask, consoleOnly]);

  const pickInstance = (id: string) => {
    setSheet(null);
    setError(null);
    if (id === instanceId) {
      return;
    }
    setInstanceId(id);
    setReceiver(recipients.find(r => recipientInstance(r) === id)?.receiver ?? '');
  };

  const buildSchedule = (): TaskSchedule | string => {
    if (schedType === 'cron') {
      return cron.trim() ? {type: 'cron', expression: cron.trim()} : tr('task_cron_required');
    }
    if (schedType === 'interval') {
      const seconds = Number(interval);
      return Number.isInteger(seconds) && seconds >= 60 ? {type: 'interval', seconds} : tr('task_interval_required');
    }
    if (!runAt.trim()) {
      return tr('task_once_required');
    }
    const unchanged = original.type === 'once' && original.run_at && onceInputValue(original.run_at) === runAt;
    return unchanged || parseOnce(runAt).getTime() > Date.now()
      ? {type: 'once', run_at: runAt.trim()}
      : tr('task_once_past');
  };

  const buildAction = (): TaskAction | string => {
    const body: TaskAction =
      actionType === 'send_message'
        ? // Clear any model a former agent task left behind; a send has none.
          {type: actionType, content: content.trim(), model: undefined, provider: undefined}
        : {
            type: actionType,
            task_description: content.trim(),
            model: model?.model || '',
            provider: model?.model ? model.provider || '' : '',
          };
    if (isWebTask) {
      return {
        ...origAction,
        ...body,
        channel_type: origAction.channel_type || 'web',
        receiver: origAction.receiver || '',
        receiver_name: origAction.receiver_name || '',
        is_group: origAction.is_group || false,
        notify_session_id: origAction.notify_session_id || '',
      };
    }
    if (!instanceId) {
      return tr('task_instance_required');
    }
    if (consoleOnly) {
      return {
        ...body,
        channel_type: 'web',
        instance_id: '',
        receiver: '',
        receiver_name: '',
        is_group: false,
        notify_session_id: '',
      };
    }
    if (!recipient) {
      return tr('task_recipient_required');
    }
    return {
      ...origAction,
      ...body,
      channel_type: recipient.channel_type,
      instance_id: recipientInstance(recipient),
      receiver: recipient.receiver,
      receiver_name: recipient.name || recipient.receiver,
      is_group: recipient.is_group || false,
      notify_session_id: recipient.session_id || recipient.receiver,
    };
  };

  const save = async () => {
    if (!name.trim()) {
      setError(tr('task_name_required'));
      return;
    }
    const schedule = buildSchedule();
    if (typeof schedule === 'string') {
      setError(schedule);
      return;
    }
    if (!content.trim()) {
      setError(tr('task_content_required'));
      return;
    }
    const action = buildAction();
    if (typeof action === 'string') {
      setError(action);
      return;
    }
    const draft: TaskDraft = {
      name: name.trim(),
      enabled,
      schedule,
      action,
      ...(consoleOnly && consoleAgent ? {agent_id: consoleAgent} : {}),
    };
    setBusy('save');
    setError(null);
    try {
      if (task) {
        await updateScheduledTask(task, {...draft, schedule: scheduleUpdate(original, schedule)});
      } else {
        await createScheduledTask(draft);
      }
      syncReminders(true);
      showToast(task ? tr('common_saved') : tr('task_created'));
      navigation.goBack();
    } catch (e) {
      setError(explain(e));
    } finally {
      setBusy(null);
    }
  };

  const remove = async () => {
    if (!task) {
      return;
    }
    setBusy('delete');
    try {
      await deleteScheduledTask(task);
      syncReminders();
      setSheet(null);
      showToast(tr('common_deleted'));
      navigation.goBack();
    } catch (e) {
      setSheet(null);
      setError(trf('common_delete_failed', {error: explain(e)}));
    } finally {
      setBusy(null);
    }
  };

  const runNow = async () => {
    if (!task) {
      return;
    }
    setBusy('run');
    setError(null);
    try {
      await runTaskNow(task.id, task.agent_id);
      setSheet(null);
      showToast(tr('task_run_started'));
    } catch (e) {
      setError(explain(e));
    } finally {
      setBusy(null);
    }
  };

  // Native fields grow with their text; a web textarea is held at its first height unless told.
  // Its reported height already counts the padding, and a box at least that tall reports its own
  // height back, so the value settles; anything added on top would grow it without end.
  const multiGrow = multiHeight ? {height: multiHeight} : null;
  const growTo = (h: number) => {
    const next = Math.ceil(h);
    setMultiHeight(prev => (Math.abs(prev - next) <= 1 ? prev : next));
  };
  const field = (
    value: string,
    onChange: (v: string) => void,
    opts: {placeholder: string; mono?: boolean; lines?: number; numeric?: boolean; label: string},
  ) => (
    <TextInput
      value={value}
      onChangeText={v => {
        onChange(v);
        setError(null);
      }}
      placeholder={opts.placeholder}
      placeholderTextColor={t.t4}
      selectionColor={t.accent}
      cursorColor={t.accent}
      autoCapitalize="none"
      autoCorrect={false}
      multiline={!!opts.lines}
      keyboardType={opts.numeric ? 'number-pad' : 'default'}
      accessibilityLabel={opts.label}
      onContentSizeChange={opts.lines && Platform.OS === 'web' ? e => growTo(e.nativeEvent.contentSize.height) : undefined}
      onChange={opts.lines && Platform.OS === 'web' ? e => growTo(webContentHeight(e) ?? multiHeight) : undefined}
      style={opts.lines ? [styles.multi, multiGrow] : [styles.input, opts.mono && styles.mono]}
    />
  );
  /** A field as one row of a card: its name on the left, what is typed on the right. */
  const inputRow = (
    title: string,
    value: string,
    onChange: (v: string) => void,
    opts: {placeholder: string; mono?: boolean; numeric?: boolean; last?: boolean},
  ) => (
    <View style={[styles.inRow, opts.last && styles.inRowLast]}>
      <Text style={styles.inTitle}>{title}</Text>
      {field(value, onChange, {...opts, label: title})}
    </View>
  );
  const contentLabel = actionType === 'send_message' ? tr('task_fixed_content') : tr('task_description');
  const cronWords = describeCron(cron);

  return (
    <View style={styles.root}>
      <PageHeader
        title={task ? tr('task_edit_title') : tr('task_add_title')}
        onBack={navigation.goBack}
        background={t.grouped}
        right={
          task ? (
            <IconButton
              icon={faClockRotateLeft}
              label={tr('task_runs')}
              size={13}
              color={t.t2}
              onPress={() => navigation.navigate('TaskRuns', {taskId: task.id, title: task.name || tr('task_runs')})}
            />
          ) : undefined
        }
      />
      <AvoidKeyboard style={styles.flex}>
        <ScrollView style={styles.flex} contentContainerStyle={styles.body} keyboardShouldPersistTaps="handled">
          <SettingCard>
            {inputRow(tr('task_name'), name, setName, {placeholder: tr('task_untitled')})}
            <SwitchRow title={tr('task_enabled')} value={enabled} onValueChange={setEnabled} last />
          </SettingCard>

          <CardLabel>{tr('task_group_schedule')}</CardLabel>
          <SettingCard>
            <SettingRow title={tr('task_schedule_type')} value={schedLabel(schedType)} onPress={() => setSheet('schedule')} />
            {schedType === 'cron' && inputRow(tr('task_sched_cron'), cron, setCron, {placeholder: '0 9 * * *', mono: true, last: true})}
            {schedType === 'interval' &&
              inputRow(tr('task_interval_seconds'), interval, setInterval, {placeholder: '3600', numeric: true, last: true})}
            {schedType === 'once' && (
              <SettingRow
                title={tr('task_once_time')}
                value={runAt ? fullTime(runAt) : tr('task_pick')}
                onPress={() => {
                  if (!runAt) {
                    setRunAt(formatOnce(defaultOnce()));
                  }
                  setSheet('once');
                }}
                last
              />
            )}
          </SettingCard>
          {schedType === 'cron' && (
            <>
              {!!cronWords && <Text style={styles.cronWords}>{cronWords}</Text>}
              <Footnote>{tr('task_cron_hint')}</Footnote>
            </>
          )}
          {schedType === 'interval' && <Footnote>{tr('task_interval_hint')}</Footnote>}

          <CardLabel>{tr('task_group_delivery')}</CardLabel>
          <SettingCard>
            <SettingRow title={tr('task_action_type')} value={actionLabel(actionType)} onPress={() => setSheet('action')} />
            {actionType === 'agent_task' && (
              <SettingRow title={tr('board_field_model')} value={modelLabel} onPress={() => setSheet('model')} />
            )}
            {isWebTask ? (
              <>
                <SettingRow title={tr('task_channel')} value={origAction.channel_type || 'web'} />
                <SettingRow title={tr('task_receiver')} value={origAction.receiver_name || origAction.receiver || '--'} last />
              </>
            ) : (
              <>
                <SettingRow
                  title={tr('task_channel')}
                  value={
                    consoleOnly
                      ? tr('task_console_only')
                      : instance
                      ? instance.name
                      : instances
                      ? tr('task_instance_placeholder')
                      : tr('common_loading')
                  }
                  detail={loadError || undefined}
                  onPress={instances ? () => setSheet('instance') : undefined}
                  last={!(consoleOnly && agents.length > 1) && !(instanceId && !consoleOnly)}
                />
                {consoleOnly && agents.length > 1 && (
                  <SettingRow
                    title={tr('task_console_agent')}
                    value={agents.find(a => a.id === consoleAgent)?.name || consoleAgent}
                    onPress={() => setSheet('agent')}
                    last
                  />
                )}
                {!!instanceId && !consoleOnly && (
                  <SettingRow
                    title={tr('task_recipient')}
                    value={
                      recipient
                        ? recipient.name || recipient.receiver
                        : scoped.length
                        ? tr('task_recipient_placeholder')
                        : tr('task_recipient_none')
                    }
                    onPress={scoped.length ? () => setSheet('recipient') : undefined}
                    last
                  />
                )}
              </>
            )}
          </SettingCard>
          {isWebTask && <Footnote>{tr('task_channel_locked')}</Footnote>}
          {!isWebTask && consoleOnly && <Footnote>{tr('task_console_hint')}</Footnote>}
          {!isWebTask && !!instanceId && !consoleOnly && !scoped.length && <Footnote>{tr('task_recipient_empty_hint')}</Footnote>}
          {!isWebTask && !instances?.length && !!instances && !consoleOnly && <Footnote>{tr('task_instance_empty')}</Footnote>}

          <CardLabel>{contentLabel}</CardLabel>
          <SettingCard>{field(content, setContent, {placeholder: contentLabel, lines: 3, label: contentLabel})}</SettingCard>

          {!!task && <ActionButton label={tr('common_delete')} tone="danger" onPress={() => setSheet('delete')} style={styles.delete} />}
        </ScrollView>
        <View style={[styles.footer, {paddingBottom: insets.bottom + 10}]}>
          {!!error && <Text style={styles.error}>{error}</Text>}
          <View style={styles.footerRow}>
            {!!task && (
              <ActionButton
                label={tr('task_run_now')}
                icon={faPlay}
                loading={busy === 'run'}
                onPress={() => setSheet('run')}
                style={styles.flex}
              />
            )}
            <ActionButton label={tr('common_save')} tone="primary" loading={busy === 'save'} onPress={save} style={styles.save} />
          </View>
        </View>
      </AvoidKeyboard>

      <ChoiceSheet
        visible={sheet === 'schedule'}
        title={tr('task_schedule_type')}
        options={schedTypes()}
        selected={schedType}
        onSelect={k => {
          setSchedType(k);
          if (k === 'once' && !runAt) {
            setRunAt(formatOnce(defaultOnce()));
          }
          setSheet(null);
          setError(null);
        }}
        onClose={() => setSheet(null)}
      />
      <ChoiceSheet
        visible={sheet === 'action'}
        title={tr('task_action_type')}
        options={actionTypes()}
        selected={actionType}
        onSelect={k => {
          setActionType(k);
          setSheet(null);
          setError(null);
        }}
        onClose={() => setSheet(null)}
      />
      <ModelSheet
        visible={sheet === 'model'}
        onClose={() => setSheet(null)}
        settings={
          providers
            ? {model: {model: model?.model ?? '', provider: model?.provider ?? '', source: model ? 'session' : 'global', providers}}
            : undefined
        }
        onSelect={pick => {
          setModel(pick);
          setSheet(null);
        }}
      />
      <ChoiceSheet
        visible={sheet === 'instance'}
        title={tr('task_channel')}
        options={[
          {key: CONSOLE, label: tr('task_console_only'), desc: tr('task_console_only_desc'), icon: faDesktop},
          ...(instances ?? []).map(i => ({
            key: i.instance_id,
            label: i.name,
            desc: i.channel_label || i.channel_type,
            leading: <ChannelIcon name={i.channel_type} size={34} />,
          })),
        ]}
        selected={instanceId || undefined}
        onSelect={pickInstance}
        onClose={() => setSheet(null)}
      />
      <ChoiceSheet
        visible={sheet === 'agent'}
        title={tr('task_console_agent')}
        options={agents.map(a => ({
          key: a.id,
          label: a.name || a.id,
          desc: a.description || undefined,
          leading: <AgentAvatar agent={a} isDefault={a.id === defaultId} size={34} />,
        }))}
        selected={consoleAgent || undefined}
        onSelect={id => {
          setConsoleAgent(id);
          setSheet(null);
        }}
        onClose={() => setSheet(null)}
      />
      <OnceTimeSheet
        visible={sheet === 'once'}
        value={runAt}
        onChange={v => {
          setRunAt(v);
          setError(null);
        }}
        onClose={() => setSheet(null)}
      />
      <ChoiceSheet
        visible={sheet === 'recipient'}
        title={tr('task_recipient')}
        options={scoped.map(r => ({
          key: r.receiver,
          label: r.name || r.receiver,
          desc: r.receiver,
        }))}
        selected={receiver || undefined}
        onSelect={k => {
          setReceiver(k);
          setSheet(null);
          setError(null);
        }}
        onClose={() => setSheet(null)}
      />
      <ConfirmSheet
        visible={sheet === 'delete'}
        title={tr('common_delete')}
        message={tr('task_delete_confirm')}
        confirmLabel={tr('common_delete')}
        danger
        onConfirm={remove}
        onClose={() => setSheet(null)}
      />
      <ConfirmSheet
        visible={sheet === 'run'}
        title={tr('task_run_now')}
        message={tr('task_run_confirm')}
        confirmLabel={tr('task_run_now')}
        onConfirm={runNow}
        onClose={() => setSheet(null)}
      />
      <ToastHost bottom={insets.bottom + 28} />
    </View>
  );
}

function OnceTimeSheet({
  visible,
  value,
  onChange,
  onClose,
}: {
  visible: boolean;
  value: string;
  onChange: (value: string) => void;
  onClose: () => void;
}) {
  return (
    <Sheet visible={visible} onClose={onClose} title={tr('task_once_time')}>
      <OnceWheels
        value={value}
        onDone={v => {
          onChange(v);
          onClose();
        }}
        onCancel={onClose}
      />
    </Sheet>
  );
}

/** Mounted fresh on every open, so the draft always starts from the saved value. */
function OnceWheels({value, onDone, onCancel}: {value: string; onDone: (value: string) => void; onCancel: () => void}) {
  const styles = useStyles();
  const today = useMemo(() => startOfToday(), []);
  const days = useMemo(() => Array.from({length: DAYS_AHEAD}, (_, i) => addDays(today, i)), [today]);
  const dayItems = useMemo(() => days.map(d => dayLabel(d, today)), [days, today]);

  const start = parseOnce(value);
  const [day, setDay] = useState(Math.max(0, Math.min(DAYS_AHEAD - 1, Math.round((startOfDay(start) - today.getTime()) / DAY_MS))));
  const [hour, setHour] = useState(start.getHours());
  const [minute, setMinute] = useState(start.getMinutes());

  const done = () => {
    const d = new Date(days[day]);
    d.setHours(hour, minute, 0, 0);
    onDone(formatOnce(d));
  };

  return (
    <View style={styles.sheetBody}>
      <WheelGroup>
        <WheelColumn label={tr('task_wheel_date')} items={dayItems} index={day} onChange={setDay} flex={2.2} />
        <WheelColumn label={tr('task_wheel_hour')} items={HOUR_ITEMS} index={hour} onChange={setHour} />
        <WheelColumn label={tr('task_wheel_minute')} items={MINUTE_ITEMS} index={minute} onChange={setMinute} />
      </WheelGroup>
      <View style={styles.sheetActions}>
        <ActionButton label={tr('common_cancel')} onPress={onCancel} style={styles.flex} />
        <ActionButton label={tr('common_confirm')} tone="primary" onPress={done} style={styles.flex} />
      </View>
    </View>
  );
}

const useStyles = makeStyles(t => ({
  root: {flex: 1, backgroundColor: t.grouped},
  flex: {flex: 1},
  body: {paddingTop: 8, paddingBottom: 28},
  inRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
    minHeight: 54,
    marginHorizontal: 14,
    borderBottomWidth: 1,
    borderBottomColor: t.line1,
  },
  inRowLast: {borderBottomWidth: 0},
  inTitle: {fontSize: 16, color: t.t1, letterSpacing: -0.2},
  input: {flex: 1, minWidth: 0, paddingVertical: 14, fontSize: 15, color: t.t1, textAlign: 'right'},
  mono: {fontFamily: MONO, fontSize: 14},
  multi: {minHeight: 140, paddingHorizontal: 14, paddingVertical: 13, fontSize: 15, lineHeight: 22, color: t.t1, textAlignVertical: 'top'},
  cronWords: {fontSize: 13, lineHeight: 19, color: t.accent, paddingHorizontal: 18, paddingTop: 12},
  error: {fontSize: 13, lineHeight: 19, color: t.danger, paddingBottom: 8},
  delete: {marginHorizontal: 16, marginTop: 28},
  footer: {
    paddingHorizontal: 16,
    paddingTop: 10,
    borderTopWidth: StyleSheet.hairlineWidth,
    borderTopColor: t.line1,
    backgroundColor: t.grouped,
  },
  footerRow: {flexDirection: 'row', gap: 10},
  save: {flex: 1.6},
  sheetBody: {paddingHorizontal: 12, paddingTop: 4},
  sheetActions: {flexDirection: 'row', gap: 10, marginTop: 16, marginBottom: 4},
}));
