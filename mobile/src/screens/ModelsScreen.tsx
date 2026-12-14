import {
  faArrowUp,
  faCheck,
  faCode,
  faLayerGroup,
  faPen,
  faPlug,
  faPlus,
  faXmark,
} from '@fortawesome/free-solid-svg-icons';
import type {StackScreenProps} from '@react-navigation/stack';
import React, {useCallback, useMemo, useState} from 'react';
import {Pressable, RefreshControl, ScrollView, Text, View} from 'react-native';
import {useFocusEffect} from '@react-navigation/native';
import {useSafeAreaInsets} from 'react-native-safe-area-context';
import {deleteCustomProvider, getModels, setChatFallback, setChatModel} from '../api/cowApi';
import {Icon} from '../components/Icon';
import {labelText, ModelPicker, type ModelPick} from '../components/ModelPicker';
import {CustomProviderSheet, ProviderSheet} from '../components/ProviderSheet';
import {
  CardLabel,
  ConfirmSheet,
  SettingCard,
  SettingRow,
  Toggle,
} from '../components/settings';
import {SHEET_DISMISS_MS, Sheet} from '../components/Sheet';
import {showToast, ToastHost} from '../components/Toast';
import {EmptyState, PageHeader} from '../components/ui';
import {tr, trf} from '../i18n';
import type {RootStackParamList} from '../navigation/types';
import type {CapabilityKey, FallbackLink, ModelsState, ProviderEntry} from '../protocol/resources';
import {useConfigStore} from '../store/configStore';
import {describeConnectError} from '../store/serverStore';
import {makeStyles, useTheme} from '../theme/theme';
import {CAPABILITY_META, capabilitySummary, moveItem} from '../utils/capabilities';

type Props = StackScreenProps<RootStackParamList, 'Models'>;

const OTHER_CAPABILITIES: CapabilityKey[] = ['vision', 'image', 'asr', 'tts', 'embedding'];
const COWAGENT_PROVIDER_ID = 'cowagent';

function searchSummary(state: ModelsState): string {
  const search = state.capabilities.search;
  if (!search) {
    return '';
  }
  const configured = search.providers.filter(p => p.configured);
  if (!configured.length) {
    return tr('common_not_configured');
  }
  if (search.strategy === 'fixed') {
    const fixed = search.providers.find(p => p.id === (search.fixed_provider || search.current_provider));
    return fixed ? labelText(fixed.label, fixed.id) : tr('settings_search_fixed');
  }
  return trf('settings_search_auto_count', {n: configured.length});
}

const vendorName = (p: ProviderEntry) => p.custom_name || labelText(p.label, p.id);

/** Every vendor, set up or not: one that has a key is picked, one without is set up first. */
function VendorSheet({
  visible,
  vendors,
  selected,
  onPick,
  onEdit,
  onAddCustom,
  onClose,
}: {
  visible: boolean;
  vendors: ProviderEntry[];
  selected: string;
  onPick: (p: ProviderEntry) => void;
  onEdit: (p: ProviderEntry) => void;
  onAddCustom: () => void;
  onClose: () => void;
}) {
  const t = useTheme();
  const styles = useStyles();
  return (
    <Sheet visible={visible} onClose={onClose} title={tr('settings_chat_provider')}>
      <ScrollView style={styles.sheetScroll} keyboardShouldPersistTaps="handled">
        {vendors.map(p => {
          const custom = p.id.startsWith('custom:');
          const ready = p.configured || custom;
          const active = p.id === selected;
          return (
            <View key={p.id} style={styles.vendorRow}>
              <Pressable
                accessibilityRole="button"
                accessibilityState={{selected: active}}
                onPress={() => onPick(p)}
                style={({pressed}) => [styles.vendorMain, pressed && styles.pressed]}>
                <Icon icon={custom ? faCode : faPlug} size={13} color={ready ? t.t2 : t.t4} />
                <Text style={[styles.vendorName, active && styles.vendorActive]} numberOfLines={1}>
                  {vendorName(p)}
                </Text>
                {active ? (
                  <Icon icon={faCheck} size={13} color={t.accent} />
                ) : (
                  <Text style={[styles.vendorState, ready && styles.vendorReady]}>
                    {ready ? tr('settings_configured') : tr('common_not_configured')}
                  </Text>
                )}
              </Pressable>
              {ready && (
                <Pressable
                  accessibilityRole="button"
                  accessibilityLabel={`${tr('common_edit')} ${vendorName(p)}`}
                  hitSlop={6}
                  onPress={() => onEdit(p)}
                  style={({pressed}) => [styles.vendorEdit, pressed && styles.pressed]}>
                  <Icon icon={faPen} size={11} color={t.t3} />
                </Pressable>
              )}
            </View>
          );
        })}
        <Pressable
          accessibilityRole="button"
          onPress={onAddCustom}
          style={({pressed}) => [styles.vendorMain, styles.vendorAdd, pressed && styles.pressed]}>
          <Icon icon={faPlus} size={12} color={t.accent} />
          <Text style={styles.vendorAddText}>{tr('settings_add_custom_vendor')}</Text>
        </Pressable>
      </ScrollView>
    </Sheet>
  );
}

