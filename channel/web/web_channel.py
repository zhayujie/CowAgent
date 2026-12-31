"""The console's URL table.

Every route the web console answers on, and the web.py application built
from it. The handlers themselves live in api/, one module per view, and the
plumbing they share lives in core/ -- see channel/web/README.md.

This module imports every handler because build_app() resolves the names in
URLS against this module's globals; see build_app at the bottom.
"""

import web

from channel.web.api.env_vars import EnvVarsHandler  # noqa: F401
from channel.web.api.agents import (  # noqa: F401
    AgentAvatarHandler, AgentCoreFileHandler, AgentsHandler,
)
from channel.web.api.artifacts import (  # noqa: F401
    ArtifactAddHandler, ArtifactDeleteHandler, ArtifactPinHandler,
    ArtifactRenameHandler, ArtifactsHandler,
)
from channel.web.api.assets import (  # noqa: F401
    AssetsCompareHandler, AssetsGitHandler, AssetsLeaveHandler, AssetsLogHandler, AssetsPeersHandler,
    AssetsRestoreHandler, AssetsStatusHandler, AssetsSyncHandler, AssetsVersionHandler,
)
from channel.web.api.auth import (  # noqa: F401
    AuthCheckHandler, AuthLoginHandler, AuthLogoutHandler,
    McpOAuthCallbackHandler,
)
from channel.web.api.channels import (  # noqa: F401
    ChannelsHandler, FeishuRegisterHandler, WeixinQrHandler,
)
from channel.web.api.chat import (  # noqa: F401
    CancelHandler, MessageHandler, PollHandler, StreamHandler, ToolConfirmHandler,
)
from channel.web.api.config import ConfigHandler, ExternalApiHandler  # noqa: F401
from channel.web.api.bash_settings import BashSettingsHandler  # noqa: F401
from channel.web.api.browser_settings import BrowserSettingsHandler  # noqa: F401
from channel.web.api.devices import (  # noqa: F401
    AuthPairHandler, DeviceHandler, DeviceSelfHandler, DevicesHandler, DevicesRevokeOthersHandler,
    PairingHandler, PairingStatusHandler, WellKnownHandler,
)
from channel.web.api.files import (  # noqa: F401
    FileRevealHandler, FileServeHandler, PreviewHandler, UploadHandler, UploadsHandler,
    VoiceAsrHandler, VoiceTtsHandler,
)
from channel.web.api.guest import (  # noqa: F401
    GUEST_URLS, GuestCancelHandler, GuestClearHandler, GuestConversationHandler,
    GuestConversationsHandler, GuestFileHandler, GuestHistoryHandler,
    GuestInfoHandler, GuestLogoHandler, GuestMessageHandler, GuestPageHandler,
    GuestSessionHandler, GuestShareActionHandler, GuestShareHandler,
    GuestShareLogoHandler, GuestShareLogHandler,
    GuestShareLogsHandler, GuestSharesHandler, GuestStreamHandler,
    GuestUploadHandler, GuestVoiceHandler,
)
from channel.web.api.integrations import IntegrationsHandler  # noqa: F401
from channel.web.api.knowledge import (  # noqa: F401
    KnowledgeActionHandler, KnowledgeGraphHandler, KnowledgeImportHandler,
    KnowledgeListHandler, KnowledgeReadHandler,
)
from channel.web.api.logs import LogsDownloadHandler, LogsHandler, LogsRevealHandler  # noqa: F401
from channel.web.api.members import (  # noqa: F401
    MemberContactsHandler, MemberEnvHandler, MemberEnvItemHandler, MemberHandler, MemberIdentitiesHandler,
    MemberIdentityHandler, MemberLinkHandler, MembersHandler, TeamFolderHandler, TeamFoldersHandler,
    TeamPlaceHandler,
)
from channel.web.api.memory import (  # noqa: F401
    MemoryContentHandler, MemoryHandler,
)
from channel.web.api.menu import MenuHandler  # noqa: F401
from channel.web.api.models import ModelsHandler  # noqa: F401
from channel.web.api.openai_compat import (  # noqa: F401
    OpenAIChatCompletionsHandler, OpenAIModelsHandler,
)
from channel.web.api.pages import (  # noqa: F401
    AssetsHandler, ChatHandler, HealthHandler, InstanceWorkerHandler, RootHandler,
)
from channel.web.api.phone import PHONE_URLS, PhoneAnswerHandler, PhonePollHandler  # noqa: F401
from channel.web.api.computer import COMPUTER_URLS, ComputerActivityHandler, ComputerStopHandler  # noqa: F401
from channel.web.api.scheduler import (  # noqa: F401
    SchedulerCalendarHandler, SchedulerCreateHandler, SchedulerDeleteHandler, SchedulerHandler,
    SchedulerInstancesHandler, SchedulerRecipientsHandler,
    SchedulerRunDeleteHandler, SchedulerRunDetailHandler, SchedulerRunHandler,
    SchedulerRunsHandler, SchedulerToggleHandler, SchedulerUpcomingHandler, SchedulerUpdateHandler,
)
from channel.web.api.sessions import (  # noqa: F401
    HistoryHandler, MessageDeleteHandler, PromptOptimizeHandler,
    SessionClearContextHandler, SessionCompactContextHandler,
    SessionContextUsageHandler, SessionDetailHandler, SessionSettingsHandler,
    RunningSessionsHandler, SessionTitleHandler, SessionsHandler, UserMessagesHandler,
)
from channel.web.api.skills import (  # noqa: F401
    McpServerTestHandler, McpServersHandler,
    SkillContentHandler, SkillCreateHandler, SkillFilesHandler,
    SkillsHandler, SkillUploadHandler, ToolsHandler,
    _install_skill_for_agent,
)
from channel.web.api.tasks import (  # noqa: F401
    ApprovalDecideHandler, ApprovalsHandler, TaskActionHandler, TaskDetailHandler, TaskInboxHandler,
    TaskModelsHandler, TaskSettingsHandler, TaskSummaryHandler, TaskTargetsHandler,
    TasksHandler,
)
from channel.web.api.themes import (  # noqa: F401
    ThemeAssetHandler, ThemeImportHandler, ThemesHandler,
)
from channel.web.api.update import (  # noqa: F401
    UpdateCheckHandler, UpdateStartHandler, UpdateStatusHandler, VersionHandler,
)
from channel.web.api.voice_live import (  # noqa: F401
    VoiceLiveAudioHandler, VoiceLiveHandler,
)
from channel.web.api.workspace import (  # noqa: F401
    ProjectBrowseHandler, ProjectCreateHandler, ProjectManageHandler,
    ProjectOrderHandler, ProjectSelectHandler, ProjectsHandler,
    WorkspaceMetaHandler, WorkspaceReadHandler, WorkspaceResolveHandler,
    WorkspaceSearchHandler, WorkspaceTreeHandler, WorkspaceWriteHandler,
)
# Re-exported, not used here. app.py waits on SERVING and channel_factory
# resolves "channel.web.web_channel.WebChannel" by name, so both have to stay
# reachable through this module; the tests reach for the rest.
from channel.web.core._common import (  # noqa: F401
    SERVING, SSEStreamState, WebMessage,
)
from channel.web.core.channel import WebChannel  # noqa: F401


