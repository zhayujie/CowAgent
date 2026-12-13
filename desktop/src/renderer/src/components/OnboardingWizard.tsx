import React, { useCallback, useEffect, useMemo, useState } from 'react'
import { Sparkles, Loader2, ArrowRight, ArrowLeft, ExternalLink, Pencil } from 'lucide-react'
import { t, getLang, setLang } from '../i18n'
import apiClient from '../api/client'
import type { ModelsData } from '../types'
import { Field, Dropdown, TextInput, type DropdownOption } from '../pages/settings/primitives'
import { resolveModels, providerLabel } from '../pages/settings/modelsHelpers'
import { isChatConfigured, useOnboardingStore } from '../store/onboardingStore'
import { BasePresetChips, activeBasePreset, initialApiBase, orderedBasePresets } from './ApiBasePresets'
import { COWAGENT_PROVIDER_ID, CowAgentSignInCard } from './CowAgentSignIn'
import {
  CODEX_PROVIDER_ID,
  CodexPanel,
  CodexPrimaryActions,
  CodexSecondaryActions,
  useCodexSetup,
} from '../pages/settings/CodexLogin'

interface OnboardingWizardProps {
  // Called after the wizard finishes so the host can refresh language/state.
  onDone: () => void
}

const TOTAL_STEPS = 2
const DEFAULT_AGENT_NAME = 'CowAgent'
const PERSONALITY_KEYS = [
  'onboarding_persona_style_pro',
  'onboarding_persona_style_fun',
  'onboarding_persona_style_warm',
  'onboarding_persona_style_brief',
] as const

// Optional "where to get an API key" console link, per provider.
const PROVIDER_KEY_CONSOLE: Record<string, string> = {
  linkai: 'https://link-ai.tech/console/interface',
}