/**
 * Model setup in the order a newcomer needs it: a vendor key first, then the
 * model that chats, then everything optional.
 */
export function ModelsScreen({navigation}: Props) {
  const t = useTheme();
  const styles = useStyles();
  const insets = useSafeAreaInsets();
  const reloadConfig = useConfigStore(s => s.load);
  const [state, setState] = useState<ModelsState | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [picker, setPicker] = useState<'vendor' | 'model' | 'fallback' | null>(null);
  // The vendor whose models the model picker lists.
  const [chatVendor, setChatVendor] = useState('');
  const [fallbackOpen, setFallbackOpen] = useState(false);
  // Switched on before any model is in the chain: nothing to save until one is added.
  const [fallbackDraft, setFallbackDraft] = useState(false);
  const [editing, setEditing] = useState<ProviderEntry | null>(null);
  const [custom, setCustom] = useState<ProviderEntry | 'new' | null>(null);
  const [removing, setRemoving] = useState<ProviderEntry | null>(null);

  const load = useCallback(async () => {
    try {
      const next = await getModels();
      setState(next);
      setError(null);
      return next;
    } catch (e) {
      setError(describeConnectError(e));
      return null;
    }
  }, []);

  // Capability and search screens save on their own; pick that up on return.
  useFocusEffect(
    useCallback(() => {
      load();
    }, [load]),
  );

  const providers = useMemo(() => state?.providers ?? [], [state]);
  const byId = useMemo(() => new Map(providers.map(p => [p.id, p])), [providers]);

  if (!state) {
    return (
      <View style={styles.root}>
        <PageHeader title={tr('settings_models')} onBack={navigation.goBack} background={t.grouped} />
        <EmptyState loading={!error} title={tr('common_load_failed')} hint={error ?? undefined} />
      </View>
    );
  }

  const chat = state.capabilities.chat;
  const fallback = state.capabilities.chat_fallback;
  const primary: ModelPick = {provider: chat.current_provider, model: chat.current_model};
  const primaryProvider = byId.get(primary.provider);
  const providerName = (id: string) => {
    const p = byId.get(id);
    return p ? vendorName(p) : id;
  };
  // The CowAgent model service leads, as on the web console.
  const builtins = providers
    .filter(p => !p.is_custom && p.api_key_field)
    .sort((a, b) => Number(b.id === COWAGENT_PROVIDER_ID) - Number(a.id === COWAGENT_PROVIDER_ID));
  const customs = providers.filter(p => p.is_custom && p.id.startsWith('custom:'));
  const vendors = [...builtins, ...customs];
  const hasVendor = providers.some(p => p.configured);
  // The chosen model only answers once its vendor has a key.
  const chatReady = !!primary.model && !!primaryProvider?.configured;
  const vendorPick = byId.get(chatVendor);
  const capabilities = OTHER_CAPABILITIES.filter(key => state.capabilities[key]);
  const fallbackOn = fallback.enabled && fallback.chain.length > 0;
  const fallbackShown = fallbackOn || fallbackDraft;

  const refresh = async () => {
    setRefreshing(true);
    await load();
    setRefreshing(false);
  };

  const later = (fn: () => void) => setTimeout(fn, SHEET_DISMISS_MS);

  const openVendor = (p: ProviderEntry) => (p.id.startsWith('custom:') ? setCustom(p) : setEditing(p));

  const openModels = (id: string) => {
    setChatVendor(id);
    setPicker('model');
  };

  // A vendor without a key is set up first, then its models are offered.
  const pickVendor = (p: ProviderEntry) => {
    setPicker(null);
    if (p.configured || p.id.startsWith('custom:')) {
      later(() => openModels(p.id));
      return;
    }
    setChatVendor(p.id);
    later(() => setEditing(p));
  };

  const editVendor = (p: ProviderEntry) => {
    setPicker(null);
    setChatVendor('');
    later(() => openVendor(p));
  };

  const addCustom = () => {
    setPicker(null);
    later(() => setCustom('new'));
  };

  const openModelPicker = () => (chatReady ? openModels(primary.provider) : setPicker('vendor'));

  /** After a key is saved: go on to a model of the vendor just set up, or of any vendor while chat still can't answer. */
  const afterVendorSaved = async (message: string) => {
    const next = await load();
    reloadConfig().catch(() => undefined);
    const nextChat = next?.capabilities.chat;
    const nextProvider = next?.providers.find(p => p.id === nextChat?.current_provider);
    const chatOk = !!nextChat?.current_model && !!nextProvider?.configured;
    // The CowAgent quick setup points chat at itself already.
    if (chatVendor && !(chatOk && nextChat?.current_provider === chatVendor)) {
      later(() => setPicker('model'));
      return;
    }
    if (next && !chatOk) {
      showToast(tr('settings_pick_chat_model'));
      later(() => setPicker('vendor'));
      return;
    }
    showToast(message);
  };

  const pickChat = async (pick: ModelPick) => {
    setPicker(null);
    if (pick.provider === primary.provider && pick.model === primary.model) {
      return;
    }
    try {
      await setChatModel(pick.provider, pick.model);
      await load();
      reloadConfig().catch(() => undefined);
      showToast(trf('settings_model_switched', {model: pick.model}));
    } catch (e) {
      showToast(trf('settings_switch_failed', {error: describeConnectError(e)}));
    }
  };

  const saveChain = async (enabled: boolean, chain: FallbackLink[]) => {
    try {
      await setChatFallback(enabled && chain.length > 0, chain);
      await load();
    } catch (e) {
      showToast(trf('common_save_failed_detail', {error: describeConnectError(e)}));
    }
  };

  const toggleFallback = (on: boolean) => {
    setFallbackDraft(on && !fallback.chain.length);
    if (fallback.chain.length) {
      saveChain(on, fallback.chain);
    }
  };

  const removeLink = (i: number) => {
    const chain = fallback.chain.filter((_, j) => j !== i);
    // Taking out the last one leaves the switch on with room to add another.
    setFallbackDraft(!chain.length);
    saveChain(fallback.enabled, chain);
  };

  const closeFallback = () => {
    setFallbackOpen(false);
    setFallbackDraft(false);
  };

  // The model picker is a sheet of its own, so the fallback sheet steps aside for it.
  const addFallback = () => {
    if (!hasVendor) {
      setFallbackOpen(false);
      later(() => setPicker('vendor'));
      return;
    }
    setFallbackOpen(false);
    later(() => setPicker('fallback'));
  };

  const closeFallbackPicker = () => {
    setPicker(null);
    later(() => setFallbackOpen(true));
  };

  const removeCustom = async () => {
    const target = removing;
    if (!target?.custom_id) {
      return;
    }
    try {
      await deleteCustomProvider(target.custom_id);
      setRemoving(null);
      await load();
      showToast(tr('common_deleted'));
    } catch (e) {
      showToast(trf('common_delete_failed', {error: describeConnectError(e)}));
    }
  };


  return (
    <View style={styles.root}>
      <PageHeader title={tr('settings_models')} onBack={navigation.goBack} background={t.grouped} />
      <ScrollView
        contentContainerStyle={[styles.body, {paddingBottom: insets.bottom + 32}]}
        refreshControl={<RefreshControl refreshing={refreshing} onRefresh={refresh} tintColor={t.t3} colors={[t.green]} />}>
        <CardLabel
          first
          action={
            <Pressable
              accessibilityRole="button"
              hitSlop={8}
              onPress={() => setFallbackOpen(true)}
              style={({pressed}) => [styles.headLink, pressed && styles.pressed]}>
              <Icon icon={faLayerGroup} size={11} color={fallbackOn ? t.accent : t.t3} />
              <Text style={[styles.headLinkText, fallbackOn && styles.headLinkOn]}>
                {fallbackOn
                  ? trf('settings_fallback_count', {n: fallback.chain.length})
                  : tr('settings_fallback_models')}
              </Text>
            </Pressable>
          }>
          {tr('settings_chat_model')}
        </CardLabel>
        <SettingCard>
          <SettingRow
            title={tr('settings_chat_provider')}
            value={primary.provider && hasVendor ? providerName(primary.provider) : tr('settings_pending')}
            detail={hasVendor && !chatReady && !!primary.model ? tr('settings_chat_model_blocked') : undefined}
            onPress={() => setPicker('vendor')}
          />
          <SettingRow
            title={tr('settings_model')}
            value={chatReady ? primary.model : hasVendor ? tr('settings_unpicked') : tr('settings_pending')}
            onPress={openModelPicker}
            last
          />
        </SettingCard>

        {(capabilities.length > 0 || !!state.capabilities.search) && (
          <>
            <CardLabel>{tr('settings_other_capabilities')}</CardLabel>
            <SettingCard>
              {capabilities.map((key, i) => (
                <SettingRow
                  key={key}
                  title={CAPABILITY_META[key].title}
                  value={capabilitySummary(state, key)}
                  onPress={() => navigation.navigate('Capability', {key})}
                  last={i === capabilities.length - 1 && !state.capabilities.search}
                />
              ))}
              {!!state.capabilities.search && (
                <SettingRow
                  title={tr('settings_web_search')}
                  value={searchSummary(state)}
                  onPress={() => navigation.navigate('WebSearch')}
                  last
                />
              )}
            </SettingCard>
          </>
        )}
      </ScrollView>

      <Sheet visible={fallbackOpen} onClose={closeFallback} title={tr('settings_fallback_models')}>
        <View style={styles.fbToggle}>
          <Text style={styles.fbToggleText}>{tr('settings_fallback_auto')}</Text>
          <Toggle value={fallbackShown} label={tr('settings_fallback_auto')} onValueChange={toggleFallback} />
        </View>
        {fallbackShown && fallback.chain.map((item, i) => (
          <View key={`${item.provider}/${item.model}`} style={styles.fbRow}>
            <Text style={styles.fbIndex}>{i + 1}</Text>
            <View style={styles.fbText}>
              <Text style={styles.fbName} numberOfLines={1}>
                {item.model}
              </Text>
              <Text style={styles.fbMeta} numberOfLines={1}>
                {providerName(item.provider)}
              </Text>
            </View>
            {i > 0 && (
              <Pressable
                accessibilityRole="button"
                accessibilityLabel={tr('settings_move_up')}
                hitSlop={6}
                onPress={() => saveChain(fallback.enabled, moveItem(fallback.chain, i, -1))}
                style={styles.fbButton}>
                <Icon icon={faArrowUp} size={11} color={t.t3} />
              </Pressable>
            )}
            <Pressable
              accessibilityRole="button"
              accessibilityLabel={trf('settings_remove_what', {model: item.model})}
              hitSlop={6}
              onPress={() => removeLink(i)}
              style={styles.fbButton}>
              <Icon icon={faXmark} size={12} color={t.t3} />
            </Pressable>
          </View>
        ))}
        {fallbackShown && (
          <Pressable
            accessibilityRole="button"
            onPress={addFallback}
            style={({pressed}) => [styles.fbAdd, pressed && styles.pressed]}>
            <Icon icon={faPlus} size={12} color={t.accent} />
            <Text style={styles.fbAddText}>{tr('settings_add_fallback')}</Text>
          </Pressable>
        )}
      </Sheet>
      <VendorSheet
        visible={picker === 'vendor'}
        vendors={vendors}
        selected={chatReady ? primary.provider : ''}
        onPick={pickVendor}
        onEdit={editVendor}
        onAddCustom={addCustom}
        onClose={() => setPicker(null)}
      />
      <ModelPicker
        visible={picker === 'model'}
        title={vendorPick ? vendorName(vendorPick) : tr('settings_chat_model')}
        providers={vendorPick ? [vendorPick] : []}
        selected={primary}
        onSelect={pickChat}
        onClose={() => setPicker(null)}
      />
      <ModelPicker
        visible={picker === 'fallback'}
        title={tr('settings_add_fallback')}
        providers={providers}
        exclude={[primary, ...fallback.chain]}
        onSelect={pick => {
          saveChain(true, [...fallback.chain, pick]);
          setFallbackDraft(false);
          closeFallbackPicker();
        }}
        onClose={closeFallbackPicker}
      />
      <ProviderSheet
        provider={editing}
        onClose={() => {
          setEditing(null);
          setChatVendor('');
        }}
        onSaved={async () => {
          setEditing(null);
          await afterVendorSaved(tr('common_saved'));
        }}
        onCleared={async () => {
          setEditing(null);
          await load();
          reloadConfig().catch(() => undefined);
          showToast(tr('settings_key_cleared'));
        }}
      />
      <CustomProviderSheet
        target={custom}
        onClose={() => {
          setCustom(null);
          setChatVendor('');
        }}
        onSaved={async name => {
          setCustom(null);
          await afterVendorSaved(trf('settings_named_saved', {name}));
        }}
        onDelete={p => {
          setCustom(null);
          later(() => setRemoving(p));
        }}
      />
      <ConfirmSheet
        visible={!!removing}
        title={trf('settings_delete_what', {name: removing?.custom_name ?? tr('settings_custom_vendor')})}
        message={tr('settings_delete_vendor_msg')}
        confirmLabel={tr('common_delete')}
        danger
        onConfirm={removeCustom}
        onClose={() => setRemoving(null)}
      />
      <ToastHost bottom={insets.bottom + 28} />
    </View>
  );
}

