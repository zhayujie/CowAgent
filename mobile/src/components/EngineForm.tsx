import {
  faBookOpen,
  faBrain,
  faLink,
  faPlug,
  faPlus,
  faRobot,
  faShieldHalved,
  faTerminal,
} from '@fortawesome/free-solid-svg-icons';
import React, {useEffect, useRef, useState} from 'react';
import {ActivityIndicator, Linking, Pressable, Text, TextInput, View} from 'react-native';
import {agentEngineAction} from '../api/cowApi';
import {getLang, tr, trf, type MessageKey} from '../i18n';
import {openWebPage} from '../navigation/openWeb';
import {copyText} from '../utils/clipboard';
import {showToast} from './Toast';
import type {AgentEngine} from '../protocol/resources';
import {describeConnectError} from '../store/serverStore';
import {radius} from '../theme/palette';
import {makeStyles, useTheme} from '../theme/theme';
import {
  ActionButton,
  CardLabel,
  ChoiceSheet,
  FieldSheet,
  MONO,
  SettingCard,
  SettingRow,
  SwitchRow,
  TileButtons,
  type Choice,
} from './settings';
import {Sheet} from './Sheet';

/**
 * An Agent may run on an external engine: a program on the computer CowAgent
 * runs on, speaking ACP (Claude Code, Codex, ...). Mirrors the web console's
 * engine form: pick the program, check that it answers, install it when
 * missing, and pass it environment variables.
 */

export const ENGINE_BUILTIN = ':builtin';
export const ENGINE_CUSTOM = ':custom';

const ENGINE_NAMES: Record<string, string> = {
  'claude-code': 'Claude Code',
  codex: 'Codex',
  gemini: 'Gemini CLI',
  opencode: 'OpenCode',
  antigravity: 'Antigravity',
};
// Variables each preset may read, so switching engines drops the previous one's keys.
const ENGINE_ENV_NAMES: Record<string, string[]> = {
  'claude-code': ['ANTHROPIC_API_KEY', 'ANTHROPIC_BASE_URL', 'ANTHROPIC_MODEL'],
  codex: ['OPENAI_API_KEY', 'OPENAI_BASE_URL', 'CODEX_API_KEY'],
  gemini: ['GEMINI_API_KEY', 'GOOGLE_GEMINI_BASE_URL'],
};
const PERMISSIONS = ['read-only', 'workspace-write', 'full-access'] as const;
type Permission = (typeof PERMISSIONS)[number];
// A ${NAME} value is resolved when the program starts, so a linked key never reaches the phone.
const ENV_REF = /^\$\{[A-Za-z_][A-Za-z0-9_]*\}$/;

interface EnginePreset {
  id: string;
  name: string;
  description?: string;
  env_keys?: string[];
  env_names?: string[];
  config_env?: Record<string, string>;
  installed?: boolean;
}

interface EngineCatalog {
  presets: EnginePreset[];
  npm: boolean;
}

interface CheckResult {
  status: string;
  agent?: {title?: string; name?: string; version?: string};
  program?: string;
  installable?: boolean;
  npm?: boolean;
  install_hint?: string;
  fallback?: boolean;
  login?: string;
  env_keys?: string[];
  sign_in?: string;
  title?: string;
  message?: string;
  output?: string;
}

interface SignInSnapshot {
  phase: string;
  signed_in?: boolean;
  user_code?: string;
  verification_url?: string;
  message?: string;
}

interface EngineJob {
  id: string;
  state: string;
  result?: CheckResult;
}

interface EnvRow {
  key: string;
  value: string;
}

export interface EngineDraft {
  choice: string;
  command: string;
  env: EnvRow[];
  permission: Permission;
  share: boolean;
}

async function waitJob(job: EngineJob | null): Promise<CheckResult | null> {
  let current = job;
  while (current && current.state !== 'done') {
    await new Promise(r => setTimeout(r, 1500));
    current = await agentEngineAction<EngineJob>({action: 'engine_job', job_id: current.id});
  }
  return current?.result ?? null;
}

let catalogCache: EngineCatalog | null = null;

function loadCatalog(force = false): Promise<EngineCatalog> {
  if (catalogCache && !force) {
    return Promise.resolve(catalogCache);
  }
  return agentEngineAction<EngineCatalog>({action: 'list_engines'}).then(c => (catalogCache = c));
}

