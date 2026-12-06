import React, { useEffect, useState } from 'react'
import { Check, Globe, Plus, Search } from 'lucide-react'
import apiClient from '../../api/client'
import { localizedLabel, t } from '../../i18n'
import type { ModelsAction, SearchCapabilityState, SearchProviderMeta, WebCapability, WebProviderValue } from '../../types'
import { Btn, Card, Dropdown, Field, Modal, TextInput } from './primitives'

type ProviderTemplate = Omit<SearchProviderMeta, 'configured' | 'needs_dedicated_key'>

export default function WebProviderCard({ capability, state, onChanged }: {
  capability: WebCapability
  state: SearchCapabilityState
  onChanged: () => Promise<void>
}) {
  const [strategy, setStrategy] = useState(state.strategy || 'auto')
  const [pinned, setPinned] = useState(state.fixed_provider || state.current_provider || '')
  const [editor, setEditor] = useState<'new' | SearchProviderMeta | null>(null)
  const [saving, setSaving] = useState(false)
  const [status, setStatus] = useState('')
  const configured = state.providers.filter(provider => provider.configured)
  const visible = state.providers.filter(provider => provider.configured || provider.disabled || provider.custom_account)
  const selected = configured.some(provider => provider.id === pinned) ? pinned : configured[0]?.id || ''
  const fetch = capability === 'fetch'

  useEffect(() => {
    setStrategy(state.strategy || 'auto')
    setPinned(state.fixed_provider || state.current_provider || '')
  }, [state.strategy, state.fixed_provider, state.current_provider])

  const write = async (action: ModelsAction) => {
    const result = await apiClient.modelsAction(action)
    if (result.status !== 'success') throw new Error(String(result.message || t('config_save_error')))
    await onChanged()
  }

  const save = async () => {
    setSaving(true)
    setStatus('')
    try {
      await write({ action: 'set_capability', capability, strategy, provider: selected })
      setStatus(t('config_saved'))
    } catch (error) {
      setStatus(error instanceof Error ? error.message : t('config_save_error'))
    } finally {
      setSaving(false)
    }
  }

  return (
    <Card icon={fetch ? <Globe size={16} /> : <Search size={16} />}
      title={t(fetch ? 'models_cap_fetch' : 'models_cap_search')}
      subtitle={t(fetch ? 'models_cap_fetch_sub' : 'models_cap_search_sub')}>
      <div className="space-y-4">
        <Field label={t('models_search_strategy')}
          hint={t(strategy === 'fixed' ? 'models_web_fixed_hint' : fetch ? 'models_web_fetch_auto_hint' : 'models_web_search_auto_hint')}>
          <Dropdown value={strategy} onChange={setStrategy} options={[
            { value: 'auto', label: t('models_search_auto') },
            { value: 'fixed', label: t('models_search_fixed') },
          ]} />
        </Field>
        {strategy === 'fixed' && (
          <Field label={t('models_search_provider')}>
            <Dropdown value={selected} onChange={setPinned} placeholder={t('models_select_provider')}
              options={configured.map(p => ({ value: p.id, label: localizedLabel(p.label) }))} />
          </Field>
        )}
        <div className="flex flex-wrap items-center gap-2">
          {visible.map(p => (
            <button key={p.id} type="button" onClick={() => setEditor(p)}
              className={`max-w-full break-words px-2 py-1 rounded-btn text-xs cursor-pointer hover:opacity-80 ${p.configured ? 'bg-accent-soft text-accent' : 'bg-inset-2 text-content-tertiary'}`}>
              {p.configured && <Check size={12} className="inline mr-1" />}
              {localizedLabel(p.label)}
              {p.anonymous && ` · ${t('models_search_anonymous_badge')}`}
              {p.vendor === 'tavily' && ` · ${p.options?.[fetch ? 'extract_depth' : 'search_depth'] || 'basic'}`}
              {p.disabled && ` · ${t('models_web_disabled')}`}
            </button>
          ))}
          <button type="button" onClick={() => setEditor('new')}
            className="inline-flex items-center gap-1 px-2 py-1 rounded-btn text-xs border border-dashed border-default text-content-tertiary hover:text-accent">
            <Plus size={12} />{t('models_web_add_account')}
          </button>
        </div>
        <div className="flex items-center justify-end gap-3">
          <span role="status" className="text-xs text-content-secondary">{status}</span>
          <Btn variant="primary" disabled={saving || (strategy === 'fixed' && !selected)} onClick={save}>
            {t('config_save')}
          </Btn>
        </div>
      </div>
      {editor && <AccountEditor capability={capability} catalog={state.catalog || []}
        account={editor === 'new' ? undefined : editor} write={write} onClose={() => setEditor(null)} />}
    </Card>
  )
}

function AccountEditor({ capability, catalog, account, write, onClose }: {
  capability: WebCapability
  catalog: ProviderTemplate[]
  account?: SearchProviderMeta
  write: (action: ModelsAction) => Promise<void>
  onClose: () => void
}) {
  const [vendor, setVendor] = useState(account?.vendor || catalog[0]?.id || '')
  const provider = account || catalog.find(entry => entry.id === vendor)
  return (
    <AccountForm key={vendor} capability={capability} catalog={catalog} account={account}
      provider={provider} write={write} onClose={onClose} onVendor={setVendor} />
  )
}

