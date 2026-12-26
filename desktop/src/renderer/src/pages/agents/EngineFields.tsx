import React, { useEffect, useRef, useState } from 'react'
import { ChevronRight, Download, Link2, Loader2, LogIn, Plus, Stethoscope, X } from 'lucide-react'
import { getLang, t } from '../../i18n'
import apiClient from '../../api/client'
import type { AgentEngine } from '../../types'
import { Btn, Dropdown, Field, TextInput, type DropdownOption } from '../settings/primitives'

/**
 * An Agent may run on an external engine: a program on this machine speaking
 * ACP (Claude Code, Codex, ...). Mirrors the web console's engine form: pick
 * the program, check that it answers, install it when missing, and pass it
 * environment variables.
 */

export const ENGINE_BUILTIN = '__builtin'
export const ENGINE_CUSTOM = '__custom'

const ENGINE_NAMES: Record<string, string> = {
  'claude-code': 'Claude Code',
  codex: 'Codex',
  gemini: 'Gemini CLI',
  opencode: 'OpenCode',
  antigravity: 'Antigravity',
}
// Variables each preset may read, so switching engines drops the previous
// one's keys even when the catalog omits env_names.
const ENGINE_ENV_NAMES: Record<string, string[]> = {
  'claude-code': ['ANTHROPIC_API_KEY', 'ANTHROPIC_BASE_URL', 'ANTHROPIC_MODEL'],
  codex: ['OPENAI_API_KEY', 'OPENAI_BASE_URL', 'CODEX_API_KEY'],
  gemini: ['GEMINI_API_KEY', 'GOOGLE_GEMINI_BASE_URL'],
}
const PERMISSIONS = ['read-only', 'workspace-write', 'full-access']
// A value written as ${NAME} is resolved when the program starts, so a key
// linked from CowAgent's settings never reaches the page.
const ENV_REF = /^\$\{[A-Za-z_][A-Za-z0-9_]*\}$/

export interface EnginePreset {
  id: string
  name: string
  description?: string
  login?: string
  env_keys?: string[]
  env_names?: string[]
  config_env?: Record<string, string>
  installed?: boolean
}

export interface EngineCatalog {
  presets: EnginePreset[]
  npm: boolean
}

interface EngineCheckResult {
  status: string
  agent?: { title?: string; name?: string; version?: string }
  program?: string
  installable?: boolean
  npm?: boolean
  install_hint?: string
  fallback?: boolean
  login?: string
  env_keys?: string[]
  sign_in?: string
  title?: string
  message?: string
  output?: string
}

interface SignInSnapshot {
  phase: string
  signed_in?: boolean
  user_code?: string
  verification_url?: string
  message?: string
}

interface EngineJob {
  id: string
  state: string
  result?: EngineCheckResult
}

interface EnvRow {
  key: string
  value: string
}

export interface EngineDraft {
  choice: string
  command: string
  env: EnvRow[]
  permission: string
  share: boolean
}

async function engineApi<T>(body: Record<string, unknown>): Promise<T> {
  const res = await apiClient.agentAction(body)
  if (res.status !== 'success') throw new Error((res.message as string) || t('agents_engine_error'))
  return res.result as T
}

async function waitEngineJob(job: EngineJob | null): Promise<EngineCheckResult | null> {
  let current = job
  while (current && current.state !== 'done') {
    await new Promise((r) => setTimeout(r, 1500))
    current = await engineApi<EngineJob>({ action: 'engine_job', job_id: current.id })
  }
  return current ? current.result || null : null
}

let catalogCache: EngineCatalog | null = null

function loadEngineCatalog(force = false): Promise<EngineCatalog> {
  if (catalogCache && !force) return Promise.resolve(catalogCache)
  return engineApi<EngineCatalog>({ action: 'list_engines' }).then((c) => {
    catalogCache = c
    return c
  })
}

export function engineLabel(engine: AgentEngine | null | undefined): string {
  if (!engine) return ''
  if (engine.preset) return ENGINE_NAMES[engine.preset] || engine.preset
  const command = Array.isArray(engine.command) ? engine.command[0] : engine.command
  return command || t('agents_engine_external')
}

export function engineName(choice: string): string {
  return ENGINE_NAMES[choice] || ''
}

function presetOf(catalog: EngineCatalog | null, id: string): EnginePreset | null {
  return catalog?.presets.find((p) => p.id === id) || null
}

