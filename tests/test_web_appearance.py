"""The console's appearance: CowAgent without an appearance file, the file's own with one."""

import json

import pytest

from channel.web.core import appearance, template


@pytest.fixture
def appearance_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(appearance, 'APPEARANCE_DIR', str(tmp_path))
    return tmp_path


def _write(appearance_dir, data):
    (appearance_dir / 'appearance.json').write_text(json.dumps(data), encoding='utf-8')


def test_default_appearance_is_cowagent(appearance_dir):
    page = appearance.apply(template.render('chat.html'))
    assert '<title>CowAgent Console</title>' in page
    assert '{{APPEARANCE' not in page
    assert appearance.load()['repo'] == 'https://github.com/zhayujie/CowAgent'
    assert appearance.image('logo.jpg') is None


def test_appearance_file_replaces_name_and_images(appearance_dir):
    (appearance_dir / 'logo.png').write_bytes(b'png')
    _write(appearance_dir, {'name': 'Acme <AI>', 'logo': 'logo.png', 'website': 'https://acme.example'})
    page = appearance.apply(template.render('chat.html'))
    assert '<title>Acme &lt;AI&gt; Console</title>' in page
    assert '<AI>' not in page
    assert appearance.image('logo.jpg') == str(appearance_dir / 'logo.png')
    assert appearance.image('favicon.ico') == str(appearance_dir / 'logo.png')
    assert appearance.image('js/boot.js') is None


def test_missing_links_are_empty_not_cowagents(appearance_dir):
    _write(appearance_dir, {'name': 'Acme', 'docs': 'javascript:alert(1)'})
    loaded = appearance.load()
    assert [loaded[k] for k in ('website', 'docs', 'repo', 'releases', 'app')] == [''] * 5
    assert loaded['skillHub'] is False


def test_images_cannot_leave_the_appearance_directory(appearance_dir):
    _write(appearance_dir, {'name': 'Acme', 'logo': '../../core/appearance.py'})
    assert appearance.image('logo.jpg') is None


def test_unreadable_appearance_file_falls_back(appearance_dir):
    (appearance_dir / 'appearance.json').write_text('{', encoding='utf-8')
    assert appearance.name() == 'CowAgent'


def test_appearance_file_with_a_bom_is_read(appearance_dir):
    (appearance_dir / 'appearance.json').write_text(json.dumps({'name': 'Acme'}), encoding='utf-8-sig')
    assert appearance.name() == 'Acme'


def test_default_agent_name_and_share_footer_follow_the_appearance(appearance_dir, monkeypatch, tmp_path):
    from agent.registry import AgentRegistry

    monkeypatch.delenv('COW_SHARE_FOOTER_TEXT', raising=False)
    monkeypatch.delenv('COW_SHARE_FOOTER_URL', raising=False)

    def agent_name():
        return AgentRegistry.from_config({'agent_workspace': str(tmp_path)}).get('default').name

    assert agent_name() == 'CowAgent'
    assert appearance.share_footer() == ('Powered by CowAgent', 'https://cowagent.ai')
    _write(appearance_dir, {'name': 'Acme'})
    assert agent_name() == 'Acme'
    assert appearance.share_footer() == ('', '')
    monkeypatch.setenv('COW_SHARE_FOOTER_TEXT', 'by Acme')
    assert appearance.share_footer() == ('by Acme', '')
    assert appearance.load()['shareFooter']['text'] == 'by Acme'
