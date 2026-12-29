import {getLang} from '../i18n';
import type {
  AssetCompare,
  AssetFileDiff,
  AssetsSync,
  AssetVersion,
  AssetVersionDetail,
  SyncAction,
} from '../protocol/assets';
import type {ServerInfo} from '../protocol/envelope';
import type {
  HistoryPage,
  SendMessageResult,
  SessionsPage,
} from '../protocol/events';
import type {
  AgentCoreFile,
  AgentCoreFileContent,
  AgentEngine,
  AgentProfile,
  AgentsResponse,
  ArtifactsPage,
  BoardTask,
  BoardTasksPage,
  CapabilityKey,
  CatalogModel,
  ChannelAccess,
  ChannelsResponse,
  ConfigUpdates,
  Contact,
  ContextUsage,
  DeviceInstance,
  DeviceList,
  ExternalApiState,
  FallbackLink,
  FolderListing,
  GlobalConfig,
  GuestShare,
  GuestShareConfig,
  GuestShareRecord,
  GuestShareSession,
  GuestSharesOverview,
  InboxPage,
  IntegrationsState,
  KnowledgeAction,
  KnowledgeDoc,
  KnowledgeGraph,
  KnowledgeImportResult,
  KnowledgeTree,
  McpProbe,
  McpServer,
  MemoryCategory,
  MemoryContent,
  MemoryPage,
  MenuDoc,
  ModelProvider,
  ModelsState,
  PairedDevice,
  PairingCode,
  ProjectState,
  QrPayload,
  ScheduleCalendar,
  ScheduledTask,
  SessionSettings,
  Skill,
  SkillContent,
  SkillFile,
  SkillMarketSource,
  HubSkill,
  SkillPreview,
  TaskAction,
  TaskApproval,
  TaskInstance,
  TaskRecipient,
  TaskRun,
  TaskSchedule,
  TaskSummary,
  ToolInfo,
  UploadedFile,
  VersionInfo,
  VoiceReplyMode,
  WorkspaceHit,
  WorkspaceListing,
  WorkspaceText,
} from '../protocol/resources';
import {HTTP_TIMEOUT_MS} from '../config/defaults';
import {appendFile, type PickedFile} from '../media/types';
import {omit} from '../utils/object';
import {ApiError, http, HttpClient, normalizeBaseUrl} from './http';
import {deviceInfo} from './pairing';
import {openEventStream, type EventStreamHandle} from './sse';

interface AuthCheck {
  status: string;
  auth_required: boolean;
  authenticated?: boolean;
}

/**
 * Probe an address before using it. Prefers `/api/info`; servers that predate
 * it are recognised through the public `/api/health`, `/auth/check` and
 * `/api/version` endpoints, and get no WebSocket URL (SSE fallback).
 */
export async function probeServer(rawUrl: string): Promise<ServerInfo> {
  // A client of its own: the app's keeps talking to the server in use meanwhile.
  const client = new HttpClient();
  client.setBaseUrl(normalizeBaseUrl(rawUrl));
  try {
    return await client.request<ServerInfo>('/api/info', {anonymous: true});
  } catch (e) {
    if (!(e instanceof ApiError) || e.status !== 404) {
      throw e;
    }
  }
  const health = await client.request<{status?: string}>('/api/health', {anonymous: true});
  if (health.status !== 'ok') {
    throw new ApiError('invalid_response', 'Not a CowAgent server');
  }
  const auth = await client.request<AuthCheck>('/auth/check', {anonymous: true});
  const version = await client
    .request<{version?: string}>('/api/version', {anonymous: true})
    .catch(() => ({version: undefined}));
  return {
    name: 'CowAgent',
    version: version.version ?? 'unknown',
    ws_url: null,
    auth_required: auth.auth_required,
  };
}

/** Whether the current token is still accepted. */
export async function checkAuth() {
  return http.request<AuthCheck>('/auth/check');
}

/** Trades the password for a token, at `baseUrl` or else the server in use. */
export async function login(password: string, baseUrl = http.getBaseUrl()): Promise<string | null> {
  const client = new HttpClient();
  client.setBaseUrl(baseUrl);
  const res = await client.request<{status: string; token?: string}>(
    '/auth/login',
    {body: {password, device: deviceInfo()}, anonymous: true},
  );
  return res.token ?? null;
}

const query = (params: Record<string, string | number | undefined | null>) =>
  Object.entries(params)
    .filter(([, v]) => v !== undefined && v !== null && v !== '')
    .map(([k, v]) => `${k}=${encodeURIComponent(String(v))}`)
    .join('&');

/** `space` narrows the list to one project space, by its key; older servers ignore it. */
export async function getSessions(page = 1, pageSize = 50, space?: string) {
  const only = space ? `&space=${encodeURIComponent(space)}` : '';
  return http.request<SessionsPage>(
    `/api/sessions?page=${page}&page_size=${pageSize}&scope=all${only}`,
  );
}

export async function updateSession(
  sessionId: string,
  patch: {title?: string; pinned?: boolean},
  agentId?: string,
) {
  return http.request<{status: string}>(`/api/sessions/${encodeURIComponent(sessionId)}`, {
    method: 'PUT',
    body: {...patch, agent_id: agentId},
  });
}

export async function deleteSession(sessionId: string, agentId?: string) {
  return http.request<{status: string}>(
    `/api/sessions/${encodeURIComponent(sessionId)}?${query({agent_id: agentId})}`,
    {method: 'DELETE'},
  );
}

export async function getHistory(
  sessionId: string,
  agentId?: string,
  page = 1,
  pageSize = 30,
) {
  return http.request<HistoryPage>(
    `/api/history?${query({
      session_id: sessionId,
      agent_id: agentId,
      page,
      page_size: pageSize,
    })}`,
  );
}

export interface OutgoingAttachment {
  file_path: string;
  file_name: string;
  file_type: string;
}

