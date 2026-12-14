import {
  faBook,
  faBrain,
  faBriefcase,
  faCamera,
  faFileLines,
  faHashtag,
  faIdBadge,
  faMicrochip,
  faPlug,
  faPowerOff,
  faPuzzlePiece,
  faRobot,
  faScaleBalanced,
  faStar,
  faUser,
} from '@fortawesome/free-solid-svg-icons';
import type {IconDefinition} from '@fortawesome/fontawesome-svg-core';
import type {StackScreenProps} from '@react-navigation/stack';
import React, {useState} from 'react';
import {ActivityIndicator, Pressable, ScrollView, StyleSheet, Text, View} from 'react-native';
import {useSafeAreaInsets} from 'react-native-safe-area-context';
import {getModels, newSessionId} from '../api/cowApi';
import {AgentAvatar} from '../components/AgentAvatar';
import {engineLabel} from '../components/EngineForm';
import {Icon} from '../components/Icon';
import {ModelPicker} from '../components/ModelPicker';
import {
  ActionButton,
  CardLabel,
  ChoiceSheet,
  ConfirmSheet,
  FieldSheet,
  SettingCard,
  SettingRow,
  SwitchRow,
  type Choice,
} from '../components/settings';
import {showToast, ToastHost} from '../components/Toast';
import {EmptyState, PageHeader} from '../components/ui';
import {tr, trf} from '../i18n';
import type {RootStackParamList} from '../navigation/types';
import type {AgentCoreFile, AgentProfile, ProviderEntry} from '../protocol/resources';
import {useAgentStore} from '../store/agentStore';
import {useConfigStore} from '../store/configStore';
import {describeConnectError} from '../store/serverStore';
import {useSessionStore} from '../store/sessionStore';
import {makeStyles, useTheme} from '../theme/theme';
import {pickAgentAvatar} from '../utils/agentAvatar';
import {copyText} from '../utils/clipboard';
import {agentModelLabel} from './AgentsScreen';

type Props = StackScreenProps<RootStackParamList, 'AgentDetail'>;

const KNOWLEDGE_OPTIONS = (): Choice<'shared' | 'own'>[] => [
  {key: 'shared', label: tr('agent_knowledge_shared'), desc: tr('agent_knowledge_shared_desc')},
  {key: 'own', label: tr('agent_knowledge_own'), desc: tr('agent_knowledge_own_desc')},
];

export const CORE_FILE_META: {name: AgentCoreFile; label: string}[] = [
  {
    name: 'AGENT.md',
    get label() {
      return tr('agent_core_file_agent');
    },
  },
  {
    name: 'USER.md',
    get label() {
      return tr('agent_core_file_user');
    },
  },
  {
    name: 'RULE.md',
    get label() {
      return tr('agent_core_file_rule');
    },
  },
  {
    name: 'MEMORY.md',
    get label() {
      return tr('agent_core_file_memory');
    },
  },
];

const CORE_FILE_ICONS: Partial<Record<AgentCoreFile, IconDefinition>> = {
  'AGENT.md': faRobot,
  'USER.md': faUser,
  'RULE.md': faScaleBalanced,
  'MEMORY.md': faBrain,
};

type Editing = 'name' | 'description' | null;

const AVATAR_SIZE = 52;

