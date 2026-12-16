"""Sign in to the CowAgent model service from the terminal."""

import json
import os
import platform
import sys
import tempfile
import time
import webbrowser

import click

from cli.utils import _config_json_path, ensure_sys_path, get_cli_language

_POLL_SECONDS = 0.5
_ERRORS = {
    "cowagent_login_network": ("无法连接到 CowAgent 账号服务，请检查网络后重试",
                               "Couldn't reach the CowAgent account service. Check your network and retry"),
    "cowagent_login_unavailable": ("CowAgent 账号服务暂不可用，请稍后重试",
                                   "The CowAgent account service is unavailable. Please try again later"),
    "cowagent_login_rate_limited": ("登录请求过于频繁，请稍后再试", "Too many sign-in attempts. Please try again later"),
    "cowagent_login_quota": ("账号的 API Key 数量已达上限，请先在控制台删除不用的 Key",
                             "Your account has reached its API key limit. Remove an unused key in the console first"),
}


def _can_open_browser() -> bool:
    """A browser opened over SSH or on a server without a screen would never be seen."""
    if os.environ.get("SSH_CONNECTION") or os.environ.get("SSH_TTY"):
        return False
    if sys.platform in ("darwin", "win32"):
        return True
    return bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY"))


def _read_config(path: str) -> dict:
    """The whole config, or an error: a file that can't be read must not be replaced by a few keys."""
    if not os.path.exists(path):
        return {}
    from cli.config_json import merge_duplicate_keys
    from common.i18n import t

    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            value = json.load(f, object_pairs_hook=merge_duplicate_keys)
    except (OSError, ValueError) as e:
        raise click.ClickException(t(f"无法读取 {path}：{e}", f"Can't read {path}: {e}"))
    if not isinstance(value, dict):
        raise click.ClickException(t(f"{path} 格式不正确", f"{path} is not a JSON object"))
    return value


def _write_json(path: str, data: dict, mode: int = 0o600) -> None:
    """Replace ``path`` in one step, so a failed write never leaves half a file."""
    path = os.path.realpath(path)
    fd, tmp = tempfile.mkstemp(prefix=".cow-login.", dir=os.path.dirname(path) or ".")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        if os.path.exists(path):
            mode = os.stat(path).st_mode & 0o777
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def _check_key(api_base: str, api_key: str) -> None:
    """Refuse a key the site turns down; an unreachable site is no reason to stop."""
    import requests
    from common.i18n import t

    try:
        resp = requests.get(f"{api_base}/models", headers={"Authorization": f"Bearer {api_key}"}, timeout=15)
    except requests.RequestException:
        click.echo(t("暂时无法验证这个 Key，已先保存", "Couldn't verify the key right now; saved it anyway"))
        return
    if resp.status_code in (401, 403):
        raise click.ClickException(t("这个 Key 无效，或不属于所选站点", "This key is invalid or belongs to the other site"))


def _sign_in(api_base: str, previous: str):
    """Browser approval of a code shown here; returns the granted key fields and the account name."""
    from common.i18n import t
    from models.cowagent_login import CowAgentLogin

    granted = {}
    session = CowAgentLogin()
    session.dispatch(
        "start",
        {
            "api_base": api_base,
            "name": f"CowAgent · {platform.system() or 'Device'}",
            "platform": "server",
            "previous_key": previous,
        },
        lambda key, base: granted.update(cowagent_api_key=key, cowagent_api_base=base),
    )

    shown = False
    try:
        while True:
            state = session.dispatch("status")
            phase = state.get("phase")
            if phase == "waiting" and not shown:
                shown = True
                url = state.get("verification_uri_complete") or state.get("verification_uri")
                click.echo(t("请在电脑或手机的浏览器中打开以下链接，登录并确认授权：", "Open this link in a browser on any device, sign in and approve:"))
                click.echo(f"  {url}")
                click.echo(t(f"  核对码：{state.get('user_code', '')}", f"  Code: {state.get('user_code', '')}"))
                if _can_open_browser():
                    webbrowser.open(url)
                click.echo(t("等待授权…（Ctrl+C 取消）", "Waiting for approval… (Ctrl+C to cancel)"))
            elif phase == "done":
                break
            elif phase in ("denied", "expired", "error"):
                if phase == "denied":
                    message = t("已在浏览器中拒绝授权", "The sign-in was denied in the browser")
                elif phase == "expired":
                    message = t("授权已超时，请重试", "The sign-in timed out. Please try again")
                else:
                    zh, en = _ERRORS.get(state.get("message_key"), ("登录失败，请重试", "Sign-in failed. Please try again"))
                    message = t(zh, en)
                raise click.ClickException(message)
            time.sleep(_POLL_SECONDS)
    except KeyboardInterrupt:
        session.dispatch("cancel")
        click.echo()
        click.echo(t("已取消登录", "Sign-in cancelled"))
        sys.exit(130)
    return granted, state.get("account_name")


@click.command(context_settings={"help_option_names": ["--help"]})
@click.option("--site", type=click.Choice(["cn", "global"]), help="cowagent.cn or cowagent.ai; follows the language by default.")
@click.option("--lang", type=click.Choice(["zh", "en"]), help="Language of the messages.")
@click.option("--key-stdin", is_flag=True, hidden=True,
              help="Use an API key read from stdin instead of the browser sign-in (used by the installer).")
@click.option("--output", type=click.Path(dir_okay=False), hidden=True,
              help="Write the result to this file instead of config.json (used by the installer).")
def login(site, lang, key_stdin, output):
    """Sign in to the CowAgent model service and use it for chat."""
    ensure_sys_path()
    from common import const, i18n
    from common.i18n import t

    if lang:
        i18n.set_language(lang)
    else:
        get_cli_language()
    if not site:
        site = "cn" if i18n.is_zh() else "global"
    api_base = const.COWAGENT_API_BASE_CN if site == "cn" else const.COWAGENT_API_BASE_GLOBAL

    from channel.web.core.providers import PROVIDER_MODELS

    config_path = _config_json_path()
    config = {} if output else _read_config(config_path)
    if key_stdin:
        api_key = sys.stdin.readline().strip()
        if not api_key:
            raise click.ClickException(t("没有收到 API Key", "No API key given"))
        _check_key(api_base, api_key)
        granted, name = {"cowagent_api_key": api_key, "cowagent_api_base": api_base}, None
    else:
        granted, name = _sign_in(api_base, config.get("cowagent_api_key") or "")

    result = {
        **granted,
        "bot_type": const.COWAGENT,
        "model": PROVIDER_MODELS[const.COWAGENT]["models"][0],
        "use_linkai": False,
    }
    if output:
        _write_json(output, result)
    else:
        _write_json(config_path, {**config, **result})
    if key_stdin:
        click.echo(t(f"✅ 已保存 CowAgent API Key，聊天模型已设为 CowAgent（{result['model']}）",
                     f"✅ CowAgent API key saved. Chat now uses CowAgent ({result['model']})"))
    else:
        click.echo(t(f"✅ 已登录{f' {name}' if name else ''}，聊天模型已设为 CowAgent（{result['model']}）",
                     f"✅ Signed in{f' as {name}' if name else ''}. Chat now uses CowAgent ({result['model']})"))
    if not output:
        click.echo(t("如果 CowAgent 正在运行，执行 cow restart 使配置生效",
                     "If CowAgent is running, run 'cow restart' to apply"))
