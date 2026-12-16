import {faArrowsRotate, faCircleInfo, faCopy} from '@fortawesome/free-solid-svg-icons';
import type {StackScreenProps} from '@react-navigation/stack';
import React, {useEffect, useRef, useState} from 'react';
import {ScrollView, Text, View} from 'react-native';
import {useSafeAreaInsets} from 'react-native-safe-area-context';
import {getIntegrations} from '../api/cowApi';
import {http} from '../api/http';
import {CardLabel, ChoiceSheet, CodeBlock, ConfirmSheet, Footnote, SettingCard, SettingRow, SwitchRow} from '../components/settings';
import {Sheet} from '../components/Sheet';
import {showToast, ToastHost} from '../components/Toast';
import {EmptyState, IconButton, PageHeader} from '../components/ui';
import {getLang, tr, trf, type MessageKey} from '../i18n';
import {openWebPage} from '../navigation/openWeb';
import type {RootStackParamList} from '../navigation/types';
import type {IntegrationsState} from '../protocol/resources';
import {useConfigStore} from '../store/configStore';
import {describeConnectError} from '../store/serverStore';
import {makeStyles, useTheme} from '../theme/theme';
import {copyText} from '../utils/clipboard';
import {integrationBase} from '../utils/integrations';

type Props = StackScreenProps<RootStackParamList, 'ExternalApi'>;

type Lang = 'curl' | 'python' | 'node';
const LANGS: {key: Lang; label: string}[] = [
  {key: 'curl', label: 'cURL'},
  {key: 'python', label: 'Python'},
  {key: 'node', label: 'Node.js'},
];

type Action = 'enable' | 'disable' | 'regenerate';
const CONFIRM: Record<Action, {title: MessageKey; message: MessageKey; ok: MessageKey; danger: boolean}> = {
  enable: {title: 'extapi_enable', message: 'extapi_enable_confirm', ok: 'extapi_enable_ok', danger: false},
  disable: {title: 'extapi_disable', message: 'extapi_disable_confirm', ok: 'extapi_disable_ok', danger: true},
  regenerate: {title: 'extapi_regenerate', message: 'extapi_regenerate_confirm', ok: 'extapi_regenerate', danger: true},
};

const mask = (key: string) => (key ? `${key.slice(0, 7)}********${key.slice(-4)}` : '');

const docsUrl = () =>
  `${getLang() === 'zh' ? 'https://docs.cowagent.ai/zh' : 'https://docs.cowagent.ai'}/channels/chat-api`;

/** Same snippets as the console's chat API card. */
function example(lang: Lang, base: string, key: string): string {
  if (lang === 'python') {
    return [
      'import requests',
      '',
      'resp = requests.post(',
      `    "${base}/chat/completions",`,
      `    headers={"Authorization": "Bearer ${key}"},`,
      '    json={"messages": [{"role": "user", "content": "Hello"}]},',
      ')',
      'print(resp.json()["choices"][0]["message"]["content"])',
    ].join('\n');
  }
  if (lang === 'node') {
    return [
      `const resp = await fetch("${base}/chat/completions", {`,
      '  method: "POST",',
      `  headers: { "Authorization": "Bearer ${key}", "Content-Type": "application/json" },`,
      '  body: JSON.stringify({ messages: [{ role: "user", content: "Hello" }] }),',
      '});',
      'const data = await resp.json();',
      'console.log(data.choices[0].message.content);',
    ].join('\n');
  }
  return [
    `curl ${base}/chat/completions \\`,
    `  -H "Authorization: Bearer ${key}" \\`,
    '  -H "Content-Type: application/json" \\',
    `  -d '{"messages": [{"role": "user", "content": "Hello"}]}'`,
  ].join('\n');
}

