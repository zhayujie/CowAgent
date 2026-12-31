# encoding:utf-8

import ast
import hashlib
import json
import logging
import os
import pickle
import re
import sys
import time

from cli.data_root import data_root
from common.log import logger
from common import i18n
from cli.config_json import deep_merge_dicts as _deep_merge_dicts, merge_duplicate_keys
from common.deployment import is_app_bundled

# All available config keys are listed in this dict (use lowercase keys).
# The values here are placeholders only; the program does NOT read them.
# They merely document the expected format — put real values in config.json.
available_setting = {
    # global UI language for CLI, startup logs, error messages, agent prompts
    # and channel replies. Options: "auto" (detect from system locale, default),
    # "zh" (Chinese) or "en" (English). An explicit value locks the language.
    # value: auto/en/zh
    "cow_lang": "auto",
    # Optional IANA timezone name (e.g. "Asia/Shanghai", "America/Los_Angeles")
    # used as the default zone for daily memory dates, temporal decay, nightly
    # flush, prompt dates, the time tool, chat hours, and scheduled tasks. Empty string
    # falls back to the host/server local timezone (Docker users can also set TZ).
    "timezone": "",
    # openai api config
    "open_ai_api_key": "",  # openai api key
    # openai api base; when use_azure_chatgpt is true, set the matching api base
    "open_ai_api_base": "https://api.openai.com/v1",
    # openai api protocol: "auto" (Responses only for models that require it), "chat" (/chat/completions) or "responses" (/responses)
    "open_ai_api_type": "auto",
    "claude_api_base": "https://api.anthropic.com/v1",  # claude api base
    # Prompt cache TTL for the system prompt + tools in agent mode: "1h" or "5m".
    # Use "5m" if the endpoint rejects the 1h TTL; the conversation always uses 5m.
    "claude_cache_ttl": "1h",
    "gemini_api_base": "https://generativelanguage.googleapis.com",  # gemini api base
    "custom_api_key": "",  # custom OpenAI-compatible provider api key (used when bot_type is "custom"); legacy single-provider field
    "custom_api_base": "",  # custom OpenAI-compatible provider api base (used when bot_type is "custom"); legacy single-provider field
    # Multiple custom (OpenAI-compatible) providers. Activated via bot_type: "custom:<id>".
    # Each item: {"id": "3f2a9c1b", "name": "my-provider", "api_key": "sk-...", "api_base": "https://api.example.com/v1", "model": "model-name"}
    "custom_providers": [],
    "proxy": "",  # proxy used by openai
    # chatgpt model; when use_azure_chatgpt is true, this is the Azure model deployment name
    "model": "deepseek-flash",  # options: gpt-4o, gpt-4o-mini, gpt-4-turbo, claude-3-sonnet, wenxin, moonshot, qwen-turbo, xunfei, glm-4, minimax, gemini, etc. See common/const.py for the full list
    "bot_type": "",  # optional; for OpenAI-compatible third-party services set "openai" or "custom" (in custom mode switching model won't auto-switch bot_type). See common/const.py for bot names; inferred from model name if left empty
    # Additional attempts per primary streaming call. Zero disables retries.
    "chat_max_retries": 3,
    # Fallback chat models, tried in order after the primary one has failed
    # permanently for a turn (all retries exhausted). Opt-in: an empty `chain`
    # disables the switch and the error surfaces as before.
    #
    # The chain is ordered and unbounded: a turn walks it from the front, and
    # the number of models the user lists *is* the number of switches on offer
    # — there is no separate cap to raise. Each entry needs both a provider and
    # a model; an entry missing either is skipped, and an entry equal to the
    # primary model (or to an earlier link) is skipped too, so a misconfigured
    # chain can never bounce a turn back onto the model that just failed.
    # {"enabled": bool, "chain": [{"provider": str, "model": str}, ...]}
    "chat_fallback": {
        "enabled": False,
        # Each item: {"provider": "openai", "model": "gpt-4o-mini"}.
        # `provider` is a provider id as used by `bot_type`
        # (e.g. "openai", "qianfan", "custom:<id>").
        "chain": [],
    },
    "use_azure_chatgpt": False,  # whether to use Azure chatgpt
    "azure_deployment_id": "",  # azure model deployment name
    "azure_api_version": "",  # azure api version
    # Bot trigger config
    "single_chat_prefix": ["bot", "@bot"],  # text must contain this prefix to trigger a reply in single chat
    "single_chat_reply_prefix": "[bot] ",  # auto-reply prefix in single chat, used to distinguish from a real person
    "single_chat_reply_suffix": "",  # auto-reply suffix in single chat; \n inserts a line break
    "group_chat_prefix": ["@bot"],  # messages containing this prefix trigger a reply in group chat
    "no_need_at": False,  # whether replying in group chat does not require an @mention
    "group_chat_reply_prefix": "",  # auto-reply prefix in group chat
    "group_chat_reply_suffix": "",  # auto-reply suffix in group chat; \n inserts a line break
    "group_chat_keyword": [],  # messages containing this keyword trigger a reply in group chat
    "group_at_off": False,  # whether to disable @bot triggering in group chat
    "group_name_white_list": ["group1", "group2"],  # group names where auto-reply is enabled
    "group_name_keyword_white_list": [],  # group-name keywords where auto-reply is enabled
    "group_chat_in_one_session": ["group1"],  # group names that share conversation context
    "group_shared_session": False,  # whether group chat shares conversation context (all members share). When False each user has an independent session in the group
    "nick_name_black_list": [],  # user nickname blacklist
    "group_welcome_msg": "",  # fixed welcome message for new group members; uses a random style when empty
    "trigger_by_self": False,  # whether the bot can be triggered by itself
    "text_to_image": "dall-e-2",  # image generation model, options: dall-e-2, dall-e-3
    # Azure OpenAI dall-e-3 config
    "dalle3_image_style": "vivid", # dalle3 image style, options: vivid, natural
    "dalle3_image_quality": "hd", # dalle3 image quality, options: standard, hd
    # Azure OpenAI DALL-E API config; when use_azure_chatgpt is true, separates the text-reply resource from the DALL-E resource
    "azure_openai_dalle_api_base": "", # [optional] azure openai endpoint for image replies; defaults to open_ai_api_base
    "azure_openai_dalle_api_key": "", # [optional] azure openai key for image replies; defaults to open_ai_api_key
    "azure_openai_dalle_deployment_id":"", # [optional] azure openai deployment id for image replies; defaults to text_to_image
    "image_proxy": True,  # whether an image proxy is needed; required when accessing LinkAI from mainland China
    "image_create_prefix": ["画", "看", "找"],  # prefixes that enable image replies
    "concurrency_in_session": 1,  # max number of in-flight messages per session; values >1 may cause out-of-order replies
    "image_create_size": "256x256",  # image size, options: 256x256, 512x512, 1024x1024 (dall-e-3 defaults to 1024x1024)
    "group_chat_exit_group": False,
    # chatgpt session params
    "expires_in_seconds": 3600,  # idle session expiry time
    # persona description (only used in chat mode)
    "character_desc": "You are a helpful AI assistant. You aim to answer and solve any questions people have, and can communicate in multiple languages.",
    "conversation_max_tokens": 1000,  # max characters of context memory
    # chatgpt rate limit config
    "rate_limit_chatgpt": 20,  # chatgpt call rate limit
    "rate_limit_dalle": 50,  # openai dalle call rate limit
    # chatgpt api params, see https://platform.openai.com/docs/api-reference/chat/create
    "temperature": 0.9,
    "top_p": 1,
    "frequency_penalty": 0,
    "presence_penalty": 0,
    "request_timeout": 180,  # chatgpt request timeout; the openai api defaults to 600, hard questions usually need longer
    "timeout": 120,  # chatgpt retry timeout; will auto-retry within this window
    # Baidu Wenxin (ERNIE) params
    "baidu_wenxin_model": "eb-instant",  # defaults to the ERNIE-Bot-turbo model
    "baidu_wenxin_api_key": "",  # Baidu api key
    "baidu_wenxin_secret_key": "",  # Baidu secret key
    "baidu_wenxin_prompt_enabled": False,  # Enable prompt if you are using ernie character model
    # Baidu Qianfan / ERNIE OpenAI-compatible API
    "qianfan_api_key": "",  # Baidu Qianfan API key in bce-v3 format
    "qianfan_api_base": "https://qianfan.baidubce.com/v2",  # Qianfan OpenAI-compatible API base
    # Xunfei Spark API
    "xunfei_app_id": "",  # Xunfei app id
    "xunfei_api_key": "",  # Xunfei API key
    "xunfei_api_secret": "",  # Xunfei API secret
    "xunfei_domain": "",  # Xunfei model domain param; for Spark4.0 Ultra it is 4.0Ultra, see https://www.xfyun.cn/doc/spark/Web.html for others
    "xunfei_spark_url": "",  # Xunfei model request url; for Spark4.0 Ultra it is wss://spark-api.xf-yun.com/v4.0/chat, see https://www.xfyun.cn/doc/spark/Web.html for others
    # claude config
    "claude_api_cookie": "",
    "claude_uuid": "",
    # claude api key
    "claude_api_key": "",
    # Tongyi Qianwen API, see https://help.aliyun.com/document_detail/2587494.html for how to obtain
    "qwen_access_key_id": "",
    "qwen_access_key_secret": "",
    "qwen_agent_key": "",
    "qwen_app_id": "",
    "qwen_node_id": "",  # id used by workflow-orchestration models; keep it an empty string if qwen_node_id is unused
    # Alibaba Lingji (Tongyi new sdk) model api key
    "dashscope_api_key": "",
    # DashScope endpoint override; the SDK's own default is used when empty.
    "dashscope_api_base": "",
    # Google Gemini Api Key
    "gemini_api_key": "",
    # Embedding model config
    "embedding_provider": "",  # explicitly set the provider: openai / linkai / dashscope / doubao / zhipu / gemini (aligned with bot_type naming)
    "embedding_model": "",     # leave empty to use the provider's default model
    "embedding_dimensions": 0, # leave empty/0 to use the provider's default dimension (1024 recommended for consistency)
    # Memory rerank config (optional, off by default)
    "rerank_provider": "",  # leave empty to disable; "local" runs a cross-encoder via sentence-transformers (install it yourself)
    "rerank_model": "",     # leave empty to use the provider's default model (local: BAAI/bge-reranker-base)
    # Memory vector search backend: "sqlite" (default, no extra dependency) or
    # "milvus" (pip install "pymilvus[milvus_lite]"). SQLite keeps the chunks and
    # embeddings either way; Milvus holds a copy of the vectors for fast search.
    "memory_vector_backend": "sqlite",
    "memory_milvus_uri": "",    # empty: a Milvus Lite file next to the index (Linux/macOS); or http://host:19530
    "memory_milvus_token": "",  # Milvus server credentials ("user:password" or an API key), if it requires them
    # voice config
    "speech_recognition": True,  # whether to enable speech recognition
    "group_speech_recognition": False,  # whether to enable group speech recognition
    "voice_reply_voice": False,  # whether to reply to voice with voice; requires the matching TTS engine api key
    "always_reply_voice": False,  # whether to always reply with voice
    "voice_to_text": "openai",  # speech recognition engine: openai,baidu,google,azure,xunfei,ali
    "text_to_voice": "openai",  # TTS engine: openai,baidu,google,azure,xunfei,ali,pytts(offline),elevenlabs,edge(online)
    "voice_native_audio": False,  # also send the recording of a voice message to a main model that takes audio
    "voice_hotwords": [],  # names and terms voice input should recognise, e.g. ["CowAgent", "Kubernetes"]; for ASR engines that transcribe live
    "voice_input_polish": True,  # drop filler words and repetitions from live voice input
    "text_to_voice_model": "tts-1",
    "tts_voice_id": "alloy",
    "tts_max_chars": 1000,  # longest text spoken per reply in the web console and apps, cut at a sentence end; 0 for no limit
    # baidu voice api config; required when using Baidu speech recognition and TTS
    "baidu_app_id": "",
    "baidu_api_key": "",
    "baidu_secret_key": "",
    # 1536 Mandarin (with basic English) 1737 English 1637 Cantonese 1837 Sichuanese 1936 Mandarin far-field
    "baidu_dev_pid": 1536,
    # azure voice api config; required when using Azure speech recognition and TTS
    "azure_voice_api_key": "",
    "azure_voice_region": "japaneast",
    # elevenlabs voice api config
    "xi_api_key": "",  # see https://docs.elevenlabs.io/api-reference/quick-start/authentication for how to obtain the api key
    "xi_voice_id": "",  # ElevenLabs offers 9 English voice ids: Adam/Antoni/Arnold/Bella/Domi/Elli/Josh/Rachel/Sam
    # service time limit
    "chat_time_module": False,  # whether to enable service-time limiting
    "chat_start_time": "00:00",  # service start time
    "chat_stop_time": "24:00",  # service stop time
    # translation api
    "translate": "baidu",  # translation api: baidu, youdao
    # baidu translation api config
    "baidu_translate_app_id": "",  # baidu translation api appid
    "baidu_translate_app_key": "",  # baidu translation api secret key
    # youdao translation api config
    "youdao_translate_app_key": "",  # youdao translation api app id
    "youdao_translate_app_secret": "",  # youdao translation api app secret
    # wechatmp config
    "wechatmp_token": "",  # WeChat Official Account token
    "wechatmp_port": 8080,  # WeChat Official Account port; needs port forwarding to 80 or 443
    "wechatmp_app_id": "",  # WeChat Official Account appID
    "wechatmp_app_secret": "",  # WeChat Official Account appsecret
    "wechatmp_aes_key": "",  # WeChat Official Account EncodingAESKey; required in encrypted mode
    # wechatcom shared config
    "wechatcom_corp_id": "",  # WeCom corp id
    # wechatcomapp config
    "wechatcomapp_token": "",  # WeCom app token
    "wechatcomapp_port": 9898,  # WeCom app service port; no port forwarding needed
    "wechatcomapp_secret": "",  # WeCom app secret
    "wechatcomapp_agent_id": "",  # WeCom app agent_id
    "wechatcomapp_aes_key": "",  # WeCom app aes_key
    # WeChat Customer Service (wechat_kf) config
    "wechat_kf_corp_id": "",  # corp_id of the company the WeChat Customer Service belongs to
    "wechat_kf_token": "",  # WeChat Customer Service callback token
    "wechat_kf_port": 9888,  # WeChat Customer Service callback service port
    "wechat_kf_secret": "",  # WeChat Customer Service app secret
    "wechat_kf_aes_key": "",  # WeChat Customer Service callback aes_key
    "wechat_kf_cursor_path": "~/.wechat_kf_cursors.json",  # path for persisting the WeChat Customer Service sync_msg cursor
    # Feishu config
    "feishu_port": 80,  # Feishu bot listening port; only needed in webhook mode
    "feishu_app_id": "",  # Feishu bot app id
    "feishu_app_secret": "",  # Feishu bot app secret
    "feishu_token": "",  # Feishu verification token; only needed in webhook mode
    "feishu_event_mode": "websocket",  # Feishu event mode: webhook(HTTP server) or websocket(long connection)
    # Feishu streaming reply (based on the official cardkit streaming-card API; requires the cardkit:card:write permission and Feishu client 7.20+)
    "feishu_stream_reply": True,  # whether to enable streaming reply (typewriter effect); auto-downgrades to non-streaming or shows an upgrade prompt on failure/old clients
    "feishu_detailed_card": True,  # render normal chat streaming as a detailed card (status header, thinking/tool panels, elapsed time); off keeps the plain typewriter card
    # DingTalk config
    "dingtalk_client_id": "",  # DingTalk bot Client ID
    "dingtalk_client_secret": "",  # DingTalk bot Client Secret
    "dingtalk_card_enabled": False,
    # QQ bot config
    "qq_app_id": "",  # QQ bot AppID
    "qq_app_secret": "",  # QQ bot AppSecret
    # WeCom smart bot config (long connection mode)
    "wecom_bot_id": "",  # WeCom smart bot BotID
    "wecom_bot_secret": "",  # WeCom smart bot long-connection secret
    # WeCom smart bot transport mode: "websocket" (long connection) or "webhook" (HTTP callback)
    "wecom_bot_mode": "websocket",
    "wecom_bot_token": "",  # webhook mode: Token configured on the bot's receive-message URL
    "wecom_bot_encoding_aes_key": "",  # webhook mode: EncodingAESKey configured on the bot's receive-message URL
    "wecom_bot_port": 9892,  # webhook mode: local HTTP server port for the receive-message URL
    # Telegram config
    "telegram_token": "",  # Bot token from @BotFather
    "telegram_proxy": "",  # Optional HTTP/SOCKS5 proxy, e.g. http://127.0.0.1:7890 or socks5://127.0.0.1:1080 (empty falls back to env vars)
    "telegram_group_trigger": "mention_or_reply",  # Group trigger: mention_or_reply(@ or reply, recommended) | mention_only(@ only) | all(every message)
    "telegram_register_commands": True,  # Auto-register the BotFather command menu on startup (aligned with web slash commands)
    # Slack config (Socket Mode, no public IP required)
    "slack_bot_token": "",  # Bot User OAuth Token, like xoxb-...
    "slack_app_token": "",  # App-Level Token (generated after enabling Socket Mode), like xapp-...
    "slack_group_trigger": "mention_or_reply",  # Channel trigger: mention_or_reply(@ or reply in a thread the bot is in, recommended) | mention_only(@ only) | all(every message)
    # Discord config (Gateway connection, no public IP required)
    "discord_token": "",  # Discord Bot Token (generated on the Bot page of the Developer Portal)
    "discord_group_trigger": "mention_or_reply",  # Channel trigger: mention_or_reply(@ or reply to bot, recommended) | mention_only(@ only) | all(every message)
    # WeChat config
    "weixin_token": "",  # bot_token obtained after WeChat login; leave empty to auto scan-login on startup
    "weixin_base_url": "https://ilinkai.weixin.qq.com",  # Weixin ilink API base URL
    "weixin_cdn_base_url": "https://novac2c.cdn.weixin.qq.com/c2c",  # CDN base URL
    "weixin_credentials_path": "~/.weixin_cow_credentials.json",  # credentials file path
    "weixin_proxy": "",  # optional proxy for QR login, for networks that cannot log in directly
    # custom trigger words for chatgpt commands
    "clear_memory_commands": ["#清除记忆"],  # session-reset command; must start with #
    # channel config
    "channel_type": "",  # channel type; supports running multiple channels at once. Single: "feishu", multiple: "feishu, dingtalk" or ["feishu", "dingtalk"]. Options: web,feishu,dingtalk,wecom_bot,weixin,wechatmp,wechatmp_service,wechatcom_app,wechat_kf,telegram,slack,discord
    "web_console": True,  # whether to auto-start the Web console (on by default). Set False to disable
    "subscribe_msg": "",  # subscribe message; supported by: wechatmp, wechatmp_service, wechatcom_app
    "debug": False,  # whether to enable debug mode; prints more logs when on
    "appdata_dir": "",  # data directory
    # plugin config
    "plugin_trigger_prefix": "$",  # prefix for plugin chat commands; avoid clashing with the admin command prefix "#"
    # whether to use the global plugin config
    "use_global_plugin_config": False,
    "max_media_send_count": 3,  # max number of media resources sent at once
    "media_send_interval": 1,  # interval between sending images, in seconds
    # Zhipu AI platform config
    "zhipu_ai_api_key": "",
    "zhipu_ai_api_base": "https://open.bigmodel.cn/api/paas/v4",
    "moonshot_api_key": "",
    "moonshot_base_url": "https://api.moonshot.cn/v1",
    # Doubao (Volcano Ark) platform config
    "ark_api_key": "",
    "ark_base_url": "https://ark.cn-beijing.volces.com/api/v3",
    # Doubao speech recognition: an API key of the speech console, or "APP_ID:ACCESS_TOKEN" of the older one
    "volcengine_speech_api_key": "",
    # ModelScope community platform config
    "modelscope_api_key": "",
    "modelscope_base_url": "https://api-inference.modelscope.cn/v1/chat/completions",
    # LinkAI platform config
    "use_linkai": False,
    "cowagent_api_key": "",
    "cowagent_api_base": "",  # empty means const.COWAGENT_API_BASE_CN
    "linkai_api_key": "",
    "linkai_app_code": "",
    "linkai_api_base": "https://api.link-ai.tech",
    "cloud_host": "client.link-ai.tech",
    "cloud_port": None,
    "cloud_deployment_id": "",
    "minimax_api_key": "",
    # minimax_bot reads this name; the older capitalised "Minimax_base_url"
    # entry could never be reached, because environment names arrive lowered
    # and nothing looked it up.
    "minimax_api_base": "https://api.minimaxi.com/v1",
    "deepseek_api_key": "",
    "deepseek_api_base": "https://api.deepseek.com/v1",
    # Xiaomi MiMo LLM
    "mimo_api_key": "",
    "mimo_api_base": "https://api.xiaomimimo.com/v1",
    "web_host": "",  # Web console bind address; empty means auto
    "web_port": 9899,
    "web_password": "",  # Web console password; empty means no authentication required
    "web_allowed_hosts": [],  # When set and web_password is empty, only these host names (plus localhost, IPs and web_public_url) are served
    "web_allowed_origins": [],  # Other sites allowed to send write requests, e.g. "https://my.dashboard.com"
    "web_https_enabled": False,  # Serve the web console over HTTPS directly; needs web_ssl_certfile + web_ssl_keyfile
    "web_ssl_certfile": "",  # PEM certificate file for direct HTTPS (full chain recommended)
    "web_ssl_keyfile": "",  # PEM private key file for direct HTTPS
    "external_api_enabled": False,  # serve the OpenAI-compatible /v1 chat API
    "external_api_token": "",  # API key for the /v1 chat API; kept while the API is off
    "external_api_default_stream": False,  # response mode when a request omits "stream"
    "external_api_tools_mode": "ignore",  # a request's own "tools": "ignore", or "delegate" to offer them to the model
    "web_session_expire_days": 30,  # Auth session expiry in days
    "web_file_serve_root": "~",  # Root dir the /api/file endpoint may serve; "/" allows the whole filesystem
    # Guest share: public chat pages (/share/<token>) backed by guest profiles in
    # <workspace>/guests/. Each page is switched on and off on its own, and all
    # are refused while web_password is empty, because the console on the same
    # port would be open to visitors.
    "guest_share": {},
    "web_public_url": "",  # Address shown in API examples, share links and embed code; empty uses the page's own
    "device_name": "",  # Name other devices show for this one; empty uses the computer's name
    "websites_base_url": "",  # Public URL prefix a static server exposes the Agent's websites/ dir at; empty disables published links
    "mcp_oauth_redirect_base": "",  # Base URL for MCP OAuth callback (e.g. http://your-ip:9899); empty uses local web console
    "agent": True,  # whether to enable Agent mode
    "agent_workspace": "~/cow",  # agent workspace path, used to store skills, memory, etc.
    # Optional native multi-agent registry. When empty or omitted, CowAgent
    # synthesizes one "default" agent from agent_workspace and behaves exactly
    # as before. Each configured workspace is a complete CowAgent workspace.
    "agents": [],
    # Agent handling conversations that no channel instance binds. Defaults to
    # the first configured agent when unset. When no agents list is configured,
    # also sets the built-in single agent's id.
    "default_agent_id": "",
    # Optional display name for the built-in single agent.
    "default_agent_name": "",
    # Optional description for the built-in single agent. Teammates see it on
    # the roster of a shared conversation and use it to route work.
    "default_agent_description": "",
    # Routes inbound conversations to an agent. Each entry needs channel_type
    # and agent_id; add conversation_id to bind one chat rather than the whole
    # channel. Unbound conversations go to default_agent_id.
    "agent_bindings": [],
    # Manual cap on the Agent-mode input budget, used to control cost / token
    # burn: history is compacted once the prompt reaches this many tokens, even
    # when the model's window is far larger. Defaults to 200000. This value is
    # still clamped below the effective model's window (window - output
    # reserve), so a small-window model is never asked for more than it allows.
    # Set 0 to disable the manual cap and follow the model window instead.
    "agent_max_context_tokens": 200000,
    "agent_max_context_turns": 30,  # max context memory turns in Agent mode
    "agent_max_steps": 100,  # max decision steps per run in Agent mode
    # Agent mode keeps one in-memory runtime per conversation. A runtime unused
    # for this many hours is released and rebuilt from the saved history on the
    # conversation's next message, which restores only the recent turns. Values
    # under 24 can let an idle conversation skip the nightly daily-memory
    # summary. 0 (default) never releases them.
    "agent_session_idle_hours": 0,
    # Default permission mode for sessions that have not picked one of their own:
    # "read-only" | "workspace-write" | "full-access". Kept at full-access so an
    # existing install behaves exactly as before an upgrade. Only a fresh desktop
    # or mobile client (no config.json yet) is tightened to the stricter
    # workspace-write in load_config(); docker/source stay at full-access.
    "agent_permission_mode": "full-access",
    # Optional hardening, all off so an upgrade changes nothing.
    # mark_external_content: results of tools that read the outside world (web
    # pages, search results, browser, MCP servers) reach the model inside a
    # boundary that marks them as data, not instructions, followed by a reminder
    # of the user's request for that turn.
    # sandbox: in read-only and workspace-write sessions, shell commands run in
    # an OS sandbox (macOS Seatbelt, Linux bubblewrap) that enforces the same
    # write boundary. Where no sandbox is available commands run as before and
    # the reason is logged. sandbox_network: false also blocks outbound network.
    # sandbox_mxc: on Windows, sandbox also needs this. It runs the commands in
    # Microsoft MXC, installed separately, which sends telemetry that cannot be
    # turned off. Commands that MXC cannot confine are refused, not run without it.
    # The sandbox also hides the credential files the file tools refuse (the
    # API key file, the device directory); sandbox_hidden_paths adds more, such
    # as "~/.ssh" or "~/.aws", which sandboxed commands can neither read nor write.
    "agent_security": {
        "mark_external_content": False,
        "sandbox": False,
        "sandbox_mxc": False,
        "sandbox_network": True,
        "sandbox_hidden_paths": [],
    },
    # In-process sub agents: the Agent hands a self-contained task to a
    # short-lived worker with its own context, and gets back only the result.
    # Set enabled to false to withhold the subagent tool entirely.
    # Types live in <workspace>/subagents/*.md alongside the built-in ones.
    "subagent": {
        "enabled": True,
        "max_depth": 1,          # 1 = only the main Agent may spawn (range 1-5)
        "max_concurrent": 3,     # parallel sub agents per spawn call (range 1-10)
        "timeout_seconds": 300,  # budget for one spawn call (range 10-3600)
    },
    # Background tasks with approvals. The board always works; these shape it.
    "task": {
        "chat_create": True,      # a conversation may start tasks with the task tool
        "max_concurrency": 5,     # tasks running at the same time (range 1-99); scheduled runs don't count
        "notify_webhook": "",     # optional URL that receives a JSON POST per notice
    },
    # Delegation between configured agents. Unlike a sub agent, the target is a
    # standing peer that answers in its own workspace. The call is synchronous:
    # the delegating Agent waits for the teammate's result. The tool only
    # appears in a team conversation (two+ enabled agents with members). Set to
    # false to withhold it entirely.
    "agent_delegation": {
        "enabled": True,
        # {"<source>": ["<target>", ...]} or "*" for any. Unset means every
        # agent may delegate to every other one. Targets are further bounded to
        # the teammates in the current conversation.
        "allowed_targets": None,
        "max_depth": 3,               # delegation hops in one chain (range 1-8)
        "timeout_seconds": 600,       # budget for one delegated run (range 0.01-3600)
        "max_message_chars": 8000,    # size limit for one delegated task
    },
    "enable_thinking": False,  # Enable deep-thinking mode for thinking-capable models
    "reasoning_effort": "high",  # Provider-native reasoning depth; allowed values depend on the active provider/model
    "reasoning_effort_by_model": {},  # Per-model effort intent: {"<provider>:<model>": "<value>"}; overrides the global key per model
    "knowledge": True,  # whether to enable the knowledge base feature
    # Self-evolution: review idle conversations to learn memory/skills. Flat keys.
    "self_evolution_enabled": True,         # switch to enable/disable self-evolution
    "self_evolution_idle_minutes": 10,      # idle time before a session is reviewed
    "self_evolution_min_turns": 6,          # min user turns (or context pressure) to trigger
    # Deep Dream: nightly memory distillation into MEMORY.md + dream diary.
    "deep_dream_enabled": True,             # scheduled deep dream switch; manual /memory dream is unaffected
    "skill": {},  # Per-skill runtime config; nested keys flatten to SKILL_<NAME>_<KEY> env vars at startup
    # Registry that installs by bare name, skill search and skill list --remote
    # use; empty means the default Skill Hub. It must speak the same API. The key,
    # if set, is sent as a bearer token to this registry only.
    "skill_hub_url": "",
    "skill_hub_api_key": "",
    "mcp_servers": [],  # MCP server list; each entry supports type "stdio" (local process) or "sse" (remote URL)
    # On-demand MCP tool retrieval: when many MCP tools are connected, inject
    # only the most query-relevant ones instead of all of them. Built-in tools
    # are always injected in full; degrades to full injection when disabled,
    # below threshold, or when no embedding provider is available.
    "mcp_tool_retrieval_enabled": False,    # switch for on-demand MCP tool retrieval
    "mcp_tool_retrieval_threshold": 20,     # only retrieve when MCP tool count exceeds this
    "mcp_tool_retrieval_top_k": 10,         # max relevant MCP tools injected per turn
}