export function AgentDetailScreen({route, navigation}: Props) {
  const t = useTheme();
  const styles = useStyles();
  const insets = useSafeAreaInsets();
  const {agentId} = route.params;
  const live = useAgentStore(s => s.roster.find(a => a.id === agentId));
  // Drawn while the page of a just-deleted Agent slides away, rather than "this Agent is gone".
  const [deleted, setDeleted] = useState<AgentProfile | null>(null);
  const agent = live ?? deleted;
  const defaultId = useAgentStore(s => s.defaultId);
  const currentId = useAgentStore(s => s.currentId);
  const update = useAgentStore(s => s.update);
  const remove = useAgentStore(s => s.remove);
  const setAvatar = useAgentStore(s => s.setAvatar);
  const setKnowledgeMode = useAgentStore(s => s.setKnowledgeMode);
  const globalModel = useConfigStore(s => s.config?.model);
  const [editing, setEditing] = useState<Editing>(null);
  const [providers, setProviders] = useState<ProviderEntry[] | null>(null);
  const [pickerOpen, setPickerOpen] = useState(false);
  const [confirmDefault, setConfirmDefault] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [avatarBusy, setAvatarBusy] = useState(false);
  const [knowledgeSheet, setKnowledgeSheet] = useState(false);
  const [knowledgeBusy, setKnowledgeBusy] = useState(false);

  if (!agent) {
    return (
      <View style={styles.root}>
        <PageHeader title="Agent" onBack={navigation.goBack} background={t.grouped} />
        <EmptyState title={tr('agent_gone')} hint={tr('agent_gone_hint')} />
      </View>
    );
  }

  const isDefault = agent.id === defaultId;
  const archived = agent.enabled === false;
  // An external engine brings its own model and memory; CowAgent still hands it the skills picked here.
  const external = !!agent.engine;
  const coreFiles = external ? CORE_FILE_META.filter(f => f.name !== 'MEMORY.md') : CORE_FILE_META;

  const apply = async (patch: Parameters<typeof update>[1], done?: string) => {
    try {
      await update(agent.id, patch);
      if (done) {
        showToast(done);
      }
    } catch (e) {
      showToast(trf('common_save_failed_detail', {error: describeConnectError(e)}));
      throw e;
    }
  };

  const openPicker = async () => {
    setPickerOpen(true);
    if (!providers) {
      try {
        setProviders((await getModels()).providers);
      } catch (e) {
        setPickerOpen(false);
        showToast(trf('agent_models_load_failed', {error: describeConnectError(e)}));
      }
    }
  };

  const changeAvatar = async () => {
    // Covers the moment Android spends scaling the photo after the picker closes, too.
    setAvatarBusy(true);
    try {
      let file;
      try {
        file = await pickAgentAvatar();
      } catch (e) {
        showToast(e instanceof Error ? e.message : String(e));
        return;
      }
      if (!file) {
        return;
      }
      try {
        await setAvatar(agent.id, file);
        showToast(tr('agent_avatar_updated'));
      } catch (e) {
        showToast(trf('agent_avatar_upload_failed', {error: describeConnectError(e)}));
      }
    } finally {
      setAvatarBusy(false);
    }
  };

  const startChat = () => {
    useAgentStore.getState().select(agent.id);
    navigation.popTo('Chat', {sessionId: newSessionId(), isNew: true});
  };

  return (
    <View style={styles.root}>
      <PageHeader title={agent.name || agent.id} onBack={navigation.goBack} background={t.grouped} />
      <ScrollView contentContainerStyle={[styles.body, {paddingBottom: insets.bottom + 32}]}>
        <SettingCard>
          <View style={styles.hero}>
            <Pressable
              accessibilityRole="button"
              accessibilityLabel={tr('agent_avatar_change')}
              accessibilityState={{busy: avatarBusy}}
              disabled={avatarBusy}
              onPress={changeAvatar}
              style={({pressed}) => pressed && styles.pressed}>
              <AgentAvatar agent={agent} isDefault={isDefault} size={AVATAR_SIZE} />
              {avatarBusy ? (
                <View style={styles.avatarBusy}>
                  <ActivityIndicator size="small" color={t.onAccent} />
                </View>
              ) : (
                <View style={styles.avatarBadge}>
                  <Icon icon={faCamera} size={10} color={t.onAccent} />
                </View>
              )}
            </Pressable>
            <View style={styles.heroText}>
              <Text style={styles.heroName} numberOfLines={1}>
                {agent.name || agent.id}
              </Text>
              <Text style={styles.heroMeta} numberOfLines={1}>
                {[
                  isDefault ? tr('agent_default') : null,
                  external ? engineLabel(agent.engine) : null,
                  agent.id === currentId ? tr('agent_in_use') : null,
                  archived ? tr('agent_archived') : null,
                ]
                  .filter(Boolean)
                  .join(' · ') || agent.id}
              </Text>
            </View>
          </View>
          {!!agent.description && <Text style={styles.heroDesc}>{agent.description}</Text>}
        </SettingCard>
        {!archived && (
          <View style={styles.primary}>
            <ActionButton label={tr('agent_start_chat')} tone="primary" onPress={startChat} />
          </View>
        )}

        <CardLabel>{tr('agent_overview')}</CardLabel>
        <SettingCard>
          <SettingRow
            icon={faIdBadge}
            title={tr('common_name')}
            value={agent.name}
            onPress={() => setEditing('name')}
            chevron
          />
          <SettingRow
            icon={faBriefcase}
            title={tr('agent_duty')}
            detail={agent.description || tr('agent_no_duty')}
            onPress={() => setEditing('description')}
            chevron
          />
          {external ? (
            <SettingRow
              icon={faPlug}
              title={tr('engine_title')}
              value={engineLabel(agent.engine)}
              onPress={() => navigation.navigate('AgentEngine', {agentId: agent.id})}
              chevron
            />
          ) : isDefault ? (
            <SettingRow
              icon={faMicrochip}
              title={tr('agent_default_model')}
              detail={tr('agent_default_model_hint')}
              value={globalModel}
              onPress={() => navigation.navigate('Models')}
              chevron
            />
          ) : (
            <SettingRow
              icon={faMicrochip}
              title={tr('agent_default_model')}
              value={agentModelLabel(agent, globalModel)}
              onPress={openPicker}
              chevron
            />
          )}
          {!external && (
            <SettingRow
              icon={faBook}
              title={tr('agent_knowledge')}
              value={agent.knowledge_mode === 'own' ? tr('agent_knowledge_own') : tr('agent_knowledge_shared')}
              detail={
                agent.knowledge_mode === 'own' ? tr('agent_knowledge_own_desc') : tr('agent_knowledge_shared_desc')
              }
              // The default Agent's knowledge directory is the shared library; only members can switch.
              onPress={isDefault || knowledgeBusy ? undefined : () => setKnowledgeSheet(true)}
              chevron={!isDefault}
            />
          )}
          <SettingRow
            icon={faPuzzlePiece}
            title={tr('agent_skills')}
            value={agent.skills == null ? tr('agent_skills_all') : trf('agent_skills_count', {n: agent.skills.length})}
            onPress={() => navigation.navigate('AgentSkills', {agentId: agent.id})}
            chevron
            last
          />
        </SettingCard>

        <CardLabel>{tr('agent_core_files')}</CardLabel>
        <SettingCard>
          {coreFiles.map((f, i) => (
            <SettingRow
              key={f.name}
              icon={CORE_FILE_ICONS[f.name] ?? faFileLines}
              title={f.label}
              value={f.name}
              mono
              onPress={() => navigation.navigate('AgentFile', {agentId: agent.id, name: f.name})}
              chevron
              last={i === coreFiles.length - 1}
            />
          ))}
        </SettingCard>

        {!isDefault && (
          <>
            <CardLabel>{tr('agent_manage')}</CardLabel>
            <SettingCard>
              {!archived && (
                <SettingRow
                  icon={faStar}
                  title={tr('agent_make_default')}
                  detail={tr('agent_make_default_desc')}
                  onPress={() => setConfirmDefault(true)}
                  chevron
                />
              )}
              <SwitchRow
                icon={faPowerOff}
                title={tr('agent_enabled')}
                detail={archived ? tr('agent_archived_desc') : tr('agent_archive_desc')}
                value={!archived}
                onValueChange={v =>
                  apply({enabled: v}, v ? tr('agent_restored') : tr('agent_archived')).catch(() => undefined)
                }
                last
              />
            </SettingCard>
          </>
        )}

        <CardLabel>{tr('agent_info')}</CardLabel>
        <SettingCard>
          <SettingRow
            icon={faHashtag}
            title="ID"
            value={agent.id}
            mono
            onPress={async () =>
              showToast((await copyText(agent.id)) ? tr('agent_id_copied') : tr('agent_copy_failed'))
            }
            last
          />
        </SettingCard>

        {!isDefault && (
          <View style={styles.danger}>
            <ActionButton label={tr('agent_delete_this')} tone="danger" onPress={() => setConfirmDelete(true)} />
          </View>
        )}
      </ScrollView>

      <FieldSheet
        visible={editing === 'name'}
        title={tr('common_name')}
        initial={agent.name}
        placeholder={tr('agent_name_placeholder')}
        onSubmit={async v => {
          await update(agent.id, {name: v.trim()});
          showToast(tr('common_saved'));
        }}
        onClose={() => setEditing(null)}
      />
      <FieldSheet
        visible={editing === 'description'}
        title={tr('agent_duty')}
        initial={agent.description ?? ''}
        placeholder={tr('agent_duty_placeholder')}
        hint={tr('agent_duty_hint')}
        multiline
        allowEmpty
        onSubmit={async v => {
          await update(agent.id, {description: v.trim()});
          showToast(tr('common_saved'));
        }}
        onClose={() => setEditing(null)}
      />
      <ModelPicker
        visible={pickerOpen && !!providers}
        title={tr('agent_default_model')}
        providers={providers ?? []}
        selected={agent.model ? {provider: agent.bot_type ?? '', model: agent.model} : null}
        lead={{
          label: tr('agent_follow_global'),
          desc: globalModel ? trf('agent_global_model_current', {model: globalModel}) : undefined,
          active: !agent.model,
          onPress: () => {
            setPickerOpen(false);
            apply({model: '', bot_type: ''}, tr('agent_followed_global')).catch(() => undefined);
          },
        }}
        onSelect={pick => {
          setPickerOpen(false);
          apply({model: pick.model, bot_type: pick.provider}, tr('common_saved')).catch(() => undefined);
        }}
        onClose={() => setPickerOpen(false)}
      />
      <ConfirmSheet
        visible={confirmDefault}
        title={trf('agent_make_default_title', {name: agent.name})}
        message={agent.model ? tr('agent_make_default_msg_model') : tr('agent_make_default_msg')}
        confirmLabel={tr('agent_set_default')}
        onConfirm={async () => {
          try {
            await apply({make_default: true}, tr('agent_set_default_done'));
          } finally {
            setConfirmDefault(false);
          }
        }}
        onClose={() => setConfirmDefault(false)}
      />
      <ConfirmSheet
        visible={confirmDelete}
        title={trf('agent_delete_title', {name: agent.name || agent.id})}
        message={tr('agent_delete_message')}
        confirmLabel={tr('common_delete')}
        danger
        onConfirm={async () => {
          const wasCurrent = agent.id === currentId;
          setDeleted(agent);
          try {
            await remove(agent.id);
          } catch (e) {
            setDeleted(null);
            setConfirmDelete(false);
            showToast(trf('common_delete_failed', {error: describeConnectError(e)}));
            return;
          }
          setConfirmDelete(false);
          // Its conversations were removed server-side.
          useSessionStore.getState().refresh().catch(() => undefined);
          if (wasCurrent) {
            // The chat underneath belonged to it; start over with the default Agent.
            navigation.popTo('Chat', {sessionId: newSessionId(), isNew: true});
          } else {
            navigation.goBack();
          }
        }}
        onClose={() => setConfirmDelete(false)}
      />
      <ChoiceSheet
        visible={knowledgeSheet}
        title={tr('agent_knowledge')}
        selected={agent.knowledge_mode === 'own' ? 'own' : 'shared'}
        options={KNOWLEDGE_OPTIONS()}
        onSelect={async mode => {
          setKnowledgeSheet(false);
          if (mode === (agent.knowledge_mode === 'own' ? 'own' : 'shared')) {
            return;
          }
          setKnowledgeBusy(true);
          try {
            await setKnowledgeMode(agent.id, mode);
            showToast(tr('common_saved'));
          } catch (e) {
            showToast(trf('agent_knowledge_failed', {error: describeConnectError(e)}));
          } finally {
            setKnowledgeBusy(false);
          }
        }}
        onClose={() => setKnowledgeSheet(false)}
      />
      <ToastHost bottom={insets.bottom + 28} />
    </View>
  );
}