export async function sendMessage(
  sessionId: string,
  message: string,
  agentId?: string,
  extra: {attachments?: OutgoingAttachment[]; isVoice?: boolean; voiceUrl?: string} = {},
) {
  return http.request<SendMessageResult>('/message', {
    body: {
      session_id: sessionId,
      message,
      stream: true,
      agent_id: agentId,
      attachments: extra.attachments?.length ? extra.attachments : undefined,
      is_voice: extra.isVoice || undefined,
      voice_url: extra.voiceUrl,
      client_type: deviceInfo().platform,
    },
  });
}

/** Steering gets an inline reply while the original request keeps streaming. */
export function steerSession(sessionId: string, message: string, agentId?: string) {
  return http.request<{steered: boolean; inline_reply: string}>('/message', {
    body: {session_id: sessionId, agent_id: agentId, message, steer: true, stream: false, lang: getLang()},
  });
}

/** The agent travels in the query string: a form field would break the multipart parser. */
export async function uploadAttachment(file: PickedFile, sessionId: string, agentId?: string) {
  const form = new FormData();
  appendFile(form, 'file', file);
  form.append('session_id', sessionId);
  return http.upload<UploadedFile>(`/upload?${query({agent_id: agentId})}`, form);
}

export async function transcribeVoice(file: PickedFile, agentId?: string) {
  const form = new FormData();
  appendFile(form, 'file', file);
  return http.upload<{text: string; audio_url?: string}>(
    `/api/voice/asr?${query({agent_id: agentId})}`,
    form,
    60_000,
  );
}

export interface LiveVoiceAnswer {
  id?: string;
  sentences?: {text: string; final: boolean}[];
  audio_url?: string;
}

/** Starts a recording that is transcribed as it goes on, or with `/<id>` adds audio to it. */
export async function postLiveVoice(path: string, body: Record<string, unknown>, timeoutMs: number) {
  return http.request<LiveVoiceAnswer>(`/api/voice/live${path}`, {body, timeoutMs});
}

/**
 * Reads a text aloud with the server's speech model. With the reply's seq the
 * server also stores the audio on it, so history plays it without asking again.
 */
export async function synthesizeSpeech(
  text: string,
  opts: {sessionId?: string; messageSeq?: number; agentId?: string} = {},
) {
  return http.request<{status: string; audio_url: string}>('/api/voice/tts', {
    body: {
      text,
      session_id: opts.sessionId,
      message_seq: opts.messageSeq,
      agent_id: opts.agentId,
    },
    timeoutMs: 120_000,
  });
}

export async function optimizePrompt(input: string, context: {role: string; content: string}[]) {
  return http.request<{optimized: string}>('/api/prompt/optimize', {
    body: {input, context_messages: context},
    timeoutMs: 60_000,
  });
}

export async function getSessionSettings(sessionId: string, agentId?: string) {
  return http.request<SessionSettings>(
    `/api/sessions/${encodeURIComponent(sessionId)}/settings?${query({agent_id: agentId})}`,
  );
}

/** Pass null for a field to drop the pin and follow the global setting again. */
export async function updateSessionSettings(
  sessionId: string,
  patch: {
    model?: string | null;
    provider?: string | null;
    permission?: string | null;
    members?: string[] | null;
  },
  agentId?: string,
) {
  return http.request<SessionSettings>(`/api/sessions/${encodeURIComponent(sessionId)}/settings`, {
    body: {...patch, agent_id: agentId},
  });
}

export async function getProjects(sessionId: string, agentId?: string) {
  return http.request<ProjectState>(`/api/projects?${query({session: sessionId, agent: agentId})}`);
}

/** null sends the session back to the Agent's own workspace. */
export async function selectProject(sessionId: string, projectDir: string | null, agentId?: string) {
  return http.request<ProjectState>('/api/projects/select', {
    body: {session: sessionId, project_dir: projectDir, agent: agentId},
  });
}

/** Creates the folder under the projects root and has the session work in it. */
export async function createProject(sessionId: string, name: string, agentId?: string) {
  return http.request<ProjectState>('/api/projects/create', {
    body: {session: sessionId, name, agent: agentId},
  });
}

/** Only the name shown changes; the folder keeps its name on disk. */
export async function renameProject(path: string, name: string) {
  return http.request<{name: string}>('/api/projects/manage', {method: 'PUT', body: {path, name}});
}

/** Forgets the project, leaving its files; the chats in it go back to the default workspace. */
export async function deleteProject(path: string) {
  return http.request<{unbound: number}>('/api/projects/manage', {method: 'DELETE', body: {path}});
}

/** `order` lists project paths, with `__default__` for the default workspace. */
export async function setProjectOrder(order: string[]) {
  return http.request<{order: string[]}>('/api/projects/order', {body: {order}});
}

/** Sub-folders of `path` on the server's computer; an empty path starts at its home folder. */
export async function browseFolders(path = '') {
  return http.request<FolderListing>(`/api/projects/browse?${query({path})}`);
}

/** One folder level, rooted where the session works; an empty path is that root. */
export async function getWorkspaceTree(path: string, sessionId?: string, agentId?: string) {
  return http.request<WorkspaceListing>(
    `/api/workspace/tree?${query({path, session: sessionId, agent_id: agentId})}`,
  );
}

const sessionPath = (sessionId: string, tail: string) =>
  `/api/sessions/${encodeURIComponent(sessionId)}/${tail}`;

export async function getContextUsage(sessionId: string, agentId?: string) {
  return http.request<ContextUsage>(`${sessionPath(sessionId, 'context_usage')}?${query({agent_id: agentId})}`);
}

export async function clearContext(sessionId: string, agentId?: string) {
  return http.request<{context_start_seq: number}>(sessionPath(sessionId, 'clear_context'), {
    body: {agent_id: agentId},
  });
}

export async function compactContext(sessionId: string, agentId?: string) {
  return http.request<{ok: boolean; compacted_turns: number; usage: ContextUsage | null}>(
    sessionPath(sessionId, 'compact_context'),
    {body: {agent_id: agentId}, timeoutMs: 120_000},
  );
}

export async function getAgents() {
  return http.request<AgentsResponse>('/api/agents');
}

export type AgentPatch = Partial<
  Pick<AgentProfile, 'name' | 'description' | 'enabled' | 'skills'> & {
    model: string;
    bot_type: string;
    /** Null moves an Agent off its external engine onto CowAgent, for good. */
    engine: AgentEngine | null;
  }
