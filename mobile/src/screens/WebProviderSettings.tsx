import React, {useState} from 'react';
import {RefreshControl, ScrollView, Text, View} from 'react-native';
import {useSafeAreaInsets} from 'react-native-safe-area-context';
import {changeWebAccount, setSearchStrategy} from '../api/cowApi';
import {InfoRow, InputRow, OptionRow, PickerSheet, Section} from '../components/forms';
import {labelText} from '../components/ModelPicker';
import {compactMask} from '../components/ProviderSheet';
import {ActionButton, StatusTag, Toggle} from '../components/settings';
import {Sheet} from '../components/Sheet';
import {showToast, ToastHost} from '../components/Toast';
import {Chip, PageHeader} from '../components/ui';
import {tr, trf} from '../i18n';
import type {
  SearchCapability, SearchProviderMeta, WebAccountAction, WebCapability, WebProviderTemplate, WebProviderValue,
} from '../protocol/resources';
import {describeConnectError} from '../store/serverStore';
import {makeStyles, useTheme} from '../theme/theme';
import {searchHelp} from '../utils/capabilities';

export function WebProviderSettings({capability, state, onChanged, onBack}: {
  capability: WebCapability;
  state: SearchCapability;
  onChanged: () => Promise<void>;
  onBack: () => void;
}) {
  const theme = useTheme();
  const styles = useStyles();
  const insets = useSafeAreaInsets();
  const [refreshing, setRefreshing] = useState(false);
  const [savingStrategy, setSavingStrategy] = useState(false);
  const [pickingVendor, setPickingVendor] = useState(false);
  const [editor, setEditor] = useState<{provider: WebProviderTemplate; account?: SearchProviderMeta} | null>(null);
  const configured = state.providers.filter(p => p.configured);
  const visible = state.providers.filter(p => p.configured || p.disabled || p.custom_account);
  const current = state.providers.find(p => p.id === state.current_provider);
  const fixed = state.strategy === 'fixed';
  const fetch = capability === 'fetch';
  const catalog = state.catalog || [];

  const saveStrategy = async (strategy: 'auto' | 'fixed', provider?: string) => {
    if (savingStrategy) {
      return;
    }
    if (strategy === 'fixed' && !provider) {
      showToast(tr('settings_search_need_vendor'));
      return;
    }
    setSavingStrategy(true);
    try {
      await setSearchStrategy(strategy, provider, capability);
      await onChanged();
      showToast(tr('common_saved'));
    } catch (error) {
      showToast(trf('common_save_failed_detail', {error: describeConnectError(error)}));
    } finally {
      setSavingStrategy(false);
    }
  };

  return (
    <View style={styles.root}>
      <PageHeader title={tr(fetch ? 'settings_web_fetch' : 'settings_web_search')}
        subtitle={tr(fetch ? 'settings_fetch_subtitle' : 'settings_search_subtitle')} onBack={onBack} />
      <ScrollView contentContainerStyle={{paddingBottom: insets.bottom + 32}}
        refreshControl={<RefreshControl refreshing={refreshing} tintColor={theme.t3} colors={[theme.green]} onRefresh={async () => {
          setRefreshing(true);
          await onChanged();
          setRefreshing(false);
        }} />}>
        <Section title={tr('settings_strategy')}>
          <OptionRow first title={tr('settings_auto')}
            hint={tr(fetch ? 'settings_web_fetch_auto_hint' : 'settings_web_search_auto_hint')}
            selected={!fixed} onPress={() => fixed && saveStrategy('auto')} />
          <OptionRow title={tr('settings_search_fixed')} hint={tr('settings_web_fixed_hint')}
            selected={fixed} onPress={() => !fixed && saveStrategy('fixed', current?.id || configured[0]?.id)} />
        </Section>
        {fixed && configured.length > 0 && (
          <Section title={tr('settings_search_used_vendor')}>
            {configured.map((p, index) => (
              <OptionRow key={p.id} first={index === 0} title={labelText(p.label, p.id)}
                selected={state.fixed_provider === p.id}
                onPress={() => state.fixed_provider !== p.id && saveStrategy('fixed', p.id)} />
            ))}
          </Section>
        )}
        <Section title={tr('settings_web_accounts')}>
          {visible.map((p, index) => (
            <InfoRow key={p.id} first={index === 0} title={labelText(p.label, p.id)}
              hint={p.anonymous ? tr('settings_anonymous_mode') : [
                p.vendor === 'tavily' ? p.options?.[fetch ? 'extract_depth' : 'search_depth'] || 'basic' : '',
                p.url_masked || (p.api_key_masked ? compactMask(p.api_key_masked) : ''),
              ].filter(Boolean).join(' · ')}
              right={<StatusTag label={tr(p.disabled ? 'settings_web_disabled' : p.configured ? 'settings_configured' : 'common_not_configured')} on={p.configured} />}
              onPress={() => setEditor({provider: p, account: p})} />
          ))}
          <InfoRow first={visible.length === 0} title={tr('settings_web_add_account')} onPress={() => setPickingVendor(true)} />
        </Section>
      </ScrollView>
      <PickerSheet visible={pickingVendor} title={tr('settings_web_add_account')}
        options={catalog.map(p => ({value: p.id, label: labelText(p.label, p.id)}))}
        onClose={() => setPickingVendor(false)} onSelect={id => {
          setPickingVendor(false);
          const provider = catalog.find(p => p.id === id);
          if (provider) {
            setEditor({provider});
          }
        }} />
      {editor && <WebAccountSheet capability={capability} {...editor} onClose={() => setEditor(null)} onChanged={onChanged} />}
      <ToastHost bottom={insets.bottom + 28} />
    </View>
  );
}

