import {faArrowUpRightFromSquare, faChevronDown} from '@fortawesome/free-solid-svg-icons';
import React, {useEffect, useState} from 'react';
import {ActivityIndicator, Pressable, ScrollView, StyleSheet, Text, TextInput, View} from 'react-native';
import {useSafeAreaInsets} from 'react-native-safe-area-context';
import {getModels, setChatModel, setProviderCredential} from '../api/cowApi';
import {getLang, tr, trf} from '../i18n';
import {openWebPage} from '../navigation/openWeb';
import type {ModelsState, ProviderEntry} from '../protocol/resources';
import {radius} from '../theme/palette';
import {makeStyles, useTheme} from '../theme/theme';
import {AvoidKeyboard, useRevealFocused} from './AvoidKeyboard';
import {CowAgentServicePanel} from './CowAgentServicePanel';
import {useCowAgentSignIn} from './CowAgentSignIn';
import {PickerSheet} from './forms';
import {Icon} from './Icon';
import {Logo} from './Logo';
import {labelText, modelsOf} from './ModelPicker';
import {PersonaFields, usePersonaForm} from './PersonaForm';
import {compactMask} from './ProviderSheet';
import {MONO} from './settings';
import {Chip} from './ui';

const TOTAL_STEPS = 2;
const COWAGENT_PROVIDER_ID = 'cowagent';
const CUSTOM_MODEL = '\u0000custom';

/** Chat providers set up with a key, the CowAgent model service first. */
const chatProviders = ({providers, capabilities}: ModelsState) =>
  providers
    .filter(p => !p.is_custom && !!p.api_key_field && (capabilities.chat?.providers?.includes(p.id) ?? true))
    .sort((a, b) => Number(b.id === COWAGENT_PROVIDER_ID) - Number(a.id === COWAGENT_PROVIDER_ID));

/** Same rule as the models page: a provider not set up yet starts on the preset for the UI language. */
function initialBase(p: ProviderEntry): string {
  const presets = p.api_base_presets ?? [];
  if (presets.length && !p.configured && (!p.api_base || p.api_base === p.api_base_default)) {
    return presets[getLang() === 'zh' ? 0 : presets.length - 1].value;
  }
  return p.api_base || '';
}

/**
 * First-run setup while chat has no usable model, as on the web console: pick
 * a provider (the CowAgent model service is preselected and signs in through
 * the browser), then an optional look at the assistant. Every step can be
 * skipped; the chat page's setup card stays.
 */
