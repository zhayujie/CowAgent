import type {ChatFile} from '../files/chatFile';
import type {AssetFileStatus} from '../protocol/assets';
import type {AgentCoreFile, CapabilityKey, MemoryCategory, ScheduledTask, TaskRun} from '../protocol/resources';

export type RootStackParamList = {
  Login: undefined;
  Chat: {sessionId: string; isNew?: boolean};
  Sessions: undefined;
  /** `focusPath` narrows the list to one file, as "view in artifacts" from a reply does. */
  Artifacts: {focusPath?: string; focusName?: string} | undefined;
  Skills: undefined;
  SkillDetail: {name: string};
  /** `path` is a file inside the skill's directory; omitted, its SKILL.md. */
  SkillFile: {name: string; path?: string; title: string; edit?: boolean};
  SkillCreate: undefined;
  SkillMarket: undefined;
  Memory: undefined;
  Knowledge: undefined;
  /** `agentId` is the request-ready id: undefined for the default Agent. */
  MemoryDoc: {filename: string; category: MemoryCategory; title: string; agentId?: string};
  /** `edit` opens straight into the editor, as a freshly created page does. */
  KnowledgeDoc: {path: string; title: string; agentId?: string; edit?: boolean; historyDir?: string};
  FilePreview: {file: ChatFile};
  /** A text file where the chat works, opened for editing; `path` may be absolute. */
  WorkspaceFile: {path: string; name: string; kind: string; relPath?: string};
  /** Any http(s) page; `title` shows until the page names itself. */
  WebPage: {url: string; title?: string};
  /** One folder of where the chat works; each level deeper is another page, so going back goes up. */
  /** Without `sessionId` it shows the Agent's own workspace. */
  Workspace: {sessionId?: string; agentId?: string; path?: string; name?: string};
  /** `tab` opens on the board or the schedules; the board only shows with background tasks on. */
  Tasks: {tab?: 'board' | 'tasks'} | undefined;
  /** A background task with its activity; polls while it runs. */
  BoardTask: {taskId: number};
  BoardTaskInfo: {taskId: number};
  BoardTaskCreate: undefined;
  /** Every background task, filtered, beyond the board's recent ones. */
  BoardHistory: {status?: string} | undefined;
  /** Approvals waiting on the user and results not yet seen. */
  Inbox: undefined;
  Approval: {approvalId: number};
  /** Without `task` the form creates a new one. */
  TaskEdit: {task?: ScheduledTask} | undefined;
  TaskRuns: {taskId?: string; title?: string} | undefined;
  TaskRun: {runId: string; run?: TaskRun};
  /** Chat apps, guest pages and the Chat API in one place. */
  Integrations: undefined;
  /** `instanceId` picks one bot in multi-Agent mode; `add` opens the connect form for a new one. */
  Channel: {name: string; instanceId?: string; add?: boolean};
  /** Who the channel's bot answers. */
  /** `claim` opens on adding the first admin, as for a bot just connected. */
  ChannelAccess: {name: string; instanceId?: string; claim?: boolean};
  Settings: undefined;
  Agents: undefined;
  AgentCreate: undefined;
  AgentDetail: {agentId: string};
  /** Per-Agent skill subset, matching the desktop Agents › Skills tab. */
  AgentSkills: {agentId: string};
  AgentEngine: {agentId: string};
  AgentFile: {agentId: string; name: AgentCoreFile};
  Models: undefined;
  Capability: {key: CapabilityKey};
  WebSearch: undefined;
  Runtime: undefined;
  Permissions: undefined;
  ExternalApi: undefined;
  Devices: undefined;
  /** Versions of the synced assets; `path` keeps to the ones that changed that file. */
  AssetsHistory: {path?: string} | undefined;
  AssetsVersion: {id: string};
  /** How `path` changed in version `id`; `restoreTo` is the version it goes back to ('' for none). */
  AssetsFile: {id: string; path: string; status: AssetFileStatus; restoreTo: string};
  /** A sync conflict waiting in the inbox, decided from the diff of each choice. */
  AssetsConflict: {approvalId: number};
  GuestShares: undefined;
  /** No `slug` creates a page; `focus` jumps to the password field. */
  GuestShareEdit: {slug?: string; focus?: 'password'};
  GuestShareEmbed: {slug: string};
  /** Visitor conversations of one guest page. */
  GuestShareLogs: {slug: string; name?: string};
  GuestShareLog: {slug: string; sessionId: string};
  McpDetail: {name: string};
  McpEdit: {name?: string} | undefined;
  Logs: undefined;
  MenuEditor: undefined;
  Version: undefined;
};