>;

export async function updateAgent(agentId: string, patch: AgentPatch, revision?: string) {
  return http.request<{revision?: string}>('/api/agents', {
    body: {action: 'update', id: agentId, revision, ...patch},
  });
}

export interface PersonaFields {
  name?: string;
  user_name?: string;
  personality?: string;
}

/** First-run profile: roster name plus the matching AGENT.md / USER.md fields; blank ones are left alone. */
export async function setAgentPersona(agentId: string, fields: PersonaFields) {
  return http.request<{result?: {written: string[]}}>('/api/agents', {
    body: {action: 'set_persona', id: agentId, ...fields},
  });
}

/** Removes the Agent for good: its workspace and conversations go with it. */
export async function deleteAgent(agentId: string, revision?: string) {
  return http.request<{revision?: string}>('/api/agents', {
    body: {action: 'delete', id: agentId, revision},
  });
}

/** Symlink vs own knowledge directory; not a roster revision edit. */
export async function setAgentKnowledgeMode(agentId: string, mode: 'shared' | 'own') {
  return http.request<{status?: string}>('/api/agents', {
    body: {action: 'set_knowledge_mode', id: agentId, mode},
  });
}

/** A blank `cloneFrom` starts from scratch; otherwise persona, skills and knowledge are copied. */
export async function createAgent(fields: {id: string; name: string; description: string; cloneFrom?: string}) {
  return http.request<{revision?: string}>('/api/agents', {
    body: {
      action: 'create',
      id: fields.id,
      name: fields.name,
      description: fields.description,
      clone_from: fields.cloneFrom || null,
    },
  });
}

/** Engine catalog, checks and installs: list_engines, check_engine, install_engine, engine_job. */
export async function agentEngineAction<T>(body: Record<string, unknown>) {
  const res = await http.request<{result: T}>('/api/agents', {body});
  return res.result;
}

export async function uploadAgentAvatar(agentId: string, file: PickedFile) {
  const form = new FormData();
  appendFile(form, 'avatar', file);
  return http.upload<{revision?: string}>(`/api/agents/${encodeURIComponent(agentId)}/avatar`, form);
}

const agentFilePath = (agentId: string, name: AgentCoreFile) =>
  `/api/agents/${encodeURIComponent(agentId)}/files/${encodeURIComponent(name)}`;

export async function getAgentFile(agentId: string, name: AgentCoreFile) {
  return http.request<AgentCoreFileContent & {exists?: boolean}>(agentFilePath(agentId, name));
}

export async function saveAgentFile(agentId: string, name: AgentCoreFile, content: string, revision: string) {
  return http.request<AgentCoreFileContent>(agentFilePath(agentId, name), {
    method: 'PUT',
    body: {content, revision},
  });
}

/** Uploaded avatars are served behind auth, so the token rides in the query. */
export function agentAvatarUrl(agent: {id: string; avatar_rev?: string}): string {
  return http.url(
    `/api/agents/${encodeURIComponent(agent.id)}/avatar?${query({v: agent.avatar_rev, token: http.confirmedToken()})}`,
  );
}

export async function getVersion() {
  return http.request<VersionInfo>('/api/version');
}

export async function getConfig() {
  return http.request<GlobalConfig>('/config');
}

/** Setting `web_password` voids every token; newer servers hand back `auth_token` signed with the new one. */
export async function updateConfig(updates: ConfigUpdates) {
  return http.request<{applied: ConfigUpdates; warning?: string | null; auth_token?: string}>('/config', {
    body: {updates},
  });
}

export async function getModels() {
  return http.request<ModelsState>('/api/models');
}

export async function setChatModel(providerId: string, model: string) {
  return http.request<{applied: Record<string, unknown>}>('/api/models', {
    body: {action: 'set_capability', capability: 'chat', provider_id: providerId, model},
  });
}

export async function setChatFallback(enabled: boolean, chain: FallbackLink[]) {
  return http.request<{applied: {enabled: boolean; chain: FallbackLink[]}}>('/api/models', {
    body: {action: 'set_capability', capability: 'chat_fallback', enabled, chain},
  });
}

/** An empty key leaves the stored one untouched; the server never returns it unmasked. */
export async function setProviderCredential(providerId: string, apiKey: string, apiBase?: string) {
  return http.request<{status: string}>('/api/models', {
    body: {
      action: 'set_provider',
      provider_id: providerId,
      api_key: apiKey,
      ...(apiBase === undefined ? {} : {api_base: apiBase}),
    },
  });
}

export interface CowAgentLoginState {
  phase: 'idle' | 'starting' | 'waiting' | 'done' | 'denied' | 'expired' | 'error';
  configured?: boolean;
  user_code?: string;
  verification_uri_complete?: string;
  account_name?: string;
  message_key?: string;
}

/** CowAgent account sign-in on the server: it shows a code, the user approves it in a browser, the key is saved. */
export async function cowagentLogin(action: 'start' | 'status' | 'cancel', body: Record<string, unknown> = {}) {
  return http.request<CowAgentLoginState>('/api/models', {body: {action: `cowagent_login_${action}`, ...body}});
}

/** Forgets a built-in vendor's key and base. */
export async function clearProviderCredential(providerId: string) {
  return http.request<{status: string}>('/api/models', {body: {action: 'delete_provider', provider_id: providerId}});
}

export interface CapabilityChoice {
  capability: CapabilityKey;
  /** Empty means automatic (vision, image, asr) or switched off (embedding). */
  provider_id: string;
  model?: string;
  voice?: string;
}

export async function setCapability(choice: CapabilityChoice) {
  return http.request<{applied: Record<string, unknown>}>('/api/models', {
    body: {action: 'set_capability', ...choice},
  });
}

export async function setVoiceReplyMode(mode: VoiceReplyMode) {
  return http.request<{status: string}>('/api/models', {body: {action: 'set_voice_reply_mode', mode}});
}

export async function setSearchStrategy(strategy: 'auto' | 'fixed', provider?: string) {
  return http.request<{status: string}>('/api/models', {
    body: {action: 'set_capability', capability: 'search', strategy, ...(provider ? {provider} : {})},
  });
}