export function OnboardingGuide({agentId, onDone}: {agentId?: string; onDone: () => void}) {
  const t = useTheme();
  const styles = useStyles();
  const insets = useSafeAreaInsets();
  const reveal = useRevealFocused();
  const [step, setStep] = useState(1);
  const [providers, setProviders] = useState<ProviderEntry[] | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  // Step 1.
  const [providerId, setProviderId] = useState('');
  const [manualKey, setManualKey] = useState(false);
  const [apiKey, setApiKey] = useState('');
  const [apiBase, setApiBase] = useState('');
  const [model, setModel] = useState('');
  const [customModel, setCustomModel] = useState(false);
  const [picking, setPicking] = useState<'provider' | 'model' | null>(null);
  const options = providers ?? [];
  const provider = options.find(p => p.id === providerId);
  const models = provider ? modelsOf(provider) : [];
  const typedModel = customModel || (!!provider && !models.length);
  const presets = (provider?.api_base_field && provider.api_base_presets) || [];
  const keysUrl = presets.find(p => p.value === apiBase.trim())?.keys_url;
  // A CowAgent key saved before (e.g. in config.json) goes straight to the fields.
  const signIn = providerId === COWAGENT_PROVIDER_ID && !provider?.configured;
  const onSignIn = signIn && !manualKey;
  const fields = !!provider && !onSignIn;

  const fillProvider = (p: ProviderEntry | undefined) => {
    setApiKey('');
    setApiBase(p ? initialBase(p) : '');
    setModel(p ? modelsOf(p)[0]?.name ?? '' : '');
    setCustomModel(false);
    setError('');
  };

  const pickProvider = (id: string, list = options) => {
    setPicking(null);
    setProviderId(id);
    fillProvider(list.find(p => p.id === id));
  };

  const load = () =>
    getModels().then(state => {
      const list = chatProviders(state);
      setProviders(list);
      return list;
    });

  useEffect(() => {
    load().then(
      list => {
        const first = list.find(p => p.id === COWAGENT_PROVIDER_ID);
        if (first) {
          pickProvider(first.id, list);
        }
      },
      () => setProviders([]),
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Fresh provider data first, so going back to step 1 shows the saved key rather than the sign-in.
  const login = useCowAgentSignIn(
    () => {
      load().then(
        list => fillProvider(list.find(p => p.id === COWAGENT_PROVIDER_ID)),
        () => undefined,
      );
      setStep(2);
    },
    {inApp: true},
  );

  const pickModel = (value: string) => {
    setPicking(null);
    if (value === CUSTOM_MODEL) {
      setCustomModel(true);
      setModel('');
      return;
    }
    setCustomModel(false);
    setModel(value);
  };

  // Step 2.
  const persona = usePersonaForm(agentId);
  const [personaShown, setPersonaShown] = useState(false);
  useEffect(() => {
    if (step === 2 && !personaShown) {
      setPersonaShown(true);
      // The roster may have loaded since the form was made; start from the assistant's own name.
      persona.reset();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [step, personaShown]);

  const modelReady = fields && (!!apiKey.trim() || !!provider?.configured) && !!model.trim();
  const canNext = step === 2 || modelReady;
  const busy = saving || persona.saving;
  // On the CowAgent sign-in, the browser approval moves on by itself.
  const showNext = step === 2 || !onSignIn;

  const saveModel = async () => {
    if (!provider || !modelReady) {
      return;
    }
    setSaving(true);
    setError('');
    try {
      const key = apiKey.trim();
      const base = provider.api_base_field ? apiBase.trim() : '';
      if (key || base) {
        await setProviderCredential(provider.id, key, base || undefined);
      }
      await setChatModel(provider.id, model.trim());
      setStep(2);
    } catch (e) {
      setError((e instanceof Error && e.message) || tr('connect_guide_save_failed'));
    } finally {
      setSaving(false);
    }
  };

  const next = async () => {
    if (step === 1) {
      await saveModel();
      return;
    }
    if (await persona.save()) {
      onDone();
    }
  };

  // Leaving the sign-in also cancels one still waiting, as on the web console.
  const leaveSignIn = () => {
    if (login.busy) {
      login.cancel();
    }
  };

  const skip = () => {
    leaveSignIn();
    onDone();
  };

  const field = {
    placeholderTextColor: t.t4,
    selectionColor: t.accent,
    autoCapitalize: 'none' as const,
    autoCorrect: false,
  };

  return (
    <View style={[styles.root, {paddingTop: insets.top}]}>
      <View style={styles.top}>
        <View style={styles.dots}>
          {Array.from({length: TOTAL_STEPS}).map((_, i) => (
            <View key={i} style={[styles.dot, i + 1 === step && styles.dotOn, i + 1 < step && styles.dotDone]} />
          ))}
        </View>
      </View>

      <AvoidKeyboard style={styles.flex}>
        <ScrollView
          {...reveal}
          style={styles.flex}
          contentContainerStyle={styles.body}
          keyboardShouldPersistTaps="handled"
          bounces={false}>
          {step === 1 ? (
            <>
              <Logo size={48} />
              <Text style={styles.title}>{tr('connect_guide_title')}</Text>
              <Text style={styles.lead}>{tr('connect_guide_desc')}</Text>

              {providers === null ? (
                <ActivityIndicator color={t.t3} style={styles.loading} />
              ) : (
                <>
                  <Text style={styles.label}>{tr('connect_guide_provider')}</Text>
                  <Pressable
                    accessibilityRole="button"
                    onPress={() => setPicking('provider')}
                    style={({pressed}) => [styles.select, pressed && styles.pressed]}>
                    <Text style={[styles.selectText, !provider && styles.placeholder]} numberOfLines={1}>
                      {provider ? labelText(provider.label, provider.id) : tr('connect_guide_select_provider')}
                    </Text>
                    <Icon icon={faChevronDown} size={12} color={t.t3} />
                  </Pressable>

                  {onSignIn && (
                    <>
                      <View style={styles.card}>
                        <CowAgentServicePanel active login={login} />
                      </View>
                      <Pressable
                        accessibilityRole="button"
                        hitSlop={8}
                        onPress={() => {
                          leaveSignIn();
                          setManualKey(true);
                        }}
                        style={styles.switch}>
                        <Text style={styles.switchText}>{tr('connect_guide_manual')}</Text>
                      </Pressable>
                    </>
                  )}

                  {fields && (
                    <>
                      <Text style={styles.label}>{tr('connect_guide_apikey')}</Text>
                      <TextInput
                        {...field}
                        style={[styles.input, styles.mono]}
                        value={apiKey}
                        onChangeText={setApiKey}
                        placeholder={
                          provider.configured && provider.api_key_masked
                            ? compactMask(provider.api_key_masked)
                            : tr('connect_guide_apikey_placeholder')
                        }
                        secureTextEntry
                      />
                      {!!keysUrl && (
                        <Pressable
                          accessibilityRole="link"
                          hitSlop={6}
                          onPress={() => openWebPage(keysUrl)}
                          style={styles.keyLink}>
                          <Text style={styles.link}>{tr('connect_guide_key_link')}</Text>
                          <Icon icon={faArrowUpRightFromSquare} size={10} color={t.accent} />
                        </Pressable>
                      )}

                      {!!provider.api_base_field && (
                        <>
                          <Text style={styles.label}>{tr('connect_guide_apibase')}</Text>
                          {getLang() === 'zh' && presets.length > 1 && (
                            <View style={styles.chips}>
                              {presets.map(p => (
                                <Chip
                                  key={p.value}
                                  label={labelText(p.label, p.value)}
                                  active={p.value === apiBase.trim()}
                                  onPress={() => setApiBase(p.value)}
                                />
                              ))}
                            </View>
                          )}
                          <TextInput
                            {...field}
                            style={[styles.input, styles.mono]}
                            value={apiBase}
                            onChangeText={setApiBase}
                            placeholder={provider.api_base_default || provider.api_base_placeholder || ''}
                            keyboardType="url"
                          />
                        </>
                      )}

                      <Text style={styles.label}>{tr('connect_guide_model')}</Text>
                      {!!models.length && (
                        <Pressable
                          accessibilityRole="button"
                          onPress={() => setPicking('model')}
                          style={({pressed}) => [styles.select, pressed && styles.pressed]}>
                          <Text
                            style={[styles.selectText, !customModel && !model && styles.placeholder]}
                            numberOfLines={1}>
                            {customModel ? tr('connect_guide_custom_model') : model || tr('connect_guide_select_model')}
                          </Text>
                          <Icon icon={faChevronDown} size={12} color={t.t3} />
                        </Pressable>
                      )}
                      {typedModel && (
                        <TextInput
                          {...field}
                          style={[styles.input, styles.mono]}
                          value={model}
                          onChangeText={setModel}
                          placeholder={tr('connect_guide_custom_model_placeholder')}
                        />
                      )}

                      {signIn && manualKey && (
                        <Pressable
                          accessibilityRole="button"
                          hitSlop={8}
                          disabled={saving}
                          onPress={() => setManualKey(false)}
                          style={styles.switch}>
                          <Text style={styles.switchMuted}>
                            {tr('connect_signin_title')} <Text style={styles.link}>{tr('connect_signin_entry')}</Text>
                          </Text>
                        </Pressable>
                      )}
                    </>
                  )}
                </>
              )}
            </>
          ) : (
            <>
              <Text style={styles.title}>{tr('chat_persona_title')}</Text>
              <Text style={styles.lead}>{tr('chat_persona_desc')}</Text>
              <PersonaFields form={persona} />
            </>
          )}
          {!!error && <Text style={styles.error}>{error}</Text>}
        </ScrollView>

        <View style={[styles.footer, {paddingBottom: insets.bottom + 16}]}>
          <Text style={styles.stepText}>
            {trf('connect_guide_step', {n: String(step), total: String(TOTAL_STEPS)})}
          </Text>
          <View style={styles.actions}>
            {step === 2 && (
              <Pressable
                accessibilityRole="button"
                disabled={busy}
                onPress={() => setStep(1)}
                style={({pressed}) => [styles.secondary, pressed && styles.pressed]}>
                <Text style={styles.secondaryText}>{tr('connect_guide_back')}</Text>
              </Pressable>
            )}
            <Pressable
              accessibilityRole="button"
              disabled={busy}
              onPress={skip}
              style={({pressed}) => [styles.secondary, pressed && styles.pressed]}>
              <Text style={styles.secondaryText}>{tr('connect_guide_skip')}</Text>
            </Pressable>
            {showNext && (
              <Pressable
                accessibilityRole="button"
                disabled={!canNext || busy}
                onPress={next}
                style={({pressed}) => [
                  styles.primary,
                  (!canNext || busy) && styles.primaryOff,
                  pressed && styles.primaryPressed,
                ]}>
                {busy ? (
                  <ActivityIndicator color={t.onAccent} />
                ) : (
                  <Text style={[styles.primaryText, !canNext && styles.primaryTextOff]}>
                    {step === TOTAL_STEPS ? tr('connect_guide_finish') : tr('connect_guide_next')}
                  </Text>
                )}
              </Pressable>
            )}
          </View>
        </View>
      </AvoidKeyboard>

      <PickerSheet
        visible={picking === 'provider'}
        title={tr('connect_guide_provider')}
        options={options.map(p => ({value: p.id, label: labelText(p.label, p.id)}))}
        selected={providerId}
        onSelect={id => {
          leaveSignIn();
          setManualKey(false);
          pickProvider(id);
        }}
        onClose={() => setPicking(null)}
      />
      <PickerSheet
        visible={picking === 'model'}
        title={tr('connect_guide_model')}
        mono
        options={[
          ...models.map(m => ({value: m.name})),
          {value: CUSTOM_MODEL, label: tr('connect_guide_custom_model')},
        ]}
        selected={customModel ? CUSTOM_MODEL : model}
        onSelect={pickModel}
        onClose={() => setPicking(null)}
      />
    </View>
  );
}

const useStyles = makeStyles(t => ({
  root: {...StyleSheet.absoluteFillObject, backgroundColor: t.bg0},
  flex: {flex: 1},
  top: {height: 48, flexDirection: 'row', alignItems: 'center', justifyContent: 'center', paddingHorizontal: 24},
  dots: {flexDirection: 'row', gap: 6},
  dot: {width: 16, height: 6, borderRadius: 3, backgroundColor: t.bg3},
  dotOn: {width: 28, backgroundColor: t.green},
  dotDone: {backgroundColor: t.green, opacity: 0.5},
  body: {flexGrow: 1, paddingHorizontal: 24, paddingTop: 16, paddingBottom: 24},
  title: {fontSize: 26, lineHeight: 34, fontWeight: '600', letterSpacing: -0.7, color: t.t1, marginTop: 20},
  lead: {fontSize: 14, lineHeight: 22, color: t.t2, marginTop: 8, marginBottom: 24},
  loading: {marginTop: 24},
  card: {padding: 16, borderRadius: radius.lg, borderWidth: 1, borderColor: t.line1, backgroundColor: t.bg1},
  switch: {alignSelf: 'center', marginTop: 16},
  switchText: {fontSize: 14, color: t.t2, fontWeight: '500'},
  switchMuted: {fontSize: 13, color: t.t3, textAlign: 'center'},
  label: {fontSize: 12, color: t.t3, marginBottom: 8, letterSpacing: 0.2},
  select: {
    height: 48,
    marginBottom: 14,
    paddingHorizontal: 14,
    flexDirection: 'row',
    alignItems: 'center',
    gap: 10,
    borderRadius: radius.md,
    borderWidth: 1,
    borderColor: t.line2,
    backgroundColor: t.bg2,
  },
  selectText: {flex: 1, fontSize: 15, color: t.t1},
  placeholder: {color: t.t4},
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
  mono: {fontFamily: MONO, fontSize: 14},
  keyLink: {flexDirection: 'row', alignItems: 'center', gap: 5, alignSelf: 'flex-start', marginTop: -6, marginBottom: 14},
  link: {fontSize: 13, color: t.accent},
  chips: {flexDirection: 'row', flexWrap: 'wrap', gap: 8, marginBottom: 10},
  error: {fontSize: 13, lineHeight: 19, color: t.danger, marginTop: 8},
  footer: {paddingHorizontal: 24, paddingTop: 12, gap: 10, borderTopWidth: 1, borderTopColor: t.line1, backgroundColor: t.bg0},
  stepText: {fontSize: 12, color: t.t4, textAlign: 'center'},
  actions: {flexDirection: 'row', gap: 10},
  secondary: {
    flex: 1,
    height: 48,
    borderRadius: radius.md,
    alignItems: 'center',
    justifyContent: 'center',
    borderWidth: 1,
    borderColor: t.line2,
    backgroundColor: t.bg1,
  },
  secondaryText: {fontSize: 16, fontWeight: '600', color: t.t2},
  primary: {flex: 1.6, height: 48, borderRadius: radius.md, alignItems: 'center', justifyContent: 'center', backgroundColor: t.green},
  primaryOff: {backgroundColor: t.bg3},
  primaryPressed: {backgroundColor: t.greenDeep},
  primaryText: {fontSize: 16, fontWeight: '600', color: t.onAccent},
  primaryTextOff: {color: t.t3},
  pressed: {opacity: 0.7},
}));
