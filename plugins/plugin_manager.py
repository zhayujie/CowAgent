# encoding:utf-8

import importlib
import importlib.util
import json
import os
import sys

from common.atomic_write import write_json_atomic
from common.log import logger
from common.singleton import singleton
from common.sorted_dict import SortedDict
from config import write_plugin_config, get_data_root, get_resource_root

from .event import *
from common.deployment import is_desktop, is_mobile


def _plugins_resource_dir():
    """Read-only plugins source dir. In a frozen bundle it lives under the
    resource root (sys._MEIPASS); a mobile app keeps its kernel sources apart
    from the working directory; from source it's the CWD-relative ./plugins."""
    if getattr(sys, "frozen", False):
        return os.path.join(get_resource_root(), "plugins")
    if is_mobile():
        return os.path.dirname(os.path.abspath(__file__))
    return "./plugins"


def _plugins_data_dir():
    """Writable dir for plugin runtime config (plugins.json). In a frozen
    bundle or a mobile app the resource dir is read-only, so redirect writes to
    the data root (~/.cow); from source it stays the CWD-relative ./plugins."""
    if getattr(sys, "frozen", False) or is_mobile():
        d = os.path.join(get_data_root(), "plugins")
        os.makedirs(d, exist_ok=True)
        return d
    return "./plugins"


