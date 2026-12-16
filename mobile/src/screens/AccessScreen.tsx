import {faCertificate, faCopy, faTrashCan} from '@fortawesome/free-solid-svg-icons';
import React, {useCallback, useEffect, useState} from 'react';
import {Platform, Pressable, RefreshControl, ScrollView, Text} from 'react-native';
import {savePublicUrl} from '../api/cowApi';
import {InfoRow, Section} from '../components/forms';
import {Icon} from '../components/Icon';
import {ConfirmSheet, FieldSheet} from '../components/settings';
import {showToast} from '../components/Toast';
import {caCertSupported, importCaCertificate, listCaCertificates, removeCaCertificate, type CaCert} from '../files/caCert';
import {tr, trf} from '../i18n';
import type {IntegrationsState} from '../protocol/resources';
import {activeServer} from '../store/serverStore';
import {makeStyles, useTheme} from '../theme/theme';
import {copyText} from '../utils/clipboard';
import {integrationBase} from '../utils/integrations';

const PUBLIC_URL_RE = /^https?:\/\/[^\s/?#]+(\/[^\s?#]*)?$/i;

/** Addresses and CA certs; also embedded as the Integrations › Settings tab. */
export function AccessPanel({
  state,
  onReload,
  refreshing,
  onRefresh,
  bottomPad,
}: {
  state: IntegrationsState;
  onReload: () => Promise<void>;
  refreshing?: boolean;
  onRefresh?: () => void;
  bottomPad?: number;
}) {
  const t = useTheme();
  const styles = useStyles();
  const [editing, setEditing] = useState(false);
  const [certs, setCerts] = useState<CaCert[]>([]);
  const [removing, setRemoving] = useState<string | null>(null);

  const refreshCerts = useCallback(async () => setCerts(await listCaCertificates()), []);

  useEffect(() => {
    refreshCerts();
  }, [refreshCerts]);

  const detected = integrationBase({public_url: '', lan_urls: state.lan_urls}, activeServer()?.baseUrl ?? '');

  const importCert = async () => {
    if (await importCaCertificate()) {
      refreshCerts();
    }
  };

  const removeCert = async (name: string) => {
    await removeCaCertificate(name);
    setRemoving(null);
    refreshCerts();
  };

  const savePublic = async (value: string) => {
    const url = value.replace(/\/+$/, '');
    if (url && !PUBLIC_URL_RE.test(url)) {
      throw new Error(tr('access_public_url_invalid'));
    }
    await savePublicUrl(url);
    await onReload();
    showToast(tr(url ? 'access_public_url_saved' : 'access_public_url_auto_restored'));
  };

  const copy = async (url: string) => {
    showToast(tr((await copyText(url)) ? 'common_copied' : 'access_copy_failed'));
  };

  return (
    <>
      <ScrollView
        contentContainerStyle={{paddingBottom: bottomPad ?? 32}}
        refreshControl={
          onRefresh ? (
            <RefreshControl refreshing={!!refreshing} onRefresh={onRefresh} tintColor={t.t3} colors={[t.green]} />
          ) : undefined
        }>
        <Section groupStyle={styles.card}>
          <InfoRow
            first
            title={tr('access_public_url')}
            value={state.public_url || detected}
            mono
            onPress={() => setEditing(true)}
          />
        </Section>

        {!!state.lan_urls.length && (
          <Section title={tr('access_lan_urls')} groupStyle={styles.card}>
            {state.lan_urls.map((url, i) => (
              <InfoRow
                key={url}
                first={i === 0}
                title={url}
                right={<Icon icon={faCopy} size={13} color={t.t3} />}
                onPress={() => copy(url)}
              />
            ))}
          </Section>
        )}

        {Platform.OS === 'android' && caCertSupported && (
          <Section
            title={tr('access_ca_cert')}
            action={<Text style={styles.certCount}>{certs.length ? `+${certs.length}` : ''}</Text>}
            footer={tr('access_ca_cert_footer')}
            groupStyle={styles.card}>
            {certs.map((cert, i) => (
              <InfoRow
                key={cert.name}
                first={i === 0}
                title={cert.name}
                hint={cert.expired ? tr('access_ca_cert_expired') : cert.subject}
                value={cert.expires?.split(' ').slice(1, 4).join(' ')}
                danger={cert.expired}
                right={
                  <Pressable
                    accessibilityRole="button"
                    accessibilityLabel={tr('access_ca_cert_remove')}
                    hitSlop={10}
                    onPress={() => setRemoving(cert.name)}
                    style={styles.certRemove}>
                    <Icon icon={faTrashCan} size={14} color={t.danger} />
                  </Pressable>
                }
              />
            ))}
            <InfoRow
              first={certs.length === 0}
              title={tr('access_ca_cert_add')}
              hint={certs.length ? undefined : tr('access_ca_cert_none')}
              right={<Icon icon={faCertificate} size={15} color={t.t2} />}
              onPress={importCert}
            />
          </Section>
        )}
      </ScrollView>

      <FieldSheet
        visible={editing}
        title={tr('access_public_url')}
        initial={state.public_url}
        placeholder={detected || 'https://cow.example.com'}
        hint={tr('access_public_url_footer')}
        keyboardType="url"
        mono
        onSubmit={savePublic}
        onClose={() => setEditing(false)}
      />
      <ConfirmSheet
        visible={!!removing}
        title={removing ? trf('access_ca_cert_remove_title', {name: removing}) : ''}
        message={tr('access_ca_cert_remove_message')}
        confirmLabel={tr('access_ca_cert_remove')}
        danger
        onConfirm={() => (removing ? removeCert(removing) : undefined)}
        onClose={() => setRemoving(null)}
      />
    </>
  );
}

const useStyles = makeStyles(t => ({
  card: {backgroundColor: t.bg0, borderColor: t.line2},
  certCount: {fontSize: 12, fontWeight: '600', color: t.t3},
  certRemove: {paddingVertical: 8, paddingLeft: 12},
}));
