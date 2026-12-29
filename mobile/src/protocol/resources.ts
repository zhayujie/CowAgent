/** Read models of the console endpoints the drawer pages show. */
import type {Artifact} from './events';

export interface AgentProfile {
  id: string;
  name: string;
  avatar?: string;
  avatar_rev?: string;
  workspace?: string;
  enabled?: boolean;
  description?: string;
  /** Unset means the Agent follows the global model. */
  model?: string | null;
  bot_type?: string | null;
  knowledge_mode?: 'shared' | 'own' | (string & {});
  skills?: string[] | null;
  /** Set when its turns run on an external program (Claude Code, Codex, ...); secret env values arrive masked. */
  engine?: AgentEngine | null;
}

export interface AgentEngine {
  protocol?: string;
  preset?: string;
  command?: string[] | string;
  args?: string[];
  cwd?: string;
  permission_mode?: string;
  timeout_seconds?: number;
  env?: Record<string, string>;
  share_assets?: boolean;
  [key: string]: unknown;
}

export interface AgentsResponse {
  default_agent_id: string;
  agents: AgentProfile[];
  /** Optimistic-lock token every roster edit must echo back. */
  revision?: string;
  /** Whether the server can start external engines; false on the phone's own kernel, absent on older servers. */
  engines?: boolean;
}

export const AGENT_CORE_FILES = ['AGENT.md', 'USER.md', 'RULE.md', 'MEMORY.md', 'BOOTSTRAP.md'] as const;
export type AgentCoreFile = (typeof AGENT_CORE_FILES)[number];

export interface AgentCoreFileContent {
  content: string;
  revision: string;
}

export interface ArtifactsPage {
  items: Artifact[];
  has_more: boolean;
}

export interface Skill {
  name: string;
  display_name?: string;
  description?: string;
  /** Shown in place of `description`, which stays what the Agent reads. */
  display_description?: string;
  source?: string;
  category?: string;
  enabled: boolean;
  icon?: string;
  version?: string;
  /** Epoch seconds the skill first showed up in the library. */
  installed_at?: number;
  /** Replaced from the installation on every start, so it reads as built-in and cannot be edited. */
  ships_with_install?: boolean;
  deletable?: boolean;
}

export interface ToolInfo {
  name: string;
  description?: string;
  /** "phone" for the tools the app carries out on the phone it runs on. */
  group?: 'phone';
  platforms?: string[];
}

/** One entry of a skill's directory, listed depth first in the order a tree draws them. */
export interface SkillFile {
  /** Relative to the skill's own directory. */
  path: string;
  name: string;
  depth: number;
  is_dir: boolean;
  kind: string;
  /** False for a bundled asset that would only print as mojibake. */
  text: boolean;
  size: number;
  mtime: number;
}

export interface SkillContent extends WorkspaceText {
  name: string;
  filename: string;
  ships_with_install: boolean;
}

/** A skill found in a fetched or uploaded package, shown before it is installed. */
export interface SkillPreviewItem {
  name: string;
  display_name?: string;
  description?: string;
  source?: string;
  file_count?: number;
  size?: number;
  /** A skill of this name is installed already and would be replaced. */
  exists?: boolean;
}

export interface SkillPreview {
  token: string;
  skills: SkillPreviewItem[];
}

export type SkillMarketSource = 'hub' | 'github' | 'clawhub';

/** A skill listed by the Skill Hub, in the language asked for. */
export interface HubSkill {
  name: string;
  display_name: string;
  description: string;
  version?: string;
  installed: boolean;
}

export type ScheduleType = 'cron' | 'interval' | 'once';
export type TaskActionType = 'send_message' | 'agent_task';

export interface TaskSchedule {
  type?: ScheduleType | (string & {});
  expression?: string;
  seconds?: number;
  /** ISO instant when `timezone` is set, else the server's naive local wall clock. */
  run_at?: string;
  timezone?: string;
}

export interface TaskAction {
  type?: TaskActionType | (string & {});
  content?: string;
  task_description?: string;
  /** For an agent task: the model it runs on; empty runs it on the Agent's own model. */
  model?: string;
  provider?: string;
  channel_type?: string;
  instance_id?: string;
  receiver?: string;
  receiver_name?: string;
  is_group?: boolean;
  notify_session_id?: string;
}

