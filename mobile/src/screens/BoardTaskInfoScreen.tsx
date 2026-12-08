import {faChevronDown, faChevronUp, faRotateRight, faStop} from '@fortawesome/free-solid-svg-icons';
import {useIsFocused} from '@react-navigation/native';
import type {StackScreenProps} from '@react-navigation/stack';
import React, {useCallback, useEffect, useMemo, useState} from 'react';
import {Pressable, ScrollView, Text, View} from 'react-native';
import {useSafeAreaInsets} from 'react-native-safe-area-context';
import {boardTaskAction, getBoardTask, updateBoardTask} from '../api/cowApi';
import {AgentAvatar} from '../components/AgentAvatar';
import {Icon} from '../components/Icon';
import {Markdown} from '../components/Markdown';
import {ActionButton, CardLabel, ConfirmSheet, SettingCard, SettingRow} from '../components/settings';
import {Sheet} from '../components/Sheet';
import {CheckpointEditor, StatusPill, TargetField, type TargetChoice} from '../components/TaskParts';
import {showToast, ToastHost} from '../components/Toast';
import {EmptyState, PageHeader} from '../components/ui';
import {tr, trf} from '../i18n';
import type {RootStackParamList} from '../navigation/types';
import type {BoardTask} from '../protocol/resources';
import {useAgentStore} from '../store/agentStore';
import {describeConnectError} from '../store/serverStore';
import {useTaskInboxStore} from '../store/taskInboxStore';
import {keepCards, peekCard} from '../store/viewCache';
import {makeStyles, useTheme} from '../theme/theme';
import {isActive, isStopped, sourceLabel, stamp, statusLabel, taskDuration} from '../utils/board';
import {useForeground} from '../utils/useForeground';

type Props = StackScreenProps<RootStackParamList, 'BoardTaskInfo'>;

const DESC_FOLD = 600;
const FOLD_LINES = 12;