/** `anonymous` keyless mode exists for AnySearch and Keenable; SearXNG takes a URL instead of a key. */
export async function setSearchCredential(provider: string, cred: {api_key?: string; url?: string; anonymous?: boolean}) {
  return http.request<{status: string}>('/api/models', {
    body: {action: 'set_search_credential', provider, ...cred},
  });
}

/** Creates when `id` is absent; an omitted `api_key` keeps the stored one. */
export async function setCustomProvider(fields: {id?: string; name: string; api_base: string; api_key?: string; model?: string}) {
  return http.request<{status: string; id?: string}>('/api/models', {
    body: {action: 'set_custom_provider', ...fields},
  });
}

export async function deleteCustomProvider(id: string) {
  return http.request<{status: string}>('/api/models', {body: {action: 'delete_custom_provider', id}});
}

/** A custom vendor has no presets, so its catalog is the whole model list. */
export async function saveCustomCatalog(providerId: string, models: CatalogModel[]) {
  return http.request<{status: string}>('/api/models', {
    body: {action: 'save_catalog', provider_id: providerId, models, hidden: []},
  });
}

export async function getIntegrations() {
  return http.request<IntegrationsState>('/api/integrations');
}

/** Empty restores automatic detection. */
export async function savePublicUrl(publicUrl: string) {
  return http.request<{status: string; public_url: string}>('/api/integrations', {
    method: 'PUT',
    body: {public_url: publicUrl},
  });
}

const SHARES = '/api/guest-shares';
const shareSlug = (slug: string) => `${SHARES}/${encodeURIComponent(slug)}`;

export type GuestShareAction = 'confirm' | 'reset-link' | 'disable' | 'enable';

export async function getGuestShares() {
  return http.request<GuestSharesOverview>(SHARES);
}

export async function setGuestSharesEnabled(enabled: boolean) {
  return http.request<{feature: GuestSharesOverview['feature']}>(SHARES, {method: 'PUT', body: {enabled}});
}

export async function getGuestShare(slug: string) {
  return http.request<{share: GuestShare}>(shareSlug(slug));
}

export async function createGuestShare(config: GuestShareConfig, guestMd: string) {
  return http.request<{share: GuestShare}>(SHARES, {body: {config, guest_md: guestMd}});
}

export async function updateGuestShare(slug: string, config: GuestShareConfig, guestMd?: string) {
  return http.request<{share: GuestShare}>(shareSlug(slug), {
    method: 'PUT',
    body: {config, ...(guestMd === undefined ? {} : {guest_md: guestMd})},
  });
}

export async function deleteGuestShare(slug: string) {
  return http.request<{status: string}>(shareSlug(slug), {method: 'DELETE'});
}

export async function guestShareAction(slug: string, action: GuestShareAction) {
  return http.request<{share: GuestShare}>(`${shareSlug(slug)}/${action}`, {method: 'POST', body: {}});
}

export async function setGuestSharePassword(slug: string, password: string) {
  return http.request<{share: GuestShare}>(`${shareSlug(slug)}/password`, {body: {password}});
}

export async function getGuestShareLogs(slug: string) {
  return http.request<{sessions?: GuestShareSession[]}>(`${shareSlug(slug)}/logs`);
}

export async function getGuestShareLog(slug: string, sessionId: string) {
  return http.request<{records?: GuestShareRecord[]}>(`${shareSlug(slug)}/logs/${encodeURIComponent(sessionId)}`);
}

export async function getExternalApi() {
  return http.request<ExternalApiState>('/api/external_api');
}

export async function setExternalApi(action: 'enable' | 'disable' | 'regenerate') {
  return http.request<ExternalApiState>('/api/external_api', {body: {action}});
}

/** mcp.json is shared unless an Agent has its own; `agentId` undefined reads the default Agent's. */
export async function getMcpServers(agentId?: string) {
  return http.request<{servers: McpServer[]; path?: string}>(`/api/mcp/servers?${query({agent_id: agentId})}`);
}

/** The whole list is written back; fields the editor never saw are kept by the server. */
export async function saveMcpServers(servers: McpServer[], agentId?: string) {
  return http.request<{servers: McpServer[]}>('/api/mcp/servers', {
    method: 'PUT',
    body: {servers: servers.map(s => omit(s, ['status'])), agent_id: agentId},
  });
}

/** A failed probe comes back as {status: "error", ok: false}, which is a result, not a fault. */
export async function testMcpServer(server: McpServer): Promise<McpProbe> {
  // A stopped server is still worth probing: that is how one checks it before turning it on.
  const cfg = {...omit(server, ['status']), disabled: false};
  try {
    return await http.request<McpProbe>('/api/mcp/servers/test', {body: {server: cfg}, timeoutMs: 45_000});
  } catch (e) {
    if (e instanceof ApiError && e.kind === 'server') {
      // The probe's own failures are fixed English phrases; screens word those themselves.
      if (e.message === 'needs authorization') {
        return {ok: false, needs_auth: true, tools: []};
      }
      return {ok: false, error: e.message === 'initialization failed' ? undefined : e.message, tools: []};
    }
    throw e;
  }
}

export type LogEvent =
  | {type: 'init'; content: string}
  | {type: 'line'; content: string}
  | {type: 'error'; message: string};

/** Replays the tail of run.log, then follows it; the server closes after ten minutes. */
export function openLogStream(onEvent: (event: LogEvent) => void, onClose: (error?: Error) => void): EventStreamHandle {
  return openEventStream<LogEvent>({
    url: http.url('/api/logs'),
    headers: http.authHeaders(),
    onEvent,
    onClose,
  });
}

export function logDownloadUrl(): string {
  return http.url(`/api/logs/download?${query({token: http.confirmedToken()})}`);
}

export async function getTaskRuns(opts: {taskId?: string; limit?: number; offset?: number} = {}) {
  return http.request<{runs: TaskRun[]}>(
    `/api/scheduler/runs?${query({task_id: opts.taskId, limit: opts.limit ?? 50, offset: opts.offset})}`,
  );
}