export interface ScheduledTask {
  id: string;
  name?: string;
  enabled: boolean;
  agent_id?: string;
  next_run_at?: string | number | null;
  schedule?: TaskSchedule;
  action?: TaskAction;
}

/** `GET /api/scheduler/instances`: a channel login a task can deliver through. */
export interface TaskInstance {
  instance_id: string;
  channel_type: string;
  name: string;
  channel_label?: string;
  agent_id?: string;
  recipient_count?: number;
}

/** `GET /api/scheduler/recipients`: someone who already messaged the Agent on a channel. */
export interface TaskRecipient {
  channel_type: string;
  instance_id?: string;
  receiver: string;
  name?: string;
  is_group?: boolean;
  session_id?: string;
  instance_name?: string;
}

/** `memory` is MEMORY.md plus the daily notes; `evolution` merges self-evolution logs and dream diaries. */
export type MemoryCategory = 'memory' | 'evolution' | 'dream';

export interface MemoryFile {
  filename: string;
  type: 'global' | 'daily' | 'evolution' | 'dream' | (string & {});
  size: number;
  updated_at: string;
}

/** `GET /api/memory/content`; `rel_path` is how the workspace editor addresses the file. */
export interface MemoryContent {
  filename: string;
  rel_path?: string;
  content: string;
}

/** `GET /api/workspace/read`. */
export interface WorkspaceText {
  path: string;
  content: string;
  mtime: number;
  editable: boolean;
  truncated?: boolean;
  lossy?: boolean;
  size?: number;
}

export interface WorkspaceHit {
  name: string;
  /** Relative to the session's working root. */
  path: string;
  is_dir?: boolean;
  kind?: string;
  /** Files only: where to fetch them, as a listing gives. */
  abs_path?: string;
  raw_url?: string;
  preview_url?: string;
  size?: number;
}

/** One row of `GET /api/workspace/tree`. */
export interface WorkspaceEntry {
  name: string;
  /** Relative to the session's working root. */
  path: string;
  abs_path: string;
  is_dir: boolean;
  kind: string;
  size: number;
  /** Unix seconds. */
  mtime: number;
  raw_url?: string;
  preview_url?: string;
}

export interface WorkspaceListing {
  path: string;
  root: string;
  /** Folders first, then files newest first. */
  entries: WorkspaceEntry[];
  /** The folder holds more than the server lists at once. */
  truncated: boolean;
}

/** An absolute directory on the computer the agent runs on. */
export interface FolderRef {
  path: string;
  name: string;
}

/** Where a session works: a project folder, or the Agent's own workspace when `current` is null. */
export interface ProjectState {
  current: FolderRef | null;
  default_workspace: string;
  /** Where a new project's folder is created. */
  projects_root: string;
  recents: FolderRef[];
}

export interface FolderListing {
  /** `__DRIVES__` on Windows stands for the list of drives, which is not itself a folder. */
  path: string;
  parent: string | null;
  dirs: FolderRef[];
}

export interface MemoryPage {
  list: MemoryFile[];
  total: number;
  page: number;
  page_size: number;
}

export interface KnowledgeFile {
  name: string;
  title?: string;
  size?: number;
}

export interface KnowledgeDir {
  dir: string;
  files: KnowledgeFile[];
  children?: KnowledgeDir[];
}

export interface KnowledgeTree {
  /** Missing while the knowledge directory doesn't exist yet. */
  root_files?: KnowledgeFile[];
  tree: KnowledgeDir[];
  /** Root files (index.md, log.md) are not counted. */
  stats?: {pages: number; size: number};
  enabled?: boolean;
  /** Where the base sits in the version history, '' when it is not kept there. */
  history_dir?: string;
}

/** `GET /api/knowledge/read`. index.md and log.md come back with `editable: false`. */
export interface KnowledgeDoc {
  path: string;
  content: string;
  mtime: number;
  editable: boolean;
  /** Absolute directory of the page, for images written relative to it. */
  dir?: string;
}

