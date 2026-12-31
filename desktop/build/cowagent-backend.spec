# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller spec for the CowAgent desktop backend (onedir).

Produces a self-contained `cowagent-backend` folder that the Electron app
spawns directly, so end users don't need Python installed.

onedir is chosen over onefile because the backend reads data files via paths
relative to the source tree (e.g. config-template.json, skills/, chat.html);
onedir preserves that layout, while onefile's temp-extraction would break it.

Build from the repo root:
    pyinstaller desktop/build/cowagent-backend.spec --noconfirm
"""
import os
import sys
from PyInstaller.utils.hooks import collect_submodules, collect_data_files

# Resolve the repo root from the spec's own location (desktop/build/ -> root),
# independent of the current working directory. PyInstaller exposes SPECPATH.
ROOT = os.path.abspath(os.path.join(SPECPATH, '..', '..'))


def rp(*parts):
    """Absolute path under the repo root."""
    return os.path.join(ROOT, *parts)


# The `pyinstaller` command does not put the repo root on sys.path, and
# collect_submodules returns an empty list for a package it can't import.
sys.path.insert(0, ROOT)


def collect_own(package):
    """Submodules of a package of this repo; finding none fails the build."""
    found = collect_submodules(package)
    if not found:
        raise SystemExit(f'no submodules found for {package!r}')
    return found

# --- Hidden imports -------------------------------------------------------
# Channels are imported dynamically by channel_factory via string names, so
# PyInstaller's static analysis can't see them. List every channel we ship.
# Feishu (channel.feishu.feishu_channel) is bundled so the channel code is
# present; its heavy lark_oapi SDK is deliberately NOT bundled — see the
# `excludes` note below and channel/feishu/lark_install.py, which downloads a
# trimmed bundle the first time the user enables Feishu (fixes
# zhayujie/CowAgent#2987: "客户端没有飞书通道").
hiddenimports = [
    # channels (dynamic import in channel/channel_factory.py)
    'channel.web.web_channel',
    'channel.terminal.terminal_channel',
    'channel.weixin.weixin_channel',
    'channel.wechatmp.wechatmp_channel',
    'channel.wechatcom.wechatcomapp_channel',
    'channel.wechat_kf.wechat_kf_channel',
    'channel.feishu.feishu_channel',
    'channel.dingtalk.dingtalk_channel',
    'channel.wecom_bot.wecom_bot_channel',
    'channel.qq.qq_channel',
    'channel.telegram.telegram_channel',
    'channel.slack.slack_channel',
    'channel.discord.discord_channel',
]

# The web console's backend: web_channel.py is the URL table, and the handlers
# live in channel/web/api/ with the shared plumbing in channel/web/core/. Those
# are namespace packages (no __init__.py anywhere in this repo), which
# collect_submodules does not reliably walk, so the list is read off the
# directory instead -- it cannot fall behind a module being added.
for _sub in ('api', 'core'):
    _dir = rp('channel', 'web', _sub)
    for _name in sorted(os.listdir(_dir)):
        if _name.endswith('.py'):
            hiddenimports.append(f'channel.web.{_sub}.{_name[:-3]}')

# Agent tools and model providers are imported lazily in places; collect their
# submodules so nothing is missed at runtime.
hiddenimports += collect_own('agent.tools')
hiddenimports += collect_own('models')
hiddenimports += collect_own('voice')
hiddenimports += collect_own('bridge')

# Plugin framework + plugins. WebChannel -> ChatChannel imports
# `from plugins import *`, and desktop mode loads plugins (in a background
# thread) so command plugins like cow_cli/godcmd (/status, #help) work. Plugin
# modules are imported dynamically by name in scan_plugins(), so list them
# explicitly. The `cli` package is a cow_cli dependency (`from cli import ...`).
hiddenimports += [
    'plugins',
    'plugins.event',
    'plugins.plugin',
    'plugins.plugin_manager',
]
hiddenimports += collect_own('plugins')

# `cli` powers cow_cli's slash commands (`cow skill install`, `cow status`, …).
# Its command modules are imported lazily inside functions, so static analysis
# misses them. collect_submodules('cli') alone proved unreliable (a build can
# end up with `cli` but not `cli.commands`), so list the command modules
# explicitly AND ship the package as data (see datas) as a belt-and-suspenders.
hiddenimports += collect_own('cli')
hiddenimports += [
    'cli',
    'cli.cli',
    'cli.utils',
    'cli.commands',
    'cli.commands.skill',
    'cli.commands.process',
    'cli.commands.context',
    'cli.commands.install',
    'cli.commands.knowledge',
]

# certifi carries the CA bundle the bundled OpenSSL lacks (see common/ssl_certs).
# requests pulls it in, but naming it keeps stdlib TLS working even if that ever
# stops being true — without it every HTTPS call through urllib/websockets fails.
hiddenimports += ['certifi']

# Third-party SDKs that use lazy/conditional imports internally.
hiddenimports += collect_submodules('dashscope')
hiddenimports += [
    'tiktoken_ext',
    'tiktoken_ext.openai_public',
]

# Document parsing libs. The read / web_fetch tools import these lazily inside
# functions (e.g. `from pypdf import PdfReader`), so PyInstaller's static
# analysis misses them and they'd be dropped from the bundle — leaving the
# desktop client unable to read PDF/Word/Excel/PPT. List them explicitly.
hiddenimports += [
    'pypdf',
    'docx',           # python-docx
    'pptx',           # python-pptx
    'openpyxl',
]
hiddenimports += collect_submodules('pypdf')
hiddenimports += collect_submodules('docx')
hiddenimports += collect_submodules('pptx')
hiddenimports += collect_submodules('openpyxl')

# Playwright powers the browser tool. Only the pure-Python package + its bundled
# Node driver are shipped (~10-15MB); the ~150MB Chromium binary is NOT bundled
# and is either satisfied by the user's system Chrome/Edge (preferred, zero
# download) or downloaded on demand into ~/.cow/ms-playwright at first use.
# Playwright imports its transport/driver lazily, so list submodules explicitly.
hiddenimports += ['playwright', 'playwright.sync_api', 'playwright._impl']
hiddenimports += collect_submodules('playwright')

# The computer tool reads other apps on Windows through UI Automation. comtypes
# writes the UIAutomationClient wrapper on first use, with its code generator.
if sys.platform == 'win32':
    hiddenimports += collect_submodules('comtypes')

# --- Data files -----------------------------------------------------------
# Runtime-read files/dirs that must travel with the executable. Paths are
# (source, dest_dir_in_bundle).
datas = [
    (rp('config-template.json'), '.'),
    (rp('skills'), 'skills'),
    # PluginManager.scan_plugins() walks the on-disk ./plugins dir at runtime
    # (it doesn't rely solely on imports), so ship the package directory too.
    (rp('plugins'), 'plugins'),
    # Ship the `cli` package as loose files too: onedir adds _internal to
    # sys.path, so `import cli.commands.*` resolves even if PyInstaller's
    # submodule collection misses the lazily-imported command modules.
    (rp('cli'), 'cli'),
    # Web console served on the backend port: ship chat.html plus its static
    # assets (~1.9MB) so the browser-based console works as a debug/fallback
    # entry alongside the Electron UI. chat.html is only a shell: channel/web/
    # template.py assembles it from templates/ on every request, so that
    # directory has to travel too or the console answers with a 500.
    (rp('channel', 'web', 'chat.html'), 'channel/web'),
    (rp('channel', 'web', 'templates'), 'channel/web/templates'),
    (rp('channel', 'web', 'static'), 'channel/web/static'),
]

# A customized build places its name, images and links here before packaging
# (channel/web/core/appearance.py); absent, the console is CowAgent.
if os.path.isdir(rp('channel', 'web', 'appearance')):
    datas.append((rp('channel', 'web', 'appearance'), 'channel/web/appearance'))

# Some libraries (tiktoken encodings, etc.) ship data files.
datas += collect_data_files('tiktoken_ext', include_py_files=False)

# python-docx / python-pptx bundle template files (default.docx / default.pptx,
# content-type XML) inside their packages; they're loaded at import/parse time,
# so ship them or document parsing fails in the frozen build.
datas += collect_data_files('docx')
datas += collect_data_files('pptx')

# Playwright ships its Node.js driver + package.json under playwright/driver/.
# These are NOT Python modules, so hiddenimports won't pull them in — collect
# them as data or `playwright install` / launching fails in the frozen build.
# include_py_files=True is required: the driver dir contains .py entrypoints.
datas += collect_data_files('playwright', include_py_files=True)

# --- Excludes -------------------------------------------------------------
# Keep the bundle lean: drop tests/docs and dev-only packages.
#
# Feishu's lark_oapi (~122MB unpacked) is intentionally EXCLUDED here. The first
# time a user enables the Feishu channel, channel/feishu/lark_install.py
# downloads a trimmed, pure-Python bundle (~1MB, built by
# desktop/build/build-feishu-vendor.py) into ~/.cow/feishu_vendor and adds it to
# sys.path. This keeps the base download small while Feishu still works out of
# the box after a one-time fetch (fixes zhayujie/CowAgent#2987).
excludes = [
    'lark_oapi',          # Feishu SDK — fetched on demand, NOT bundled (see above)
    'tests',
    'pip',
    'wheel',
    'pytest',
    # NOTE: playwright is now BUNDLED (pure-Python package + Node driver, ~10-15MB)
    # so the browser tool works out of the box on desktop. The heavy Chromium
    # binary is still NOT bundled: it comes from the user's system Chrome/Edge or
    # is downloaded on demand into ~/.cow/ms-playwright. See browser_env.py.
]

block_cipher = None

a = Analysis(
    [rp('app.py')],
    pathex=[ROOT],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='cowagent-backend',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=True,
    disable_windowed_traceback=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='cowagent-backend',
)