export function engineLabel(engine: AgentEngine | null | undefined): string {
  if (!engine) {
    return '';
  }
  if (engine.preset) {
    return ENGINE_NAMES[engine.preset] || engine.preset;
  }
  const command = Array.isArray(engine.command) ? engine.command[0] : engine.command;
  return command || tr('engine_external');
}

function isPreset(choice: string): boolean {
  return choice !== ENGINE_BUILTIN && choice !== ENGINE_CUSTOM;
}

function presetOf(catalog: EngineCatalog | null, id: string): EnginePreset | null {
  return catalog?.presets.find(p => p.id === id) ?? null;
}

function presetEnvNames(catalog: EngineCatalog | null, id: string): string[] {
  const preset = presetOf(catalog, id);
  const names = preset?.env_names?.length
    ? preset.env_names
    : [...(preset?.env_keys ?? []), ...Object.keys(preset?.config_env ?? {})];
  return [...names, ...(ENGINE_ENV_NAMES[id] ?? [])];
}

function rowsOf(env: Record<string, string> | undefined): EnvRow[] {
  return Object.entries(env ?? {}).map(([key, value]) => ({key, value}));
}

/** Drops the variables only `fromId` reads and links CowAgent's settings for `toId`, keeping the user's own. */
function relinkEnv(rows: EnvRow[], catalog: EngineCatalog | null, fromId: string, toId: string): EnvRow[] {
  const stale = new Set(presetEnvNames(catalog, fromId));
  const linked = rowsOf(presetOf(catalog, toId)?.config_env);
  const kept = rows.filter(r => r.key.trim() && !stale.has(r.key.trim()) && !linked.some(l => l.key === r.key));
  return [...kept, ...linked];
}

function draftFromEngine(engine: AgentEngine | null | undefined): EngineDraft {
  const e = engine ?? {};
  const command = [...(Array.isArray(e.command) ? e.command : e.command ? [e.command] : []), ...(e.args ?? [])];
  const permission = PERMISSIONS.find(p => p === e.permission_mode) ?? 'workspace-write';
  return {
    choice: e.preset || (command.length ? ENGINE_CUSTOM : 'claude-code'),
    command: command.join(' '),
    env: rowsOf(e.env),
    permission,
    share: e.share_assets !== false,
  };
}

/** The engine a draft describes, on top of `base` so settings the form doesn't show survive an edit. */
export function engineFromDraft(draft: EngineDraft, base?: AgentEngine | null): AgentEngine {
  const engine: AgentEngine = {...base, protocol: 'acp'};
  for (const key of ['preset', 'command', 'args', 'permission_mode', 'share_assets', 'env']) {
    delete engine[key];
  }
  if (draft.choice === ENGINE_CUSTOM) {
    engine.command = draft.command.trim();
  } else {
    engine.preset = draft.choice;
  }
  if (draft.permission !== 'workspace-write') {
    engine.permission_mode = draft.permission;
  }
  if (!draft.share) {
    engine.share_assets = false;
  }
  const env: Record<string, string> = {};
  for (const row of draft.env) {
    if (row.key.trim()) {
      env[row.key.trim()] = row.value.trim();
    }
  }
  if (Object.keys(env).length) {
    engine.env = env;
  }
  return engine;
}

