import {faPlus, faTrashCan} from '@fortawesome/free-solid-svg-icons';
import type {StackScreenProps} from '@react-navigation/stack';
import React, {useCallback, useEffect, useState} from 'react';
import {Pressable, ScrollView, Text, View} from 'react-native';
import {useSafeAreaInsets} from 'react-native-safe-area-context';
import {getGuestShare, getIntegrations, updateGuestShare} from '../api/cowApi';
import {Icon} from '../components/Icon';
import {CardLabel, CodeBlock, ConfirmSheet, FieldSheet, Footnote, SettingCard, SettingRow} from '../components/settings';
import {showToast, ToastHost} from '../components/Toast';
import {EmptyState, PageHeader} from '../components/ui';
import {tr, trf} from '../i18n';
import type {RootStackParamList} from '../navigation/types';
import type {GuestShare} from '../protocol/resources';
import {activeServer, describeConnectError} from '../store/serverStore';
import {makeStyles, useTheme} from '../theme/theme';
import {copyText} from '../utils/clipboard';
import {describeShareError, parseShareOrigins, shareEmbedCode} from '../utils/guestShares';
import {integrationBase} from '../utils/integrations';

type Props = StackScreenProps<RootStackParamList, 'GuestShareEmbed'>;

/** The embed snippet of one guest page and the sites allowed to frame it. */
export function GuestShareEmbedScreen({navigation, route}: Props) {
  const {slug} = route.params;
  const t = useTheme();
  const styles = useStyles();
  const insets = useSafeAreaInsets();
  const [share, setShare] = useState<GuestShare | null>(null);
  const [base, setBase] = useState('');
  const [error, setError] = useState<string | null>(null);
  /** No index adds a site. */
  const [editing, setEditing] = useState<{index?: number} | null>(null);
  const [removing, setRemoving] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [detail, access] = await Promise.all([getGuestShare(slug), getIntegrations().catch(() => null)]);
      setShare(detail.share);
      setBase(integrationBase(access, activeServer()?.baseUrl ?? ''));
      setError(null);
    } catch (e) {
      setError(describeConnectError(e));
    }
  }, [slug]);

  useEffect(() => {
    load();
  }, [load]);

  if (!share) {
    return (
      <View style={styles.root}>
        <PageHeader title={tr('share_embed')} onBack={navigation.goBack} background={t.grouped} />
        <EmptyState loading={!error} title={tr('common_load_failed')} hint={error ?? undefined} />
      </View>
    );
  }

  const code = shareEmbedCode(share, base);
  const origins = share.raw_config?.access?.allowed_origins ?? [];

  const copy = async () => {
    showToast(tr((await copyText(code)) ? 'share_code_copied' : 'access_copy_failed'));
  };

  const saveOrigins = async (next: string[]) => {
    try {
      // Re-read so edits made elsewhere since this page opened are kept.
      const fresh = (await getGuestShare(slug)).share;
      const config = {...(fresh.raw_config ?? {})};
      config.access = {...(config.access ?? {}), allowed_origins: Array.from(new Set(next))};
      setShare((await updateGuestShare(slug, config)).share);
    } catch (e) {
      throw new Error(describeShareError(e));
    }
  };

  const submitOrigin = async (text: string) => {
    const [origin] = parseShareOrigins(text);
    if (!origin || !editing) {
      return;
    }
    const next = [...origins];
    if (editing.index === undefined) {
      next.push(origin);
    } else {
      next[editing.index] = origin;
    }
    await saveOrigins(next);
    showToast(tr('common_saved'));
  };

  const removeOrigin = async (origin: string) => {
    try {
      await saveOrigins(origins.filter(o => o !== origin));
      setRemoving(null);
      showToast(tr('common_deleted'));
    } catch (e) {
      showToast(e instanceof Error ? e.message : String(e));
    }
  };

  return (
    <View style={styles.root}>
      <PageHeader
        title={tr('share_embed')}
        subtitle={share.name || share.slug}
        onBack={navigation.goBack}
        background={t.grouped}
      />
      <ScrollView contentContainerStyle={[styles.body, {paddingBottom: insets.bottom + 32}]}>
        <CardLabel
          action={
            code ? (
              <Pressable accessibilityRole="button" hitSlop={8} onPress={copy}>
                <Text style={styles.link}>{tr('common_copy')}</Text>
              </Pressable>
            ) : undefined
          }>
          {tr('share_embed_code')}
        </CardLabel>
        {code ? (
          <>
            <CodeBlock text={code} style={styles.code} />
            <Footnote>{tr('share_embed_desc')}</Footnote>
          </>
        ) : (
          <Footnote>{tr('share_no_link')}</Footnote>
        )}

        <CardLabel>{tr('share_origins')}</CardLabel>
        <SettingCard>
          {origins.map((o, i) => (
            <SettingRow
              key={o}
              title={o}
              mono
              chevron={false}
              onPress={() => setEditing({index: i})}
              action={
                <Pressable
                  accessibilityRole="button"
                  accessibilityLabel={trf('share_origin_remove_title', {o})}
                  hitSlop={10}
                  onPress={() => setRemoving(o)}
                  style={styles.remove}>
                  <Icon icon={faTrashCan} size={14} color={t.danger} />
                </Pressable>
              }
            />
          ))}
          <SettingRow icon={faPlus} title={tr('share_origin_add')} onPress={() => setEditing({})} last />
        </SettingCard>
        <Footnote>{tr('share_origins_hint')}</Footnote>
      </ScrollView>

      <FieldSheet
        visible={!!editing}
        title={tr(editing?.index === undefined ? 'share_origin_add' : 'share_origin_edit')}
        initial={editing?.index === undefined ? '' : origins[editing.index] ?? ''}
        placeholder="https://example.com"
        keyboardType="url"
        mono
        allowEmpty={false}
        onSubmit={submitOrigin}
        onClose={() => setEditing(null)}
      />
      <ConfirmSheet
        visible={!!removing}
        title={removing ? trf('share_origin_remove_title', {o: removing}) : ''}
        message={tr('share_origin_remove_message')}
        confirmLabel={tr('common_delete')}
        danger
        onConfirm={() => (removing ? removeOrigin(removing) : undefined)}
        onClose={() => setRemoving(null)}
      />
      <ToastHost bottom={insets.bottom + 28} />
    </View>
  );
}

const useStyles = makeStyles(t => ({
  root: {flex: 1, backgroundColor: t.grouped},
  body: {paddingTop: 8},
  link: {fontSize: 13, fontWeight: '500', color: t.accent},
  code: {marginHorizontal: 16, backgroundColor: t.card},
  remove: {paddingVertical: 8, paddingLeft: 12},
}));
