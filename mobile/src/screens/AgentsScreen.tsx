import {faPlus} from '@fortawesome/free-solid-svg-icons';
import type {StackScreenProps} from '@react-navigation/stack';
import React, {useCallback, useEffect, useState} from 'react';
import {Pressable, RefreshControl, ScrollView, Text, View} from 'react-native';
import {useSafeAreaInsets} from 'react-native-safe-area-context';
import {AgentAvatar} from '../components/AgentAvatar';
import {engineLabel} from '../components/EngineForm';
import {CardLabel, Footnote, SettingCard, SettingRow, StatusTag} from '../components/settings';
import {EmptyState, PageHeader} from '../components/ui';
import {tr, trf} from '../i18n';
import type {RootStackParamList} from '../navigation/types';
import type {AgentProfile} from '../protocol/resources';
import {useAgentStore} from '../store/agentStore';
import {useConfigStore} from '../store/configStore';
import {describeConnectError} from '../store/serverStore';
import {makeStyles, useTheme} from '../theme/theme';

type Props = StackScreenProps<RootStackParamList, 'Agents'>;

/** "gpt-5" for an Agent with its own model, "跟随全局 · gpt-5" otherwise, the engine's name for an external one. */
export function agentModelLabel(agent: AgentProfile, globalModel?: string): string {
  if (agent.engine) {
    return engineLabel(agent.engine);
  }
  if (agent.model) {
    return agent.model;
  }
  return globalModel ? trf('agent_follow_global_model', {model: globalModel}) : tr('agent_follow_global');
}

export function AgentsScreen({navigation}: Props) {
  const t = useTheme();
  const styles = useStyles();
  const insets = useSafeAreaInsets();
  const roster = useAgentStore(s => s.roster);
  const defaultId = useAgentStore(s => s.defaultId);
  const currentId = useAgentStore(s => s.currentId);
  const load = useAgentStore(s => s.load);
  const config = useConfigStore(s => s.config);
  const loadConfig = useConfigStore(s => s.load);
  const [loaded, setLoaded] = useState(roster.length > 0);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [bannerClosed, setBannerClosed] = useState(false);

  const reload = useCallback(async () => {
    try {
      await Promise.all([load(), loadConfig().catch(() => undefined)]);
      setError(null);
    } catch (e) {
      setError(describeConnectError(e));
    } finally {
      setLoaded(true);
    }
  }, [load, loadConfig]);

  useEffect(() => {
    reload();
  }, [reload]);

  const members = roster
    .filter(a => a.enabled !== false)
    .sort((a, b) => Number(b.id === defaultId) - Number(a.id === defaultId));
  const archived = roster.filter(a => a.enabled === false);
  const readOnly = config?.agent_permission_mode === 'read-only';
  const create = () => navigation.navigate('AgentCreate');

  const row = (agent: AgentProfile, last: boolean) => {
    const isDefault = agent.id === defaultId;
    const isArchived = agent.enabled === false;
    const inUse = !isArchived && agent.id === currentId;
    const tag = isArchived
      ? tr('agent_archived')
      : inUse
        ? tr('agent_in_use')
        : isDefault
          ? tr('agent_default_badge')
          : '';
    return (
      <SettingRow
        key={agent.id}
        leading={<AgentAvatar agent={agent} isDefault={isDefault} size={30} />}
        title={agent.name || agent.id}
        detail={agent.description || agentModelLabel(agent, config?.model)}
        dim={isArchived}
        right={tag ? <StatusTag label={tag} on={inUse} /> : undefined}
        onPress={() => navigation.navigate('AgentDetail', {agentId: agent.id})}
        last={last}
      />
    );
  };

  return (
    <View style={styles.root}>
      <PageHeader
        title={tr('agent_title')}
        count={roster.length || undefined}
        onBack={navigation.goBack}
        background={t.grouped}
      />
      <ScrollView
        contentContainerStyle={[styles.body, {paddingBottom: insets.bottom + 32}]}
        refreshControl={
          <RefreshControl
            refreshing={refreshing}
            onRefresh={async () => {
              setRefreshing(true);
              await reload();
              setRefreshing(false);
            }}
            tintColor={t.t3}
            colors={[t.green]}
          />
        }>
        {readOnly && !bannerClosed && (
          <SettingCard style={styles.bannerCard}>
            <View style={styles.banner}>
              <Text style={styles.bannerText} numberOfLines={1}>
                <Text style={styles.bannerStrong}>{tr('agent_read_only')}</Text>
                <Text style={styles.bannerDot}> · </Text>
                {tr('agent_read_only_desc')}
              </Text>
              <Pressable hitSlop={10} accessibilityLabel={tr('agent_dismiss_banner')} onPress={() => setBannerClosed(true)}>
                <Text style={styles.bannerClose}>×</Text>
              </Pressable>
            </View>
          </SettingCard>
        )}

        {!roster.length ? (
          <EmptyState
            loading={!loaded}
            title={error ? tr('common_load_failed') : tr('agent_empty')}
            hint={error ?? undefined}
          />
        ) : (
          <>
            <CardLabel first={!readOnly || bannerClosed}>{tr('agent_group_members')}</CardLabel>
            <SettingCard>
              {members.map(agent => row(agent, false))}
              <SettingRow icon={faPlus} title={tr('agent_create')} onPress={create} last />
            </SettingCard>
            {members.length > 1 && <Footnote>{tr('agent_team_note')}</Footnote>}

            {archived.length > 0 && (
              <>
                <CardLabel>{tr('agent_archived')}</CardLabel>
                <SettingCard>{archived.map((agent, i) => row(agent, i === archived.length - 1))}</SettingCard>
              </>
            )}
          </>
        )}
      </ScrollView>
    </View>
  );
}

const useStyles = makeStyles(t => ({
  root: {flex: 1, backgroundColor: t.grouped},
  body: {paddingTop: 8, flexGrow: 1},
  bannerCard: {marginBottom: 4},
  banner: {flexDirection: 'row', alignItems: 'center', gap: 10, paddingHorizontal: 14, paddingVertical: 12},
  bannerText: {flex: 1, fontSize: 13, color: t.t2},
  bannerStrong: {color: t.t1, fontWeight: '600'},
  bannerDot: {color: t.t4},
  bannerClose: {fontSize: 17, lineHeight: 18, color: t.t4},
}));