export async function getTaskRun(runId: string) {
  return http.request<{run: TaskRun}>(`/api/scheduler/runs/detail?${query({run_id: runId})}`);
}

export async function deleteTaskRun(runId: string) {
  return http.request<{status: string}>('/api/scheduler/runs/delete', {body: {run_id: runId}});
}

export async function runTaskNow(taskId: string, agentId?: string) {
  return http.request<{message?: string}>('/api/scheduler/run', {body: {task_id: taskId, agent_id: agentId}});
}

export async function getMenu() {
  return http.request<{menu: MenuDoc | null}>('/api/menu');
}

export async function saveMenu(menu: MenuDoc | null) {
  return http.request<{menu: MenuDoc | null}>('/api/menu', {body: {menu}});
}

export async function getArtifacts(opts: {
  kind?: string;
  q?: string;
  path?: string;
  offset?: number;
  limit?: number;
}) {
  return http.request<ArtifactsPage>(
    `/api/artifacts?${query({scope: 'all', limit: 60, ...opts})}`,
  );
}

export async function pinArtifact(id: number, agentId: string, pinned: boolean) {
  return http.request<{status: string}>('/api/artifacts/pin', {
    body: {id, agent_id: agentId, pinned},
  });
}

export async function getSkills(agentId?: string) {
  return http.request<{skills: Skill[]}>(`/api/skills?${query({agent_id: agentId})}`);
}

export async function getTools() {
  return http.request<{tools: ToolInfo[]}>('/api/tools');
}

export async function setSkillEnabled(name: string, enabled: boolean, agentId?: string) {
  return http.request<{status: string}>('/api/skills', {
    body: {action: enabled ? 'open' : 'close', name, agent_id: agentId},
  });
}

export async function deleteSkill(name: string, agentId?: string) {
  return http.request<{status: string}>('/api/skills', {body: {action: 'delete', name, agent_id: agentId}});
}

export async function getSkillFiles(name: string, agentId?: string) {
  return http.request<{files: SkillFile[]; truncated?: boolean}>(
    `/api/skills/files?${query({name, agent_id: agentId})}`,
  );
}

/** `path` is a file inside the skill's directory; omitted, its SKILL.md. */
export async function readSkillFile(name: string, path?: string, agentId?: string) {
  return http.request<SkillContent>(`/api/skills/content?${query({name, path, agent_id: agentId})}`);
}

/** A stale `expectedMtime` fails with an ApiError whose body carries `code: "conflict"`. */
export async function writeSkillFile(
  name: string,
  path: string | undefined,
  content: string,
  expectedMtime: number | null,
  agentId?: string,
) {
  return http.request<{path: string; size: number; mtime: number}>('/api/skills/content', {
    body: {name, path: path ?? '', content, expected_mtime: expectedMtime, agent_id: agentId},
  });
}

/** `name` is a title; the server reduces it to the hyphen-case name the directory uses. */
export async function createSkill(fields: {name: string; description: string; body: string}, agentId?: string) {
  const form = new FormData();
  form.append('name', fields.name);
  form.append('description', fields.description);
  form.append('body', fields.body);
  // In the query, not the form: web.py merges the two, and a field in both arrives as a list.
  return http.upload<{name: string; files: string[]}>(`/api/skills/create?${query({agent_id: agentId})}`, form);
}

/** Fetches a skill into a staging area so it can be reviewed before it is installed. */
export async function previewSkill(source: SkillMarketSource, value: string, agentId?: string) {
  return http.request<SkillPreview>('/api/skills', {
    body: {action: 'preview', source, value, agent_id: agentId},
    timeoutMs: 120_000,
  });
}

/** Stages an uploaded archive or SKILL.md for preview. */
export async function uploadSkill(files: PickedFile[], agentId?: string) {
  const form = new FormData();
  files.forEach(f => {
    appendFile(form, 'files', f);
    form.append('paths', f.name);
  });
  return http.upload<SkillPreview>(`/api/skills/upload?${query({agent_id: agentId})}`, form);
}

/** One page of the Skill Hub catalog, or the hits for `q`. */
export async function getHubSkills(q: string, page: number, lang: string) {
  return http.request<{skills: HubSkill[]; has_more?: boolean}>('/api/skills', {
    body: {action: 'hub_list', q, page, lang},
  });
}

export async function installHubSkill(skill: HubSkill, agentId?: string) {
  return http.request<{installed: string[]}>('/api/skills', {
    body: {
      action: 'install',
      name: skill.name,
      meta: {display_name: skill.display_name, display_description: skill.description, version: skill.version},
      agent_id: agentId,
    },
    timeoutMs: 120_000,
  });
}

export async function confirmSkillInstall(token: string, names: string[], agentId?: string) {
  return http.request<{installed: string[]}>('/api/skills', {
    body: {action: 'confirm', token, names, agent_id: agentId},
    timeoutMs: 120_000,
  });
}

export async function discardSkillPreview(token: string) {
  return http.request<{status: string}>('/api/skills', {body: {action: 'discard', token}}).catch(() => undefined);
}

export async function getScheduledTasks() {
  return http.request<{tasks: ScheduledTask[]}>('/api/scheduler');
}

/** One task by id, whichever Agent owns it; null once it no longer exists. */
export async function getScheduledTask(taskId: string): Promise<ScheduledTask | null> {
  const res = await http.request<{tasks?: ScheduledTask[]}>(`/api/scheduler?${query({task_id: taskId})}`);
  return res.tasks?.[0] ?? null;
}

export async function toggleScheduledTask(taskId: string, enabled: boolean) {
  return http.request<{status: string; task?: ScheduledTask}>('/api/scheduler/toggle', {
    body: {task_id: taskId, enabled},
  });
}

export interface TaskDraft {
  name: string;
  enabled: boolean;
  schedule: TaskSchedule;
  action: TaskAction;
  /** Who runs a console-only task; a channel task follows its bot's Agent instead. */
  agent_id?: string;
}

/** The recipient must already be in the trusted directory; the server fills in who they are. */
export async function createScheduledTask(draft: TaskDraft) {
  return http.request<{task?: ScheduledTask}>('/api/scheduler/create', {body: draft});
}