class Config(dict):
    def __init__(self, d=None):
        super().__init__()
        if d is None:
            d = {}
        for k, v in d.items():
            self[k] = v
        # user_datas: per-user data; key is the username, value is the user's data (also a dict)
        self.user_datas = {}

    def __getitem__(self, key):
        return super().__getitem__(key)

    def __setitem__(self, key, value):
        return super().__setitem__(key, value)

    def get(self, key, default=None):
        # skip comment fields starting with an underscore
        if key.startswith("_"):
            return super().get(key, default)
        
        # if the key is not in available_setting, fall back to dict.get and return the value actually loaded from config.json (or default if absent)
        if key not in available_setting:
            return super().get(key, default)
        
        try:
            return self[key]
        except KeyError:
            return default
        except Exception as e:
            raise e

    # Make sure to return a dictionary to ensure atomic
    def get_user_data(self, user) -> dict:
        if self.user_datas.get(user) is None:
            self.user_datas[user] = {}
        return self.user_datas[user]

    # SECURITY NOTE: pickle.load() can execute arbitrary code during
    # deserialization. This is safe as long as user_datas.pkl is trusted
    # (local app data directory, written only by this process). For a future
    # hardening pass, consider migrating to JSON (json.load/json.dump) if the
    # data structures are JSON-serializable, or adding an HMAC signature to
    # detect tampering of the pickle file.
    def load_user_datas(self):
        try:
            with open(os.path.join(get_appdata_dir(), "user_datas.pkl"), "rb") as f:
                self.user_datas = pickle.load(f)
                logger.debug("[Config] User datas loaded.")
        except FileNotFoundError:
            logger.debug("[Config] User datas file not found, ignore.")
        except Exception as e:
            logger.warning("[Config] User datas error: {}".format(e))
            self.user_datas = {}

    def save_user_datas(self):
        try:
            # SECURITY: pickle.dump output should only be loaded by this same
            # process. See note on load_user_datas() above.
            #
            # Serialize fully in memory and swap the file atomically. This
            # runs on SIGTERM, and the update relay SIGKILLs the process a
            # fixed grace period later (cli/commands/process.py) — a pickle
            # truncated mid-dump would make load_user_datas fall back to {}
            # on the next start and silently wipe all plugin/session user data.
            from common.atomic_write import write_bytes_atomic

            write_bytes_atomic(
                os.path.join(get_appdata_dir(), "user_datas.pkl"),
                pickle.dumps(self.user_datas),
            )
            logger.info("[Config] User datas saved.")
        except Exception as e:
            logger.info("[Config] User datas error: {}".format(e))