function AccountForm({ capability, catalog, provider, account, write, onClose, onVendor }: {
  capability: WebCapability
  catalog: ProviderTemplate[]
  provider?: ProviderTemplate
  account?: SearchProviderMeta
  write: (action: ModelsAction) => Promise<void>
  onClose: () => void
  onVendor: (id: string) => void
}) {
  const [name, setName] = useState(typeof account?.label === 'string' ? account.label : '')
  const [key, setKey] = useState('')
  const [base, setBase] = useState(account?.api_base || '')
  const [url, setUrl] = useState(account?.url_masked || '')
  const [anonymous, setAnonymous] = useState(!!account?.anonymous)
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [values, setValues] = useState<Record<string, string>>(() =>
    Object.fromEntries(Object.entries(account?.options || {}).map(([field, value]) =>
      [field, Array.isArray(value) ? value.join(', ') : String(value)]
    )))
  if (!provider) return null

  const saveAction = async (action: ModelsAction) => {
    if (busy) return
    setBusy(true)
    setError('')
    try {
      await write(action)
      onClose()
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : t('config_save_error'))
      setBusy(false)
    }
  }
  const save = () => {
    const options: Record<string, WebProviderValue> = {}
    for (const field of provider.fields || []) {
      const raw = values[field.key]?.trim()
      if (!raw) continue
      if (field.type === 'boolean') options[field.key] = raw === 'true'
      else if (field.type === 'integer') options[field.key] = Number(raw)
      else if (field.type === 'list') options[field.key] = raw.split(/[,，]/).map(item => item.trim()).filter(Boolean)
      else options[field.key] = raw
    }
    void saveAction({
      action: 'set_web_account', capability, id: account?.id, vendor: provider.vendor,
      name: name.trim(), options, api_key: key.trim() || undefined,
      api_base: provider.allows_api_base ? base.trim() : undefined,
      url: provider.needs_url && url.trim() !== (account?.url_masked || '') ? url.trim() : undefined,
      anonymous: provider.allows_anonymous ? anonymous : undefined,
    })
  }

  const keyMissing = provider.needs_key && !provider.api_key_masked && !key.trim() && !anonymous
  const urlMissing = provider.needs_url && !account?.configured && !account?.disabled && !url.trim()
  const helpKey = `models_search_${provider.vendor}_desc`
  const help = t(helpKey)
  return (
    <Modal open title={account ? localizedLabel(account.label) : t('models_web_add_account')}
      onClose={() => { if (!busy) onClose() }} footer={
      <>
        {account && account.id !== 'direct' && (
          <Btn variant="ghost" disabled={busy} onClick={() => saveAction({
            action: 'set_web_account_enabled', capability, id: account.id, enabled: !!account.disabled,
          })}>{t(account.disabled ? 'models_web_enable' : 'models_web_disable')}</Btn>
        )}
        {account?.custom_account && (
          <Btn variant="danger" disabled={busy} onClick={() => {
            if (!confirmDelete) setConfirmDelete(true)
            else void saveAction({ action: 'delete_web_account', capability, id: account.id })
          }}>{t(confirmDelete ? 'models_web_confirm_delete' : 'models_web_delete')}</Btn>
        )}
        <Btn variant="ghost" disabled={busy} onClick={onClose}>{t('config_cancel')}</Btn>
        <Btn variant="primary" disabled={busy || keyMissing || urlMissing} onClick={save}>
          {t('config_save')}
        </Btn>
      </>
    }>
      <div className="space-y-3">
        {!account && <Field label={t('models_search_provider')}>
          <Dropdown value={provider.id} onChange={onVendor}
            options={catalog.map(p => ({ value: p.id, label: localizedLabel(p.label) }))} />
        </Field>}
        {capability === 'search' && help !== helpKey && <p className="text-xs text-content-tertiary">{help}</p>}
        <Field label={t('models_web_display_name')}>
          <TextInput aria-label={t('models_web_display_name')} value={name} maxLength={80}
            placeholder={t('models_web_name_hint')} onChange={e => setName(e.target.value)} />
        </Field>
        {provider.needs_url && <Field label={t('models_search_instance_url')}>
          <TextInput aria-label={t('models_search_instance_url')} type="url" value={url} onChange={e => setUrl(e.target.value)} />
        </Field>}
        {provider.allows_api_base && <Field label="Base URL">
          <TextInput aria-label="Base URL" type="url" value={base} onChange={e => setBase(e.target.value)} />
        </Field>}
        {provider.needs_key && <Field label="API Key">
          <TextInput aria-label="API Key" type="password" autoComplete="new-password"
            value={key} placeholder={provider.api_key_masked} onChange={e => setKey(e.target.value)} />
        </Field>}
        {provider.allows_anonymous && <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={anonymous} onChange={e => setAnonymous(e.target.checked)} />
          {t('models_search_anonymous_badge')}
        </label>}
        {(provider.fields || []).map(field => {
          const value = values[field.key] || ''
          const update = (next: string) => setValues(current => ({ ...current, [field.key]: next }))
          const label = localizedLabel(field.label)
          return (
            <Field key={field.key} label={label}>
              {field.type === 'select' || field.type === 'boolean' ? (
                <Dropdown value={value} onChange={update} options={[
                  { value: '', label: localizedLabel(field.choice_labels?.['']) || t('models_web_default') },
                  ...(field.type === 'boolean' ? [
                    { value: 'true', label: t('models_web_enable') },
                    { value: 'false', label: t('models_web_disable') },
                  ] : (field.choices || []).map(choice => ({
                    value: choice, label: localizedLabel(field.choice_labels?.[choice]) || choice,
                  }))),
                ]} />
              ) : (
                <TextInput aria-label={label} type={field.type === 'integer' ? 'number' : 'text'}
                  min={field.min} max={field.max} placeholder={field.type === 'list' ? 'example.com, example.org' : ''}
                  value={value} onChange={event => update(event.target.value)} />
              )}
            </Field>
          )
        })}
        {error && <p role="alert" className="text-xs text-content-secondary">{error}</p>}
      </div>
    </Modal>
  )
}
