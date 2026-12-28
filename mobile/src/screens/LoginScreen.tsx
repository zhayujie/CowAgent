import {
  faCertificate,
  faChevronLeft,
  faCircleCheck,
  faDesktop,
  faKeyboard,
  faQrcode,
  faTrashCan,
} from '@fortawesome/free-solid-svg-icons';
import React, {useEffect, useRef, useState} from 'react';
import {
  ActivityIndicator,
  Animated,
  BackHandler,
  Image,
  Platform,
  Pressable,
  ScrollView,
  Text,
  TextInput,
  View,
} from 'react-native';
import {useSafeAreaInsets} from 'react-native-safe-area-context';
import {isPublicCleartext} from '../api/http';
import {addressCandidates, parsePairLink, type PairTarget} from '../api/pairing';
import logo from '../assets/logo-mark.png';
import {importCaCertificate, listCaCertificates, removeCaCertificate, type CaCert} from '../files/caCert';
import {Icon} from '../components/Icon';
import {usePairAction} from '../components/PairFlow';
import {QrScanner, qrScannerAvailable, qrScannerShowsBusy} from '../components/QrScanner';
import {ChoiceSheet, ConfirmSheet} from '../components/settings';
import {SHEET_DISMISS_MS} from '../components/Sheet';
import {tr, trf, useLangStore, type Lang} from '../i18n';
import {isLocalKernelAvailable, LOCAL_SERVER_ID} from '../kernel/localKernel';
import {hostOf} from '../components/ServerPicker';
import {activeServer, describeConnectError, savedToken, useServerStore, type ServerProfile} from '../store/serverStore';
import {radius} from '../theme/palette';
import {makeStyles, useTheme} from '../theme/theme';
import {AvoidKeyboard, useRevealFocused} from '../components/AvoidKeyboard';

type Step = 'welcome' | 'manual';
type Where = 'local' | 'remote';
type RemoteWay = 'scan' | 'manual';

/** Each language names itself, so a wrong pick can always be undone. */
const LANGS: {key: Lang; label: string}[] = [
  {key: 'zh', label: '中文'},
  {key: 'en', label: 'EN'},
];

/**
 * First screen whenever no server is signed in: run the built-in agent, or
 * connect a computer by scanning its pairing code or typing its address.
 */