/** Draft state for one engine form, plus the preset catalog it draws from. `enabled` false skips the catalog. */
export function useEngineDraft(engine: AgentEngine | null | undefined, enabled = true) {
  const [catalog, setCatalog] = useState<EngineCatalog | null>(catalogCache);
  const [draft, setDraft] = useState<EngineDraft>(() => draftFromEngine(engine));
  const catalogRef = useRef(catalog);
  catalogRef.current = catalog;

  // An engine with no variables yet gets CowAgent's settings linked.
  const linkDefaults = (d: EngineDraft, c: EngineCatalog | null): EngineDraft =>
    d.env.length || !isPreset(d.choice) ? d : {...d, env: rowsOf(presetOf(c, d.choice)?.config_env)};

  useEffect(() => {
    if (!enabled) {
      return;
    }
    let alive = true;
    loadCatalog()
      .then(c => {
        if (alive) {
          setCatalog(c);
          setDraft(d => linkDefaults(d, c));
        }
      })
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, [enabled]);

  const choose = (choice: string) =>
    setDraft(d => (d.choice === choice ? d : {...d, choice, env: relinkEnv(d.env, catalogRef.current, d.choice, choice)}));
  const refreshCatalog = () =>
    loadCatalog(true)
      .then(setCatalog)
      .catch(() => undefined);

  return {draft, setDraft, catalog, choose, refreshCatalog};
}

/**
 * The row naming the engine, which opens the list of engines; `withBuiltin` offers CowAgent itself
 * first. Sits in a SettingCard like any other row.
 */
export function EnginePickerRow({
  value,
  catalog,
  withBuiltin,
  onChange,
  last,
}: {
  value: string;
  catalog: EngineCatalog | null;
  withBuiltin: boolean;
  onChange: (choice: string) => void;
  last?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const presets: Choice<string>[] = catalog
    ? catalog.presets.map(p => ({
        key: p.id,
        label: p.name,
        desc: p.installed === false ? tr('engine_not_installed_short') : p.description,
        icon: faPlug,
      }))
    : Object.entries(ENGINE_NAMES).map(([key, label]) => ({key, label, icon: faPlug}));
  const options: Choice<string>[] = [
    ...(withBuiltin
      ? [{key: ENGINE_BUILTIN, label: tr('engine_builtin'), desc: tr('engine_builtin_desc'), icon: faRobot}]
      : []),
    ...presets,
    {key: ENGINE_CUSTOM, label: tr('engine_custom'), desc: tr('engine_custom_desc'), icon: faTerminal},
  ];
  const current = options.find(o => o.key === value);
  return (
    <>
      <SettingRow
        icon={current?.icon ?? faPlug}
        title={current?.label ?? value}
        detail={current?.desc}
        onPress={() => setOpen(true)}
        chevron
        last={last}
      />
      <ChoiceSheet
        visible={open}
        title={tr('engine_title')}
        options={options}
        selected={value}
        onSelect={key => {
          setOpen(false);
          onChange(key);
        }}
        onClose={() => setOpen(false)}
      />
    </>
  );
}

type CheckState =
  | {state: 'idle'}
  | {state: 'checking' | 'installing'}
  | {state: 'done'; result: CheckResult}
  | {state: 'signing_in'; result: CheckResult; code?: string; url?: string};

const PERMISSION_KEYS: Record<Permission, {label: MessageKey; desc: MessageKey}> = {
  'read-only': {label: 'composer_perm_read_only', desc: 'composer_perm_read_only_desc'},
  'workspace-write': {label: 'composer_perm_workspace_write', desc: 'composer_perm_workspace_write_desc'},
  'full-access': {label: 'composer_perm_full_access', desc: 'composer_perm_full_access_desc'},
};

/** Linked keys say so; secret values already arrive masked by the server. */
function shownValue(value: string): string {
  return ENV_REF.test(value) ? tr('engine_env_ref') : value;
}

/**
 * Everything an external engine is set up with, as grouped cards: the engine card (`picker`, the
 * command of a custom one, whether it answers), its variables, and the rarely changed settings.
 * `agentId` is the Agent checked ('' before it exists); `base` its stored engine, whose masked keys
 * the server fills back in.
 */
export function EngineFields({
  picker,
  draft,
  setDraft,
  catalog,
  refreshCatalog,
  agentId,
  base,
  first,
}: {
  picker: React.ReactNode;
  /** The engine card opens the page, so its title sits close to the header. */
  first?: boolean;
  draft: EngineDraft;
  setDraft: React.Dispatch<React.SetStateAction<EngineDraft>>;
  catalog: EngineCatalog | null;
  refreshCatalog: () => Promise<void>;
  agentId: string;
  base?: AgentEngine | null;
}) {
  const styles = useStyles();
  const [check, setCheck] = useState<CheckState>({state: 'idle'});
  const [sheet, setSheet] = useState<'command' | 'permission' | null>(null);
  // Index of the variable being edited; -1 adds one.
  const [envEdit, setEnvEdit] = useState<number | null>(null);
  const seq = useRef(0);
  const draftRef = useRef(draft);
  draftRef.current = draft;

  const runCheck = () => {
    const engine = engineFromDraft(draftRef.current, base);
    const mine = ++seq.current;
    if (engine.command === '') {
      setCheck({state: 'done', result: {status: 'error', message: tr('engine_command_required')}});
      return;
    }
    setCheck({state: 'checking'});
    agentEngineAction<EngineJob>({action: 'check_engine', engine, ...(agentId ? {id: agentId} : {})})
      .then(waitJob)
      .then(result => {
        if (mine === seq.current) {
          setCheck({state: 'done', result: result ?? {status: 'error'}});
        }
      })
      .catch(e => {
        if (mine === seq.current) {
          setCheck({state: 'done', result: {status: 'error', message: describeConnectError(e)}});
        }
      });
  };

  const install = () => {
    const mine = ++seq.current;
    setCheck({state: 'installing'});
    agentEngineAction<EngineJob>({action: 'install_engine', preset: draftRef.current.choice})
      .then(waitJob)
      .then(async result => {
        if (mine !== seq.current) {
          return;
        }
        if (result?.status === 'installed') {
          await refreshCatalog();
          runCheck();
          return;
        }
        const message = [result?.message, result?.output].filter(Boolean).join('\n');
        setCheck({state: 'done', result: {status: 'error', title: tr('engine_install_failed'), message}});
      })
      .catch(e => {
        if (mine === seq.current) {
          const message = describeConnectError(e);
          setCheck({state: 'done', result: {status: 'error', title: tr('engine_install_failed'), message}});
        }
      });
  };

  // The device-code sign-in the engine offers itself; once the user
  // authorizes in the browser, the engine is checked again.
  const cancelSignIn = useRef<() => void>(() => {});
  const signIn = async (result: CheckResult) => {
    const mine = ++seq.current;
    const call = (op: string) =>
      agentEngineAction<SignInSnapshot>({action: 'engine_sign_in', preset: draftRef.current.choice, op});
    let canceled = false;
    cancelSignIn.current = () => {
      canceled = true;
      call('cancel').catch(() => {});
    };
    setCheck({state: 'signing_in', result});
    try {
      let snap = await call('login');
      while (!['idle', 'error'].includes(snap.phase)) {
        // Left the form or picked another engine: drop the pending code.
        if (mine !== seq.current) {
          call('cancel').catch(() => {});
          return;
        }
        // A cancel sent before the code arrived had nothing to stop yet.
        if (canceled && snap.phase === 'waiting') {
          call('cancel').catch(() => {});
        }
        setCheck({state: 'signing_in', result, ...(canceled ? {} : {code: snap.user_code, url: snap.verification_url})});
        await new Promise(r => setTimeout(r, 1500));
        snap = await call('status');
      }
      if (mine !== seq.current) {
        return;
      }
      if (snap.phase === 'error') {
        setCheck({state: 'done', result: {status: 'error', title: tr('engine_sign_in_failed'), message: snap.message ?? ''}});
      } else if (snap.signed_in) {
        runCheck();
      } else {
        setCheck({state: 'done', result});
      }
    } catch (e) {
      if (mine === seq.current) {
        setCheck({state: 'done', result: {status: 'error', title: tr('engine_sign_in_failed'), message: describeConnectError(e)}});
      }
    }
  };
  useEffect(
    () => () => {
      seq.current++;
    },
    [],
  );

  // A preset is checked as soon as it is picked; a saved Agent's only when it has no variables yet.
  const opened = useRef(false);
  useEffect(() => {
    const opening = !opened.current;
    opened.current = true;
    seq.current++;
    setCheck({state: 'idle'});
    if (!isPreset(draft.choice) || (opening && agentId && draft.env.length)) {
      return;
    }
    runCheck();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [draft.choice]);

  const setEnv = (env: EnvRow[]) => setDraft(d => ({...d, env}));
  const preset = presetOf(catalog, draft.choice);
  const linkable = !!Object.keys(preset?.config_env ?? {}).length;
  const linkKeys = () => {
    const drop = new Set(presetEnvNames(catalog, draft.choice));
    setEnv([...draft.env.filter(r => r.key.trim() && !drop.has(r.key.trim())), ...rowsOf(preset?.config_env)]);
  };
  const custom = draft.choice === ENGINE_CUSTOM;

  return (
    <>
      <CardLabel desc={tr('engine_hint')} first={first}>
        {tr('engine_title')}
      </CardLabel>
      <SettingCard>
        {picker}
        {custom && (
          <SettingRow
            icon={faTerminal}
            title={tr('engine_command')}
            value={draft.command || tr('engine_command_unset')}
            mono={!!draft.command}
            onPress={() => setSheet('command')}
            chevron
          />
        )}
        <StatusRow
          check={check}
          catalog={catalog}
          onCheck={runCheck}
          onInstall={install}
          onSignIn={signIn}
          onCancelSignIn={() => cancelSignIn.current()}
        />
      </SettingCard>

      <CardLabel desc={tr('engine_env_hint')}>{tr('engine_env')}</CardLabel>
      {draft.env.length > 0 && (
        <SettingCard>
          {draft.env.map((row, i) => (
            <SettingRow
              key={`${row.key}:${i}`}
              title={row.key}
              value={shownValue(row.value)}
              mono
              onPress={() => setEnvEdit(i)}
              chevron
              last={i === draft.env.length - 1}
            />
          ))}
        </SettingCard>
      )}
      <TileButtons
        style={[styles.tiles, !draft.env.length && styles.tilesFirst]}
        items={[
          {icon: faPlus, label: tr('engine_env_add'), onPress: () => setEnvEdit(-1)},
          ...(linkable ? [{icon: faLink, label: tr('engine_env_link'), onPress: linkKeys}] : []),
        ]}
      />

      <CardLabel>{tr('engine_advanced')}</CardLabel>
      <SettingCard>
        <SettingRow
          icon={faShieldHalved}
          title={tr('engine_permission')}
          value={tr(PERMISSION_KEYS[draft.permission].label)}
          onPress={() => setSheet('permission')}
          chevron
        />
        <SwitchRow
          icon={faBrain}
          title={tr('engine_share')}
          value={draft.share}
          onValueChange={share => setDraft(d => ({...d, share}))}
          last
        />
      </SettingCard>

      <FieldSheet
        visible={sheet === 'command'}
        title={tr('engine_command')}
        initial={draft.command}
        placeholder={tr('engine_command_placeholder')}
        hint={tr('engine_custom_desc')}
        mono
        allowEmpty={false}
        onSubmit={command => setDraft(d => ({...d, command}))}
        onClose={() => setSheet(null)}
      />
      <ChoiceSheet
        visible={sheet === 'permission'}
        title={tr('engine_permission')}
        options={PERMISSIONS.map(p => ({key: p, label: tr(PERMISSION_KEYS[p].label), desc: tr(PERMISSION_KEYS[p].desc)}))}
        selected={draft.permission}
        onSelect={permission => {
          setSheet(null);
          setDraft(d => ({...d, permission}));
        }}
        onClose={() => setSheet(null)}
      />
      <EnvSheet
        row={envEdit === null ? null : (draft.env[envEdit] ?? {key: '', value: ''})}
        adding={envEdit === -1}
        placeholderKey={preset?.env_keys?.[0]}
        onSave={row => {
          setEnv(envEdit === -1 ? [...draft.env, row] : draft.env.map((r, i) => (i === envEdit ? row : r)));
          setEnvEdit(null);
        }}
        onRemove={() => {
          setEnv(draft.env.filter((_, i) => i !== envEdit));
          setEnvEdit(null);
        }}
        onClose={() => setEnvEdit(null)}
      />
    </>
  );
}

/** One variable: its name and value, saved together. */
function EnvSheet({
  row,
  adding,
  placeholderKey,
  onSave,
  onRemove,
  onClose,
}: {
  row: EnvRow | null;
  adding: boolean;
  placeholderKey?: string;
  onSave: (row: EnvRow) => void;
  onRemove: () => void;
  onClose: () => void;
}) {
  const t = useTheme();
  const styles = useStyles();
  const [key, setKey] = useState('');
  const [value, setValue] = useState('');
  const [error, setError] = useState<string | null>(null);

  // Keyed on the values, not the object: a new variable's row is rebuilt on every render of the form.
  const open = !!row;
  useEffect(() => {
    if (row) {
      setKey(row.key);
      setValue(row.value);
      setError(null);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, row?.key, row?.value]);

  const input = (v: string, onChange: (next: string) => void, placeholder: string, autoFocus?: boolean) => (
    <TextInput
      value={v}
      onChangeText={next => {
        onChange(next);
        setError(null);
      }}
      placeholder={placeholder}
      placeholderTextColor={t.t4}
      selectionColor={t.accent}
      cursorColor={t.accent}
      autoCapitalize="none"
      autoCorrect={false}
      autoFocus={autoFocus}
      style={styles.sheetField}
    />
  );

  const save = () => {
    if (!key.trim()) {
      setError(tr('engine_env_key_required'));
      return;
    }
    onSave({key: key.trim(), value: value.trim()});
  };

  return (
    <Sheet visible={!!row} onClose={onClose} title={adding ? tr('engine_env_add') : tr('engine_env_edit')}>
      <View style={styles.sheetBody}>
        {input(key, setKey, placeholderKey || tr('engine_env_key'), adding)}
        <View style={styles.sheetGap} />
        {input(value, setValue, tr('engine_env_value'))}
        <Text style={[styles.sheetHint, !!error && {color: t.danger}]}>
          {error ?? (ENV_REF.test(value) ? tr('engine_env_ref_hint') : ' ')}
        </Text>
        <View style={styles.sheetActions}>
          {!adding && <ActionButton label={tr('engine_env_remove')} tone="danger" onPress={onRemove} style={styles.flex} />}
          <ActionButton label={tr('common_save')} tone="primary" onPress={save} style={styles.flex} />
        </View>
      </View>
    </Sheet>
  );
}

function loginHint(r: CheckResult): string {
  const keys = (r.env_keys ?? []).join(' / ');
  if (r.login && keys) {
    return trf('engine_login_hint', {login: r.login, keys});
  }
  if (r.login) {
    return trf('engine_login_hint_cmd', {login: r.login});
  }
  return r.message ?? '';
}

/** Whether the engine answers, with the way to find out again or to install it. */
function StatusRow({
  check,
  catalog,
  onCheck,
  onInstall,
  onSignIn,
  onCancelSignIn,
}: {
  check: CheckState;
  catalog: EngineCatalog | null;
  onCheck: () => void;
  onInstall: () => void;
  onSignIn: (result: CheckResult) => void;
  onCancelSignIn: () => void;
}) {
  const t = useTheme();
  const styles = useStyles();
  const busy = check.state === 'checking' || check.state === 'installing' || check.state === 'signing_in';
  let dot = t.t4;
  let text = tr('engine_status_unknown');
  let extra = '';
  let installable = false;
  let signInFor: CheckResult | null = null;
  let loginDocs = false;
  if (check.state === 'checking') {
    text = tr('engine_checking');
  } else if (check.state === 'installing') {
    text = tr('engine_installing');
  } else if (check.state === 'signing_in') {
    text = tr('engine_signing_in');
    if (check.code) {
      extra = trf('engine_sign_in_code', {url: check.url ?? '', code: check.code});
    }
  } else if (check.state === 'done') {
    const r = check.result;
    if (r.status === 'ready') {
      const who = [r.agent?.title || r.agent?.name, r.agent?.version].filter(Boolean).join(' ');
      dot = t.green;
      text = tr('engine_ready') + (who ? ` · ${who}` : '');
    } else if (r.status === 'not_installed') {
      dot = t.danger;
      text = trf('engine_not_installed', {program: r.program ?? ''});
      installable = !!r.installable;
      if (!installable) {
        if (r.install_hint) {
          extra = trf('engine_install_hint', {command: r.install_hint});
        } else {
          extra = (r.npm ?? catalog?.npm) ? tr('engine_not_on_path') : tr('engine_need_npm');
        }
      }
      if (r.fallback) {
        dot = t.warn;
        extra = tr('engine_fallback');
      }
    } else if (r.status === 'needs_login') {
      dot = t.warn;
      text = tr('engine_needs_login');
    } else {
      dot = t.danger;
      text = r.title || tr('engine_error');
      extra = r.message ?? '';
    }
    // Not signed in, or its credentials were refused: say how to sign in.
    if (r.login) {
      extra = r.status === 'needs_login' ? loginHint(r) : `${r.message ?? ''}\n${loginHint(r)}`;
      loginDocs = true;
      if (r.sign_in === 'chatgpt') {
        signInFor = r;
      }
    }
  }
  const signingIn = check.state === 'signing_in' ? check : null;
  // The code goes to the clipboard, so it only needs pasting on the page.
  const openAuthorization = async () => {
    if (!signingIn?.code || !signingIn.url) {
      return;
    }
    if (await copyText(signingIn.code)) {
      showToast(tr('common_copied'));
    }
    Linking.openURL(signingIn.url).catch(() => showToast(tr('file_link_unsupported')));
  };
  let action: React.ReactNode;
  if (signingIn) {
    action = (
      <View style={styles.statusActions}>
        {!!signingIn.code && <SmallButton label={tr('engine_sign_in_open')} primary onPress={openAuthorization} />}
        <SmallButton label={tr('common_cancel')} onPress={onCancelSignIn} />
      </View>
    );
  } else if (!busy) {
    action = (
      <View style={styles.statusActions}>
        {signInFor && <SmallButton label={tr('engine_sign_in')} primary onPress={() => onSignIn(signInFor!)} />}
        {installable && <SmallButton label={tr('engine_install')} primary onPress={onInstall} />}
        <SmallButton label={tr('engine_check')} onPress={onCheck} />
      </View>
    );
  }
  return (
    <>
      <SettingRow
        leading={
          <View style={styles.statusTile}>
            {busy ? <ActivityIndicator size="small" color={t.t3} /> : <View style={[styles.dot, {backgroundColor: dot}]} />}
          </View>
        }
        title={text}
        detail={extra || undefined}
        fullDetail
        action={action}
        last={!loginDocs}
      />
      {loginDocs && (
        <SettingRow icon={faBookOpen} title={tr('engine_login_docs')} onPress={() => openWebPage(engineDocsUrl())} last />
      )}
    </>
  );
}

const engineDocsUrl = () =>
  `${getLang() === 'zh' ? 'https://docs.cowagent.ai/zh' : 'https://docs.cowagent.ai'}/multi-agent/external#login`;

function SmallButton({label, primary, onPress}: {label: string; primary?: boolean; onPress: () => void}) {
  const t = useTheme();
  const styles = useStyles();
  return (
    <Pressable
      accessibilityRole="button"
      onPress={onPress}
      hitSlop={6}
      style={({pressed}) => [styles.small, primary && styles.smallPrimary, pressed && styles.pressed]}>
      <Text style={[styles.smallText, {color: primary ? t.onAccent : t.t1}]}>{label}</Text>
    </Pressable>
  );
}

const useStyles = makeStyles(t => ({
  flex: {flex: 1},
  pressed: {opacity: 0.7},
  tiles: {marginHorizontal: 16, marginTop: 10},
  tilesFirst: {marginTop: 0},
  statusTile: {
    width: 30,
    height: 30,
    borderRadius: radius.xs,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: t.isDark ? t.bg3 : t.bg2,
  },
  dot: {width: 9, height: 9, borderRadius: 4.5},
  statusActions: {flexDirection: 'row', alignItems: 'center', gap: 8},
  small: {
    height: 32,
    paddingHorizontal: 12,
    alignItems: 'center',
    justifyContent: 'center',
    borderRadius: radius.sm,
    backgroundColor: t.isDark ? t.bg3 : t.bg2,
  },
  smallPrimary: {backgroundColor: t.green},
  smallText: {fontSize: 13, fontWeight: '500'},
  sheetBody: {paddingHorizontal: 12, paddingTop: 4},
  sheetField: {
    minHeight: 46,
    paddingHorizontal: 14,
    paddingVertical: 12,
    borderRadius: radius.sm,
    backgroundColor: t.bg2,
    borderWidth: 1,
    borderColor: t.line1,
    fontFamily: MONO,
    fontSize: 14,
    color: t.t1,
  },
  sheetGap: {height: 10},
  sheetHint: {fontSize: 12, lineHeight: 18, color: t.t4, paddingTop: 8},
  sheetActions: {flexDirection: 'row', gap: 10, marginTop: 14, marginBottom: 4},
}));