export interface KnowledgeGraph {
  nodes: {id: string; label: string; category: string}[];
  links: {source: string; target: string}[];
}

export type KnowledgeAction =
  | {action: 'create_category'; payload: {path: string}}
  | {action: 'rename_category'; payload: {path: string; new_path: string}}
  | {action: 'delete_category'; payload: {path: string; confirm: boolean}}
  | {action: 'create_document'; payload: {path: string; content: string; overwrite?: boolean}}
  | {action: 'update_document'; payload: {path: string; content: string; expected_mtime: number | null}}
  | {action: 'delete_documents'; payload: {paths: string[]}}
  | {action: 'move_documents'; payload: {paths: string[]; target_category: string}};

export interface KnowledgeImportResult {
  imported: number;
  skipped: number;
  failed: number;
  results: {path?: string; filename?: string; status: string; reason?: string}[];
}

export interface ChannelField {
  key: string;
  label: {zh?: string; en?: string} | string;
  type: 'text' | 'secret' | 'number' | 'bool';
  /** Secrets come back masked, e.g. `sk-1****abcd`. */
  value?: string | number | boolean | null;
  default?: string | number | boolean;
}

/** WeChat only: where the running channel's scan login stands. */
export type ChannelLoginStatus = 'idle' | 'waiting_scan' | 'scanned' | 'logged_in' | 'unknown' | string;

export interface ChannelInfo {
  /** The channel type, e.g. `feishu`. */
  name: string;
  label?: {zh?: string; en?: string} | string;
  active: boolean;
  fields?: ChannelField[];
  login_status?: ChannelLoginStatus;
  /** Multi-Agent instance cards only. */
  instance_id?: string;
  channel_type?: string;
  instance_name?: string;
  /** Owner Agent; empty follows the default Agent. */
  agent_id?: string;
  /** Teammates the owner may delegate to, in order. */
  members?: string[];
  project_dir?: string;
  /** Personal WeChat: only the account owner can message it. */
  personal?: boolean;
  /** Who else gets answered: '' everyone, 'blocked' nobody, 'guest' with limits. */
  access_others?: '' | 'blocked' | 'guest';
  /** An open channel (Telegram, Discord) nobody has been made the admin of yet. */
  access_unclaimed?: boolean;
}

/** Someone a channel or guest page has met. */
export interface Contact {
  id: string;
  kind: 'user' | 'group';
  channel_type: string;
  instance_id: string;
  /** The owner's alias when set, else the name the channel reported. */
  name: string;
  avatar: string;
  alias: string;
  alias_avatar: string;
  channel_name: string;
  channel_avatar: string;
  role: string;
  personal?: boolean;
  messages: number;
  last_seen: number;
}

/** Who a channel's bot answers: its admins always, everyone else by `others`. */
export interface ChannelAccess {
  others: '' | 'blocked' | 'guest';
  /** What everyone else gets in `guest` mode; `daily_messages` 0 means no limit. */
  guest: {tools: string[]; daily_messages: number};
  admins: Contact[];
  /** People who messaged the bot and are not admins yet. */
  contacts: Contact[];
  /** Someone the channel names as a likely admin, e.g. the app's owner; only while there are no admins. */
  suggested: {id: string; name: string} | null;
}

export interface ChannelsResponse {
  channels: ChannelInfo[];
  multi_agent?: boolean;
  /** Types that can run several bots at once in multi-Agent mode. */
  multi_instance_types?: string[];
  /** Multi-Agent mode: one card per running bot of a multi-instance type. */
  instances?: ChannelInfo[];
}

export interface QrPayload {
  status: string;
  qrcode_url?: string;
  /** A data URI, ready for an Image. */
  qr_image?: string;
  /** `channel`: the running WeChat channel owns the QR and logs itself in. */
  source?: string;
  message?: string;
}

export type PermissionMode = 'read-only' | 'workspace-write' | 'full-access';

/** Where a session's effective value comes from: its own pin, its Agent, or global config. */
export type SettingSource = 'session' | 'agent' | 'global';

export interface ModelProvider {
  id: string;
  label: string | {zh?: string; en?: string};
  models: string[];
  /** Display aliases keyed by model name. */
  labels?: Record<string, string>;
}