export async function updateScheduledTask(task: ScheduledTask, draft: Omit<TaskDraft, 'schedule'> & {schedule?: TaskSchedule}) {
  return http.request<{task?: ScheduledTask}>('/api/scheduler/update', {
    body: {task_id: task.id, agent_id: task.agent_id || '', ...draft},
  });
}

export async function deleteScheduledTask(task: ScheduledTask) {
  return http.request<{status: string}>('/api/scheduler/delete', {
    body: {task_id: task.id, agent_id: task.agent_id || ''},
  });
}

export async function getTaskInstances() {
  return http.request<{instances: TaskInstance[]}>('/api/scheduler/instances');
}

export async function getTaskRecipients() {
  return http.request<{recipients: TaskRecipient[]}>('/api/scheduler/recipients');
}

/** `bounds` are the local midnights around the days shown, at most 15 of them. */
export async function getScheduleCalendar(bounds: number[]) {
  return http.request<ScheduleCalendar>(`/api/scheduler/calendar?${query({bounds: bounds.join(',')})}`);
}

/** `finishedAfter` (epoch seconds) keeps to tasks finished since then, `total` included; older servers ignore it. */
export async function getBoardTasks(
  opts: {status?: string; source?: string; limit?: number; offset?: number; before?: string; finishedAfter?: number} = {},
) {
  return http.request<BoardTasksPage>(
    `/api/tasks?${query({
      limit: opts.limit ?? 300,
      offset: opts.offset,
      before: opts.before,
      finished_after: opts.finishedAfter,
      status: opts.status,
      source: opts.source,
    })}`,
  );
}

export async function getBoardTask(taskId: number) {
  return http.request<{task: BoardTask; approvals: TaskApproval[]}>(`/api/tasks/${taskId}`);
}

/** `target` null reports to the console only; `agentId` empty runs it as the default Agent. */
export async function createBoardTask(fields: {
  prompt: string;
  title?: string;
  agentId?: string;
  target: {instance_id: string; receiver: string} | null;
  checkpoints: string[];
  /** Absent runs it on its Agent's own model. */
  model?: {provider: string; model: string} | null;
}) {
  return http.request<{task: BoardTask}>('/api/tasks', {
    body: {
      prompt: fields.prompt,
      title: fields.title,
      agent_id: fields.agentId,
      target: fields.target,
      checkpoints: fields.checkpoints,
      model: fields.model?.model ?? '',
      provider: fields.model?.provider ?? '',
    },
  });
}

/** The models a new task can run on, as the chat's model switcher lists them. */
export async function getTaskModels() {
  return http.request<{providers: ModelProvider[]}>('/api/tasks/models');
}

export async function boardTaskAction(taskId: number, action: 'cancel' | 'retry' | 'delete' | 'read') {
  return http.request<{status: string}>(`/api/tasks/${taskId}/${action}`, {body: {}});
}

export async function updateBoardTask(
  taskId: number,
  changes: {target?: {instance_id: string; receiver: string} | null; checkpoints?: string[]},
) {
  return http.request<{task: BoardTask}>(`/api/tasks/${taskId}/update`, {body: changes});
}

/** `steer`: the running round takes it after its current step; otherwise it queues or starts a round. */
export async function replyBoardTask(
  taskId: number,
  message: string,
  attachments: {name: string; path: string; kind: string}[] = [],
) {
  const files = attachments.map(a => ({file_path: a.path, file_name: a.name, file_type: a.kind}));
  return http.request<{mode: string}>(`/api/tasks/${taskId}/reply`, {body: {message, attachments: files}});
}

/** With `etag` from the last answer, the server holds the request up to `wait` seconds until the counts move. */
export async function getTaskSummary(since: number, wait?: {seconds: number; etag: string}) {
  return http.request<TaskSummary>(
    `/api/tasks/summary?${query({since, wait: wait?.seconds, etag: wait?.etag})}`,
    wait ? {timeoutMs: wait.seconds * 1000 + HTTP_TIMEOUT_MS} : undefined,
  );
}

export async function getTaskInbox(opts: {before?: string; limit?: number} = {}) {
  return http.request<InboxPage>(`/api/tasks/inbox?${query({limit: opts.limit, before: opts.before})}`);
}

export async function markInboxRead() {
  return http.request<{marked: number}>('/api/tasks/inbox', {body: {}});
}

/** `cursor` (null on the last page) is absent on a server that returns one page only. */
export async function getApprovals(status = 'pending', opts: {limit?: number; before?: string} = {}) {
  return http.request<{approvals: TaskApproval[]; cursor?: string | null}>(
    `/api/approvals?${query({status, limit: opts.limit, before: opts.before})}`,
  );
}

/** `choice` is the index of the option picked, on an approval that offers some. */
export async function decideApproval(approvalId: number, decision: 'approve' | 'reject', note = '', choice?: number) {
  return http.request<{approval: TaskApproval}>(`/api/approvals/${approvalId}/decide`, {
    body: {decision, note: note || undefined, choice},
  });
}

export async function getMemoryFiles(opts: {
  category?: MemoryCategory;
  agentId?: string;
  page?: number;
  pageSize?: number;
} = {}) {
  return http.request<MemoryPage>(
    `/api/memory?${query({
      page: opts.page ?? 1,
      page_size: opts.pageSize ?? 50,
      category: opts.category ?? 'memory',
      agent_id: opts.agentId,
    })}`,
  );
}

export async function getMemoryContent(filename: string, category: MemoryCategory, agentId?: string) {
  return http.request<MemoryContent>(`/api/memory/content?${query({filename, category, agent_id: agentId})}`);
}

/**
 * Without `sessionId` this reads the Agent's state root, where memory lives; with it, the
 * project folder the session works in.
 */
export async function readWorkspaceText(path: string, agentId?: string, sessionId?: string) {
  return http.request<WorkspaceText>(`/api/workspace/read?${query({path, agent_id: agentId, session: sessionId})}`);
}