config = Config()


_SENSITIVE_KEY_PARTS = ("key", "secret", "token", "password", "passwd", "cookie", "authorization")
_FULLY_MASKED_KEY_PARTS = ("password", "passwd")


def _mask_value(val, full=False):
    """Mask a sensitive string value, keeping first 3 and last 3 chars of a
    long one. Short values and passwords are hidden entirely, since a few
    characters of them is most of the secret."""
    if not isinstance(val, str) or not val:
        return val
    if full or len(val) <= 8:
        return "*" * 8
    return val[0:3] + "*" * 5 + val[-3:]


def _mask_sensitive_recursive(obj):
    """Recursively mask string values whose keys name a credential."""
    if isinstance(obj, dict):
        masked = {}
        for k, v in obj.items():
            name = str(k).lower()
            if isinstance(v, str) and any(p in name for p in _SENSITIVE_KEY_PARTS):
                masked[k] = _mask_value(v, full=any(p in name for p in _FULLY_MASKED_KEY_PARTS))
            else:
                masked[k] = _mask_sensitive_recursive(v)
        return masked
    elif isinstance(obj, list):
        return [_mask_sensitive_recursive(item) for item in obj]
    return obj


def drag_sensitive(config):
    try:
        if isinstance(config, str):
            conf_dict: dict = json.loads(config)
            conf_dict_copy = _mask_sensitive_recursive(conf_dict)
            return json.dumps(conf_dict_copy, indent=4)

        elif isinstance(config, dict):
            return _mask_sensitive_recursive(config)
    except ValueError:
        # Unparseable config string (e.g. a corrupted config.json). This is
        # handled and reported by load_config's self-heal path, so don't scare
        # the log with a full traceback here — just return it unmasked.
        return config
    except Exception as e:
        logger.exception(e)
        return config
    return config


