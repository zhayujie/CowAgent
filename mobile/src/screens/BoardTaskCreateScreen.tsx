import type {StackScreenProps} from '@react-navigation/stack';
import React, {useEffect, useState} from 'react';
import {Platform, ScrollView, StyleSheet, Text, TextInput, View} from 'react-native';
import {useSafeAreaInsets} from 'react-native-safe-area-context';
import {createBoardTask, getTaskModels} from '../api/cowApi';
import {AgentAvatar} from '../components/AgentAvatar';
import {AvoidKeyboard, useRevealFocused} from '../components/AvoidKeyboard';
import {ModelSheet} from '../components/ComposerSheets';
import {ActionButton, CardLabel, ChoiceSheet, Footnote, SettingCard, SettingRow} from '../components/settings';
import {Sheet} from '../components/Sheet';
import {CheckpointEditor, TargetField, type TargetChoice} from '../components/TaskParts';
import {PageHeader} from '../components/ui';
import {tr, trf} from '../i18n';
import type {RootStackParamList} from '../navigation/types';
import type {ModelProvider} from '../protocol/resources';
import {readJSON, writeJSON} from '../storage/kv';
import {agentParam, useAgentStore} from '../store/agentStore';
import {describeConnectError, useServerStore} from '../store/serverStore';
import {checkTaskSummary} from '../store/taskInboxStore';
import {makeStyles, useTheme} from '../theme/theme';
import {webContentHeight} from '../utils/webTextarea';

type Props = StackScreenProps<RootStackParamList, 'BoardTaskCreate'>;

/** Where the last task on this server reported; most tasks go to the same place, and another server's chats aren't valid here. */
const lastTargetKey = () => `board:last_target:${useServerStore.getState().activeId ?? ''}`;
const PROMPT_MIN = 140;