/** Files and folders whose name matches `q`, rooted where the session works. */
export async function searchWorkspace(q: string, sessionId?: string, agentId?: string, limit = 12) {
  return http.request<{results: WorkspaceHit[]}>(
    `/api/workspace/search?${query({q, limit, session: sessionId, agent_id: agentId})}`,
  );
}

/** A stale `expectedMtime` fails with an ApiError whose body carries `code: "conflict"`. */
export async function writeWorkspaceText(
  path: string,
  content: string,
  expectedMtime: number | null,
  agentId?: string,
  sessionId?: string,
) {
  return http.request<{path: string; size: number; mtime: number}>('/api/workspace/write', {
    body: {path, content, expected_mtime: expectedMtime, agent_id: agentId, session: sessionId},
  });
}

export async function getKnowledgeTree(agentId?: string) {
  return http.request<KnowledgeTree>(`/api/knowledge/list?${query({agent_id: agentId})}`);
}

export async function getKnowledgeDoc(path: string, agentId?: string) {
  return http.request<KnowledgeDoc>(`/api/knowledge/read?${query({path, agent_id: agentId})}`);
}

export async function getKnowledgeGraph(agentId?: string) {
  return http.request<KnowledgeGraph>(`/api/knowledge/graph?${query({agent_id: agentId})}`);
}

/** A stale `update_document` fails with an ApiError whose body carries `payload.conflict`. */
export async function knowledgeAction<P = Record<string, unknown>>(req: KnowledgeAction, agentId?: string) {
  const res = await http.request<{payload: P}>('/api/knowledge/action', {
    body: {...req, agent_id: agentId},
    timeoutMs: 60_000,
  });
  return res.payload;
}

/** Same-named files are kept side by side rather than skipped or overwritten. */
export async function importKnowledge(files: PickedFile[], targetCategory: string, agentId?: string) {
  const form = new FormData();
  form.append('target_category', targetCategory);
  form.append('conflict_strategy', 'rename');
  files.forEach(f => appendFile(form, 'files', f));
  const res = await http.upload<{payload: KnowledgeImportResult}>(
    `/api/knowledge/import?${query({agent_id: agentId})}`,
    form,
  );
  return res.payload;
}

export async function getChannels() {
  return http.request<ChannelsResponse>(`/api/channels?lang=${getLang()}`);
}

export async function listContacts(source = '', search = '') {
  return http.request<{
    status: string;
    contacts?: Contact[];
    sources?: string[];
    profiles?: {slug: string; name: string}[];
    message?: string;
  }>('/api/channels', {body: {action: 'contacts_list', source, query: search}});
}

/** `instanceId` empty means the channel's only bot. Personal channels reject these. */
function channelAccessCall<T>(action: string, channel: string, instanceId: string, extra: Record<string, unknown> = {}) {
  return http.request<T>('/api/channels', {body: {action, channel, instance_id: instanceId, ...extra}});
}

export async function getChannelAccess(channel: string, instanceId: string) {
  return channelAccessCall<ChannelAccess>('access_get', channel, instanceId);
}

/** `guest` replaces the guest settings; leaving it out keeps them. */
export async function setChannelOthers(
  channel: string,
  instanceId: string,
  others: ChannelAccess['others'],
  guest?: ChannelAccess['guest'],
) {
  return channelAccessCall<ChannelAccess>('access_set_others', channel, instanceId, guest ? {others, guest} : {others});
}

export async function setChannelAdmin(channel: string, instanceId: string, id: string, admin: boolean, name = '') {
  return channelAccessCall<ChannelAccess>('access_set_admin', channel, instanceId, {id, admin, name});
}

/** A one-time code; whoever sends `/claim <code>` to the bot privately becomes an admin. */
export async function startChannelClaim(channel: string, instanceId: string) {
  return channelAccessCall<{code: string; expires_in: number}>('access_claim', channel, instanceId);
}

export async function getChannelClaim(channel: string, instanceId: string) {
  return channelAccessCall<{pending: boolean; claimed_by: {id: string; name?: string} | null}>(
    'access_claim_status',
    channel,
    instanceId,
  );
}

/** An empty name or avatar clears that override. */
export async function setContactAlias(
  contact: Pick<Contact, 'instance_id' | 'id' | 'kind'>,
  name: string,
  avatar: string,
) {
  return http.request<{status: string; contact?: Contact; message?: string}>('/api/channels', {
    body: {
      action: 'contacts_set_alias',
      instance_id: contact.instance_id,
      id: contact.id,
      kind: contact.kind,
      name,
      avatar,
    },
  });
}

export type ChannelAction = 'save' | 'connect' | 'disconnect';

/**
 * `instanceId` matters only in multi-Agent mode: an empty string creates a new
 * bot, a real id edits that one, and leaving it out takes the per-type path.
 */
export async function channelAction(
  action: ChannelAction,
  channel: string,
  config?: Record<string, unknown>,
  instanceId?: string,
) {
  const body: Record<string, unknown> = {action, channel, config};
  if (instanceId !== undefined) {
    body.instance_id = instanceId;
  }
  return http.request<{status: string; instance_id?: string; downloading?: boolean; needs_admin?: boolean}>(
    '/api/channels',
    {body},
  );
}

export async function renameChannelInstance(channel: string, instanceId: string, name: string) {
  return http.request<{instance_id?: string; name?: string}>('/api/channels', {
    body: {action: 'rename', channel, instance_id: instanceId, name},
  });
}

/** Owner first, then teammates; an empty owner follows the default Agent. Applies without a restart. */
export async function bindChannelInstance(channelType: string, instanceId: string, ownerId: string, members: string[]) {
  return http.request('/api/agents', {
    body: {action: 'bind_channel_instance', channel_type: channelType, instance_id: instanceId, agent_id: ownerId, members},
  });
}

export async function getWeixinQr(instanceId?: string) {
  return http.request<QrPayload>(`/api/weixin/qrlogin?${query({instance_id: instanceId})}`, {timeoutMs: 30_000});
}

/** The server long-polls WeChat for about ten seconds. */
export async function pollWeixinQr() {
  return http.request<QrPayload & {qr_status?: string}>('/api/weixin/qrlogin', {
    body: {action: 'poll'},
    timeoutMs: 30_000,
  });
}