def _quarantine_corrupted_config(config_path):
    """Move a corrupted config.json aside so startup can reinitialize cleanly.

    Renames the bad file to ``config.json.corrupted-<timestamp>`` (kept for
    inspection rather than deleted) and never raises: recovery must proceed even
    if the rename fails, in which case the fresh config is written over it.
    """
    try:
        backup_path = "{}.corrupted-{}".format(config_path, time.strftime("%Y%m%d%H%M%S"))
        os.replace(config_path, backup_path)
        logger.warning("[INIT] backed up corrupted config to {}".format(backup_path))
    except Exception as e:
        logger.warning("[INIT] failed to back up corrupted config: {}".format(e))


# Config keys mirrored into environment variables at startup so that
# subprocesses (e.g. shell skill scripts) can read them directly.
CONFIG_TO_ENV = {
    "open_ai_api_key": "OPENAI_API_KEY",
    "open_ai_api_base": "OPENAI_API_BASE",
    "cowagent_api_key": "COWAGENT_API_KEY",
    "cowagent_api_base": "COWAGENT_API_BASE",
    "linkai_api_key": "LINKAI_API_KEY",
    "linkai_api_base": "LINKAI_API_BASE",
    "claude_api_key": "CLAUDE_API_KEY",
    "claude_api_base": "CLAUDE_API_BASE",
    "gemini_api_key": "GEMINI_API_KEY",
    "gemini_api_base": "GEMINI_API_BASE",
    "minimax_api_key": "MINIMAX_API_KEY",
    "minimax_api_base": "MINIMAX_API_BASE",
    "deepseek_api_key": "DEEPSEEK_API_KEY",
    "deepseek_api_base": "DEEPSEEK_API_BASE",
    "mimo_api_key": "MIMO_API_KEY",
    "mimo_api_base": "MIMO_API_BASE",
    "qianfan_api_key": "QIANFAN_API_KEY",
    "qianfan_api_base": "QIANFAN_API_BASE",
    "zhipu_ai_api_key": "ZHIPU_AI_API_KEY",
    "zhipu_ai_api_base": "ZHIPU_AI_API_BASE",
    "moonshot_api_key": "MOONSHOT_API_KEY",
    # The bots read `moonshot_base_url` / `ark_base_url`; the table used to name
    # `*_api_base`, which no reader looked up, so those two variables only ever
    # created a dead key.
    "moonshot_base_url": "MOONSHOT_API_BASE",
    "ark_api_key": "ARK_API_KEY",
    "ark_base_url": "ARK_API_BASE",
    "volcengine_speech_api_key": "VOLCENGINE_SPEECH_API_KEY",
    "dashscope_api_key": "DASHSCOPE_API_KEY",
    "dashscope_api_base": "DASHSCOPE_API_BASE",
    # Channel credentials (used by skills that check env vars)
    "feishu_app_id": "FEISHU_APP_ID",
    "feishu_app_secret": "FEISHU_APP_SECRET",
    "dingtalk_client_id": "DINGTALK_CLIENT_ID",
    "dingtalk_client_secret": "DINGTALK_CLIENT_SECRET",
    "wechatmp_app_id": "WECHATMP_APP_ID",
    "wechatmp_app_secret": "WECHATMP_APP_SECRET",
    "wechatcomapp_agent_id": "WECHATCOMAPP_AGENT_ID",
    "wechatcomapp_secret": "WECHATCOMAPP_SECRET",
    "wechatcom_corp_id": "WECHATCOM_CORP_ID",
    "wechat_kf_corp_id": "WECHAT_KF_CORP_ID",
    "wechat_kf_secret": "WECHAT_KF_SECRET",
    "wechat_kf_token": "WECHAT_KF_TOKEN",
    "wechat_kf_aes_key": "WECHAT_KF_AES_KEY",
    "qq_app_id": "QQ_APP_ID",
    "qq_app_secret": "QQ_APP_SECRET",
    "weixin_token": "WEIXIN_TOKEN",
}

