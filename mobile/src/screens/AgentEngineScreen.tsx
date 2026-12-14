import type {StackScreenProps} from '@react-navigation/stack';
import React, {useState} from 'react';
import {ScrollView, Text, View} from 'react-native';
import {useSafeAreaInsets} from 'react-native-safe-area-context';
import {AvoidKeyboard} from '../components/AvoidKeyboard';
import {
  ENGINE_BUILTIN,
  ENGINE_CUSTOM,
  EngineFields,
  EnginePickerRow,
  engineFromDraft,
  useEngineDraft,
} from '../components/EngineForm';
import {ActionButton, CardLabel, ConfirmSheet, Footnote, Notice, SettingCard} from '../components/settings';
import {showToast, ToastHost} from '../components/Toast';
import {EmptyState, PageHeader} from '../components/ui';
import {tr, trf} from '../i18n';
import type {RootStackParamList} from '../navigation/types';
import {useAgentStore} from '../store/agentStore';
import {describeConnectError} from '../store/serverStore';
import {makeStyles, useTheme} from '../theme/theme';

type Props = StackScreenProps<RootStackParamList, 'AgentEngine'>;

/** The engine settings of an Agent that runs on an external program, or moving it onto CowAgent. */
export function AgentEngineScreen({route, navigation}: Props) {
  const t = useTheme();
  const styles = useStyles();
  const insets = useSafeAreaInsets();
  const agent = useAgentStore(s => s.roster.find(a => a.id === route.params.agentId));
  const engines = useAgentStore(s => s.engines);
  const update = useAgentStore(s => s.update);
  const engine = useEngineDraft(agent?.engine, engines);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [confirmMove, setConfirmMove] = useState(false);

  if (!agent) {
    return (
      <View style={styles.root}>
        <PageHeader title={tr('engine_settings')} onBack={navigation.goBack} background={t.grouped} />
        <EmptyState title={tr('agent_gone')} hint={tr('agent_gone_hint')} />
      </View>
    );
  }

  const toBuiltin = engine.draft.choice === ENGINE_BUILTIN;

  const commit = async (patch: Parameters<typeof update>[1], done: string) => {
    setBusy(true);
    setError(null);
    try {
      await update(agent.id, patch);
      showToast(done);
      navigation.goBack();
    } catch (e) {
      setError(trf('common_save_failed_detail', {error: describeConnectError(e)}));
    } finally {
      setBusy(false);
    }
  };

  const save = () => {
    if (toBuiltin) {
      setConfirmMove(true);
      return;
    }
    if (engine.draft.choice === ENGINE_CUSTOM && !engine.draft.command.trim()) {
      setError(tr('engine_command_required'));
      return;
    }
    commit({engine: engineFromDraft(engine.draft, agent.engine)}, tr('engine_saved'));
  };

  const editable = engines && !toBuiltin;
  const picker = (
    <EnginePickerRow
      value={engine.draft.choice}
      catalog={engine.catalog}
      withBuiltin
      onChange={choice => {
        setError(null);
        engine.choose(choice);
      }}
      last={!editable}
    />
  );

  return (
    <View style={styles.root}>
      <PageHeader title={tr('engine_settings')} onBack={navigation.goBack} background={t.grouped} />
      <AvoidKeyboard style={styles.flex}>
        <ScrollView
          contentContainerStyle={[styles.body, {paddingBottom: insets.bottom + 32}]}
          keyboardShouldPersistTaps="handled">
          {!engines && <Notice style={styles.notice}>{tr('engine_runs_on_computer')}</Notice>}

          {editable ? (
            <EngineFields
              picker={picker}
              draft={engine.draft}
              setDraft={engine.setDraft}
              catalog={engine.catalog}
              refreshCatalog={engine.refreshCatalog}
              agentId={agent.id}
              base={agent.engine}
              first
            />
          ) : (
            <>
              <CardLabel desc={tr('engine_hint')} first>
                {tr('engine_title')}
              </CardLabel>
              <SettingCard>{picker}</SettingCard>
              {toBuiltin && <Footnote>{tr('engine_to_builtin_hint')}</Footnote>}
            </>
          )}

          {!!error && <Text style={[styles.error, {color: t.danger}]}>{error}</Text>}
          <View style={styles.primary}>
            <ActionButton
              label={toBuiltin ? tr('engine_to_builtin_title') : tr('engine_save')}
              tone="primary"
              loading={busy}
              disabled={!toBuiltin && !engines}
              onPress={save}
            />
          </View>
        </ScrollView>
      </AvoidKeyboard>
      <ConfirmSheet
        visible={confirmMove}
        title={tr('engine_to_builtin_title')}
        message={trf('engine_to_builtin_confirm', {name: agent.name || agent.id})}
        confirmLabel={tr('engine_to_builtin_ok')}
        onConfirm={async () => {
          setConfirmMove(false);
          await commit({engine: null}, tr('common_saved'));
        }}
        onClose={() => setConfirmMove(false)}
      />
      <ToastHost bottom={insets.bottom + 28} />
    </View>
  );
}

const useStyles = makeStyles(t => ({
  root: {flex: 1, backgroundColor: t.grouped},
  flex: {flex: 1},
  body: {paddingTop: 8},
  notice: {marginTop: 4, marginBottom: 0},
  error: {fontSize: 13, lineHeight: 20, paddingHorizontal: 18, paddingTop: 16},
  primary: {paddingHorizontal: 16, paddingTop: 24},
}));