function presetEnvNames(catalog: EngineCatalog | null, id: string): string[] {
  const preset = presetOf(catalog, id)
  const names = preset?.env_names?.length
    ? preset.env_names
    : [...(preset?.env_keys || []), ...Object.keys(preset?.config_env || {})]
  return [...names, ...(ENGINE_ENV_NAMES[id] || [])]
}

function rowsOf(env: Record<string, string> | undefined): EnvRow[] {
  return Object.entries(env || {}).map(([key, value]) => ({ key, value }))
}

// Drop the variables only `fromId` reads and link CowAgent's own settings for
// `toId`, keeping whatever else the user added.
function relinkEnv(rows: EnvRow[], catalog: EngineCatalog | null, fromId: string, toId: string): EnvRow[] {
  const stale = new Set(presetEnvNames(catalog, fromId))
  const kept = rows.filter((r) => r.key.trim() && !stale.has(r.key.trim()))
  const linked = rowsOf(presetOf(catalog, toId)?.config_env)
  return [...kept.filter((r) => !linked.some((l) => l.key === r.key)), ...linked]
}

export function draftFromEngine(engine: AgentEngine | null | undefined, isNew: boolean): EngineDraft {
  const e = engine || {}
  const command = [...(Array.isArray(e.command) ? e.command : e.command ? [e.command] : []), ...(e.args || [])]
  return {
    choice: e.preset || (command.length ? ENGINE_CUSTOM : isNew ? ENGINE_BUILTIN : 'claude-code'),
    command: command.join(' '),
    env: rowsOf(e.env),
    permission: e.permission_mode || 'workspace-write',
    share: e.share_assets !== false,
  }
}

/** The engine a draft describes, on top of `base` so settings the form does
 *  not show (cwd, timeouts, the agent's own mode, ...) survive an edit. */
export function engineFromDraft(draft: EngineDraft, base?: AgentEngine | null): AgentEngine {
  const engine: AgentEngine = { ...(base || {}), protocol: 'acp' }
  delete engine.preset
  delete engine.command
  delete engine.args
  if (draft.choice === ENGINE_CUSTOM) engine.command = draft.command.trim()
  else engine.preset = draft.choice
  if (draft.permission !== 'workspace-write') engine.permission_mode = draft.permission
  else delete engine.permission_mode
  if (!draft.share) engine.share_assets = false
  else delete engine.share_assets
  const env: Record<string, string> = {}
  for (const row of draft.env) {
    if (row.key.trim()) env[row.key.trim()] = row.value.trim()
  }
  if (Object.keys(env).length) engine.env = env
  else delete engine.env
  return engine
}

export function isPreset(choice: string): boolean {
  return choice !== ENGINE_BUILTIN && choice !== ENGINE_CUSTOM
}

/** Draft state for one engine form, plus the preset catalog it draws from. */
export function useEngineDraft(engine: AgentEngine | null | undefined, isNew: boolean) {
  const [catalog, setCatalog] = useState<EngineCatalog | null>(catalogCache)
  const [draft, setDraft] = useState<EngineDraft>(() => draftFromEngine(engine, isNew))
  const catalogRef = useRef(catalog)
  catalogRef.current = catalog

  // An engine with no variables yet gets CowAgent's settings linked.
  const linkDefaults = (d: EngineDraft, c: EngineCatalog | null): EngineDraft =>
    d.env.length || !isPreset(d.choice) ? d : { ...d, env: rowsOf(presetOf(c, d.choice)?.config_env) }

  useEffect(() => {
    let alive = true
    loadEngineCatalog()
      .then((c) => {
        if (!alive) return
        setCatalog(c)
        setDraft((d) => linkDefaults(d, c))
      })
      .catch(() => {})
    return () => {
      alive = false
    }
  }, [])

  const choose = (choice: string) =>
    setDraft((d) =>
      d.choice === choice ? d : { ...d, choice, env: relinkEnv(d.env, catalogRef.current, d.choice, choice) },
    )
  const reset = (next: AgentEngine | null | undefined, nextIsNew: boolean) =>
    setDraft(linkDefaults(draftFromEngine(next, nextIsNew), catalogRef.current))
  const refreshCatalog = () =>
    loadEngineCatalog(true)
      .then(setCatalog)
      .catch(() => {})

  return { draft, setDraft, catalog, choose, reset, refreshCatalog }
}