# Scripts run by an agent get AGENT_WORKSPACE set to their own directory. This
# carries the value the service itself was started with (empty: none), so a
# service started from such a script does not take that directory as its workspace.
SERVICE_WORKSPACE_ENV = "COW_SERVICE_AGENT_WORKSPACE"


def workspace_from_env() -> str:
    """The agent_workspace override in the environment, or "" when there is none.

    For readers that take config.json from disk and so have to apply it
    themselves to agree with load_config().
    """
    found = ""
    for name, value in os.environ.items():
        if name.lower() == "agent_workspace":
            found = os.environ.get(SERVICE_WORKSPACE_ENV, value) or found
    return found

# The same table read backwards, for the import pass below. It is the authority
# on which variable feeds which key, because the two spellings are not always
# related: OPENAI_API_KEY feeds `open_ai_api_key`. Looking a variable up by its
# own name alone silently dropped it, which is what happened to every name here
# whose key differed -- including the conventional OPENAI_API_KEY.
ENV_TO_CONFIG = {env.lower(): key for key, env in CONFIG_TO_ENV.items()}

# Keys whose variable may only *fill* an empty value, even though the variable
# carries the key's own name. These four were not importable before the table
# above mentioned them, so nothing relies on the same-name override, and the
# export pass writes them into the environment on every startup: with the
# override they would read their own stale copy back and undo a value the user
# had just saved. A `qq_app_id` changed in config.json survived until the next
# `load_config()` and then reverted.
FILL_ONLY_KEYS = frozenset({
    "dashscope_api_base",
    "minimax_api_base",
    "qq_app_id",
    "qq_app_secret",
})