function WebAccountSheet({capability, provider, account, onClose, onChanged}: {
  capability: WebCapability;
  provider: WebProviderTemplate;
  account?: SearchProviderMeta;
  onClose: () => void;
  onChanged: () => Promise<void>;
}) {
  const styles = useStyles();
  const [name, setName] = useState(typeof account?.label === 'string' ? account.label : '');
  const [key, setKey] = useState('');
  const [base, setBase] = useState(account?.api_base || '');
  const [url, setUrl] = useState(account?.url_masked || '');
  const [anonymous, setAnonymous] = useState(!!account?.anonymous);
  const [options, setOptions] = useState<Record<string, string>>(() => Object.fromEntries(
    Object.entries(account?.options || {}).map(([field, value]) =>
      [field, Array.isArray(value) ? value.join(', ') : String(value)]),
  ));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [confirmDelete, setConfirmDelete] = useState(false);

  const write = async (action: WebAccountAction) => {
    if (busy) {
      return;
    }
    setBusy(true);
    setError('');
    try {
      await changeWebAccount(capability, action);
      await onChanged();
      onClose();
      showToast(tr('common_saved'));
    } catch (failure) {
      setError(describeConnectError(failure));
      setBusy(false);
    }
  };
  const save = () => {
    const values: Record<string, WebProviderValue> = {};
    for (const field of provider.fields || []) {
      const raw = options[field.key]?.trim();
      if (!raw) {
        continue;
      }
      if (field.type === 'boolean') {
        values[field.key] = raw === 'true';
      } else if (field.type === 'integer') {
        values[field.key] = Number(raw);
      } else if (field.type === 'list') {
        values[field.key] = raw.split(/[,，]/).map(item => item.trim()).filter(Boolean);
      } else {
        values[field.key] = raw;
      }
    }
    void write({
      action: 'set_web_account', vendor: provider.vendor, id: account?.id, name: name.trim(), options: values,
      api_key: key.trim() || undefined, api_base: provider.allows_api_base ? base.trim() : undefined,
      url: provider.needs_url && url.trim() !== (account?.url_masked || '') ? url.trim() : undefined,
      anonymous: provider.allows_anonymous ? anonymous : undefined,
    });
  };

  const keyMissing = provider.needs_key && !provider.api_key_masked && !key.trim() && !anonymous;
  const urlMissing = provider.needs_url && !account?.configured && !account?.disabled && !url.trim();
  const help = capability === 'search' && provider.needs_key ? searchHelp(provider.vendor || provider.id) : '';
  return (
    <Sheet visible title={labelText(provider.label, provider.id)} onClose={() => { if (!busy) { onClose(); } }}>
      <ScrollView style={styles.editor} keyboardShouldPersistTaps="handled">
        {!!help && <Text style={styles.hint}>{help}</Text>}
        <Section>
          <InputRow first label={tr('settings_web_display_name')} placeholder={tr('settings_web_name_hint')}
            value={name} maxLength={80} onChangeText={setName} />
          {provider.needs_url && <InputRow label={trf('settings_instance_url_title', {name: labelText(provider.label, provider.id)})}
            value={url} onChangeText={setUrl} keyboardType="url" />}
          {provider.allows_api_base && <InputRow label={tr('settings_api_base')} value={base} onChangeText={setBase} keyboardType="url" />}
          {provider.needs_key && <InputRow label="API Key" value={key} onChangeText={setKey} secure mono
            placeholder={provider.api_key_masked ? compactMask(provider.api_key_masked) : tr('settings_paste_api_key')} />}
          {provider.allows_anonymous && <InfoRow title={tr('settings_anonymous_mode')}
            right={<Toggle value={anonymous} label={tr('settings_anonymous_mode')} onValueChange={setAnonymous} />} />}
        </Section>
        {!!provider.fields?.length && <Section title={tr('settings_web_parameters')}>
          {provider.fields.map((field, index) => {
            const label = labelText(field.label, field.key);
            const value = options[field.key] || '';
            const update = (next: string) => setOptions(current => ({...current, [field.key]: next}));
            if (field.type !== 'select' && field.type !== 'boolean') {
              return <InputRow first={index === 0} key={field.key} label={label} value={value} onChangeText={update}
                keyboardType={field.type === 'integer' ? 'number-pad' : 'default'}
                placeholder={field.type === 'list' ? 'example.com, example.org' : undefined} />;
            }
            const choices = [
              {value: '', label: labelText(field.choice_labels?.[''], tr('settings_web_default'))},
              ...(field.type === 'boolean'
                ? [{value: 'true', label: tr('settings_web_enable')}, {value: 'false', label: tr('settings_web_disable')}]
                : (field.choices || []).map(choice => ({
                  value: choice, label: labelText(field.choice_labels?.[choice], choice),
                }))),
            ];
            return <View key={field.key} style={[styles.choices, index !== 0 && styles.divider]}>
              <Text style={styles.fieldLabel}>{label}</Text>
              <View style={styles.chips}>
                {choices.map(choice => <Chip key={choice.value} label={choice.label}
                  active={value === choice.value} onPress={() => update(choice.value)} />)}
              </View>
            </View>;
          })}
        </Section>}
        {!!error && <Text accessibilityRole="alert" style={styles.error}>{error}</Text>}
        <View style={styles.actions}>
          <ActionButton label={tr('common_save')} tone="primary" loading={busy}
            disabled={!!keyMissing || !!urlMissing} onPress={save} />
          {account && account.id !== 'direct' && <ActionButton
            label={tr(account.disabled ? 'settings_web_enable' : 'settings_web_disable')} disabled={busy}
            onPress={() => write({action: 'set_web_account_enabled', id: account.id, enabled: !!account.disabled})} />}
          {account?.custom_account && <ActionButton
            label={tr(confirmDelete ? 'settings_web_confirm_delete' : 'settings_web_delete')} tone="danger" disabled={busy}
            onPress={() => {
              if (confirmDelete) {
                void write({action: 'delete_web_account', id: account.id});
              } else {
                setConfirmDelete(true);
              }
            }} />}
        </View>
      </ScrollView>
    </Sheet>
  );
}

const useStyles = makeStyles(t => ({
  root: {flex: 1, backgroundColor: t.bg0},
  editor: {flexGrow: 0, flexShrink: 1},
  hint: {fontSize: 12, color: t.t3, paddingHorizontal: 16, paddingTop: 8},
  error: {fontSize: 13, color: t.danger, paddingHorizontal: 16, paddingTop: 12},
  actions: {padding: 16, gap: 8},
  choices: {padding: 12, gap: 8},
  divider: {borderTopWidth: 1, borderTopColor: t.line1},
  fieldLabel: {fontSize: 13, color: t.t2},
  chips: {flexDirection: 'row', flexWrap: 'wrap', gap: 8},
}));