export interface SessionSettings {
  model: {
    model: string;
    provider: string;
    source: SettingSource;
    global?: {model: string; provider: string};
    agent?: {model: string; provider: string} | null;
    providers: ModelProvider[];
  };
  permission: {
    mode: PermissionMode;
    source: SettingSource;
    global: PermissionMode;
    modes: PermissionMode[];
  };
  team?: SessionTeam;
}

/** What `/upload` answers for a single file. */
export interface UploadedFile {
  file_path: string;
  file_name: string;
  file_type: 'image' | 'video' | 'file' | (string & {});
  preview_url?: string;
}

export interface AgentBadge {
  id: string;
  name: string;
  avatar?: string;
  avatar_rev?: string;
  available?: boolean;
}

/** The owner answers by default and can hand work to the members. */
export interface SessionTeam {
  owner: AgentBadge;
  members: AgentBadge[];
  candidates: AgentBadge[];
}

export interface ContextUsage {
  available: boolean;
  estimated?: boolean;
  restored?: boolean;
  model?: string | null;
  window?: number;
  limit?: number;
  used?: number;
  messages?: number;
  breakdown?: {system: number; tools: number; history: number; free: number};
}

export interface ReasoningMeta {
  supported: boolean;
  param?: string;
  default?: string;
  options?: {value: string; label: string}[];
}

/** `GET /config`: the console's basic settings tab. */
export interface GlobalConfig {
  /** The server as a device: its id and the name every client shows for it. */
  device?: {id: string; name: string};
  model: string;
  bot_type: string;
  use_linkai: boolean;
  agent_max_context_tokens: number;
  agent_max_context_turns: number;
  agent_max_steps: number;
  enable_thinking: boolean;
  reasoning_effort: string;
  /** Keyed `${provider}:${model.toLowerCase()}`, as the console writes it. */
  reasoning_effort_by_model?: Record<string, string>;
  self_evolution_enabled: boolean;
  subagent_enabled: boolean;
  agent_permission_mode: PermissionMode;
  permission_modes: PermissionMode[];
  web_password_masked?: string;
  providers: Record<
    string,
    {
      label: string | {zh?: string; en?: string};
      models: string[];
      reasoning?: ReasoningMeta;
      reasoning_by_model?: Record<string, ReasoningMeta>;
    }
  >;
}

export type ConfigUpdates = Partial<{
  agent_max_context_tokens: number;
  agent_max_context_turns: number;
  agent_max_steps: number;
  enable_thinking: boolean;
  reasoning_effort: string;
  /** Merged into the stored map server-side. */
  reasoning_effort_by_model: Record<string, string>;
  self_evolution_enabled: boolean;
  subagent_enabled: boolean;
  agent_permission_mode: PermissionMode;
  web_password: string;
  /** Server-side language for agent replies, logs and the CLI. */
  cow_lang: 'zh' | 'en';
}>;

export interface CatalogModel {
  name: string;
  capabilities?: string[];
  context_window?: number;
  max_output_tokens?: number;
}

export interface ProviderEntry {
  id: string;
  label: string | {zh?: string; en?: string};
  configured: boolean;
  is_custom?: boolean;
  api_key_field?: string | null;
  api_base_field?: string | null;
  api_key_masked?: string;
  api_base?: string;
  api_base_default?: string;
  api_base_placeholder?: string;
  /** Known bases to pick from, each with where its keys are issued. */
  api_base_presets?: {label: string | {zh?: string; en?: string}; value: string; keys_url?: string}[];
  /** `custom:<custom_id>` vendors carry their own display name. */
  custom_id?: string;
  custom_name?: string;
  catalog?: CatalogModel[];
  effective?: CatalogModel[];
  models: string[];
}

export interface FallbackLink {
  provider: string;
  model: string;
}

/** `GET /api/models`: vendors plus who serves each capability. */
export interface ModelsState {
  providers: ProviderEntry[];
  capabilities: {
    chat: {current_provider: string; current_model: string; providers?: string[]; use_linkai?: boolean};
    chat_fallback: {enabled: boolean; chain: FallbackLink[]};
    vision?: CapabilityPick;
    asr?: CapabilityPick;
    tts?: CapabilityPick;
    embedding?: CapabilityPick;
    image?: CapabilityPick;
    search?: SearchCapability;
  };
}

