"""The console's brand: CowAgent without a brand file, the file's own with one."""

import json

import pytest

from channel.web.core import brand, template


@pytest.fixture
def brand_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(brand, 'BRAND_DIR', str(tmp_path))
    return tmp_path


def _write(brand_dir, data):
    (brand_dir / 'brand.json').write_text(json.dumps(data), encoding='utf-8')


def test_default_brand_is_cowagent(brand_dir):
    page = brand.apply(template.render('chat.html'))
    assert '<title>CowAgent Console</title>' in page
    assert '{{BRAND' not in page
    assert brand.load()['repo'] == 'https://github.com/zhayujie/CowAgent'
    assert brand.image('logo.jpg') is None


def test_brand_file_replaces_name_and_images(brand_dir):
    (brand_dir / 'logo.png').write_bytes(b'png')
    _write(brand_dir, {'name': 'Acme <AI>', 'logo': 'logo.png', 'website': 'https://acme.example'})
    page = brand.apply(template.render('chat.html'))
    assert '<title>Acme &lt;AI&gt; Console</title>' in page
    assert '<AI>' not in page
    assert brand.image('logo.jpg') == str(brand_dir / 'logo.png')
    assert brand.image('favicon.ico') == str(brand_dir / 'logo.png')
    assert brand.image('js/boot.js') is None


def test_missing_links_are_empty_not_cowagents(brand_dir):
    _write(brand_dir, {'name': 'Acme', 'docs': 'javascript:alert(1)'})
    loaded = brand.load()
    assert [loaded[k] for k in ('website', 'docs', 'repo', 'releases', 'app')] == [''] * 5
    assert loaded['skillHub'] is False


def test_images_cannot_leave_the_brand_directory(brand_dir):
    _write(brand_dir, {'name': 'Acme', 'logo': '../../core/brand.py'})
    assert brand.image('logo.jpg') is None


def test_unreadable_brand_file_falls_back(brand_dir):
    (brand_dir / 'brand.json').write_text('{', encoding='utf-8')
    assert brand.name() == 'CowAgent'