export const EnginePicker: React.FC<{
  value: string
  catalog: EngineCatalog | null
  withBuiltin: boolean
  onChange: (v: string) => void
}> = ({ value, catalog, withBuiltin, onChange }) => {
  const presets: DropdownOption[] = catalog
    ? catalog.presets.map((p) => ({
        value: p.id,
        label: p.name,
        hint: p.installed === false ? t('agents_engine_not_installed_short') : undefined,
      }))
    : Object.entries(ENGINE_NAMES).map(([v, label]) => ({ value: v, label }))
  const options: DropdownOption[] = [
    ...(withBuiltin ? [{ value: ENGINE_BUILTIN, label: t('agents_engine_builtin') }] : []),
    ...presets,
    { value: ENGINE_CUSTOM, label: t('agents_engine_custom') },
  ]
  return <Dropdown value={value} options={options} hintAlign="inline" onChange={onChange} />
}

type CheckState =
  | { state: 'idle' }
  | { state: 'checking' | 'installing' }
  | { state: 'done'; result: EngineCheckResult }
  | { state: 'signing_in'; result: EngineCheckResult; code?: string; url?: string }

const engineDocsUrl = () =>
  `${getLang() === 'zh' ? 'https://docs.cowagent.ai/zh' : 'https://docs.cowagent.ai'}/multi-agent/external#login`

function loginHint(r: EngineCheckResult): string {
  const keys = (r.env_keys || []).join(' / ')
  if (r.login && keys) return t('agents_engine_login_hint').replace('{login}', r.login).replace('{keys}', keys)
  if (r.login) return t('agents_engine_login_hint_cmd').replace('{login}', r.login)
  return r.message || ''
}

const Segmented: React.FC<{
  value: string
  options: { value: string; label: string }[]
  onChange: (v: string) => void
}> = ({ value, options, onChange }) => (
  <div className="inline-flex items-center gap-0.5 p-0.5 rounded-btn border border-default bg-surface-2">
    {options.map((o) => (
      <button
        key={o.value}
        type="button"
        onClick={() => onChange(o.value)}
        className={`h-[26px] px-3 rounded-[6px] text-xs font-medium cursor-pointer transition-colors ${
          o.value === value
            ? 'bg-elevated text-accent shadow-sm dark:bg-white/10'
            : 'text-content-tertiary hover:text-content-secondary'
        }`}
      >
        {o.label}
      </button>
    ))}
  </div>
)

/**
 * What an external engine needs below its picker: the command for a custom
 * one, whether it answers, its variables, and the rarely changed settings.
 * `agentId` is the Agent the check runs for ('' before it exists); `base` is
 * its stored engine, whose masked keys the backend fills back in.
 */