/** A model or voice option; the object form adds a short hint such as a voice's gender. */
export type ModelOption = string | {value: string; hint?: string};

export type VoiceReplyMode = 'off' | 'voice_if_voice' | 'always';

export interface CapabilityPick {
  editable?: boolean;
  strategy?: string;
  current_provider?: string;
  current_model?: string;
  current_voice?: string;
  current_dim?: number;
  suggested_provider?: string;
  fallback_provider?: string;
  fallback_model?: string;
  /** Provider ids that can serve this capability, in display order. */
  providers?: string[];
  /** Speech recognition only: the ones that transcribe while the user is still talking. */
  streaming_providers?: string[];
  provider_models?: Record<string, ModelOption[]>;
  /** Voices per provider; some vendors key them by model first. */
  provider_voices?: Record<string, ModelOption[] | Record<string, ModelOption[]>>;
  reply_mode?: VoiceReplyMode;
  note?: string;
}

export interface SearchProviderMeta {
  id: string;
  label: string | {zh?: string; en?: string};
  configured: boolean;
  needs_dedicated_key: boolean;
  api_key_masked?: string;
  anonymous?: boolean;
  needs_url?: boolean;
  url_masked?: string;
  api_base?: string;
}

export interface SearchCapability {
  providers: SearchProviderMeta[];
  strategy: 'auto' | 'fixed';
  current_provider?: string;
  fixed_provider?: string;
  configured_providers?: string[];
  available?: boolean;
}

export type CapabilityKey = 'vision' | 'image' | 'asr' | 'tts' | 'embedding';

/** `GET /api/integrations`: how this server is reached. */
export interface IntegrationsState {
  public_url: string;
  lan_urls: string[];
  /** This server's address on the relay it is connected to, else empty. */
  relay_url?: string;
  listen: {host: string; port: number};
  /** The desktop client owns the port. */
  port_fixed?: boolean;
  local_only: boolean;
  password_set: boolean;
}

export type GuestShareStatus = 'active' | 'unconfirmed' | 'password_missing' | 'disabled' | 'expired';

export interface GuestShareConfig {
  name?: string;
  language?: string;
  welcome?: string;
  suggested_questions?: string[];
  provider?: string;
  model?: string;
  tools?: string[];
  skills?: string[];
  references?: {path: string; note?: string}[];
  expires_at?: string;
  limits?: {daily_messages?: number};
  /** `allowed_origins` are the sites allowed to embed the page. */
  access?: {password_required?: boolean; allowed_origins?: string[]};
  network?: {enabled?: boolean};
  branding?: {color?: string; footer_text?: string; footer_url?: string};
  [key: string]: unknown;
}

export interface GuestShare {
  slug: string;
  name: string;
  status: GuestShareStatus;
  share_token: string;
  password_set: boolean;
  disabled: boolean;
  pending: string[];
  notices: string[];
  file_config: GuestShareConfig;
  effective_config: GuestShareConfig;
  logo_version?: string;
  raw_config?: GuestShareConfig;
  guest_md?: string;
}

/** One visitor conversation on a guest page, as its owner sees it. */
export interface GuestShareSession {
  session_id: string;
  /** The latest question, cut at 120 characters. */
  last: string;
  questions: number;
  created_at: number;
  updated_at: number;
  /** The visitor removed it on their side; the owner keeps the transcript. */
  deleted: boolean;
}

/** A turn of a visitor conversation; `event` marks a clear or a delete by the visitor. */
export interface GuestShareRecord {
  role: 'user' | 'assistant' | 'event';
  content?: string;
  ts: number;
  tokens?: number;
  status?: string;
  error?: string;
  event?: string;
  attachments?: string[];
  files?: {path?: string; file_name?: string}[];
  steps?: {type?: string; name?: string; is_error?: boolean}[];
}