/** A task's facts, where it reports and stops to ask, and what can be done to it: the web page's side panel. */
export function BoardTaskInfoScreen({navigation, route}: Props) {
  const {taskId} = route.params;
  const t = useTheme();
  const styles = useStyles();
  const insets = useSafeAreaInsets();
  const focused = useIsFocused();
  const agents = useAgentStore(s => s.agents);
  const roster = useAgentStore(s => s.roster);
  const defaultId = useAgentStore(s => s.defaultId);

  const [task, setTask] = useState<BoardTask | null>(() => peekCard(taskId) ?? null);
  const [error, setError] = useState<string | null>(null);
  const [sheet, setSheet] = useState<'cancel' | 'delete' | 'checkpoints' | null>(null);
  const [ckptDraft, setCkptDraft] = useState<string[]>([]);
  const [savingCkpt, setSavingCkpt] = useState(false);
  const [retrying, setRetrying] = useState(false);
  const [descOpen, setDescOpen] = useState(false);

  const load = useCallback(async () => {
    try {
      const res = await getBoardTask(taskId);
      setTask(res.task);
      keepCards([res.task]);
      setError(null);
    } catch (e) {
      setError(describeConnectError(e));
    }
  }, [taskId]);

  const version = useTaskInboxStore(s => s.version);
  useEffect(() => {
    if (focused) {
      load();
    }
  }, [focused, version, load]);
  useForeground(load, focused);

  const agent = useMemo(() => {
    const id = task?.agent_id || defaultId || '';
    return agents.find(a => a.id === id) ?? roster.find(a => a.id === id) ?? null;
  }, [task?.agent_id, agents, roster, defaultId]);

  const act = async (action: 'cancel' | 'retry' | 'delete') => {
    if (!task) {
      return;
    }
    if (action === 'retry') {
      setRetrying(true);
    }
    try {
      await boardTaskAction(task.id, action);
      setSheet(null);
      if (action === 'delete') {
        showToast(tr('common_deleted'));
        navigation.pop(2);
        return;
      }
      if (action === 'retry') {
        showToast(tr('board_retried'));
      }
      navigation.goBack();
    } catch (e) {
      setSheet(null);
      showToast(trf('board_action_failed', {error: describeConnectError(e)}));
    } finally {
      setRetrying(false);
    }
  };

  const saveTarget = async (target: TargetChoice) => {
    if (!task) {
      return;
    }
    try {
      const res = await updateBoardTask(task.id, {target: target ? {instance_id: target.instance_id, receiver: target.receiver} : null});
      setTask(res.task);
      showToast(tr('common_saved'));
    } catch (e) {
      showToast(trf('board_action_failed', {error: describeConnectError(e)}));
    }
  };

  const saveCheckpoints = async () => {
    if (!task) {
      return;
    }
    setSavingCkpt(true);
    try {
      const res = await updateBoardTask(task.id, {checkpoints: ckptDraft});
      setTask(res.task);
      setSheet(null);
      showToast(tr('common_saved'));
    } catch (e) {
      showToast(trf('board_action_failed', {error: describeConnectError(e)}));
    } finally {
      setSavingCkpt(false);
    }
  };

  if (!task) {
    return (
      <View style={styles.root}>
        <PageHeader title={tr('board_info')} onBack={navigation.goBack} background={t.grouped} />
        <EmptyState loading={!error} title={tr('board_load_failed')} hint={error ?? undefined} />
      </View>
    );
  }

  const duration = taskDuration(task);
  const origin =
    task.source === 'chat'
      ? trf('board_desc_from_chat', {agent: agent?.name || task.agent_id || 'Agent'})
      : tr(task.source === 'schedule' ? 'board_desc_from_schedule' : 'board_desc_from_manual');
  const prompt = task.prompt || '';
  const longPrompt = prompt.length > DESC_FOLD;
  const targetInstance = task.target?.instance_id || task.target?.channel_type || '';
  const target: TargetChoice =
    task.target && !task.target.console && targetInstance && task.target.receiver
      ? {instance_id: targetInstance, receiver: task.target.receiver, label: task.target.label || ''}
      : null;

  return (
    <View style={styles.root}>
      <PageHeader title={tr('board_info')} onBack={navigation.goBack} background={t.grouped} />
      <ScrollView contentContainerStyle={[styles.body, {paddingBottom: insets.bottom + 28}]}>
        <SettingCard>
          <SettingRow
            title={tr('board_meta_status')}
            right={<StatusPill status={task.status} label={isStopped(task) ? tr('board_status_stopped') : statusLabel(task.status)} />}
          />
          <SettingRow
            title={tr('board_meta_agent')}
            value={agent?.name || task.agent_id || 'Agent'}
            right={agent ? <AgentAvatar agent={agent} isDefault={agent.id === defaultId} size={20} /> : undefined}
          />
          <SettingRow title={tr('board_field_model')} value={task.model || tr('board_model_agent')} />
          <SettingRow title={tr('board_meta_source')} value={sourceLabel(task.source)} />
          <SettingRow title={tr('board_meta_created')} value={stamp(task.created_at)} />
          {!!duration && <SettingRow title={tr('board_meta_duration')} value={duration} />}
          {task.run_count > 1 && <SettingRow title={tr('board_meta_rounds')} value={String(task.run_count)} />}
          <SettingRow title={tr('board_meta_id')} value={`#${task.id}`} last />
        </SettingCard>

        <CardLabel desc={origin}>{tr('board_desc_title')}</CardLabel>
        <SettingCard style={styles.desc}>
          {longPrompt && !descOpen ? (
            <Text style={styles.descPlain} numberOfLines={FOLD_LINES}>
              {prompt}
            </Text>
          ) : (
            <Markdown value={prompt} />
          )}
          {longPrompt && (
            <Pressable hitSlop={8} onPress={() => setDescOpen(v => !v)} style={styles.descMore}>
              <Text style={styles.descMoreText}>{tr(descOpen ? 'board_desc_less' : 'board_desc_more')}</Text>
              <Icon icon={descOpen ? faChevronUp : faChevronDown} size={9} color={t.accent} />
            </Pressable>
          )}
        </SettingCard>

        <CardLabel>{tr('board_group_notify')}</CardLabel>
        <SettingCard>
          {task.source === 'schedule' ? (
            <SettingRow title={tr('task_channel')} value={tr('board_target_schedule')} last />
          ) : (
            <TargetField value={target} onChange={saveTarget} last />
          )}
        </SettingCard>

        <CardLabel>{tr('board_group_settings')}</CardLabel>
        <SettingCard>
          <SettingRow
            title={tr('board_field_checkpoints')}
            value={task.checkpoints?.length ? trf('ckpt_count', {n: task.checkpoints.length}) : tr('common_not_set')}
            onPress={() => {
              setCkptDraft(task.checkpoints ?? []);
              setSheet('checkpoints');
            }}
            last
          />
        </SettingCard>

        <CardLabel>{tr('board_group_actions')}</CardLabel>
        <SettingCard>
          {isActive(task.status) ? (
            <SettingRow icon={faStop} title={tr('board_cancel_task')} onPress={() => setSheet('cancel')} last />
          ) : (
            <SettingRow
              icon={faRotateRight}
              title={tr('board_retry')}
              detail={tr('board_retry_note')}
              onPress={retrying ? undefined : () => act('retry')}
              last
            />
          )}
        </SettingCard>

        <ActionButton label={tr('board_delete')} tone="danger" onPress={() => setSheet('delete')} style={styles.delete} />
      </ScrollView>

      <ConfirmSheet
        visible={sheet === 'cancel'}
        title={tr('board_cancel_task')}
        message={tr('board_cancel_confirm_msg')}
        confirmLabel={tr('board_cancel_task')}
        danger
        onConfirm={() => act('cancel')}
        onClose={() => setSheet(null)}
      />
      <ConfirmSheet
        visible={sheet === 'delete'}
        title={tr('board_delete')}
        message={tr('board_delete_confirm_msg')}
        confirmLabel={tr('common_delete')}
        danger
        onConfirm={() => act('delete')}
        onClose={() => setSheet(null)}
      />
      <Sheet visible={sheet === 'checkpoints'} onClose={() => setSheet(null)} title={tr('board_field_checkpoints')}>
        <Text style={styles.sheetHint}>{tr('ckpt_hint')}</Text>
        <CheckpointEditor value={ckptDraft} onChange={setCkptDraft} />
        <ActionButton label={tr('common_save')} tone="primary" loading={savingCkpt} onPress={saveCheckpoints} style={styles.sheetSave} />
      </Sheet>
      <ToastHost bottom={insets.bottom + 28} />
    </View>
  );
}

const useStyles = makeStyles(t => ({
  root: {flex: 1, backgroundColor: t.grouped},
  body: {paddingTop: 8},
  desc: {paddingHorizontal: 16, paddingVertical: 12},
  descPlain: {fontSize: 15, lineHeight: 23, color: t.t1},
  descMore: {flexDirection: 'row', alignItems: 'center', gap: 5, alignSelf: 'flex-start', paddingTop: 8},
  descMoreText: {fontSize: 13, color: t.accent},
  delete: {marginHorizontal: 16, marginTop: 28},
  sheetHint: {fontSize: 13, lineHeight: 19, color: t.t3, paddingHorizontal: 18, paddingBottom: 12},
  sheetSave: {marginHorizontal: 18, marginTop: 16, marginBottom: 4},
}));