# Variables this module writes from config but never reads back into it.
# skills/image-generation/scripts/generate.py accepts DASHSCOPE_API_BASE and
# MINIMAX_API_BASE with or without the version path, but dashscope_bot /
# minimax_bot expect the versioned base already in the value. A bare host root
# is valid for the skill only, so importing one would break chat for whoever
# exported it in that shape.
EXPORT_ONLY_ENV = frozenset({
    "dashscope_api_base",
    "minimax_api_base",
})


def load_config():
    global config

    # print ASCII logo
    logger.info("  ____                _                    _   ")
    logger.info(" / ___|_____      __ / \\   __ _  ___ _ __ | |_ ")
    logger.info("| |   / _ \\ \\ /\\ / // _ \\ / _` |/ _ \\ '_ \\| __|")
    logger.info("| |__| (_) \\ V  V // ___ \\ (_| |  __/ | | | |_ ")
    logger.info(" \\____\\___/ \\_/\\_//_/   \\_\\__, |\\___|_| |_|\\__|")
    logger.info("                          |___/                 ")
    logger.info("")
    user_config_path = os.path.join(get_data_root(), "config.json")
    config_path = user_config_path
    if os.path.exists(config_path):
        logger.info(f"[INIT] config file: {config_path}")
    else:
        logger.info(f"[INIT] {config_path} not found, falling back to config-template.json")
        config_path = get_config_template_path()

    config_str = read_file(config_path)
    logger.debug("[INIT] config str: {}".format(drag_sensitive(config_str)))

    # Deserialize the json string into a dict.
    # `object_pairs_hook` lets us catch users who accidentally typed the
    # same key twice (e.g. two `"tools"` blocks) — json.loads would
    # otherwise silently drop all but the last occurrence.
    #
    # Self-heal a corrupted user config.json instead of crashing on startup —
    # but ONLY for the packaged desktop and mobile clients. A truncated or
    # invalid file (e.g. a bad write during a previous update) would otherwise
    # make json.loads raise and strand the app on "Initialization
    # Failed" forever, with no way for an end user to recover short of manually
    # deleting the file. Source deployments deliberately keep the original
    # behavior (raise): a developer editing config.json wants a clear error to
    # fix, not to have their file silently backed up and replaced by defaults.
    bundled_mode = is_app_bundled()
    try:
        config = Config(json.loads(config_str, object_pairs_hook=_merge_duplicate_keys))
    except ValueError as parse_err:
        if not bundled_mode or config_path != user_config_path:
            # Source run, or the bundled template itself is broken (a packaging
            # bug we can't heal by falling back further) — surface it.
            raise
        logger.error(
            "[INIT] config.json is corrupted ({}); backing it up and "
            "reinitializing from config-template.json".format(parse_err)
        )
        _quarantine_corrupted_config(user_config_path)
        template_str = read_file(get_config_template_path())
        config = Config(json.loads(template_str, object_pairs_hook=_merge_duplicate_keys))
        # Persist the fresh config so the recovered defaults survive the next
        # launch (and the app has a valid file to write user changes back into).
        try:
            with open(user_config_path, mode="w", encoding="utf-8") as f:
                json.dump(dict(config), f, ensure_ascii=False, indent=2)
        except Exception as write_err:
            # A failed rewrite must not re-crash startup: we already hold a valid
            # in-memory config, so run with it and retry the write next launch.
            logger.warning("[INIT] failed to write recovered config.json: {}".format(write_err))

    # Migrate legacy singular keys (`tool`, `skill`) into the canonical
    # plural buckets so the rest of the codebase only reads one schema.
    # Deep-merge so existing `tools`/`skills` entries are preserved and
    # only missing namespaces are filled in from the legacy section.
    _merge_legacy_namespace(config, legacy="tool",  canonical="tools")
    _merge_legacy_namespace(config, legacy="skill", canonical="skills")
    # A backup model configured before the fallback chain must survive the
    # upgrade, so normalize it into the current shape before anything reads it.
    _migrate_chat_fallback(config)

    # The template's "workspace-write" reaches fresh installs only. A packaged
    # client only lacks config.json on its very first launch (config_path fell
    # back to the bundled template) — once the user configures anything (e.g. a
    # model) the console persists config.json, so an existing install always has
    # it and is never silently tightened by an upgrade. A source or docker
    # deployment without config.json reads the template on every start (e.g.
    # configured by environment variables alone), so it keeps the "full-access"
    # it has always run with. Placed before the env override so
    # AGENT_PERMISSION_MODE still wins if explicitly set.
    if config_path != user_config_path:
        config["agent_permission_mode"] = "workspace-write" if is_app_bundled() else "full-access"

    # override config with environment variables.
    # Some online deployment platforms (e.g. Railway) deploy project from github directly. So you shouldn't put your secrets like api key in a config file, instead use environment variables to override the default config.
    for name, value in os.environ.items():
        name = name.lower()
        # skip comment fields starting with an underscore
        if name.startswith("_"):
            continue
        # Under an agent's shell this is the script's directory, not ours.
        if name == "agent_workspace":
            value = os.environ.get(SERVICE_WORKSPACE_ENV, value)
        # A blank value is a placeholder (docker-compose lists every key as
        # ''), not a request to wipe what the user saved in config.json.
        if value == "":
            continue
        # A variable whose name is not itself a key still feeds one when the
        # export table says so (OPENAI_API_KEY -> open_ai_api_key). It may only
        # *fill* an empty key, never overwrite a configured one: the export pass
        # below writes every configured key back into the environment, so the
        # exported copy would otherwise shadow the value the user just saved --
        # a `/config` change would be undone by the next load_config() -- and a
        # shell that exports OPENAI_API_KEY for some unrelated tool would
        # outrank the key in config.json.
        if name in EXPORT_ONLY_ENV:
            continue
        if name in available_setting and name not in FILL_ONLY_KEYS:
            target, fill_only = name, False
        else:
            target = ENV_TO_CONFIG.get(name) or (name if name in available_setting else "")
            if not target:
                continue
            fill_only = True
        if fill_only and config.get(target) not in ("", None):
            continue
        if target in available_setting:
            logger.info("[INIT] override config by environ args: {}={}".format(
                target, drag_sensitive({target: value})[target]))
            try:
                # SECURITY: Use ast.literal_eval instead of eval().
                # ast.literal_eval only parses Python literals (strings, numbers,
                # tuples, lists, dicts, booleans, None) and CANNOT execute
                # arbitrary code, preventing environment-variable injection.
                parsed = ast.literal_eval(value)
                # A text setting keeps any other literal as typed: read as a
                # number, the password 12e45678 would become inf.
                if isinstance(available_setting[target], str) and not isinstance(
                        parsed, (str, list, bool, type(None))):
                    parsed = value
                config[target] = parsed
            except Exception:
                # literal_eval can raise ValueError/SyntaxError for non-literal
                # strings, but also TypeError/RecursionError on malformed input
                # (e.g. unhashable dict keys); catch broadly to avoid crashing
                # startup, and fall back to treating the value as a plain string.
                # Numeric keys reject it instead: a string there fails much later.
                if value.lower() == "false":
                    config[target] = False
                elif value.lower() == "true":
                    config[target] = True
                elif type(available_setting[target]) in (int, float):
                    logger.warning("[INIT] ignoring environment override {}: not a {}".format(
                        target, type(available_setting[target]).__name__))
                else:
                    config[target] = value

    # An endpoint with a default is never meant to be empty: some readers
    # fill an empty base from another vendor's.
    for name, default in available_setting.items():
        if name.endswith("_api_base") and isinstance(default, str) and default and config.get(name) == "":
            config[name] = default

    if config.get("debug", False):
        logger.setLevel(logging.DEBUG)
        logger.debug("[INIT] set log level to DEBUG")

    # The registry caches profiles on first access. Anything that resolved a
    # path before this point cached the pre-config workspace, so drop it.
    # Rebuilding here also surfaces an invalid "agents" block at startup
    # rather than on the first inbound message.
    from agent.registry import get_agent_registry, set_agent_registry

    set_agent_registry(None)
    agent_registry = get_agent_registry()

    # Resolve the global UI language as early as possible so that every
    # downstream layer (logs, CLI, agent prompts, channel replies) shares it.
    resolved_lang = i18n.resolve_language(config.get("cow_lang", "auto"))

    logger.info("[INIT] load config: {}".format(drag_sensitive(config)))

    # print system initialization info
    logger.info("[INIT] ========================================")
    logger.info("[INIT] System Initialization")
    logger.info("[INIT] ========================================")
    logger.info("[INIT] Language: {}".format(resolved_lang))
    logger.info("[INIT] Channel: {}".format(config.get("channel_type", "unknown")))
    logger.info("[INIT] Model: {}".format(config.get("model", "unknown")))

    # Agent mode info
    if config.get("agent", True):
        profiles = agent_registry.list(include_disabled=False)
        if len(profiles) == 1:
            logger.info("[INIT] Mode: Agent (workspace: {})".format(profiles[0].workspace))
        else:
            logger.info("[INIT] Mode: Agent ({} agents)".format(len(profiles)))
            for profile in profiles:
                marker = " (default)" if profile.id == agent_registry.default_agent_id else ""
                logger.info(
                    "[INIT]   - {}{}: {}".format(profile.id, marker, profile.workspace)
                )
    else:
        logger.info("[INIT] Mode: Chat (set \"agent\":true in config.json to enable Agent mode)")

    logger.info("[INIT] Debug: {}".format(config.get("debug", False)))
    logger.info("[INIT] ========================================")

    # Sync selected config values to environment variables so that
    # subprocesses (e.g. shell skill scripts) can access them directly.
    # Existing env vars are NOT overwritten (env takes precedence).
    injected = 0
    for conf_key, env_key in CONFIG_TO_ENV.items():
        if not os.environ.get(env_key):
            val = config.get(conf_key, "")
            if val:
                os.environ[env_key] = str(val)
                injected += 1

    # Skill scripts only see the environment, so hand them the same base the
    # runtime falls back to when cowagent_api_base is unset.
    if config.get("cowagent_api_key") and not os.environ.get("COWAGENT_API_BASE"):
        from models.cowagent_provider import default_cowagent_api_base
        os.environ["COWAGENT_API_BASE"] = default_cowagent_api_base()
        injected += 1

    injected += _sync_skill_config_to_env(config.get("skills", {}))
    injected += sync_image_generation_custom_provider_env(config)

    if injected:
        logger.info("[INIT] Synced {} config values to environment variables".format(injected))

    config.load_user_datas()