// First-run guided setup: chat model (the CowAgent model service by default,
// or any provider's key and model), then an optional look at the assistant.
// The language follows the system and can be switched later, so it isn't
// asked here. Rendered in place of the chat page, beside the nav rail; reuses
// the same models API and primitives as the settings page.
const OnboardingWizard: React.FC<OnboardingWizardProps> = ({ onDone }) => {
  const finish = useOnboardingStore((s) => s.finish)

  const [step, setStep] = useState(1)
  const lang = getLang()
  const [models, setModels] = useState<ModelsData | null>(null)

  // Step 1 form state.
  const [provider, setProvider] = useState('')
  const [apiKey, setApiKey] = useState('')
  const [apiBase, setApiBase] = useState('')
  const [model, setModel] = useState('')

  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')

  // The CowAgent model service is picked by default and signs in from the form;
  // a key of its own stays behind a link.
  const [manualKey, setManualKey] = useState(false)
  const cowagentMeta = models?.providers?.find((p) => p.id === COWAGENT_PROVIDER_ID)
  const signIn = provider === COWAGENT_PROVIDER_ID && !cowagentMeta?.configured && !manualKey
  const onSignedIn = () => {
    // Fresh provider data, so going back to step 1 shows the saved key rather than the sign-in.
    apiClient.getModels().then(setModels).catch(() => {})
    setStep(2)
  }

  // Step 2: an optional first look at the assistant; skipping leaves it to the first chat.
  const [agentId, setAgentId] = useState('')
  const [originalName, setOriginalName] = useState(DEFAULT_AGENT_NAME)
  const [agentName, setAgentName] = useState(DEFAULT_AGENT_NAME)
  const [userName, setUserName] = useState('')
  const [personality, setPersonality] = useState('')
  const [avatarFile, setAvatarFile] = useState<File | null>(null)
  const avatarPreview = useMemo(() => (avatarFile ? URL.createObjectURL(avatarFile) : ''), [avatarFile])
  useEffect(() => () => {
    if (avatarPreview) URL.revokeObjectURL(avatarPreview)
  }, [avatarPreview])
  useEffect(() => {
    if (step !== 2 || agentId) return
    apiClient
      .getAgents()
      .then((r) => {
        const id = r.default_agent_id || ''
        const name = r.agents?.find((a) => a.id === id)?.name || DEFAULT_AGENT_NAME
        setAgentId(id)
        setOriginalName(name)
        setAgentName(name)
      })
      .catch(() => {})
  }, [step, agentId])
  const personalities = PERSONALITY_KEYS.map((k) => t(k))

  // Load the models console data once for the provider/model dropdowns. Leaving
  // the chat page unmounts the guide, so a model set up meanwhile in settings
  // closes it on return.
  useEffect(() => {
    apiClient
      .getModels()
      .then((data) => {
        if (isChatConfigured(data)) {
          finish()
          return
        }
        setModels(data)
        if (data.capabilities?.chat?.providers?.includes(COWAGENT_PROVIDER_ID)) {
          handleProvider(COWAGENT_PROVIDER_ID, data)
        }
      })
      .catch(() => setError(t('onboarding_save_failed')))
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // Persist the auto-detected language (driven by OS locale) on first show so
  // the backend uses it too.
  useEffect(() => {
    if (localStorage.getItem('cow_lang')) return
    setLang(lang)
    apiClient.updateConfig({ cow_lang: lang }).catch(() => {})
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  // The CowAgent model service leads; every other provider follows in the backend's order.
  const providerOptions: DropdownOption[] = useMemo(() => {
    const ids = (models?.capabilities?.chat?.providers || []).slice()
    ids.sort((a, b) => Number(b === COWAGENT_PROVIDER_ID) - Number(a === COWAGENT_PROVIDER_ID))
    return ids.map((id) => ({
      value: id,
      label: providerLabel(models, id),
    }))
  }, [models])

  const isCodex = provider === CODEX_PROVIDER_ID
  // Codex models come from the signed-in account, not the provider presets.
  const [codexModels, setCodexModels] = useState<string[] | null>(null)

  const modelOptions: DropdownOption[] = useMemo(() => {
    if (isCodex) return (codexModels || []).map((m) => ({ value: m, label: m }))
    return resolveModels(models, provider, models?.capabilities?.chat?.provider_models).map((o) => ({
      value: o.value,
      label: o.value,
      hint: o.hint,
    }))
  }, [models, provider, isCodex, codexModels])

  const onCodexModels = useCallback((list: string[] | null) => {
    setCodexModels(list)
    if (list) setModel((cur) => (list.includes(cur) ? cur : list[0] || ''))
  }, [])

  // The currently selected provider's api_base placeholder/default, if any.
  const providerMeta = models?.providers?.find((p) => p.id === provider)
  const apiBasePlaceholder = providerMeta?.api_base_placeholder || providerMeta?.api_base_default
  const basePresets = orderedBasePresets(providerMeta?.api_base_presets)
  const keyConsole = activeBasePreset(basePresets, apiBase)?.keys_url || PROVIDER_KEY_CONSOLE[provider]

  const handleProvider = (id: string, data: ModelsData | null = models) => {
    setProvider(id)
    setApiBase(initialApiBase(data?.providers?.find((p) => p.id === id)))
    if (id === CODEX_PROVIDER_ID) {
      setCodexModels(null)
      setModel('')
      return
    }
    const first = resolveModels(data, id, data?.capabilities?.chat?.provider_models)[0]
    setModel(first?.value || '')
  }

  // Step 1 needs a provider, key and model (a key saved before counts); the
  // CowAgent sign-in moves on by itself. Step 2 is all optional.
  const hasKey = !!apiKey.trim() || !!providerMeta?.configured
  const canNext = step !== 1 || (!!provider && !signIn && (isCodex ? !!codexModels : hasKey) && !!model)

  const savePersona = async () => {
    const name = agentName.trim()
    const user = userName.trim()
    const style = personality.trim()
    // Untouched, it stays with the first chat to get to know each other.
    if (!agentId || ((!name || name === originalName) && !user && !style && !avatarFile)) {
      complete()
      return
    }
    setSaving(true)
    try {
      const res = await apiClient.agentAction({
        action: 'set_persona',
        id: agentId,
        name: name || originalName,
        user_name: user,
        personality: style,
      })
      if (res.status !== 'success') throw new Error(String(res.message || ''))
      if (avatarFile) {
        const up = await apiClient.uploadAgentAvatar(agentId, avatarFile)
        if (up.status !== 'success') throw new Error(up.message || '')
      }
    } catch {
      setSaving(false)
      setError(t('onboarding_save_failed'))
      return
    }
    setSaving(false)
    complete()
  }

  const goNext = async () => {
    setError('')
    if (step === 2) {
      await savePersona()
      return
    }
    // Step 1: persist the provider credentials and point the chat capability at it.
    setSaving(true)
    try {
      // Codex has no key to store; signing in already set up its credentials.
      // A key saved before stays as it is unless a new one is typed.
      const key = apiKey.trim()
      const base = providerMeta?.api_base_field ? apiBase.trim() : ''
      if (!isCodex && (key || base)) {
        await apiClient.modelsAction({
          action: 'set_provider',
          provider_id: provider,
          ...(key ? { api_key: key } : {}),
          ...(base ? { api_base: base } : {}),
        })
      }
      const res = await apiClient.modelsAction({
        action: 'set_capability',
        capability: 'chat',
        provider_id: provider,
        model,
      })
      if (res.status !== 'success') throw new Error(String(res.message || ''))
    } catch {
      setSaving(false)
      setError(t('onboarding_save_failed'))
      return
    }
    setSaving(false)
    setStep(2)
  }

  const goBack = () => {
    setError('')
    setStep((s) => Math.max(1, s - 1))
  }

  const complete = () => {
    finish()
    onDone()
  }

  const stepLabel = t('onboarding_step').replace('{n}', String(step)).replace('{total}', String(TOTAL_STEPS))

  return (
    <div className="flex-1 flex overflow-y-auto bg-base">
      {/* m-auto rather than justify-center, so a tall step scrolls instead of clipping its top. */}
      <div className="m-auto w-full max-w-lg px-8 py-10">
        {/* Progress dots */}
        <div className="flex items-center justify-center gap-2 mb-8">
          {Array.from({ length: TOTAL_STEPS }).map((_, i) => (
            <span
              key={i}
              className={`h-1.5 rounded-full transition-all ${
                i + 1 === step ? 'w-8 bg-accent' : i + 1 < step ? 'w-4 bg-accent opacity-50' : 'w-4 bg-surface-2'
              }`}
            />
          ))}
        </div>

        {step === 1 && (
          <div className="space-y-6">
            <div className="text-center space-y-2">
              <div className="w-16 h-16 rounded-2xl bg-accent-soft text-accent flex items-center justify-center mx-auto">
                <Sparkles size={30} />
              </div>
              <h1 className="text-2xl font-bold text-content">{t('onboarding_welcome_title')}</h1>
              <p className="text-sm text-content-secondary">{t('onboarding_model_desc')}</p>
            </div>
            <div className="space-y-4">
              <Field label={t('onboarding_provider')}>
                <Dropdown
                  value={provider}
                  options={providerOptions}
                  placeholder={t('onboarding_select_provider')}
                  onChange={handleProvider}
                />
              </Field>
              {isCodex && <OnboardingCodexLogin onModels={onCodexModels} />}
              {isCodex && codexModels && (
                <Field label={t('onboarding_model')}>
                  <Dropdown
                    value={model}
                    options={modelOptions}
                    placeholder={t('onboarding_select_model')}
                    onChange={setModel}
                  />
                </Field>
              )}
              {signIn && (
                <div className="space-y-3">
                  {/* Unmounted when switching away, which also cancels a sign-in still waiting. */}
                  <CowAgentSignInCard meta={cowagentMeta} useForChat onDone={onSignedIn} />
                  <p className="text-center text-xs">
                    <button
                      onClick={() => setManualKey(true)}
                      className="text-content-tertiary hover:text-accent cursor-pointer transition-colors"
                    >
                      {t('onboarding_signin_manual')}
                    </button>
                  </p>
                </div>
              )}
              {provider && !isCodex && !signIn && (
                <>
                  <Field label={t('onboarding_apikey')}>
                    <TextInput
                      type="password"
                      value={apiKey}
                      onChange={(e) => setApiKey(e.target.value)}
                      placeholder={
                        providerMeta?.configured && providerMeta.api_key_masked
                          ? providerMeta.api_key_masked
                          : t('onboarding_apikey_placeholder')
                      }
                      className="font-mono placeholder:font-sans"
                    />
                    {keyConsole && (
                      <a
                        href={keyConsole}
                        target="_blank"
                        rel="noreferrer"
                        className="mt-1.5 inline-flex items-center gap-1 text-xs text-accent hover:underline"
                      >
                        {t('onboarding_key_guide')}
                        <ExternalLink size={11} />
                      </a>
                    )}
                  </Field>
                  {providerMeta?.api_base_field && (
                    <Field
                      label={t('onboarding_apibase')}
                      labelAction={<BasePresetChips presets={basePresets} value={apiBase} onPick={setApiBase} />}
                    >
                      <TextInput
                        value={apiBase}
                        onChange={(e) => setApiBase(e.target.value)}
                        placeholder={apiBasePlaceholder || ''}
                        className="font-mono"
                      />
                    </Field>
                  )}
                  <Field label={t('onboarding_model')}>
                    <Dropdown
                      value={model}
                      options={modelOptions}
                      placeholder={t('onboarding_select_model')}
                      onChange={setModel}
                    />
                  </Field>
                </>
              )}
              {error && <p className="text-sm text-danger">{error}</p>}
            </div>
            {provider === COWAGENT_PROVIDER_ID && !cowagentMeta?.configured && manualKey && (
              <p className="text-center text-xs text-content-tertiary">
                {t('cowagent_login_title')}{' '}
                <button
                  onClick={() => setManualKey(false)}
                  className="text-accent hover:underline cursor-pointer"
                >
                  {t('cowagent_login_entry')}
                </button>
              </p>
            )}
          </div>
        )}

        {step === 2 && (
          <div className="space-y-6">
            <div className="text-center space-y-2">
              <label className="relative w-16 h-16 mx-auto block cursor-pointer" title={t('onboarding_persona_avatar')}>
                <img src={avatarPreview || './logo.jpg'} alt="" className="w-16 h-16 rounded-2xl object-cover" />
                <span className="absolute -right-1.5 -bottom-1.5 w-6 h-6 rounded-full bg-accent text-accent-contrast border-2 border-base flex items-center justify-center">
                  <Pencil size={11} />
                </span>
                <input
                  type="file"
                  accept="image/png,image/jpeg,image/webp,image/gif"
                  className="hidden"
                  onChange={(e) => setAvatarFile(e.target.files?.[0] || null)}
                />
              </label>
              <h1 className="text-2xl font-bold text-content">{t('onboarding_persona_title')}</h1>
              <p className="text-sm text-content-secondary">{t('onboarding_persona_desc')}</p>
            </div>
            <div className="space-y-4">
              <Field label={t('onboarding_persona_name')}>
                <TextInput
                  value={agentName}
                  onChange={(e) => setAgentName(e.target.value)}
                  placeholder={t('onboarding_persona_name_placeholder')}
                  maxLength={40}
                />
              </Field>
              <Field label={t('onboarding_persona_user')}>
                <TextInput
                  value={userName}
                  onChange={(e) => setUserName(e.target.value)}
                  placeholder={t('onboarding_persona_user_placeholder')}
                  maxLength={40}
                />
              </Field>
              <Field label={t('onboarding_persona_style')}>
                <div className="flex flex-wrap gap-2">
                  {personalities.map((p) => (
                    <button
                      key={p}
                      onClick={() => setPersonality((cur) => (cur.trim() === p ? '' : p))}
                      className={`px-3 py-1.5 rounded-full border text-sm cursor-pointer transition-colors ${
                        personality.trim() === p
                          ? 'border-accent bg-accent-soft text-accent'
                          : 'border-strong text-content-secondary hover:bg-surface-2'
                      }`}
                    >
                      {p}
                    </button>
                  ))}
                </div>
                <TextInput
                  value={personality}
                  onChange={(e) => setPersonality(e.target.value)}
                  placeholder={t('onboarding_persona_style_placeholder')}
                  maxLength={120}
                  className="mt-2"
                />
              </Field>
              {error && <p className="text-sm text-danger">{error}</p>}
            </div>
          </div>
        )}

        {/* Footer controls */}
        <div className="mt-10 flex items-center justify-between">
          <div className="text-xs text-content-tertiary">{stepLabel}</div>
          <div className="flex items-center gap-2">
            {/* Step 2: back to the model. */}
            {step === 2 && (
              <button
                onClick={goBack}
                disabled={saving}
                className="px-4 py-2 rounded-btn border border-strong text-content-secondary hover:bg-surface-2 text-sm font-medium cursor-pointer transition-colors disabled:opacity-50 inline-flex items-center gap-1.5"
              >
                <ArrowLeft size={15} />
                {t('onboarding_back')}
              </button>
            )}
            {/* Skip is available on every step: dismiss and go straight to chat. */}
            <button
              onClick={complete}
              disabled={saving}
              className="px-4 py-2 rounded-btn text-sm font-medium text-content-tertiary hover:text-content cursor-pointer transition-colors disabled:opacity-50"
            >
              {t('onboarding_skip')}
            </button>
            {/* Primary action: advance, save the model, then save the profile. Account sign-in advances on its own. */}
            {!(step === 1 && signIn) && (
              <button
                onClick={goNext}
                disabled={!canNext || saving}
                className="px-5 py-2 rounded-btn bg-accent text-accent-contrast hover:bg-accent-hover text-sm font-medium cursor-pointer transition-colors disabled:opacity-50 disabled:cursor-not-allowed inline-flex items-center gap-1.5"
              >
                {saving && <Loader2 size={15} className="animate-spin" />}
                {saving
                  ? t('onboarding_saving')
                  : step === TOTAL_STEPS
                    ? t('onboarding_finish')
                    : t('onboarding_next')}
                {!saving && <ArrowRight size={15} />}
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  )
}

// Inline ChatGPT sign-in for the Codex provider. Reports the account's model
// list once signed in (null while signed out).
const OnboardingCodexLogin: React.FC<{ onModels: (models: string[] | null) => void }> = ({ onModels }) => {
  const setup = useCodexSetup({ configured: false })
  const { signedIn, snap } = setup
  const ready = signedIn && !!snap.models_ready
  const list = ready ? (snap.models || []).join('\n') : ''
  useEffect(() => {
    onModels(list ? list.split('\n') : null)
  }, [list, onModels])
  useEffect(() => () => onModels(null), [onModels])

  return (
    <div className="space-y-3 rounded-card border border-default p-4">
      <CodexPanel setup={setup} />
      <div className="flex flex-wrap items-center justify-end gap-2">
        <div className="mr-auto flex items-center gap-2">
          <CodexSecondaryActions setup={setup} showLogout={false} />
        </div>
        <CodexPrimaryActions setup={setup} />
      </div>
    </div>
  )
}

export default OnboardingWizard