const useStyles = makeStyles(t => ({
  root: {flex: 1, backgroundColor: t.grouped},
  body: {paddingTop: 8},
  pressed: {opacity: 0.6},
  headLink: {flexDirection: 'row', alignItems: 'center', gap: 5},
  headLinkText: {fontSize: 13, color: t.t3},
  headLinkOn: {color: t.accent, fontWeight: '500'},
  sheetScroll: {flexGrow: 0, flexShrink: 1},
  vendorRow: {flexDirection: 'row', alignItems: 'center'},
  vendorMain: {
    flex: 1,
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
    paddingHorizontal: 12,
    paddingVertical: 13,
    borderRadius: 10,
  },
  vendorName: {flex: 1, fontSize: 15, color: t.t1},
  vendorActive: {color: t.accent, fontWeight: '600'},
  vendorState: {fontSize: 12, color: t.t4},
  vendorReady: {color: t.t3},
  vendorEdit: {width: 32, height: 32, marginRight: 6, alignItems: 'center', justifyContent: 'center', borderRadius: 16},
  vendorAdd: {flex: 0, marginTop: 4},
  vendorAddText: {fontSize: 15, fontWeight: '500', color: t.accent},
  fbToggle: {flexDirection: 'row', alignItems: 'center', gap: 12, paddingHorizontal: 12, paddingVertical: 10},
  fbToggleText: {flex: 1, fontSize: 15, color: t.t1},
  fbRow: {flexDirection: 'row', alignItems: 'center', gap: 12, paddingHorizontal: 12, paddingVertical: 10},
  fbIndex: {
    width: 22,
    height: 22,
    borderRadius: 11,
    overflow: 'hidden',
    textAlign: 'center',
    lineHeight: 22,
    fontSize: 12,
    fontWeight: '600',
    color: t.t2,
    backgroundColor: t.bg2,
  },
  fbText: {flex: 1, minWidth: 0},
  fbName: {fontSize: 15, color: t.t1},
  fbMeta: {fontSize: 12, color: t.t3, marginTop: 2},
  fbButton: {width: 30, height: 30, alignItems: 'center', justifyContent: 'center', borderRadius: 15, backgroundColor: t.bg2},
  fbAdd: {flexDirection: 'row', alignItems: 'center', gap: 8, paddingHorizontal: 12, paddingVertical: 14},
  fbAddText: {fontSize: 15, fontWeight: '500', color: t.accent},
}));
