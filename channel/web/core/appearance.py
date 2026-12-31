"""The name, images and links the web console presents itself with.

A build can ship its own by placing ``channel/web/appearance/appearance.json`` (and the
images it names) next to the console before it runs or is packaged; see
channel/web/README.md. Without that file everything below is CowAgent.

An appearance file is complete on its own: a link it leaves out is hidden rather
than filled in with CowAgent's.
"""

import json
import os
from html import escape

from common.log import logger

_WEB_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APPEARANCE_DIR = os.path.join(_WEB_DIR, 'appearance')

DEFAULT_NAME = 'CowAgent'

# A link is a URL, or a {"zh": ..., "en": ...} pair.
_DEFAULT_LINKS = {
    'website': {'zh': 'https://cowagent.cn', 'en': 'https://cowagent.ai'},
    'docs': {'zh': 'https://docs.cowagent.ai/zh', 'en': 'https://docs.cowagent.ai'},
    'repo': 'https://github.com/zhayujie/CowAgent',
    'releases': 'https://github.com/zhayujie/CowAgent/releases',
    'app': {
        'zh': 'https://cowagent.cn/zh/download/#mobile',
        'zh-Hant': 'https://cowagent.ai/zh/download/#mobile',
        'en': 'https://cowagent.ai/download/#mobile',
    },
}

# Static asset paths an appearance image stands in for, by appearance.json key.
_IMAGES = {'logo.jpg': ('logo',), 'favicon.ico': ('favicon', 'logo')}


def _read():
    """The parsed appearance file, or None for the default appearance."""
    path = os.path.join(APPEARANCE_DIR, 'appearance.json')
    if not os.path.isfile(path):
        return None
    try:
        # utf-8-sig: Windows editors such as Notepad may start the file with a BOM.
        with open(path, 'r', encoding='utf-8-sig') as f:
            data = json.load(f)
        if isinstance(data, dict) and str(data.get('name') or '').strip():
            return data
        logger.warning("[WebChannel] appearance.json has no name; using the default appearance")
    except (OSError, ValueError) as e:
        logger.warning(f"[WebChannel] cannot read appearance.json: {e}")
    return None


def _link(value):
    """``value`` with anything that is not an http(s) URL dropped."""
    if isinstance(value, dict):
        return {lang: _link(url) for lang, url in value.items()}
    if isinstance(value, str) and value.startswith(('https://', 'http://')):
        return value
    return ''


def load() -> dict:
    data = _read()
    if data is None:
        return {'custom': False, 'name': DEFAULT_NAME, 'skillHub': True, **_DEFAULT_LINKS}
    return {
        'custom': True,
        'name': str(data['name']).strip(),
        # So the share editor starts from the footer the server would use.
        'shareFooter': {'text': os.environ.get('COW_SHARE_FOOTER_TEXT', ''),
                        'url': os.environ.get('COW_SHARE_FOOTER_URL', '')},
        'skillHub': data.get('skill_hub') is True,
        **{key: _link(data.get(key)) for key in _DEFAULT_LINKS},
    }


def name() -> str:
    return load()['name']


def share_footer() -> tuple:
    """The default (text, url) of a share page's footer. The environment wins;
    a custom appearance otherwise has none."""
    custom = load()['custom']
    return (os.environ.get('COW_SHARE_FOOTER_TEXT', '' if custom else 'Powered by CowAgent'),
            os.environ.get('COW_SHARE_FOOTER_URL', '' if custom else 'https://cowagent.ai'))


def image(asset_path: str):
    """The appearance file served in place of ``static/<asset_path>``, or None."""
    keys = _IMAGES.get(asset_path)
    data = _read() if keys else None
    if data is None:
        return None
    for key in keys:
        filename = os.path.basename(str(data.get(key) or ''))
        path = os.path.join(APPEARANCE_DIR, filename)
        if filename and os.path.isfile(path):
            return path
    return None


def apply(html: str) -> str:
    """Fill the appearance placeholders of the console page."""
    appearance = load()
    return (html.replace('{{APP_NAME}}', escape(appearance['name']))
            .replace('{{APPEARANCE_JSON}}', json.dumps(appearance).replace('<', '\\u003c')))