def _merge_duplicate_keys(pairs):
    """Merge duplicate keys with the app's existing diagnostic behavior."""
    def report_duplicates(unique):
        # logger may not be wired yet — fall back to print so we never lose the warning.
        try:
            logger.warning("[INIT] config.json has duplicate keys (merged): %s", unique)
        except Exception:
            print("[INIT] config.json has duplicate keys (merged):", unique)

    return merge_duplicate_keys(pairs, on_duplicates=report_duplicates)


def _migrate_chat_fallback(cfg) -> None:
    """Upgrade the single-model ``chat_fallback`` to the chain shape.

    Before the fallback chain, ``chat_fallback`` held one ``provider`` and one
    ``model`` (plus a ``max_switches`` cap). An existing config with a backup
    model configured would otherwise load as an empty chain — silently
    disabling a safety net the user had turned on — so fold those fields into
    a one-entry chain here. ``max_switches`` is dropped rather than carried
    over: the chain length is the new bound, and the old counter never
    actually bounded anything (the fallback was already sticky for a run).
    """
    raw = cfg.get("chat_fallback")
    if not isinstance(raw, dict):
        return
    chain = raw.get("chain")
    if isinstance(chain, list):
        raw.pop("max_switches", None)
        return
    provider = (raw.get("provider") or "").strip()
    model = (raw.get("model") or "").strip()
    entry = []
    if provider and model:
        entry = [{"provider": provider, "model": model}]
    raw.pop("provider", None)
    raw.pop("model", None)
    raw.pop("max_switches", None)
    raw["chain"] = entry
    if entry:
        logger.warning(
            "[INIT] chat_fallback.provider/model is deprecated; migrated into "
            "chat_fallback.chain. Please rewrite it as a list in config.json."
        )


def _merge_legacy_namespace(cfg, legacy: str, canonical: str) -> None:
    """Fold deprecated singular keys (``tool`` / ``skill``) into their plural
    canonical counterparts at load time. Canonical entries always win."""
    legacy_section = cfg.get(legacy)
    if not isinstance(legacy_section, dict) or not legacy_section:
        cfg.pop(legacy, None)
        return
    canonical_section = cfg.get(canonical)
    if not isinstance(canonical_section, dict):
        canonical_section = {}
    merged_keys = []
    for name, val in legacy_section.items():
        if name in canonical_section:
            if isinstance(canonical_section[name], dict) and isinstance(val, dict):
                for sub_key, sub_val in val.items():
                    if (
                        sub_key in canonical_section[name]
                        and isinstance(canonical_section[name][sub_key], dict)
                        and isinstance(sub_val, dict)
                    ):
                        _deep_merge_dicts(sub_val, canonical_section[name][sub_key])
                        canonical_section[name][sub_key] = sub_val
                    else:
                        canonical_section[name].setdefault(sub_key, sub_val)
            continue
        canonical_section[name] = val
        merged_keys.append(name)
    cfg[canonical] = canonical_section
    cfg.pop(legacy, None)
    if merged_keys:
        logger.warning(
            "[INIT] Legacy config key '{}' is deprecated; merged into '{}': {}. "
            "Please rename '{}' to '{}' in your config.json.".format(
                legacy, canonical, merged_keys, legacy, canonical,
            )
        )