export interface GuestSharesOverview {
  feature: {enabled: boolean; web_password_set: boolean; serving: boolean; reason?: string};
  shares: GuestShare[];
  skills: {name: string; description?: string; needs_shell?: boolean}[];
  references: {path: string; agent: string; category: string}[];
  models: {id: string; label: string | {zh?: string; en?: string}; models: string[]}[];
}

export interface ExternalApiState {
  enabled: boolean;
  api_key: string;
}

export type McpTransport = 'stdio' | 'sse' | 'streamable-http';
export type McpStatus = 'ready' | 'pending' | 'failed' | 'needs_auth' | 'disabled' | 'idle';

export interface McpServer {
  name: string;
  type: McpTransport;
  command?: string;
  args?: string[];
  env?: Record<string, string>;
  url?: string;
  headers?: Record<string, string>;
  timeout?: number;
  disabled?: boolean;
  status?: McpStatus;
  [extra: string]: unknown;
}

export interface McpProbe {
  ok: boolean;
  error?: string | null;
  needs_auth?: boolean;
  tools: {name: string; description?: string}[];
}

export interface TaskRun {
  run_id: string;
  agent_id: string;
  session_id?: string;
  task_id: string;
  status: 'running' | 'success' | 'failed' | 'error' | 'cancelled' | (string & {});
  started_at: number;
  ended_at?: number | null;
  error?: string;
  task_name?: string;
  action_type?: string;
  channel_type?: string;
  trigger?: string;
  output_preview?: string;
  full_output?: string | null;
  /** The board task a run went through, and whether it is still there to open. */
  background_task_id?: number | null;
  background_task_exists?: boolean;
}

export type BoardStatus = 'queued' | 'running' | 'stopping' | 'waiting' | 'done' | 'failed' | 'cancelled';
export type BoardSource = 'manual' | 'chat' | 'schedule';

/** Where a background task reports, as the server words it. */
export interface BoardTarget {
  console: boolean;
  label: string;
  channel_type?: string;
  instance_id?: string;
  receiver?: string;
  is_group?: boolean;
  name?: string;
}

/** `GET /api/tasks`: a background task as the board shows it. Times are epoch seconds, 0 when not yet. */
export interface BoardTask {
  id: number;
  agent_id: string;
  title: string;
  prompt: string;
  status: BoardStatus;
  source: BoardSource | (string & {});
  schedule_id?: string;
  session_id: string;
  checkpoints: string[];
  notify_level?: string;
  error?: string;
  run_count: number;
  created_at: number;
  updated_at: number;
  started_at: number;
  finished_at: number;
  read_at?: number;
  origin_channel?: string;
  target: BoardTarget;
  /** Empty runs it on its Agent's own model. */
  model?: string;
  provider?: string;
  result_preview?: string;
  /** On a waiting task: an approval is open. False means the user stopped its reply. */
  awaiting_approval?: boolean;
  /** Only `GET /api/tasks/<id>` carries these. */
  result?: string;
  pending_display?: string;
}

export interface BoardTasksPage {
  enabled: boolean;
  tasks: BoardTask[];
  total: number;
  counts: Partial<Record<BoardStatus, number>>;
  pending_approvals: number;
  /** Where the next page starts; null on the last one, absent on a server that pages by offset only. */
  cursor?: string | null;
}

/** A point where a task stopped to ask the user. */
export interface TaskApproval {
  id: number;
  task_id: number;
  label: string;
  summary: string;
  status: 'pending' | 'approved' | 'rejected' | 'expired' | (string & {});
  agent_id?: string;
  /** Answers the Agent offers in place of a plain approve, recommended first. */
  options?: string[];
  /** Placeholder for the note box, saying what input would help. */
  note_hint?: string;
  /** The option picked on approval. */
  choice?: string;
  decision_note?: string;
  /** `web`, `feishu`, `dingtalk`, `im`, … */
  decided_via?: string;
  created_at: number;
  decided_at?: number;
  /** Only in the approvals list. */
  task_title?: string;
  /** `asset_conflict`: a sync conflict, decided by picking a version of the file. */
  kind?: string;
  payload?: Record<string, unknown>;
}