const useStyles = makeStyles(t => ({
  root: {flex: 1, backgroundColor: t.grouped},
  body: {paddingTop: 8},
  hero: {flexDirection: 'row', alignItems: 'center', gap: 14, paddingHorizontal: 14, paddingVertical: 14},
  pressed: {opacity: 0.7},
  avatarBadge: {
    position: 'absolute',
    right: -3,
    bottom: -3,
    width: 20,
    height: 20,
    borderRadius: 10,
    borderWidth: 2,
    borderColor: t.card,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: t.accent,
  },
  avatarBusy: {
    ...StyleSheet.absoluteFillObject,
    borderRadius: Math.round(AVATAR_SIZE * 0.3),
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: 'rgba(0,0,0,0.45)',
  },
  heroText: {flex: 1, minWidth: 0},
  heroName: {fontSize: 17, fontWeight: '600', letterSpacing: -0.3, color: t.t1},
  heroMeta: {fontSize: 13, color: t.t3, marginTop: 5},
  heroDesc: {
    fontSize: 14,
    lineHeight: 21,
    color: t.t2,
    marginHorizontal: 14,
    paddingVertical: 12,
    borderTopWidth: 1,
    borderTopColor: t.line1,
  },
  primary: {paddingHorizontal: 16, paddingTop: 14},
  danger: {paddingHorizontal: 16, marginTop: 32},
}));