export function LoginScreen() {
  const t = useTheme();
  const styles = useStyles();
  const insets = useSafeAreaInsets();
  const reveal = useRevealFocused();
  const lang = useLangStore(s => s.lang);
  const local = isLocalKernelAvailable();

  const [step, setStep] = useState<Step>('welcome');
  const [remoteOpen, setRemoteOpen] = useState(false);
  const [scanning, setScanning] = useState(false);
  // Signed out of a server, or its session ran out: start from its address.
  const [address, setAddress] = useState(() => {
    const server = activeServer();
    return server && !server.local ? server.baseUrl : '';
  });
  const [secret, setSecret] = useState('');
  const [focus, setFocus] = useState<'address' | 'secret' | null>(null);
  const [certs, setCerts] = useState<CaCert[]>([]);
  const [removingCert, setRemovingCert] = useState<string | null>(null);
  // Starting the built-in agent, which needs no form input.
  const [pending, setPending] = useState(false);
  // A server that stepped aside (e.g. another machine now at its address) says why, once.
  const [formError, setFormError] = useState<string | null>(() => useServerStore.getState().problem);

  const refreshCerts = React.useCallback(() => {
    listCaCertificates().then(setCerts).catch(() => {});
  }, []);

  useEffect(() => {
    refreshCerts();
  }, [refreshCerts]);

  const [flashName, setFlashName] = useState<string | null>(null);
  const flashAnim = useRef(new Animated.Value(0)).current;

  const addCert = async () => {
    const entry = await importCaCertificate();
    if (!entry) {
      return;
    }
    refreshCerts();
    // Highlight the row that was just added so the result of the pick is unmistakable.
    setFlashName(entry.name);
    flashAnim.stopAnimation();
    flashAnim.setValue(1);
    Animated.timing(flashAnim, {
      toValue: 0,
      duration: 1400,
      delay: 300,
      useNativeDriver: false,
    }).start(({finished}) => {
      if (finished) {
        setFlashName(null);
      }
    });
  };

  const dropCert = async (name: string) => {
    await removeCaCertificate(name);
    setRemovingCert(null);
    refreshCerts();
  };
  useEffect(() => {
    if (useServerStore.getState().problem) {
      useServerStore.setState({problem: null});
    }
  }, []);
  const pairing = usePairAction();
  const busy = pairing.busy || pending;
  const error = formError || pairing.error;

  const clearErrors = () => {
    setFormError(null);
    pairing.setError(null);
  };

  const openScanner = () => {
    clearErrors();
    if (qrScannerAvailable) {
      setScanning(true);
    } else {
      setStep('manual');
    }
  };

  const onScanned = async (target: PairTarget) => {
    if (!qrScannerShowsBusy) {
      setScanning(false);
    }
    // Signing in swaps the whole stack, unmounting this screen along with the scanner.
    await pairing.run(target);
    setScanning(false);
  };

  const toManual = () => {
    setScanning(false);
    clearErrors();
    // iOS can't push the next screen while the camera modal is still closing.
    setTimeout(() => setStep('manual'), scanning ? SHEET_DISMISS_MS : 0);
  };

  // Paired before and still holding a token: one tap away, with no code to scan.
  const servers = useServerStore(s => s.servers);
  const [saved, setSaved] = useState<ServerProfile[]>([]);
  useEffect(() => {
    let alive = true;
    const remotes = servers.filter(s => !s.local);
    Promise.all(remotes.map(s => savedToken(s.id).catch(() => null))).then(tokens => {
      if (alive) {
        setSaved(remotes.filter((_, i) => tokens[i]));
      }
    });
    return () => {
      alive = false;
    };
  }, [servers]);

  const start = async (id: string) => {
    setPending(true);
    clearErrors();
    try {
      await useServerStore.getState().switchTo(id);
    } catch (e) {
      setFormError(describeConnectError(e));
    } finally {
      setPending(false);
    }
  };

  const go = (target: Where) => {
    if (busy) {
      return;
    }
    if (target === 'local') {
      start(LOCAL_SERVER_ID);
      return;
    }
    clearErrors();
    if (qrScannerAvailable) {
      setRemoteOpen(true);
    } else {
      toManual();
    }
  };

  const onRemoteWay = (way: RemoteWay) => {
    setRemoteOpen(false);
    // The scanner is a modal too, and iOS can't open one while another closes.
    setTimeout(() => (way === 'scan' ? openScanner() : toManual()), SHEET_DISMISS_MS);
  };

  /** Returns whether there was somewhere to go, so the system back gesture otherwise leaves the app. */
  const back = (): boolean => {
    if (busy) {
      return true;
    }
    clearErrors();
    if (step === 'manual') {
      setStep('welcome');
      return true;
    }
    return false;
  };
  const backRef = useRef(back);
  backRef.current = back;
  useEffect(() => {
    const sub = BackHandler.addEventListener('hardwareBackPress', () => backRef.current());
    return () => sub.remove();
  }, []);

  const pastedLink = parsePairLink(address);
  const submitDisabled = busy || !address.trim() || (!secret.trim() && !pastedLink);
  const submit = async () => {
    if (submitDisabled) {
      return;
    }
    clearErrors();
    if (pastedLink) {
      await pairing.run(pastedLink);
      return;
    }
    await pairing.run({code: secret.trim(), urls: addressCandidates(address)});
  };

  const langSwitch = (
    <View style={styles.langs}>
      {LANGS.map(l => {
        const active = lang === l.key;
        return (
          <Pressable
            key={l.key}
            accessibilityRole="radio"
            accessibilityState={{selected: active}}
            onPress={() => useLangStore.getState().setLang(l.key)}
            style={[styles.lang, active && styles.langActive]}>
            <Text style={[styles.langText, active && styles.langTextActive]}>{l.label}</Text>
          </Pressable>
        );
      })}
    </View>
  );

  const errorBox = !!error && <Text style={styles.error}>{error}</Text>;

  return (
    <AvoidKeyboard style={styles.root}>
      <ScrollView
        {...reveal}
        contentContainerStyle={[styles.body, {paddingTop: insets.top + 12, paddingBottom: insets.bottom + 32}]}
        keyboardShouldPersistTaps="handled">
        <View style={styles.topBar}>
          {step === 'manual' ? (
            <Pressable
              accessibilityRole="button"
              accessibilityLabel={tr('common_back')}
              hitSlop={10}
              disabled={busy}
              onPress={back}
              style={styles.backButton}>
              <Icon icon={faChevronLeft} size={16} color={t.t2} />
            </Pressable>
          ) : (
            <View />
          )}
          {langSwitch}
        </View>

        {step === 'welcome' ? (
          <>
            <Image source={logo} style={styles.logo} />
            <Text style={styles.eyebrow}>COWAGENT</Text>
            <Text style={styles.title}>{tr('connect_welcome_title')}</Text>
            <Text style={styles.lead}>{local ? tr('connect_welcome_lead') : tr('connect_welcome_lead_remote')}</Text>

            {errorBox}

            {saved.length > 0 && <Text style={styles.label}>{tr('connect_saved')}</Text>}
            {saved.map(s => (
              <Pressable
                key={s.id}
                accessibilityRole="button"
                disabled={busy}
                onPress={() => start(s.id)}
                style={({pressed}) => [styles.saved, pressed && styles.savedPressed]}>
                <Icon icon={faDesktop} size={14} color={t.t2} />
                <View style={styles.savedText}>
                  <Text style={styles.savedName} numberOfLines={1}>
                    {s.name}
                  </Text>
                  <Text style={styles.savedHost} numberOfLines={1}>
                    {hostOf(s.baseUrl)}
                  </Text>
                </View>
                <Text style={styles.savedAction}>{tr('connect_again')}</Text>
              </Pressable>
            ))}

            <View style={styles.spacer} />
            <Pressable
              accessibilityRole="button"
              disabled={busy}
              onPress={() => go(local ? 'local' : 'remote')}
              style={({pressed}) => [styles.button, styles.nextButton, pressed && styles.buttonPressed]}>
              {pending || (!local && pairing.busy) ? (
                <ActivityIndicator color={t.onAccent} />
              ) : (
                <Text style={styles.buttonText}>{local ? tr('connect_start') : tr('connect_pc_title')}</Text>
              )}
            </Pressable>
            {local && (
              <Pressable
                accessibilityRole="button"
                hitSlop={8}
                disabled={busy}
                onPress={() => go('remote')}
                style={styles.remoteLink}>
                {pairing.busy ? (
                  <ActivityIndicator color={t.t3} />
                ) : (
                  <>
                    <Icon icon={faDesktop} size={13} color={t.t2} />
                    <Text style={styles.remoteLinkText}>{tr('connect_remote_link')}</Text>
                  </>
                )}
              </Pressable>
            )}
          </>
        ) : (
          <>
            <Text style={[styles.title, styles.titleManual]}>{tr('connect_manual_title')}</Text>
            <Text style={styles.lead}>{tr('connect_manual_lead')}</Text>

            <Text style={styles.label}>{tr('connect_address')}</Text>
            <TextInput
              style={[styles.input, focus === 'address' && styles.inputFocused]}
              value={address}
              onChangeText={setAddress}
              onFocus={() => setFocus('address')}
              onBlur={() => setFocus(null)}
              placeholder={tr('connect_address_placeholder')}
              placeholderTextColor={t.t4}
              selectionColor={t.accent}
              autoCapitalize="none"
              autoCorrect={false}
              keyboardType="url"
              returnKeyType="next"
            />
            {!pastedLink && addressCandidates(address).every(isPublicCleartext) && !!address.trim() && (
              <Text style={styles.warning}>{tr('login_cleartext_warning')}</Text>
            )}
            <Text style={styles.label}>{tr('connect_code')}</Text>
            <TextInput
              style={[styles.input, styles.codeInput, focus === 'secret' && styles.inputFocused]}
              value={secret}
              onChangeText={setSecret}
              onFocus={() => setFocus('secret')}
              onBlur={() => setFocus(null)}
              placeholder={tr('connect_code_placeholder')}
              placeholderTextColor={t.t4}
              selectionColor={t.accent}
              autoCapitalize="characters"
              autoCorrect={false}
              maxLength={12}
              returnKeyType="go"
              onSubmitEditing={submit}
            />
            {errorBox}
            <Pressable
              accessibilityRole="button"
              disabled={submitDisabled}
              onPress={submit}
              style={({pressed}) => [styles.button, submitDisabled && styles.buttonOff, pressed && styles.buttonPressed]}>
              {pairing.busy ? (
                <ActivityIndicator color={t.onAccent} />
              ) : (
                <Text style={[styles.buttonText, submitDisabled && styles.buttonTextOff]}>{tr('connect_submit')}</Text>
              )}
            </Pressable>
            <Text style={styles.footnote}>{tr('connect_code_footnote')}</Text>
            {Platform.OS === 'android' && (
              <View style={styles.caBox}>
                <Pressable
                  accessibilityRole="button"
                  disabled={busy}
                  onPress={addCert}
                  style={({pressed}) => [styles.caCert, pressed && styles.caCertPressed]}>
                  <Icon icon={faCertificate} size={13} color={t.accent} />
                  <Text style={styles.caCertText}>{tr('connect_ca_cert')}</Text>
                </Pressable>
                {certs.map(cert => (
                  <Animated.View
                    key={cert.name}
                    style={[
                      styles.caItem,
                      cert.name === flashName && {
                        backgroundColor: flashAnim.interpolate({
                          inputRange: [0, 1],
                          outputRange: [t.bg1, t.accentSoft],
                        }),
                        borderColor: flashAnim.interpolate({
                          inputRange: [0, 1],
                          outputRange: ['transparent', t.accent],
                        }),
                      },
                    ]}>
                    <Icon icon={faCircleCheck} size={14} color={t.green} />
                    <Text style={styles.caItemText} numberOfLines={1}>
                      {cert.name}
                    </Text>
                    <Text style={[styles.caItemDate, cert.expired && {color: t.danger}]}>
                      {cert.expired ? tr('access_ca_cert_expired') : cert.expires?.split(' ').slice(1, 4).join(' ')}
                    </Text>
                    <Pressable accessibilityRole="button" hitSlop={10} onPress={() => setRemovingCert(cert.name)}>
                      <Icon icon={faTrashCan} size={13} color={t.t3} />
                    </Pressable>
                  </Animated.View>
                ))}
              </View>
            )}
          </>
        )}
      </ScrollView>

      <ChoiceSheet<RemoteWay>
        visible={remoteOpen}
        title={tr('connect_pc_title')}
        options={[
          {key: 'scan', label: tr('connect_scan'), desc: tr('connect_scan_desc'), icon: faQrcode},
          {key: 'manual', label: tr('connect_manual'), desc: tr('connect_manual_desc'), icon: faKeyboard},
        ]}
        note={tr('connect_remote_note')}
        onSelect={onRemoteWay}
        onClose={() => setRemoteOpen(false)}
      />
      <ConfirmSheet
        visible={!!removingCert}
        title={removingCert ? trf('access_ca_cert_remove_title', {name: removingCert}) : ''}
        message={tr('access_ca_cert_remove_message')}
        confirmLabel={tr('access_ca_cert_remove')}
        danger
        onConfirm={() => (removingCert ? dropCert(removingCert) : undefined)}
        onClose={() => setRemovingCert(null)}
      />
      <QrScanner
        visible={scanning}
        onClose={() => setScanning(false)}
        onScanned={onScanned}
        onManual={toManual}
        busy={pairing.busy}
      />
    </AvoidKeyboard>
  );
}