def _sync_skill_config_to_env(skill_section) -> int:
    """Flatten skill-namespaced config into environment variables.

    Mapping rule: ``config["skills"][<name>][<key>]`` -> ``SKILL_<NAME>_<KEY>``
    (e.g. ``skills["image-generation"].model`` -> ``SKILL_IMAGE_GENERATION_MODEL``).

    This lets subprocess-based skill scripts read their own settings without
    importing project code. Existing env vars are NOT overwritten so the
    real environment always wins.

    Returns the number of variables actually injected.
    """
    if not isinstance(skill_section, dict):
        return 0
    injected = 0
    for skill_name, skill_conf in skill_section.items():
        if not isinstance(skill_conf, dict):
            continue
        name_part = str(skill_name).replace("-", "_").upper()
        for key, val in skill_conf.items():
            if val is None or val == "":
                continue
            env_key = "SKILL_{}_{}".format(name_part, str(key).upper())
            if env_key in os.environ:
                continue
            os.environ[env_key] = str(val)
            injected += 1
    return injected


def sync_image_generation_custom_provider_env(
    config_data,
    overwrite=False,
) -> int:
    """Expose the selected custom image provider to the skill subprocess."""
    env_key = "SKILL_IMAGE_GENERATION_CUSTOM_PROVIDER"
    skills = config_data.get("skills") if isinstance(config_data, dict) else {}
    image_config = (
        skills.get("image-generation")
        if isinstance(skills, dict)
        else {}
    )
    provider_id = (
        image_config.get("provider", "")
        if isinstance(image_config, dict)
        else ""
    )

    selected = None
    if isinstance(provider_id, str) and provider_id.startswith("custom:"):
        custom_id = provider_id[len("custom:"):]
        providers = config_data.get("custom_providers", [])
        if isinstance(providers, list):
            selected = next(
                (
                    provider
                    for provider in providers
                    if isinstance(provider, dict)
                    and provider.get("id") == custom_id
                ),
                None,
            )

    if selected is None:
        if overwrite:
            os.environ.pop(env_key, None)
        return 0
    if env_key in os.environ and not overwrite:
        return 0

    payload = {
        key: selected.get(key)
        for key in ("id", "name", "api_key", "api_base", "model")
        if selected.get(key) is not None
    }
    os.environ[env_key] = json.dumps(payload, ensure_ascii=False)
    return 1


def get_root():
    return os.path.dirname(os.path.abspath(__file__))


def get_resource_root():
    """Directory holding bundled read-only resources (e.g. config-template.json).

    Under PyInstaller, data files live in sys._MEIPASS (the onedir _internal
    folder), which differs from get_root() — the latter is used for writable
    user data and should stay next to the executable, not inside the bundle.
    """
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return sys._MEIPASS
    return os.path.dirname(os.path.abspath(__file__))


def get_config_template_path():
    """Path to the bundled config-template.json.

    Resolved via get_resource_root() so it works both from source and from a
    frozen (PyInstaller) bundle, where the template ships inside sys._MEIPASS
    and CWD may differ.
    """
    template_path = os.path.join(get_resource_root(), "config-template.json")
    return template_path if os.path.exists(template_path) else "./config-template.json"


def read_config_template():
    """Load config-template.json as a dict; returns {} when unreadable."""
    try:
        return json.loads(read_file(get_config_template_path()))
    except Exception as e:
        logger.warning("[Config] failed to read config template: {}".format(e))
        return {}


def get_data_root():
    """Directory for writable user data (config.json, user_datas.pkl, run.log).

    See cli.data_root for how it is chosen.
    """
    path = data_root(get_root())
    os.makedirs(path, exist_ok=True)
    return path


def get_device_base_dir() -> str:
    """Where every instance on this machine keeps its device directory."""
    return os.path.join(os.path.expanduser(os.environ.get("COW_DATA_DIR") or "~/.cow"), "device")


def source_instance_key(root: str) -> str:
    """Folder name for a source deployment at ``root``: readable, and unique
    to the path."""
    real = os.path.realpath(root)
    name = re.sub(r"[^A-Za-z0-9._-]", "", os.path.basename(real))[:40] or "cow"
    digest = hashlib.sha256(real.encode("utf-8", "surrogatepass")).hexdigest()[:8]
    return f"{name}-{digest}"


def get_device_dir(create: bool = True):
    """Directory for who this install is and who may sign in to it: its device
    id, the paired devices, the session key and the running console's local key.

    It sits under COW_DATA_DIR when set. A source deployment keeps it out of the
    project directory, under ~/.cow/device, in a folder of its own per project:
    two checkouts, or a checkout beside the desktop app, are separate instances
    with their own devices and keys.
    """
    data_dir = os.environ.get("COW_DATA_DIR")
    if data_dir:
        path = os.path.join(os.path.expanduser(data_dir), "device")
    else:
        path = os.path.join(get_device_base_dir(), source_instance_key(get_root()))
    if create:
        # An unwritable home must not stop the server: what lives here then
        # stays in memory until a restart.
        try:
            os.makedirs(path, mode=0o700, exist_ok=True)
        except OSError as e:
            if path not in _unwritable_device_dirs:
                _unwritable_device_dirs.add(path)
                logger.warning(f"[Config] Could not create device directory {path}: {e}")
    return path


_unwritable_device_dirs = set()


def read_file(path):
    with open(path, mode="r", encoding="utf-8-sig") as f:
        return f.read()


def conf():
    return config


def get_appdata_dir():
    data_path = os.path.join(get_data_root(), conf().get("appdata_dir", ""))
    if not os.path.exists(data_path):
        logger.info("[INIT] data path not exists, create it: {}".format(data_path))
        os.makedirs(data_path, exist_ok=True)
    return data_path


def get_weixin_credentials_path(instance_id: str = ""):
    """Resolve the Weixin credentials (token) file path.

    Honors an explicit ``weixin_credentials_path`` from config. Otherwise the
    packaged desktop build (COW_DATA_DIR set) keeps it under the data dir
    (~/.cow) so all user data stays together, while source deployments retain
    the legacy ~/.weixin_cow_credentials.json default unchanged.

    ``instance_id`` isolates the credentials file when several Weixin instances
    run in one process, each logged into a different account: their tokens must
    not share (and overwrite) one file. Empty (the single-instance default)
    keeps the legacy path byte-for-byte, so existing installs are untouched.
    """
    configured = conf().get("weixin_credentials_path")
    if configured:
        base = os.path.expanduser(configured)
    elif os.environ.get("COW_DATA_DIR"):
        base = os.path.join(get_data_root(), "weixin_credentials.json")
    else:
        base = os.path.expanduser("~/.weixin_cow_credentials.json")
    if not instance_id:
        return base
    root, ext = os.path.splitext(base)
    return f"{root}.{instance_id}{ext or '.json'}"


def subscribe_msg():
    prefixes = conf().get("single_chat_prefix") or [""]
    trigger_prefix = prefixes[0]
    msg = conf().get("subscribe_msg", "")
    return msg.format(trigger_prefix=trigger_prefix)


# global plugin config
plugin_config = {}


def write_plugin_config(pconf: dict):
    """
    Write the global plugin config.
    :param pconf: the full plugin config
    """
    global plugin_config
    for k in pconf:
        plugin_config[k.lower()] = pconf[k]

def remove_plugin_config(name: str):
    """
    Remove the global config of a plugin pending reload.
    :param name: name of the plugin to reload
    """
    global plugin_config
    plugin_config.pop(name.lower(), None)


def pconf(plugin_name: str) -> dict:
    """
    Get the config for a plugin by name.
    :param plugin_name: plugin name
    :return: the plugin's config
    """
    return plugin_config.get(plugin_name.lower())


# global config holding globally-effective state
global_config = {"admin_users": []}