export const EngineFields: React.FC<{
  draft: EngineDraft
  setDraft: React.Dispatch<React.SetStateAction<EngineDraft>>
  catalog: EngineCatalog | null
  refreshCatalog: () => Promise<void>
  agentId: string
  base?: AgentEngine | null
}> = ({ draft, setDraft, catalog, refreshCatalog, agentId, base }) => {
  const [check, setCheck] = useState<CheckState>({ state: 'idle' })
  const [advanced, setAdvanced] = useState(draft.permission !== 'workspace-write' || !draft.share)
  const seq = useRef(0)
  const draftRef = useRef(draft)
  draftRef.current = draft

  const runCheck = () => {
    const engine = engineFromDraft(draftRef.current, base)
    const mine = ++seq.current
    if (engine.command === '') {
      setCheck({ state: 'done', result: { status: 'error', message: t('agents_engine_command_required') } })
      return
    }
    setCheck({ state: 'checking' })
    engineApi<EngineJob>({ action: 'check_engine', engine, ...(agentId ? { id: agentId } : {}) })
      .then(waitEngineJob)
      .then((result) => {
        if (mine === seq.current) setCheck({ state: 'done', result: result || { status: 'error' } })
      })
      .catch((err: Error) => {
        if (mine === seq.current) setCheck({ state: 'done', result: { status: 'error', message: err.message } })
      })
  }

  const install = () => {
    const mine = ++seq.current
    setCheck({ state: 'installing' })
    engineApi<EngineJob>({ action: 'install_engine', preset: draftRef.current.choice })
      .then(waitEngineJob)
      .then(async (result) => {
        if (mine !== seq.current) return
        if (result?.status === 'installed') {
          await refreshCatalog()
          runCheck()
          return
        }
        setCheck({
          state: 'done',
          result: {
            status: 'error',
            title: t('agents_engine_install_failed'),
            message: [result?.message, result?.output].filter(Boolean).join('\n'),
          },
        })
      })
      .catch((err: Error) => {
        if (mine === seq.current) {
          setCheck({ state: 'done', result: { status: 'error', title: t('agents_engine_install_failed'), message: err.message } })
        }
      })
  }

  // The device-code sign-in the engine offers itself; once the user
  // authorizes in the browser, the engine is checked again.
  const cancelSignIn = useRef<() => void>(() => {})
  const signIn = async (result: EngineCheckResult) => {
    const mine = ++seq.current
    const call = (op: string) =>
      engineApi<SignInSnapshot>({ action: 'engine_sign_in', preset: draftRef.current.choice, op })
    let canceled = false
    cancelSignIn.current = () => {
      canceled = true
      call('cancel').catch(() => {})
    }
    setCheck({ state: 'signing_in', result })
    try {
      let snap = await call('login')
      while (!['idle', 'error'].includes(snap.phase)) {
        // Left the form or picked another engine: drop the pending code.
        if (mine !== seq.current) {
          call('cancel').catch(() => {})
          return
        }
        // A cancel sent before the code arrived had nothing to stop yet.
        if (canceled && snap.phase === 'waiting') call('cancel').catch(() => {})
        setCheck({ state: 'signing_in', result, ...(canceled ? {} : { code: snap.user_code, url: snap.verification_url }) })
        await new Promise((r) => setTimeout(r, 1500))
        snap = await call('status')
      }
      if (mine !== seq.current) return
      if (snap.phase === 'error') {
        setCheck({ state: 'done', result: { status: 'error', title: t('agents_engine_sign_in_failed'), message: snap.message || '' } })
      } else if (snap.signed_in) runCheck()
      else setCheck({ state: 'done', result })
    } catch (err) {
      if (mine === seq.current) {
        setCheck({ state: 'done', result: { status: 'error', title: t('agents_engine_sign_in_failed'), message: (err as Error).message } })
      }
    }
  }
  useEffect(() => () => void seq.current++, [])

  // A preset is checked as soon as it is picked; a saved Agent's only when it
  // has no variables yet; a command of one's own on demand once typed in.
  const first = useRef(true)
  useEffect(() => {
    const opening = first.current
    first.current = false
    seq.current++
    setCheck({ state: 'idle' })
    if (!isPreset(draft.choice)) return
    if (opening && agentId && draft.env.length) return
    runCheck()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [draft.choice])

  const setEnv = (env: EnvRow[]) => setDraft((d) => ({ ...d, env }))
  const rows = draft.env.length ? draft.env : [{ key: '', value: '' }]
  const preset = presetOf(catalog, draft.choice)
  const linkable = !!Object.keys(preset?.config_env || {}).length

  const linkKeys = () => {
    const drop = new Set(presetEnvNames(catalog, draft.choice))
    setEnv([...draft.env.filter((r) => r.key.trim() && !drop.has(r.key.trim())), ...rowsOf(preset?.config_env)])
  }

  return (
    <div className="space-y-4">
      {draft.choice === ENGINE_CUSTOM && (
        <Field label={t('agents_engine_command')} labelTip={t('agents_engine_command_hint')}>
          <TextInput
            value={draft.command}
            onChange={(e) => setDraft((d) => ({ ...d, command: e.target.value }))}
            placeholder={t('agents_engine_command_placeholder')}
            className="font-mono"
            spellCheck={false}
          />
        </Field>
      )}

      <EngineStatus
        check={check}
        catalog={catalog}
        onCheck={runCheck}
        onInstall={install}
        onSignIn={signIn}
        onCancelSignIn={() => cancelSignIn.current()}
      />

      <Field label={t('agents_engine_env')} labelTip={t('agents_engine_env_hint')}>
        <div className="space-y-2">
          {rows.map((row, i) => {
            const ref = ENV_REF.test(row.value)
            const update = (patch: Partial<EnvRow>) =>
              setEnv(rows.map((r, j) => (j === i ? { ...r, ...patch } : r)))
            return (
              <div key={i} className="flex items-center gap-2">
                <TextInput
                  value={row.key}
                  onChange={(e) => update({ key: e.target.value })}
                  placeholder={(i === 0 && preset?.env_keys?.[0]) || 'KEY'}
                  className="font-mono flex-1"
                  spellCheck={false}
                  autoComplete="off"
                />
                {ref ? (
                  <div className="flex-1 flex items-center gap-1.5 px-3 py-2 rounded-btn border border-dashed border-strong bg-inset text-xs text-content-tertiary">
                    <Link2 size={13} />
                    <span className="truncate">{t('agents_engine_env_ref')}</span>
                  </div>
                ) : (
                  <TextInput
                    value={row.value}
                    onChange={(e) => update({ value: e.target.value })}
                    placeholder={t('agents_engine_env_value')}
                    className="font-mono flex-1"
                    spellCheck={false}
                    autoComplete="off"
                  />
                )}
                <button
                  type="button"
                  aria-label={t('agents_engine_env_remove')}
                  onClick={() => setEnv(rows.filter((_, j) => j !== i))}
                  className="p-1.5 rounded-btn text-content-tertiary hover:text-content hover:bg-surface-2 cursor-pointer transition-colors"
                >
                  <X size={14} />
                </button>
              </div>
            )
          })}
          <div className="flex items-center gap-4 pt-0.5">
            <button
              type="button"
              onClick={() => setEnv([...rows, { key: '', value: '' }])}
              className="inline-flex items-center gap-1 text-xs text-accent hover:underline cursor-pointer"
            >
              <Plus size={13} />
              {t('agents_engine_env_add')}
            </button>
            {linkable && (
              <button
                type="button"
                onClick={linkKeys}
                className="inline-flex items-center gap-1 text-xs text-accent hover:underline cursor-pointer"
              >
                <Link2 size={13} />
                {t('agents_engine_env_link')}
              </button>
            )}
          </div>
        </div>
      </Field>

      <button
        type="button"
        onClick={() => setAdvanced((v) => !v)}
        className="inline-flex items-center gap-1 text-xs font-medium text-content-secondary hover:text-content cursor-pointer"
      >
        <ChevronRight size={14} className={`transition-transform ${advanced ? 'rotate-90' : ''}`} />
        {t('agents_engine_advanced')}
      </button>
      {advanced && (
        <div className="space-y-4 pl-1">
          <Field label={t('agents_engine_permission')} labelTip={t('agents_engine_permission_hint')}>
            <Segmented
              value={draft.permission}
              options={PERMISSIONS.map((m) => ({ value: m, label: t('perm_' + m.replace(/-/g, '_')) }))}
              onChange={(permission) => setDraft((d) => ({ ...d, permission }))}
            />
          </Field>
          <Field label={t('agents_engine_share')} labelTip={t('agents_engine_share_hint')}>
            <Segmented
              value={draft.share ? 'on' : 'off'}
              options={[
                { value: 'on', label: t('agents_engine_share_on') },
                { value: 'off', label: t('agents_engine_share_off') },
              ]}
              onChange={(v) => setDraft((d) => ({ ...d, share: v === 'on' }))}
            />
          </Field>
        </div>
      )}
    </div>
  )
}

// The device code the user enters on the authorization page.
const SignInCode: React.FC<{ code: string; url: string }> = ({ code, url }) => {
  const parts = t('agents_engine_sign_in_code').split(/(\{url\}|\{code\})/)
  return (
    <p className="mt-1.5 text-xs text-content-tertiary break-words">
      {parts.map((part, i) =>
        part === '{url}' ? (
          <a
            key={i}
            href={url}
            onClick={(e) => {
              e.preventDefault()
              window.open(url, '_blank', 'noopener,noreferrer')
            }}
            className="text-accent underline"
          >
            {url}
          </a>
        ) : part === '{code}' ? (
          <code key={i} className="px-1.5 py-0.5 rounded bg-elevated border border-default font-mono text-[13px] font-semibold text-content-primary select-all">
            {code}
          </code>
        ) : (
          part
        ),
      )}
    </p>
  )
}

const EngineStatus: React.FC<{
  check: CheckState
  catalog: EngineCatalog | null
  onCheck: () => void
  onInstall: () => void
  onSignIn: (result: EngineCheckResult) => void
  onCancelSignIn: () => void
}> = ({ check, catalog, onCheck, onInstall, onSignIn, onCancelSignIn }) => {
  const busy = check.state === 'checking' || check.state === 'installing'
  let dot = ''
  let text = t('agents_engine_status_unknown')
  let extra = ''
  let loginDocs = false
  let installable = false
  let signInFor: EngineCheckResult | null = null
  if (check.state === 'checking') text = t('agents_engine_checking')
  else if (check.state === 'installing') text = t('agents_engine_installing')
  else if (check.state === 'signing_in') text = t('agents_engine_signing_in')
  else if (check.state === 'done') {
    const r = check.result
    if (r.status === 'ready') {
      const who = [r.agent?.title || r.agent?.name, r.agent?.version].filter(Boolean).join(' ')
      dot = 'bg-emerald-500'
      text = t('agents_engine_ready') + (who ? ` · ${who}` : '')
    } else if (r.status === 'not_installed') {
      dot = 'bg-danger'
      text = t('agents_engine_not_installed').replace('{program}', r.program || '')
      installable = !!r.installable
      if (!installable && r.install_hint) {
        extra = t('agents_engine_install_hint').replace('{command}', () => r.install_hint || '')
      } else if (!installable) extra = (r.npm ?? catalog?.npm) ? t('agents_engine_not_on_path') : t('agents_engine_need_npm')
      if (r.fallback) {
        dot = 'bg-amber-500'
        extra = t('agents_engine_fallback')
      }
    } else if (r.status === 'needs_login') {
      dot = 'bg-amber-500'
      text = t('agents_engine_needs_login')
    } else {
      dot = 'bg-danger'
      text = r.title || t('agents_engine_error')
      extra = r.message || ''
    }
    // Not signed in, or its credentials were refused: say how to sign in.
    if (r.login) {
      extra = r.status === 'needs_login' ? loginHint(r) : `${r.message || ''}\n${loginHint(r)}`
      loginDocs = true
      if (r.sign_in === 'chatgpt') signInFor = r
    }
  }
  return (
    <div className="rounded-btn border border-default bg-surface-2 px-3 py-2.5">
      <div className="flex items-center gap-2 min-h-[30px]">
        {busy || check.state === 'signing_in' ? (
          <Loader2 size={13} className="animate-spin text-content-tertiary flex-shrink-0" />
        ) : (
          <span className={`w-2 h-2 rounded-full flex-shrink-0 ${dot || 'bg-content-tertiary opacity-50'}`} />
        )}
        <span className="flex-1 min-w-0 text-sm text-content-secondary">{text}</span>
        {check.state === 'signing_in' && (
          <Btn onClick={onCancelSignIn} className="!px-3 !py-1 text-xs flex-shrink-0">
            {t('cancel')}
          </Btn>
        )}
        {!busy && check.state !== 'signing_in' && (
          <div className="flex items-center gap-2 flex-shrink-0">
            {signInFor && (
              <Btn variant="primary" onClick={() => onSignIn(signInFor!)} className="!px-3 !py-1 text-xs">
                <span className="flex items-center gap-1">
                  <LogIn size={13} />
                  {t('agents_engine_sign_in')}
                </span>
              </Btn>
            )}
            {installable && (
              <Btn variant="primary" onClick={onInstall} className="!px-3 !py-1 text-xs">
                <span className="flex items-center gap-1">
                  <Download size={13} />
                  {t('agents_engine_install')}
                </span>
              </Btn>
            )}
            <Btn onClick={onCheck} className="!px-3 !py-1 text-xs">
              <span className="flex items-center gap-1">
                <Stethoscope size={13} />
                {t('agents_engine_check')}
              </span>
            </Btn>
          </div>
        )}
      </div>
      {extra && (
        <p className="mt-1.5 text-xs text-content-tertiary whitespace-pre-line break-words">
          {extra}
          {loginDocs && (
            <a href={engineDocsUrl()} target="_blank" rel="noopener noreferrer" className="ml-1 text-accent hover:underline">
              {t('agents_engine_login_docs')}
            </a>
          )}
        </p>
      )}
      {check.state === 'signing_in' && check.code && <SignInCode code={check.code} url={check.url || ''} />}
    </div>
  )
}
