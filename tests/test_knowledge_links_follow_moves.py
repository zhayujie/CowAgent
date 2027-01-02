"""Links between knowledge pages keep working when a page or category moves."""

import pytest

from agent.knowledge.service import KnowledgeService


class NoIndex:
    """Stands in for the memory manager; search is not under test here."""

    def __getattr__(self, name):
        raise RuntimeError("no index")


def base(tmp_path, files):
    root = tmp_path / "knowledge"
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
    return KnowledgeService(str(tmp_path), NoIndex()), root


def rename(svc, path, new_path):
    result = svc.dispatch("rename_category", {"path": path, "new_path": new_path})
    assert result["code"] == 200, result


def move(svc, paths, target):
    result = svc.dispatch("move_documents", {"paths": paths, "target_category": target})
    assert result["payload"]["moved"] == len(paths), result


@pytest.mark.parametrize("before,after", [
    ("[MoE](../concepts/moe.md)", "[MoE](../ideas/moe.md)"),
    ("[MoE](../concepts/moe.md#routing)", "[MoE](../ideas/moe.md#routing)"),
    ('[MoE](../concepts/moe.md "Mixture")', '[MoE](../ideas/moe.md "Mixture")'),
    ("[MoE](<../concepts/moe.md>)", "[MoE](<../ideas/moe.md>)"),
    ("[`MoE`](../concepts/moe.md)", "[`MoE`](../ideas/moe.md)"),
    ("[my notes](../concepts/my%20notes.md)", "[my notes](../ideas/my%20notes.md)"),
    ("[my notes](<../concepts/my notes.md>)", "[my notes](<../ideas/my notes.md>)"),
    ("[MoE](concepts/moe.md)", "[MoE](ideas/moe.md)"),
    ("[MoE](knowledge/concepts/moe.md)", "[MoE](knowledge/ideas/moe.md)"),
    ("[MoE](/concepts/moe.md)", "[MoE](/ideas/moe.md)"),
    ("[MoE](../../concepts/moe.md)", "[MoE](../ideas/moe.md)"),
    ("``a ` b`` [MoE](../concepts/moe.md)", "``a ` b`` [MoE](../ideas/moe.md)"),
    ("[MoE](./../concepts/moe.md)", "[MoE](../ideas/moe.md)"),
    ("[my notes](<../concepts/my%20notes.md>)", "[my notes](<../ideas/my%20notes.md>)"),
    ("1. ```sh\n   a\n\n   b\n   ```\n2. [MoE](../concepts/moe.md)",
     "1. ```sh\n   a\n\n   b\n   ```\n2. [MoE](../ideas/moe.md)"),
    ("![chart](../concepts/chart.png)", "![chart](../ideas/chart.png)"),
    ("MoE[^1]\n\n[^1]: ../concepts/moe.md", "MoE[^1]\n\n[^1]: ../ideas/moe.md"),
    ("[MoE][1]\n\n[1]: ../concepts/moe.md", "[MoE][1]\n\n[1]: ../ideas/moe.md"),
])
def test_links_to_a_renamed_category_follow_it(tmp_path, before, after):
    svc, root = base(tmp_path, {
        "concepts/moe.md": "# MoE\n",
        "concepts/my notes.md": "# My notes\n",
        "concepts/chart.png": b"png",
        "entities/deepseek.md": f"# DeepSeek\n\n{before}\n",
    })
    rename(svc, "concepts", "ideas")
    assert (root / "entities/deepseek.md").read_text(encoding="utf-8") == f"# DeepSeek\n\n{after}\n"


@pytest.mark.parametrize("text", [
    "```\n[MoE](../concepts/moe.md)\n```",
    "~~~md\n[MoE](../concepts/moe.md)\n~~~",
    "`[MoE](../concepts/moe.md)`",
    "- a\n\n  ```\n  [MoE](../concepts/moe.md)\n  ```",
    "> ```\n> [MoE](../concepts/moe.md)\n> ```",
    "1. ```\n\n   [MoE](../concepts/moe.md)\n   ```",
    "```\n```js\n[MoE](../concepts/moe.md)\n```",
    r"\[MoE\](../concepts/moe.md)",
    "````\n```\n[MoE](../concepts/moe.md)\n````",
    "``[MoE](../concepts/moe.md) ` ``",
    "[note]: ../concepts/moe.md is the page to read",
    "[my](../concepts my/moe.md)",
    "[more](../concepts-more/moe.md)",
    "[itself](../entities/deepseek.md)",
    "[other](../../other/moe.md) next to the concepts",
    "[gone](../concepts/gone.md)",
    "[other](../other/moe.md)",
    "[site](https://example.com/concepts/moe.md)",
    "the folder ../concepts/moe.md",
])
def test_everything_else_in_a_page_stays(tmp_path, text):
    svc, root = base(tmp_path, {
        "concepts/moe.md": "# MoE\n", "other/moe.md": "# Other\n", "entities/deepseek.md": text,
        "concepts my/moe.md": "# My\n", "concepts-more/moe.md": "# More\n", "ideas-more/moe.md": "# Ideas\n",
    })
    rename(svc, "concepts", "ideas")
    assert (root / "entities/deepseek.md").read_text(encoding="utf-8") == text


def test_links_inside_a_renamed_category(tmp_path):
    page = "# A\n\n[B](b.md) [B](./b.md) [C](../entities/c.md)\n"
    svc, root = base(tmp_path, {
        "concepts/a.md": page, "concepts/b.md": "# B\n", "entities/c.md": "# C\n",
    })
    rename(svc, "concepts", "ideas")
    assert (root / "ideas/a.md").read_text(encoding="utf-8") == page
    # One level deeper, the way out of the category gets longer.
    rename(svc, "ideas", "research/ideas")
    assert (root / "research/ideas/a.md").read_text(encoding="utf-8") == page.replace(
        "../entities", "../../entities")
    rename(svc, "research/ideas", "ideas")
    assert (root / "ideas/a.md").read_text(encoding="utf-8") == page