@singleton
class PluginManager:
    """Plugin system v1, event based.

    Deprecated: new plugins should use plugin system v2 in ``agent.plugin``
    (a ``plugin.yaml`` manifest plus ``apply(ctx)``), which can also provide
    tools, skills, MCP servers, channels and model providers. This manager
    keeps working for existing plugins and will be removed in a later version.
    """

    def __init__(self):
        self.plugins = SortedDict(lambda k, v: v.priority, reverse=True)
        self.listening_plugins = {}
        self.instances = {}
        self.pconf = {}
        self.current_plugin_path = None
        self.loaded = {}

    def register(self, name: str, desire_priority: int = 0, **kwargs):
        def wrapper(plugincls):
            plugincls.name = name
            plugincls.priority = desire_priority
            plugincls.desc = kwargs.get("desc")
            plugincls.author = kwargs.get("author")
            plugincls.path = self.current_plugin_path
            plugincls.version = kwargs.get("version") if kwargs.get("version") != None else "1.0"
            plugincls.namecn = kwargs.get("namecn") if kwargs.get("namecn") != None else name
            plugincls.hidden = kwargs.get("hidden") if kwargs.get("hidden") != None else False
            # enabled 默认 True；示例性插件可在装饰器中显式传 enabled=False，
            # 首次启动写入 plugins.json 时即为关闭状态，避免拦截用户消息。
            plugincls.enabled = kwargs.get("enabled", True)
            if self.current_plugin_path == None:
                raise RuntimeError("Plugin path not set")
            self.plugins[name.upper()] = plugincls
            logger.debug("Plugin %s_v%s registered, path=%s" % (name, plugincls.version, plugincls.path))
            # A decorator replaces the name it decorates with whatever it
            # returns. Without this the module-level `class Foo` bound to None,
            # so a plugin module could not reach its own class by name (only the
            # manager, which keeps the class in `self.plugins`, could).
            return plugincls

        return wrapper

    def save_config(self):
        """Persist plugins.json through a sibling file, then swap it in.

        Writing straight into plugins.json truncates it before the new bytes are
        there, so anything that fails while serialising -- a full disk, an
        interrupted update -- leaves a half-written store behind. The next start
        then reads it with json.load, which cannot parse a truncated document,
        and load_config has no guard around that. See load_config for why a
        damaged store must not be allowed to abort the load.
        """
        write_json_atomic(os.path.join(_plugins_data_dir(), "plugins.json"), self.pconf)

    @staticmethod
    def _read_plugin_store(path: str):
        """Return the plugin config stored at ``path``, or None if unusable.

        Both "not there" and "there but damaged" answer None, so the caller can
        move on to the next copy instead of aborting. json.load is the single
        step that turns a half-written file into a crash, and the shape check
        below keeps a file that parsed but lost its "plugins" mapping from
        raising KeyError one line later.
        """
        if not os.path.exists(path):
            return None
        try:
            with open(path, "r", encoding="utf-8") as f:
                stored = json.load(f)
        except (OSError, ValueError) as e:
            logger.warning("Unreadable plugin config %s, ignoring it: %s" % (path, e))
            return None
        if not isinstance(stored, dict) or not isinstance(stored.get("plugins"), dict):
            logger.warning("Plugin config %s has no \"plugins\" mapping, ignoring it" % path)
            return None
        entries = stored["plugins"]
        for name in list(entries):
            entry = entries[name]
            if not isinstance(entry, dict):
                logger.warning("Plugin entry %s in %s is not an object, ignoring it" % (name, path))
                del entries[name]
                continue
            # Both keys are read with a bare subscript from here on -- the sort
            # below and scan_plugins -- so a hand-edited entry that lost one of
            # them takes every plugin down with it. Fall back to the values the
            # plugin's own registration uses (register/desire_priority).
            priority = entry.get("priority")
            if isinstance(priority, bool) or not isinstance(priority, (int, float)):
                logger.warning("Plugin entry %s in %s has no numeric priority, using 0" % (name, path))
                entry["priority"] = 0
            if not isinstance(entry.get("enabled"), bool):
                logger.warning("Plugin entry %s in %s has no enabled flag, using true" % (name, path))
                entry["enabled"] = True
        return stored

    def load_config(self):
        logger.debug("Loading plugins config...")

        # Prefer the writable copy (data dir); fall back to the one shipped in
        # the resource dir (first run in a frozen bundle, before any save).
        data_cfg = os.path.join(_plugins_data_dir(), "plugins.json")
        res_cfg = os.path.join(_plugins_resource_dir(), "plugins.json")
        cfg_path = data_cfg if os.path.exists(data_cfg) else res_cfg

        # A copy that exists but cannot be parsed is exactly the case this
        # fallback is for -- a truncated write, an update interrupted partway --
        # yet an os.path.exists check cannot tell it apart from a healthy file,
        # so a damaged store used to abort the load instead of falling through.
        # app.py loads plugins on first start and the desktop client does it on
        # a daemon thread, so the raise became either a failed start or a
        # silently dead plugin system with nothing in the log.
        stored = None
        source = None
        for candidate in dict.fromkeys((cfg_path, res_cfg)):
            stored = self._read_plugin_store(candidate)
            if stored is not None:
                source = candidate
                break

        if stored is None:
            # Neither copy is usable: a first run, or a file that never made it
            # to disk. Start from an empty store and write it out below.
            pconf = {"plugins": SortedDict(lambda k, v: v["priority"], reverse=True)}
        else:
            stored["plugins"] = SortedDict(lambda k, v: v["priority"], stored["plugins"], reverse=True)
            pconf = stored
        self.pconf = pconf
        # The writable copy is the one that has to end up right: if we only got
        # here through the shipped default (or through nothing at all), write a
        # usable file back so the next start does not have to fall back again.
        if source != data_cfg:
            self.save_config()
        return pconf

    @staticmethod
    def _load_all_config():
        """
        背景: 目前插件配置存放于每个插件目录的config.json下，docker运行时不方便进行映射，故增加统一管理的入口，优先
        加载 plugins/config.json，原插件目录下的config.json 不受影响

        从 plugins/config.json 中加载所有插件的配置并写入 config.py 的全局配置中，供插件中使用
        插件实例中通过 config.pconf(plugin_name) 即可获取该插件的配置
        """
        all_config_path = os.path.join(_plugins_resource_dir(), "config.json")
        try:
            if os.path.exists(all_config_path):
                # read from all plugins config
                with open(all_config_path, "r", encoding="utf-8") as f:
                    all_conf = json.load(f)
                    logger.info(f"load all config from plugins/config.json: {all_conf}")

                # write to global config
                write_plugin_config(all_conf)
        except Exception as e:
            logger.error(e)

    def scan_plugins(self):
        logger.debug("Scanning plugins ...")
        plugins_dir = _plugins_resource_dir()
        raws = {name: self.plugins[name] for name in self.plugins}
        for plugin_name in os.listdir(plugins_dir):
            plugin_path = os.path.join(plugins_dir, plugin_name)
            if os.path.isdir(plugin_path):
                # 判断插件是否包含同名__init__.py文件
                main_module_path = os.path.join(plugin_path, "__init__.py")
                if os.path.isfile(main_module_path):
                    # 导入插件
                    import_path = "plugins.{}".format(plugin_name)
                    try:
                        self.current_plugin_path = plugin_path
                        if plugin_path in self.loaded:
                            if plugin_name.upper() != 'GODCMD':
                                logger.info("reload module %s" % plugin_name)
                                self.loaded[plugin_path] = importlib.reload(sys.modules[import_path])
                                dependent_module_names = [name for name in sys.modules.keys() if name.startswith(import_path + ".")]
                                for name in dependent_module_names:
                                    logger.info("reload module %s" % name)
                                    importlib.reload(sys.modules[name])
                        else:
                            self.loaded[plugin_path] = importlib.import_module(import_path)
                        self.current_plugin_path = None
                    except Exception as e:
                        logger.warn("Failed to import plugin %s: %s" % (plugin_name, e))
                        continue
        pconf = self.pconf
        # Compare by registry key: a reload registers a new class object.
        new_plugins = [self.plugins[name] for name in self.plugins
                       if name not in raws]
        modified = False
        for name, plugincls in self.plugins.items():
            rawname = plugincls.name
            if rawname not in pconf["plugins"]:
                modified = True
                logger.info("Plugin %s not found in pconfig, adding to pconfig..." % name)
                pconf["plugins"][rawname] = {
                    "enabled": plugincls.enabled,
                    "priority": plugincls.priority,
                }
            else:
                self.plugins[name].enabled = pconf["plugins"][rawname]["enabled"]
                self.plugins[name].priority = pconf["plugins"][rawname]["priority"]
                self.plugins._update_heap(name)  # 更新下plugins中的顺序
        if modified:
            self.save_config()
        return new_plugins

    def refresh_order(self):
        for event in self.listening_plugins.keys():
            self.listening_plugins[event].sort(key=lambda name: self.plugins[name].priority, reverse=True)

    def activate_plugins(self):  # 生成新开启的插件实例
        failed_plugins = []
        for name, plugincls in self.plugins.items():
            if plugincls.enabled:
                if 'GODCMD' in self.instances and name == 'GODCMD':
                    continue
                # if name not in self.instances:
                try:
                    instance = plugincls()
                except Exception as e:
                    logger.warn("Failed to init %s, diabled. %s" % (name, e))
                    self.disable_plugin(name)
                    failed_plugins.append(name)
                    continue
                if name in self.instances:
                    self.instances[name].handlers.clear()
                self.instances[name] = instance
                for event in self.listening_plugins:
                    self.listening_plugins[event] = [plugin for plugin in self.listening_plugins[event] if plugin != name]
                for event in instance.handlers:
                    if event not in self.listening_plugins:
                        self.listening_plugins[event] = []
                    if name not in self.listening_plugins[event]:
                        self.listening_plugins[event].append(name)
        self.refresh_order()
        return failed_plugins

    def reload_plugin(self, name: str):
        name = name.upper()
        # Keep the loaded config: a plugin only falls back to its own config.json,
        # so settings from plugins/config.json would be lost. #reconf reloads config.
        if name in self.instances:
            for event in self.listening_plugins:
                if name in self.listening_plugins[event]:
                    self.listening_plugins[event].remove(name)
            if name in self.instances:
                self.instances[name].handlers.clear()
            del self.instances[name]
            self.activate_plugins()
            return True
        return False

    # IM-channel-only plugins that make no sense in the single-user desktop app
    # and, worse, write config.json into their bundle dir on init — which breaks
    # the macOS code-signature seal of the packaged .app. cow_cli stays enabled
    # so desktop chat commands (/status, /help, ...) keep working.
    DESKTOP_DISABLED_PLUGINS = {
        "GODCMD", "KEYWORD", "BANWORDS", "ROLE", "DUNGEON", "HELLO", "FINISH",
    }

    def _apply_desktop_plugin_denylist(self):
        """In desktop mode, force-disable IM-only plugins regardless of what
        plugins.json (bundle default or user copy) says. Runs after scan (which
        syncs enabled from plugins.json) and before activate, so denied plugins
        are never instantiated and never write into the read-only bundle."""
        if not is_desktop():
            return
        for name in list(self.plugins.keys()):
            if name.upper() in self.DESKTOP_DISABLED_PLUGINS and self.plugins[name].enabled:
                self.plugins[name].enabled = False
                logger.info("[desktop] plugin %s disabled (not needed in desktop client)" % name)

    def load_plugins(self):
        self.load_config()
        self.scan_plugins()
        # 加载全量插件配置
        self._load_all_config()
        pconf = self.pconf
        logger.debug("plugins.json config={}".format(pconf))
        for name, plugin in pconf["plugins"].items():
            if name.upper() not in self.plugins:
                logger.error("Plugin %s not found, but found in plugins.json" % name)
        self._apply_desktop_plugin_denylist()
        self.activate_plugins()

    def emit_event(self, e_context: EventContext, *args, **kwargs):
        if e_context.event in self.listening_plugins:
            for name in self.listening_plugins[e_context.event]:
                if self.plugins[name].enabled and e_context.action == EventAction.CONTINUE:
                    logger.debug("Plugin %s triggered by event %s" % (name, e_context.event))
                    instance = self.instances[name]
                    instance.handlers[e_context.event](e_context, *args, **kwargs)
                    if e_context.is_break():
                        e_context["breaked_by"] = name
                        logger.debug("Plugin %s breaked event %s" % (name, e_context.event))
        return e_context

    def set_plugin_priority(self, name: str, priority: int):
        name = name.upper()
        if name not in self.plugins:
            return False
        if self.plugins[name].priority == priority:
            return True
        self.plugins[name].priority = priority
        self.plugins._update_heap(name)
        rawname = self.plugins[name].name
        self.pconf["plugins"][rawname]["priority"] = priority
        self.pconf["plugins"]._update_heap(rawname)
        self.save_config()
        self.refresh_order()
        return True

    def enable_plugin(self, name: str):
        name = name.upper()
        if name not in self.plugins:
            return False, "插件不存在"
        if not self.plugins[name].enabled:
            self.plugins[name].enabled = True
            rawname = self.plugins[name].name
            self.pconf["plugins"][rawname]["enabled"] = True
            self.save_config()
            failed_plugins = self.activate_plugins()
            if name in failed_plugins:
                return False, "插件开启失败"
            return True, "插件已开启"
        return True, "插件已开启"

    def disable_plugin(self, name: str):
        name = name.upper()
        if name not in self.plugins:
            return False
        if self.plugins[name].enabled:
            self.plugins[name].enabled = False
            rawname = self.plugins[name].name
            self.pconf["plugins"][rawname]["enabled"] = False
            self.save_config()
            return True
        return True

    def list_plugins(self):
        return self.plugins

    def install_plugin(self, repo: str):
        try:
            import common.package_manager as pkgmgr

            pkgmgr.check_dulwich()
        except Exception as e:
            logger.error("Failed to install plugin, {}".format(e))
            return False, "无法导入dulwich，安装插件失败"
        import re

        from dulwich import porcelain

        logger.info("clone git repo: {}".format(repo))

        match = re.match(r"^(https?:\/\/|git@)([^\/:]+)[\/:]([^\/:]+)\/(.+).git$", repo)

        if not match:
            try:
                with open("./plugins/source.json", "r", encoding="utf-8") as f:
                    source = json.load(f)
                if repo in source["repo"]:
                    repo = source["repo"][repo]["url"]
                    match = re.match(r"^(https?:\/\/|git@)([^\/:]+)[\/:]([^\/:]+)\/(.+).git$", repo)
                    if not match:
                        return False, "安装插件失败，source中的仓库地址不合法"
                else:
                    return False, "安装插件失败，仓库地址不合法"
            except Exception as e:
                logger.error("Failed to install plugin, {}".format(e))
                return False, "安装插件失败，请检查仓库地址是否正确"
        # Only the last path segment names the clone directory, so subgroup
        # URLs still work and nothing can point it outside ./plugins.
        repo_name = match.group(4).rsplit("/", 1)[-1]
        if repo_name in (".", "..") or not re.match(r"^[A-Za-z0-9_.-]+$", repo_name):
            return False, "安装插件失败，仓库地址不合法"
        dirname = os.path.join("./plugins", repo_name)
        try:
            repo = porcelain.clone(repo, dirname, checkout=True)
            requirements_path = os.path.join(dirname, "requirements.txt")
            if os.path.exists(requirements_path):
                logger.info("detect requirements.txt，installing...")
                if pkgmgr.install_requirements(requirements_path):
                    return False, "安装插件失败，依赖安装失败，请手动执行 pip install -r " + requirements_path
            return True, "安装插件成功，请使用 #scanp 命令扫描插件或重启程序，开启前请检查插件是否需要配置"
        except Exception as e:
            logger.error("Failed to install plugin, {}".format(e))
            return False, "安装插件失败，" + str(e)

    def update_plugin(self, name: str):
        try:
            import common.package_manager as pkgmgr

            pkgmgr.check_dulwich()
        except Exception as e:
            logger.error("Failed to install plugin, {}".format(e))
            return False, "无法导入dulwich，更新插件失败"
        from dulwich import porcelain

        name = name.upper()
        if name not in self.plugins:
            return False, "插件不存在"
        if name in [
            "HELLO",
            "GODCMD",
            "ROLE",
            "TOOL",
            "BDUNIT",
            "BANWORDS",
            "FINISH",
            "DUNGEON",
        ]:
            return False, "预置插件无法更新，请更新主程序仓库"
        dirname = self.plugins[name].path
        try:
            porcelain.pull(dirname, "origin")
            requirements_path = os.path.join(dirname, "requirements.txt")
            if os.path.exists(requirements_path):
                logger.info("detect requirements.txt，installing...")
                if pkgmgr.install_requirements(requirements_path):
                    return False, "更新插件失败，依赖安装失败，请手动执行 pip install -r " + requirements_path
            return True, "更新插件成功，请重新运行程序"
        except Exception as e:
            logger.error("Failed to update plugin, {}".format(e))
            return False, "更新插件失败，" + str(e)

    def uninstall_plugin(self, name: str):
        name = name.upper()
        if name not in self.plugins:
            return False, "插件不存在"
        if name in self.instances:
            self.disable_plugin(name)
        dirname = self.plugins[name].path
        try:
            import shutil

            shutil.rmtree(dirname)
            rawname = self.plugins[name].name
            for event in self.listening_plugins:
                if name in self.listening_plugins[event]:
                    self.listening_plugins[event].remove(name)
            del self.plugins[name]
            del self.pconf["plugins"][rawname]
            self.loaded[dirname] = None
            self.save_config()
            return True, "卸载插件成功"
        except Exception as e:
            logger.error("Failed to uninstall plugin, {}".format(e))
            return False, "卸载插件失败，请手动删除文件夹完成卸载，" + str(e)