/** `GET /api/tasks/inbox`: a finished task the user has not opened yet. */
export interface InboxResult {
  id: number;
  title: string;
  status: 'done' | 'failed' | (string & {});
  source: string;
  finished_at: number;
  agent_id: string;
  preview: string;
}

/** What happened since the last `GET /api/tasks/summary`. */
export interface TaskEvent {
  type: 'approval' | 'task_done' | 'task_failed' | (string & {});
  id: number;
  task_id?: number;
  label?: string;
  summary?: string;
  title?: string;
  source?: string;
  notify_level?: string;
  origin_channel?: string;
}

export interface TaskSummary {
  enabled: boolean;
  pending_approvals: number;
  /** Missing on a server from before the inbox. */
  unread_results?: number;
  counts?: Partial<Record<BoardStatus, number>>;
  events: TaskEvent[];
  now: number;
  /** Sent back with `wait` to hold the request until something moves; absent on an older server. */
  etag?: string;
}

export interface InboxPage {
  results: InboxResult[];
  unread: number;
  /** As on `BoardTasksPage`. */
  cursor?: string | null;
}

export type CalendarStatus = 'scheduled' | 'running' | 'waiting' | 'done' | 'failed' | 'cancelled' | 'skipped' | 'missed';

/** One slot of a schedule in the span asked for, with what became of it. `day` indexes the bounds. */
export interface CalendarItem {
  schedule_id: string | null;
  name: string;
  agent_id: string;
  action_type: string;
  at: number;
  status: CalendarStatus | (string & {});
  trigger: string;
  board_task_id: number | null;
  run: TaskRun | null;
  day: number;
  made_up_at?: number;
  blocked_by?: number;
}

/** A schedule firing too often on one day to list slot by slot. */
export interface CalendarSummary {
  schedule_id: string | null;
  name: string;
  agent_id: string;
  day: number;
  count: number;
  counts: Partial<Record<CalendarStatus, number>>;
  first_at: number;
  every_seconds?: number | null;
}

/** `GET /api/scheduler/calendar`. */
export interface ScheduleCalendar {
  schedules: ScheduledTask[];
  items: CalendarItem[];
  summaries: CalendarSummary[];
  now: number;
}

export interface VersionInfo {
  version?: string;
  install_kind?: string;
  update_supported?: boolean;
  unsupported_reason?: string;
  platform?: string;
}

export type MenuItem =
  | {id: string; type: 'builtin'; view: string; title: string; icon: string; hidden?: boolean}
  | {
      id: string;
      type: 'artifact';
      title: string;
      icon: string;
      path: string;
      file?: {file_name: string; kind: string; exists: boolean; preview_url: string; raw_url: string};
    }
  | {id: string; type: 'url'; title: string; icon: string; url: string; open?: 'embed' | 'tab'};

export interface MenuGroup {
  id: string;
  title: string;
  items: MenuItem[];
}

export interface MenuDoc {
  version?: number;
  groups: MenuGroup[];
}

/** A client signed in to the server, with a pairing code or the password. Times are epoch seconds. */
export interface PairedDevice {
  id: string;
  name: string;
  platform: string;
  app_version: string;
  created_at: number;
  last_seen_at: number;
  via?: 'pairing' | 'password';
  /** The web page that paired it from another origin. */
  origin?: string;
  last_ip?: string;
  online?: boolean;
  /** `sync`: another CowAgent that only syncs data through this one. */
  scope?: '' | 'sync';
  instance_id?: string;
}

/** The server as a device. */
export interface DeviceInstance {
  id: string;
  name: string;
  version: string;
  /** Run and named by whoever hosts it: no rename here. */
  managed?: boolean;
}

/** `GET /api/devices`. */
export interface DeviceList {
  devices: PairedDevice[];
  /** This app's own entry; empty when signed in some other way. */
  current: string;
  instance: DeviceInstance;
  password_set: boolean;
}

/** `POST /api/pairing`: a code another device can redeem for its own token. */
export interface PairingCode {
  pairing_id: string;
  code: string;
  expires_in: number;
  urls: string[];
  link: string;
  qr_image?: string;
  password_set: boolean;
  instance: DeviceInstance;
}
