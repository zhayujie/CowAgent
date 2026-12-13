import {faArrowUpRightFromSquare} from '@fortawesome/free-solid-svg-icons';
import React, {useEffect, useState} from 'react';
import {ActivityIndicator, Pressable, Text, View} from 'react-native';
import {getModels} from '../api/cowApi';
import {getLang, tr} from '../i18n';
import type {ProviderEntry} from '../protocol/resources';
import {radius} from '../theme/palette';
import {makeStyles, useTheme} from '../theme/theme';
import type {useCowAgentSignIn} from './CowAgentSignIn';
import {Icon} from './Icon';
import {labelText} from './ModelPicker';
import {MONO} from './settings';
import {Sheet} from './Sheet';
import {Chip} from './ui';

const PROVIDER_ID = 'cowagent';

type Presets = NonNullable<ProviderEntry['api_base_presets']>;

/** A base set on purpose (configured, or not the default) wins; otherwise the China site for Chinese, the global one (listed last) for the rest. */
function initialSite(provider: ProviderEntry | undefined, presets: Presets): string {
  const unset = !provider?.configured && (!provider?.api_base || provider.api_base === provider.api_base_default);
  if (!unset && provider?.api_base) {
    return provider.api_base;
  }
  return presets.length ? presets[getLang() === 'zh' ? 0 : presets.length - 1].value : '';
}

/** The CowAgent model service: pick the account's site, then approve in the browser. */
export function CowAgentServiceSheet({
  visible,
  login,
  onClose,
}: {
  visible: boolean;
  login: ReturnType<typeof useCowAgentSignIn>;
  onClose: () => void;
}) {
  const t = useTheme();
  const styles = useStyles();
  const [presets, setPresets] = useState<Presets>([]);
  const [site, setSite] = useState('');
  const {state, busy} = login;

  useEffect(() => {
    if (!visible) {
      return;
    }
    let live = true;
    getModels().then(
      models => {
        if (!live) {
          return;
        }
        const provider = models.providers.find(p => p.id === PROVIDER_ID);
        const list = provider?.api_base_presets ?? [];
        setPresets(list);
        setSite(initialSite(provider, list));
      },
      () => undefined,
    );
    return () => {
      live = false;
    };
  }, [visible]);

  return (
    <Sheet visible={visible} onClose={onClose} title={tr('connect_signin_entry')}>
      <View style={styles.body}>
        <Text style={styles.desc}>{tr('connect_signin_desc')}</Text>
        {presets.length > 1 && (
          <>
            <Text style={styles.label}>{tr('connect_signin_site')}</Text>
            <View style={styles.presets}>
              {presets.map(p => (
                <Chip
                  key={p.value}
                  label={labelText(p.label, p.value)}
                  active={p.value === site}
                  onPress={() => !busy && setSite(p.value)}
                />
              ))}
            </View>
          </>
        )}
        {state.phase === 'waiting' && state.user_code ? (
          <View style={styles.code}>
            <Text style={styles.codeHint}>{tr('connect_signin_waiting')}</Text>
            <Text style={styles.codeLine} selectable>
              {tr('connect_signin_code')} <Text style={styles.codeText}>{state.user_code}</Text>
            </Text>
            <View style={styles.codeActions}>
              <Pressable accessibilityRole="button" hitSlop={8} onPress={login.cancel}>
                <Text style={styles.linkMuted}>{tr('connect_signin_cancel')}</Text>
              </Pressable>
              <Pressable accessibilityRole="button" hitSlop={8} onPress={login.reopen}>
                <Text style={styles.link}>{tr('connect_signin_reopen')}</Text>
              </Pressable>
            </View>
          </View>
        ) : (
          <Pressable
            accessibilityRole="button"
            disabled={busy}
            onPress={() => login.start(site || undefined)}
            style={({pressed}) => [styles.start, pressed && styles.pressed]}>
            {busy ? (
              <ActivityIndicator color={t.onAccent} />
            ) : (
              <>
                <Icon icon={faArrowUpRightFromSquare} size={13} color={t.onAccent} />
                <Text style={styles.startText}>{tr('connect_signin_button')}</Text>
              </>
            )}
          </Pressable>
        )}
        {!!login.notice && <Text style={styles.notice}>{login.notice}</Text>}
      </View>
    </Sheet>
  );
}

const useStyles = makeStyles(t => ({
  body: {paddingHorizontal: 20, paddingBottom: 12, gap: 14},
  desc: {fontSize: 14, lineHeight: 21, color: t.t2},
  label: {fontSize: 12, color: t.t3, marginBottom: -6},
  presets: {flexDirection: 'row', flexWrap: 'wrap', gap: 8},
  pressed: {opacity: 0.6},
  start: {
    height: 46,
    flexDirection: 'row',
    gap: 8,
    borderRadius: radius.md,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: t.green,
  },
  startText: {fontSize: 15, fontWeight: '600', color: t.onAccent},
  code: {gap: 6, padding: 12, borderRadius: radius.md, backgroundColor: t.bg2},
  codeHint: {fontSize: 13, color: t.t2},
  codeLine: {fontSize: 12, color: t.t3},
  codeText: {fontFamily: MONO, letterSpacing: 1, color: t.t2},
  codeActions: {flexDirection: 'row', justifyContent: 'space-between', marginTop: 2},
  link: {fontSize: 13, color: t.accent},
  linkMuted: {fontSize: 13, color: t.t3},
  notice: {fontSize: 12, lineHeight: 18, color: t.danger},
}));