export async function getFeishuRegister() {
  return http.request<QrPayload & {register_status?: string}>('/api/feishu/register', {timeoutMs: 30_000});
}

export async function pollFeishuRegister() {
  return http.request<QrPayload & {register_status?: string; app_id?: string; app_secret?: string}>(
    '/api/feishu/register',
    {body: {action: 'poll'}, timeoutMs: 30_000},
  );
}

export async function listDevices() {
  return http.request<DeviceList>('/api/devices');
}

/** Renames the server itself; an empty name goes back to the computer's. */
export async function renameInstance(name: string) {
  return http.request<{instance: DeviceInstance}>('/api/device', {method: 'PATCH', body: {name}});
}

export async function renameDevice(id: string, name: string) {
  return http.request<{device: PairedDevice}>(`/api/devices/${encodeURIComponent(id)}`, {
    method: 'PATCH',
    body: {name},
  });
}

export async function removeDevice(id: string) {
  return http.request(`/api/devices/${encodeURIComponent(id)}`, {method: 'DELETE'});
}

/** `baseUrl` is the address this app reaches the server at, offered to the other device among the LAN ones. */
export async function createPairing(baseUrl: string) {
  return http.request<PairingCode>('/api/pairing', {body: {base_url: baseUrl}});
}

export async function getPairing(id: string) {
  return http.request<{state: 'pending' | 'paired' | 'expired'; device?: PairedDevice}>(
    `/api/pairing/${encodeURIComponent(id)}`,
  );
}

// Asset sync and change history. Refusals come back as ApiError('server') whose
// body carries `reason` (and `paths` for a revert blocked by later changes).

export async function getAssetsStatus() {
  return http.request<{sync: AssetsSync}>('/api/assets/status');
}

export async function assetsSync(body: SyncAction, client: HttpClient = http) {
  // Joining tries every address in the link, each with its own probe and pairing wait.
  const timeoutMs = body.action === 'join' ? 90_000 : 30_000;
  return client.request<{sync?: AssetsSync}>('/api/assets/sync', {body, timeoutMs});
}

/** Newest first; with `path`, only the versions that changed that file. */
export async function getAssetsLog(limit: number, offset = 0, path = '') {
  return http.request<{versions: AssetVersion[]; more?: boolean}>(
    `/api/assets/log?${query({limit, offset, path: path || undefined})}`,
  );
}

/** A version and the files it changed, without their diffs: one file's diff is fetched when opened. */
export async function getAssetsVersion(id: string) {
  return http.request<{version: AssetVersionDetail}>(`/api/assets/versions/${encodeURIComponent(id)}?diffs=0`);
}

export async function getAssetsFileDiff(id: string, path: string): Promise<AssetFileDiff> {
  const res = await http.request<{file?: AssetFileDiff; version?: AssetVersionDetail}>(
    `/api/assets/versions/${encodeURIComponent(id)}?${query({path})}`,
  );
  // A server from before per-file diffs answers with the whole version.
  const file = res.file ?? res.version?.files.find(f => f.path === path);
  if (!file || !Array.isArray(file.lines)) {
    throw new ApiError('invalid_response', 'No diff for this file');
  }
  return file as AssetFileDiff;
}

export async function revertAssetsVersion(id: string) {
  return http.request<{version?: string}>(`/api/assets/versions/${encodeURIComponent(id)}`, {
    body: {action: 'revert'},
  });
}

/** Puts `path` back as it was in `version`. */
export async function restoreAsset(path: string, version: string) {
  return http.request<{version?: string}>('/api/assets/restore', {body: {path, version}});
}

export async function compareAsset(path: string, blob: string) {
  return http.request<{compare: AssetCompare}>(`/api/assets/compare?${query({path, blob})}`);
}

/** Absolute URL for a server-relative path such as an artifact preview. */
export function serverUrl(path: string): string {
  return /^https?:\/\//i.test(path) ? path : http.url(path);
}

/**
 * URL for a file on the server's disk. Image views cannot send headers on every
 * platform, so the token rides in the query string, which the server accepts.
 */
export function serverFileUrl(filePath: string): string {
  const token = http.confirmedToken();
  return http.url(`/api/file?${query({path: filePath, token})}`);
}

/** A server-relative link that sits behind auth, with the token added for the same reason. */
export function authedUrl(path: string): string {
  if (/^https?:\/\//i.test(path)) {
    return path;
  }
  const token = http.confirmedToken();
  if (!token) {
    return http.url(path);
  }
  return http.url(`${path}${path.includes('?') ? '&' : '?'}${query({token})}`);
}

export interface WorkspaceEntry {
  name: string;
  path?: string;
  abs_path?: string;
  is_dir?: boolean;
  kind?: string;
  previewable?: boolean;
  size?: number;
  raw_url?: string;
  preview_url?: string;
}

/** Preview and download links for a workspace-relative or absolute path. */
export async function resolveWorkspacePath(path: string, sessionId?: string, agentId?: string) {
  return http.request<{status: string; file?: WorkspaceEntry; message?: string}>(
    `/api/workspace/resolve?${query({path, session: sessionId, agent: agentId})}`,
  );
}

/**
 * Removes a stored turn. `cascade` also drops every turn that came after it,
 * which is what an edit needs before the message is sent again.
 */
export async function deleteMessages(
  sessionId: string,
  userSeq: number,
  opts: {deleteUser?: boolean; cascade?: boolean} = {},
  agentId?: string | null,
) {
  return http.request<{status: string; deleted?: number}>('/api/messages/delete', {
    body: {
      session_id: sessionId,
      user_seq: userSeq,
      delete_user: opts.deleteUser ?? true,
      cascade: !!opts.cascade,
      agent_id: agentId || undefined,
    },
  });
}

export async function cancelRequest(requestId: string, sessionId: string) {
  return http.request<{status: string}>('/cancel', {
    body: {request_id: requestId, session_id: sessionId},
  });
}

export function newSessionId(): string {
  return `session_${Date.now().toString(36)}${Math.random()
    .toString(36)
    .slice(2, 6)}`;
}
