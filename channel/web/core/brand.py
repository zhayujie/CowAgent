"""The name, images and links the web console presents itself with.

A build can ship its own by placing ``channel/web/brand/brand.json`` (and the
images it names) next to the console before it runs or is packaged; see
channel/web/README.md. Without that file everything below is CowAgent.

A brand file is complete on its own: a link it leaves out is hidden rather
than filled in with CowAgent's.
"""

import json
import os
from html import escape

from common.log import logger

_WEB_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BRAND_DIR = os.path.join(_WEB_DIR, 'brand')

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

# Static asset paths a brand image stands in for, by brand.json key.
_IMAGES = {'logo.jpg': ('logo',), 'favicon.ico': ('favicon', 'logo')}


def _read():
    """The parsed brand file, or None for the default brand."""
    path = os.path.join(BRAND_DIR, 'brand.json')
    if not os.path.isfile(path):
        return None
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
        if isinstance(data, dict) and str(data.get('name') or '').strip():
            return data
        logger.warning("[WebChannel] brand.json has no name; using the default brand")
    except (OSError, ValueError) as e:
        logger.warning(f"[WebChannel] cannot read brand.json: {e}")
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
        'skillHub': data.get('skill_hub') is True,
        **{key: _link(data.get(key)) for key in _DEFAULT_LINKS},
    }


def name() -> str:
    return load()['name']


def image(asset_path: str):
    """The brand file served in place of ``static/<asset_path>``, or None."""
    keys = _IMAGES.get(asset_path)
    data = _read() if keys else None
    if data is None:
        return None
    for key in keys:
        filename = os.path.basename(str(data.get(key) or ''))
        path = os.path.join(BRAND_DIR, filename)
        if filename and os.path.isfile(path):
            return path
    return None


def apply(html: str) -> str:
    """Fill the brand placeholders of the console page."""
    brand = load()
    return (html.replace('{{BRAND_NAME}}', escape(brand['name']))
            .replace('{{BRAND_JSON}}', json.dumps(brand).replace('<', '\\u003c')))