URLS = (
    '/', 'ChatHandler',
    '/chat', 'RootHandler',
    '/api/health', 'HealthHandler',
    # Guest share visitor pages (/share/<token>) and the owner's share API.
    *GUEST_URLS,
    '/api/integrations', 'IntegrationsHandler',
    '/api/tools/bash/settings', 'BashSettingsHandler',
    '/api/tools/browser/settings', 'BrowserSettingsHandler',
    '/auth/login', 'AuthLoginHandler',
    '/auth/check', 'AuthCheckHandler',
    '/auth/logout', 'AuthLogoutHandler',
    '/auth/pair', 'AuthPairHandler',
    '/.well-known/cowagent', 'WellKnownHandler',
    '/api/pairing', 'PairingHandler',
    '/api/pairing/(p_[0-9a-f]+)', 'PairingStatusHandler',
    '/api/devices', 'DevicesHandler',
    '/api/device', 'DeviceSelfHandler',
    '/api/devices/revoke_others', 'DevicesRevokeOthersHandler',
    '/api/devices/(d_[0-9a-f]+)', 'DeviceHandler',
    '/api/env', 'EnvVarsHandler',
    '/api/members', 'MembersHandler',
    '/api/members/contacts', 'MemberContactsHandler',
    '/api/members/([a-z0-9_]+)', 'MemberHandler',
    '/api/members/([a-z0-9_]+)/link', 'MemberLinkHandler',
    '/api/members/([a-z0-9_]+)/env', 'MemberEnvHandler',
    '/api/members/([a-z0-9_]+)/env/([A-Za-z0-9_]+)', 'MemberEnvItemHandler',
    '/api/members/([a-z0-9_]+)/identities', 'MemberIdentitiesHandler',
    '/api/members/([a-z0-9_]+)/identities/(\\d+)', 'MemberIdentityHandler',
    '/api/team/folders', 'TeamFoldersHandler',
    '/api/team/folders/([a-z0-9_]+)', 'TeamFolderHandler',
    '/api/team/place', 'TeamPlaceHandler',
    '/api/assets/status', 'AssetsStatusHandler',
    '/api/assets/sync', 'AssetsSyncHandler',
    '/api/assets/log', 'AssetsLogHandler',
    '/api/assets/versions/([0-9a-f]{40})', 'AssetsVersionHandler',
    '/api/assets/restore', 'AssetsRestoreHandler',
    '/api/assets/compare', 'AssetsCompareHandler',
    '/api/assets/leave', 'AssetsLeaveHandler',
    '/api/assets/peers', 'AssetsPeersHandler',
    '/api/assets/git(/.*)?', 'AssetsGitHandler',
    '/instance-sw.js', 'InstanceWorkerHandler',
    '/message', 'MessageHandler',
    '/upload', 'UploadHandler',
    '/uploads/(.*)', 'UploadsHandler',
    '/api/file/reveal', 'FileRevealHandler',
    '/api/file', 'FileServeHandler',
    '/preview/(.+)', 'PreviewHandler',
    '/api/workspace/tree', 'WorkspaceTreeHandler',
    '/api/workspace/search', 'WorkspaceSearchHandler',
    '/api/workspace/resolve', 'WorkspaceResolveHandler',
    '/api/workspace/meta', 'WorkspaceMetaHandler',
    '/api/workspace/read', 'WorkspaceReadHandler',
    '/api/workspace/write', 'WorkspaceWriteHandler',
    '/api/artifacts/add', 'ArtifactAddHandler',
    '/api/artifacts/pin', 'ArtifactPinHandler',
    '/api/artifacts/rename', 'ArtifactRenameHandler',
    '/api/menu', 'MenuHandler',
    '/api/themes', 'ThemesHandler',
    '/api/themes/asset', 'ThemeAssetHandler',
    '/api/themes/import', 'ThemeImportHandler',
    '/api/artifacts/delete', 'ArtifactDeleteHandler',
    '/api/artifacts', 'ArtifactsHandler',
    '/api/projects', 'ProjectsHandler',
    '/api/projects/select', 'ProjectSelectHandler',
    '/api/projects/create', 'ProjectCreateHandler',
    '/api/projects/browse', 'ProjectBrowseHandler',
    '/api/projects/order', 'ProjectOrderHandler',
    '/api/projects/manage', 'ProjectManageHandler',
    '/api/voice/asr', 'VoiceAsrHandler',
    '/api/voice/live', 'VoiceLiveHandler',
    '/api/voice/live/([0-9a-f]{32})', 'VoiceLiveAudioHandler',
    '/api/voice/tts', 'VoiceTtsHandler',
    '/poll', 'PollHandler',
    '/stream', 'StreamHandler',
    '/cancel', 'CancelHandler',
    '/api/tool_confirm', 'ToolConfirmHandler',
    '/v1/chat/completions', 'OpenAIChatCompletionsHandler',
    '/v1/models', 'OpenAIModelsHandler',
    '/config', 'ConfigHandler',
    '/api/external_api', 'ExternalApiHandler',
    '/api/models', 'ModelsHandler',
    '/api/channels', 'ChannelsHandler',
    '/api/weixin/qrlogin', 'WeixinQrHandler',
    '/api/feishu/register', 'FeishuRegisterHandler',
    '/api/tools', 'ToolsHandler',
    *PHONE_URLS,
    *COMPUTER_URLS,
    '/api/mcp/servers', 'McpServersHandler',
    '/api/mcp/servers/test', 'McpServerTestHandler',
    '/api/skills', 'SkillsHandler',
    '/api/skills/content', 'SkillContentHandler',
    '/api/skills/files', 'SkillFilesHandler',
    '/api/skills/create', 'SkillCreateHandler',
    '/api/skills/upload', 'SkillUploadHandler',
    '/api/memory', 'MemoryHandler',
    '/api/memory/content', 'MemoryContentHandler',
    '/api/knowledge/list', 'KnowledgeListHandler',
    '/api/knowledge/read', 'KnowledgeReadHandler',
    '/api/knowledge/graph', 'KnowledgeGraphHandler',
    '/api/knowledge/action', 'KnowledgeActionHandler',
    '/api/knowledge/import', 'KnowledgeImportHandler',
    '/api/scheduler', 'SchedulerHandler',
    '/api/scheduler/runs/detail', 'SchedulerRunDetailHandler',
    '/api/scheduler/runs/delete', 'SchedulerRunDeleteHandler',
    '/api/scheduler/runs', 'SchedulerRunsHandler',
    '/api/scheduler/upcoming', 'SchedulerUpcomingHandler',
    '/api/scheduler/calendar', 'SchedulerCalendarHandler',
    '/api/scheduler/run', 'SchedulerRunHandler',
    '/api/scheduler/toggle', 'SchedulerToggleHandler',
    '/api/scheduler/update', 'SchedulerUpdateHandler',
    '/api/scheduler/delete', 'SchedulerDeleteHandler',
    '/api/scheduler/create', 'SchedulerCreateHandler',
    '/api/scheduler/recipients', 'SchedulerRecipientsHandler',
    '/api/scheduler/instances', 'SchedulerInstancesHandler',
    '/api/tasks', 'TasksHandler',
    '/api/tasks/settings', 'TaskSettingsHandler',
    '/api/tasks/summary', 'TaskSummaryHandler',
    '/api/tasks/inbox', 'TaskInboxHandler',
    '/api/tasks/targets', 'TaskTargetsHandler',
    '/api/tasks/models', 'TaskModelsHandler',
    '/api/tasks/(\\d+)', 'TaskDetailHandler',
    '/api/tasks/(\\d+)/(cancel|retry|delete|reply|update|read)', 'TaskActionHandler',
    '/api/approvals', 'ApprovalsHandler',
    '/api/approvals/(\\d+)/decide', 'ApprovalDecideHandler',
    '/api/agents', 'AgentsHandler',
    '/api/agents/([^/]+)/avatar', 'AgentAvatarHandler',
    '/api/agents/([^/]+)/files/([^/]+)', 'AgentCoreFileHandler',
    '/api/sessions', 'SessionsHandler',
    '/api/running_sessions', 'RunningSessionsHandler',
    '/api/sessions/(.*)/generate_title', 'SessionTitleHandler',
    '/api/prompt/optimize', 'PromptOptimizeHandler',
    '/api/sessions/(.*)/clear_context', 'SessionClearContextHandler',
    '/api/sessions/(.*)/context_usage', 'SessionContextUsageHandler',
    '/api/sessions/(.*)/compact_context', 'SessionCompactContextHandler',
    '/api/sessions/(.*)/settings', 'SessionSettingsHandler',
    '/api/sessions/(.*)', 'SessionDetailHandler',
    '/api/history/user_messages', 'UserMessagesHandler',
    '/api/history', 'HistoryHandler',
    '/api/messages/delete', 'MessageDeleteHandler',
    '/api/logs/download', 'LogsDownloadHandler',
    '/api/logs/reveal', 'LogsRevealHandler',
    '/api/logs', 'LogsHandler',
    '/api/version', 'VersionHandler',
    '/api/update/check', 'UpdateCheckHandler',
    '/api/update/start', 'UpdateStartHandler',
    '/api/update/status', 'UpdateStatusHandler',
    '/mcp/oauth/callback', 'McpOAuthCallbackHandler',
    '/assets/(.*)', 'AssetsHandler',
    # Views inside the single-page console. Each serves the same shell;
    # the frontend router reads the path and opens the view it names,
    # so a reload or a shared link lands where it says. Last in the
    # table on purpose: web.py takes the first match, so no view name
    # can ever shadow an API route above -- which is also why the
    # settings view is /settings and not /config, a path the config
    # API already owns.
    '/(?:agents|artifacts|settings|skills|memory|knowledge|integrations|channels|scheduler|logs)'
    '(?:/[a-z]+)?/?', 'ChatHandler',
    # A page the user put in the menu: /m/<item id>.
    '/m/[A-Za-z0-9_-]{1,40}/?', 'ChatHandler',
    # One background task: /task/<task id>.
    '/task/[0-9]{1,12}/?', 'ChatHandler',
)


def build_app():
    """The web.py application, built against this module's namespace.

    web.py resolves the handler names in URLS by looking them up in a
    namespace dict, so the application has to be built where those names are
    in scope. That is here -- this module imports every handler -- and it is
    why WebChannel, which only runs the server, asks for the app instead of
    assembling one.
    """
    return web.application(URLS, globals(), autoreload=False)