const useStyles = makeStyles(t => ({
  root: {flex: 1, backgroundColor: t.bg0},
  body: {flexGrow: 1, paddingHorizontal: 24},
  topBar: {flexDirection: 'row', alignItems: 'center', justifyContent: 'space-between', marginBottom: 36, minHeight: 34},
  backButton: {width: 34, height: 34, borderRadius: 17, alignItems: 'center', justifyContent: 'center', backgroundColor: t.bg2},
  langs: {flexDirection: 'row', padding: 3, borderRadius: 999, backgroundColor: t.bg2},
  lang: {paddingHorizontal: 11, paddingVertical: 5, borderRadius: 999},
  langActive: {backgroundColor: t.isDark ? t.bg3 : t.bg0},
  langText: {fontSize: 12, color: t.t3, fontWeight: '500'},
  langTextActive: {color: t.t1, fontWeight: '600'},
  logo: {width: 48, height: 48, marginBottom: 24},
  eyebrow: {fontSize: 11, fontWeight: '600', letterSpacing: 1.8, color: t.accent, marginBottom: 10},
  title: {fontSize: 26, lineHeight: 34, fontWeight: '600', letterSpacing: -0.7, color: t.t1},
  titleManual: {marginTop: 4},
  lead: {fontSize: 14, lineHeight: 22, color: t.t2, marginTop: 8, marginBottom: 28},
  spacer: {flexGrow: 1, minHeight: 24},
  nextButton: {marginTop: 0},
  remoteLink: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 7,
    minHeight: 44,
    marginTop: 12,
  },
  remoteLinkText: {fontSize: 14, color: t.t2, fontWeight: '500'},
  saved: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
    minHeight: 56,
    marginBottom: 8,
    paddingHorizontal: 14,
    paddingVertical: 9,
    borderRadius: radius.md,
    backgroundColor: t.bg2,
  },
  savedPressed: {opacity: 0.6},
  savedText: {flex: 1, gap: 2},
  savedName: {fontSize: 15, color: t.t1, fontWeight: '500'},
  savedHost: {fontSize: 12, color: t.t3},
  savedAction: {fontSize: 14, color: t.accent, fontWeight: '600'},
  label: {fontSize: 12, color: t.t3, marginBottom: 8, marginTop: 4, letterSpacing: 0.2},
  input: {
    height: 48,
    marginBottom: 14,
    paddingHorizontal: 14,
    borderRadius: radius.md,
    borderWidth: 1,
    borderColor: t.line2,
    backgroundColor: t.bg2,
    color: t.t1,
    fontSize: 15,
  },
  codeInput: {fontSize: 18, letterSpacing: 3, fontWeight: '600'},
  inputFocused: {borderColor: t.accentLine},
  warning: {fontSize: 12, lineHeight: 18, color: t.danger, marginTop: -6, marginBottom: 12},
  error: {
    fontSize: 13,
    lineHeight: 19,
    color: t.danger,
    backgroundColor: t.dangerSoft,
    paddingHorizontal: 12,
    paddingVertical: 9,
    borderRadius: radius.sm,
    overflow: 'hidden',
    marginTop: 2,
    marginBottom: 14,
  },
  button: {
    height: 48,
    marginTop: 4,
    borderRadius: radius.md,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: t.green,
  },
  buttonOff: {backgroundColor: t.bg3},
  buttonPressed: {backgroundColor: t.greenDeep},
  buttonText: {fontSize: 16, fontWeight: '600', color: t.onAccent},
  buttonTextOff: {color: t.t3},
  footnote: {fontSize: 12, lineHeight: 18, color: t.t4, marginTop: 14},
  caBox: {marginTop: 16, gap: 8},
  caCert: {flexDirection: 'row', alignItems: 'center', alignSelf: 'center', gap: 6, paddingVertical: 6, paddingHorizontal: 10},
  caCertPressed: {opacity: 0.6},
  caCertText: {fontSize: 13, color: t.accent},
  caItem: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    paddingVertical: 10,
    paddingHorizontal: 12,
    borderRadius: radius.md,
    borderWidth: 1,
    borderColor: 'transparent',
    backgroundColor: t.bg1,
  },
  caItemText: {flex: 1, fontSize: 13, color: t.t1, fontWeight: '600'},
  caItemDate: {fontSize: 11, color: t.t4},
}));