export function BoardTaskCreateScreen({navigation}: Props) {
  const t = useTheme();
  const styles = useStyles();
  const insets = useSafeAreaInsets();
  const agents = useAgentStore(s => s.agents);
  const defaultId = useAgentStore(s => s.defaultId);
  const currentId = useAgentStore(s => s.currentId);
  const [prompt, setPrompt] = useState('');
  const [title, setTitle] = useState('');
  const [agentId, setAgentId] = useState(currentId || defaultId || '');
  const [target, setTarget] = useState<TargetChoice>(null);
  const [checkpoints, setCheckpoints] = useState<string[]>([]);
  const [model, setModel] = useState<{provider: string; model: string} | null>(null);
  const [providers, setProviders] = useState<ModelProvider[] | null>(null);
  const [sheet, setSheet] = useState<'agent' | 'model' | 'checkpoints' | null>(null);
  const [promptHeight, setPromptHeight] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const reveal = useRevealFocused();

  useEffect(() => {
    readJSON<TargetChoice>(lastTargetKey(), null).then(saved => saved && setTarget(prev => prev ?? saved));
    getTaskModels().then(
      res => setProviders(res.providers ?? []),
      () => setProviders([]),
    );
  }, []);

  const agent = agents.find(a => a.id === agentId);
  const modelLabel = model ? providers?.find(p => p.id === model.provider)?.labels?.[model.model] || model.model : tr('board_model_agent');

  const submit = async () => {
    if (!prompt.trim()) {
      setError(tr('board_prompt_required'));
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const res = await createBoardTask({
        prompt: prompt.trim(),
        title: title.trim() || undefined,
        agentId: agentParam(agentId),
        target: target ? {instance_id: target.instance_id, receiver: target.receiver} : null,
        checkpoints,
        model,
      });
      writeJSON(lastTargetKey(), target).catch(() => undefined);
      checkTaskSummary().catch(() => undefined);
      navigation.replace('BoardTask', {taskId: res.task.id});
    } catch (e) {
      setError(describeConnectError(e));
    } finally {
      setBusy(false);
    }
  };

  // A web textarea is held at its first height unless told; its reported height already counts the padding.
  const growTo = (h: number) => {
    const next = Math.max(PROMPT_MIN, Math.ceil(h));
    setPromptHeight(prev => (Math.abs(prev - next) <= 1 ? prev : next));
  };

  return (
    <View style={styles.root}>
      <PageHeader title={tr('board_create_title')} onBack={navigation.goBack} background={t.grouped} />
      <AvoidKeyboard style={styles.flex}>
        <ScrollView {...reveal} style={styles.flex} contentContainerStyle={styles.body} keyboardShouldPersistTaps="handled">
          <SettingCard>
            <View style={styles.inRow}>
              <Text style={styles.inTitle}>{tr('task_name')}</Text>
              <TextInput
                value={title}
                onChangeText={setTitle}
                placeholder={tr('board_title_auto')}
                placeholderTextColor={t.t4}
                selectionColor={t.accent}
                cursorColor={t.accent}
                maxLength={80}
                accessibilityLabel={tr('task_name')}
                style={styles.input}
              />
            </View>
            {agents.length > 1 && (
              <SettingRow
                title={tr('board_field_agent')}
                value={agent?.name || agentId}
                right={agent ? <AgentAvatar agent={agent} isDefault={agent.id === defaultId} size={20} /> : undefined}
                onPress={() => setSheet('agent')}
              />
            )}
            <SettingRow title={tr('board_field_model')} value={modelLabel} onPress={() => setSheet('model')} last />
          </SettingCard>

          <CardLabel>{tr('board_group_notify')}</CardLabel>
          <SettingCard>
            <TargetField value={target} onChange={setTarget} last />
          </SettingCard>
          <CardLabel>{tr('task_description')}</CardLabel>
          <SettingCard>
            <TextInput
              value={prompt}
              onChangeText={v => {
                setPrompt(v);
                setError(null);
              }}
              placeholder={tr('board_prompt_placeholder')}
              placeholderTextColor={t.t4}
              selectionColor={t.accent}
              cursorColor={t.accent}
              multiline
              accessibilityLabel={tr('task_description')}
              onContentSizeChange={Platform.OS === 'web' ? e => growTo(e.nativeEvent.contentSize.height) : undefined}
              onChange={Platform.OS === 'web' ? e => growTo(webContentHeight(e) ?? promptHeight) : undefined}
              style={[styles.multi, !!promptHeight && {height: promptHeight}]}
            />
          </SettingCard>
          <Footnote>{tr('board_prompt_hint')}</Footnote>

          <SettingCard style={styles.gap}>
            <SettingRow
              title={tr('board_field_checkpoints')}
              value={checkpoints.length ? trf('ckpt_count', {n: checkpoints.length}) : tr('common_not_set')}
              onPress={() => setSheet('checkpoints')}
              last
            />
          </SettingCard>
          <Footnote>{tr('ckpt_hint')}</Footnote>
        </ScrollView>

        <View style={[styles.footer, {paddingBottom: insets.bottom + 10}]}>
          {!!error && <Text style={styles.error}>{error}</Text>}
          <ActionButton label={tr('board_submit')} tone="primary" loading={busy} onPress={submit} />
        </View>
      </AvoidKeyboard>

      <ChoiceSheet
        visible={sheet === 'agent'}
        title={tr('board_field_agent')}
        options={agents.map(a => ({
          key: a.id,
          label: a.name || a.id,
          desc: a.description || undefined,
          leading: <AgentAvatar agent={a} isDefault={a.id === defaultId} size={34} />,
        }))}
        selected={agentId || undefined}
        onSelect={id => {
          setAgentId(id);
          setSheet(null);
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
      <Sheet visible={sheet === 'checkpoints'} onClose={() => setSheet(null)} title={tr('board_field_checkpoints')}>
        <CheckpointEditor value={checkpoints} onChange={setCheckpoints} />
        <ActionButton label={tr('common_done')} tone="primary" onPress={() => setSheet(null)} style={styles.sheetDone} />
      </Sheet>
    </View>
  );
}

const useStyles = makeStyles(t => ({
  root: {flex: 1, backgroundColor: t.grouped},
  flex: {flex: 1},
  body: {paddingTop: 8, paddingBottom: 28},
  gap: {marginTop: 24},
  inRow: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
    minHeight: 54,
    marginHorizontal: 14,
    borderBottomWidth: 1,
    borderBottomColor: t.line1,
  },
  inTitle: {fontSize: 16, color: t.t1, letterSpacing: -0.2},
  input: {flex: 1, minWidth: 0, paddingVertical: 14, fontSize: 15, color: t.t1, textAlign: 'right'},
  multi: {
    minHeight: PROMPT_MIN,
    paddingHorizontal: 14,
    paddingVertical: 13,
    fontSize: 15,
    lineHeight: 22,
    color: t.t1,
    textAlignVertical: 'top',
  },
  error: {fontSize: 13, lineHeight: 19, color: t.danger, paddingBottom: 8},
  footer: {
    paddingHorizontal: 16,
    paddingTop: 10,
    borderTopWidth: StyleSheet.hairlineWidth,
    borderTopColor: t.line1,
    backgroundColor: t.grouped,
  },
  sheetDone: {marginHorizontal: 18, marginTop: 16, marginBottom: 4},
}));
