from agent.skills.frontmatter import parse_frontmatter, strip_frontmatter
from agent.skills.loader import SkillLoader


def test_frontmatter_parses_when_closing_fence_ends_the_file():
    content = '---\nname: example\ndescription: Read examples\n---'
    assert parse_frontmatter(content)['description'] == 'Read examples'
    assert strip_frontmatter(content) == ''


def test_closing_fence_with_trailing_spaces_and_no_newline():
    content = '---\nname: example\ndescription: Read examples\n---   '
    assert parse_frontmatter(content)['name'] == 'example'


def test_skill_without_a_body_keeps_its_description(tmp_path):
    skill_dir = tmp_path / 'example'
    skill_dir.mkdir()
    (skill_dir / 'SKILL.md').write_text(
        '---\nname: example\ndescription: Read examples\n---', encoding='utf-8')
    result = SkillLoader().load_all_skills(custom_dir=str(tmp_path))
    assert 'example' in result
    assert result['example'].skill.description == 'Read examples'


def test_closing_fence_must_still_be_its_own_line():
    assert parse_frontmatter('---\nname: example\n---not a fence\n') == {}


def test_body_after_the_closing_fence_is_unchanged():
    content = '---\nname: example\ndescription: Read examples\n---\nBody\n'
    assert strip_frontmatter(content) == 'Body\n'