def test_links_of_a_moved_page_and_links_to_it(tmp_path):
    svc, root = base(tmp_path, {
        "concepts/a.md": "[B](b.md) [C](../entities/c.md) ![x](img/x.png)\n",
        "concepts/b.md": "[A](./a.md)\n",
        "concepts/img/x.png": b"png",
        "entities/c.md": "[A](../concepts/a.md)\n",
    })
    move(svc, ["concepts/a.md"], "entities")
    assert (root / "entities/a.md").read_text(encoding="utf-8") == (
        "[B](../concepts/b.md) [C](../entities/c.md) ![x](../concepts/img/x.png)\n")
    assert (root / "concepts/b.md").read_text(encoding="utf-8") == "[A](../entities/a.md)\n"
    assert (root / "entities/c.md").read_text(encoding="utf-8") == "[A](a.md)\n"


def test_a_new_name_that_needs_encoding(tmp_path):
    svc, root = base(tmp_path, {
        "concepts/moe.md": "# MoE\n", "a.md": "[MoE](./concepts/moe.md) [MoE](<concepts/moe.md>)\n",
    })
    rename(svc, "concepts", "C# (new)")
    assert (root / "a.md").read_text(encoding="utf-8") == (
        "[MoE](./C%23%20%28new%29/moe.md) [MoE](<C%23 (new)/moe.md>)\n")


@pytest.mark.parametrize("before,after", [
    ("[计划](../项目/发布计划.md)", "[计划](../My%20Projects/发布计划.md)"),
    ("[计划](<../项目/发布计划.md>)", "[计划](<../My Projects/发布计划.md>)"),
    ("[计划](../%E9%A1%B9%E7%9B%AE/%E5%8F%91%E5%B8%83%E8%AE%A1%E5%88%92.md)",
     "[计划](../My%20Projects/%E5%8F%91%E5%B8%83%E8%AE%A1%E5%88%92.md)"),
    ("[计划](../项目/a%20b.md) [计划](../项目/发布计划.md)",
     "[计划](../My%20Projects/a%20b.md) [计划](../My%20Projects/发布计划.md)"),
])
def test_a_chinese_path_stays_as_it_was_written(tmp_path, before, after):
    svc, root = base(tmp_path, {
        "项目/发布计划.md": "# 发布计划\n", "项目/a b.md": "# A B\n", "entities/a.md": before})
    rename(svc, "项目", "My Projects")
    assert (root / "entities/a.md").read_text(encoding="utf-8") == after


def test_a_half_encoded_chinese_link_keeps_its_readable_part(tmp_path):
    svc, root = base(tmp_path, {"concepts/计划 一.md": "# 一\n", "a.md": "[一](concepts/计划%20一.md)"})
    rename(svc, "concepts", "ideas")
    assert (root / "a.md").read_text(encoding="utf-8") == "[一](ideas/计划%20一.md)"


def test_a_link_is_read_relative_to_its_page_first(tmp_path):
    svc, root = base(tmp_path, {
        "concepts/moe.md": "# Root\n", "notes/concepts/moe.md": "# Nested\n",
        "notes/a.md": "[nested](concepts/moe.md)\n",
    })
    rename(svc, "concepts", "ideas")
    assert (root / "notes/a.md").read_text(encoding="utf-8") == "[nested](concepts/moe.md)\n"


def test_only_the_generated_index_and_the_log_are_passed_over(tmp_path):
    link = "[MoE](concepts/moe.md)\n"
    svc, root = base(tmp_path, {
        "concepts/moe.md": "# MoE\n", "log.md": link, "notes/index.md": "[MoE](../concepts/moe.md)\n",
    })
    rename(svc, "concepts", "ideas")
    assert (root / "log.md").read_text(encoding="utf-8") == link
    assert (root / "notes/index.md").read_text(encoding="utf-8") == "[MoE](../ideas/moe.md)\n"


def test_a_partly_failed_move_updates_the_pages_that_moved(tmp_path):
    svc, root = base(tmp_path, {
        "concepts/a.md": "# A\n", "concepts/b.md": "# B\n", "entities/b.md": "# Other B\n",
        "notes.md": "[A](concepts/a.md) [B](concepts/b.md)\n",
    })
    result = svc.dispatch("move_documents", {
        "paths": ["concepts/a.md", "concepts/b.md"], "target_category": "entities"})
    assert result["payload"]["moved"] == 1
    assert (root / "notes.md").read_text(encoding="utf-8") == "[A](entities/a.md) [B](concepts/b.md)\n"


def test_bytes_around_a_link_are_kept(tmp_path):
    svc, root = base(tmp_path, {
        "concepts/moe.md": "# MoE\n",
        "windows.md": b"\xef\xbb\xbf# W\r\n\r\n[MoE](concepts/moe.md)\r\n",
        "gbk.md": "# 中文 [MoE](concepts/moe.md)\n".encode("gbk"),
    })
    rename(svc, "concepts", "ideas")
    assert (root / "windows.md").read_bytes() == b"\xef\xbb\xbf# W\r\n\r\n[MoE](ideas/moe.md)\r\n"
    assert (root / "gbk.md").read_bytes() == "# 中文 [MoE](concepts/moe.md)\n".encode("gbk")