export function ExternalApiScreen({navigation}: Props) {
  const t = useTheme();
  const styles = useStyles();
  const insets = useSafeAreaInsets();
  const state = useConfigStore(s => s.externalApi);
  const error = useConfigStore(s => s.error);
  const load = useConfigStore(s => s.load);
  const setExternalApi = useConfigStore(s => s.setExternalApi);
  const [lang, setLang] = useState<Lang>('curl');
  const [langSheet, setLangSheet] = useState(false);
  const [confirm, setConfirm] = useState<Action | null>(null);
  const [infoSheet, setInfoSheet] = useState(false);
  // Keeps the sheet's text while it slides away.
  const shown = useRef<Action>('enable');
  if (confirm) {
    shown.current = confirm;
  }
  const [access, setAccess] = useState<IntegrationsState | null>(null);

  useEffect(() => {
    load().catch(() => undefined);
    getIntegrations().then(setAccess, () => undefined);
  }, [load]);

  if (!state) {
    return (
      <View style={styles.root}>
        <PageHeader title={tr('extapi_title')} onBack={navigation.goBack} background={t.grouped} />
        <EmptyState loading={!error} title={tr('common_load_failed')} hint={error ?? undefined} />
      </View>
    );
  }

  const base = `${integrationBase(access, http.getBaseUrl())}/v1`;
  const key = state.api_key;
  const sheet = CONFIRM[shown.current];
  const langLabel = LANGS.find(l => l.key === lang)?.label ?? LANGS[0].label;

  const copy = async (text: string, what: string) => {
    showToast((await copyText(text)) ? trf('common_copied_what', {what}) : tr('extapi_copy_unsupported'));
  };

  const run = async (action: Action) => {
    try {
      await setExternalApi(action);
      if (action === 'regenerate') {
        showToast(tr('extapi_regenerated'));
      }
    } catch (e) {
      showToast(trf('extapi_action_failed', {error: describeConnectError(e)}));
    } finally {
      setConfirm(null);
    }
  };

  const docsLink = (
    <Text style={styles.docs} onPress={() => openWebPage(docsUrl())}>
      {tr('extapi_docs')}
    </Text>
  );

  return (
    <View style={styles.root}>
      <PageHeader title={tr('extapi_title')} onBack={navigation.goBack} background={t.grouped} />
      <ScrollView contentContainerStyle={[styles.body, {paddingBottom: insets.bottom + 32}]}>
        <SettingCard>
          <SwitchRow
            title={tr('extapi_title')}
            detail={tr('extapi_desc')}
            value={state.enabled}
            onValueChange={on => setConfirm(on ? 'enable' : 'disable')}
            last
          />
        </SettingCard>

        {!state.enabled || !key ? (
          <Footnote>
            {tr('extapi_off_hint')} {docsLink}
          </Footnote>
        ) : (
          <>
            <CardLabel>{tr('extapi_base_url')}</CardLabel>
            <SettingCard>
              <SettingRow
                title={base}
                mono
                chevron={false}
                action={
                  <IconButton icon={faCopy} label={tr('common_copy')} size={14} onPress={() => copy(base, tr('extapi_base_url'))} />
                }
                last
              />
            </SettingCard>

            <CardLabel>API Key</CardLabel>
            <SettingCard>
              <SettingRow
                title={mask(key)}
                mono
                chevron={false}
                action={
                  <View style={styles.keyActions}>
                    <IconButton
                      icon={faArrowsRotate}
                      label={tr('extapi_regenerate')}
                      size={14}
                      onPress={() => setConfirm('regenerate')}
                    />
                    <IconButton icon={faCopy} label={tr('common_copy')} size={14} onPress={() => copy(key, 'API Key')} />
                  </View>
                }
                last
              />
            </SettingCard>

            <View style={styles.exampleHead}>
              <Text style={styles.exampleTitle}>{tr('extapi_example')}</Text>
              <IconButton
                icon={faCircleInfo}
                label={tr('extapi_example_hint')}
                size={14}
                onPress={() => setInfoSheet(true)}
              />
            </View>
            <SettingCard>
              <SettingRow title={tr('extapi_lang')} value={langLabel} onPress={() => setLangSheet(true)} last />
            </SettingCard>
            <View style={styles.codeWrap}>
              <CodeBlock text={example(lang, base, mask(key))} style={styles.code} />
              <View style={styles.codeCopy}>
                <IconButton
                  icon={faCopy}
                  label={tr('common_copy')}
                  size={14}
                  onPress={() => copy(example(lang, base, key), tr('extapi_example'))}
                />
              </View>
            </View>
            <Footnote>{docsLink}</Footnote>
          </>
        )}
      </ScrollView>

      <ChoiceSheet
        visible={langSheet}
        title={tr('extapi_lang')}
        options={LANGS.map(l => ({key: l.key, label: l.label}))}
        selected={lang}
        onSelect={k => {
          setLang(k);
          setLangSheet(false);
        }}
        onClose={() => setLangSheet(false)}
      />

      <Sheet visible={infoSheet} onClose={() => setInfoSheet(false)} title={tr('extapi_example')}>
        <Text style={styles.sheetTip}>{tr('extapi_example_hint')}</Text>
      </Sheet>

      <ConfirmSheet
        visible={!!confirm}
        title={tr(sheet.title)}
        message={tr(sheet.message)}
        confirmLabel={tr(sheet.ok)}
        danger={sheet.danger}
        onConfirm={() => run(shown.current)}
        onClose={() => setConfirm(null)}
      />
      <ToastHost bottom={insets.bottom + 28} />
    </View>
  );
}

const useStyles = makeStyles(t => ({
  root: {flex: 1, backgroundColor: t.grouped},
  body: {paddingTop: 8},
  keyActions: {flexDirection: 'row', alignItems: 'center', gap: 2},
  exampleHead: {flexDirection: 'row', alignItems: 'center', gap: 4, paddingHorizontal: 22, marginTop: 28, marginBottom: 10},
  exampleTitle: {fontSize: 16, fontWeight: '600', letterSpacing: -0.2, color: t.t1},
  codeWrap: {position: 'relative'},
  codeCopy: {position: 'absolute', top: 16, right: 22},
  sheetTip: {fontSize: 14, lineHeight: 21, color: t.t2, paddingHorizontal: 12, paddingBottom: 14},
  docs: {fontWeight: '500', color: t.accent},
  code: {marginHorizontal: 16, marginTop: 10, backgroundColor: t.card},
}));
