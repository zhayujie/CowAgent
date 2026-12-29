"""Files linked in a LinkAI answer must keep their decoded name."""
from pathlib import Path

from models.linkai import link_ai_bot


def download(monkeypatch, tmp_path, url):
    monkeypatch.setattr(link_ai_bot.state_dir, "tmp_dir", lambda: tmp_path)
    monkeypatch.setattr(link_ai_bot, "download_to_file",
                        lambda url, path, *args, **kwargs: Path(path).write_bytes(b"data"))
    path = link_ai_bot._download_file(url)
    assert path is not None
    return Path(path)


def test_percent_encoded_file_name_is_decoded(monkeypatch, tmp_path):
    path = download(monkeypatch, tmp_path, "https://files.invalid/docs/%E4%BA%A7%E5%93%81%E6%89%8B%E5%86%8C.pdf")
    assert path.name == "产品手册.pdf"
    assert path.read_bytes() == b"data"


def test_space_in_file_name_is_decoded(monkeypatch, tmp_path):
    path = download(monkeypatch, tmp_path, "https://files.invalid/price%20list.xlsx?sig=abc")
    assert path.name == "price list.xlsx"


def test_encoded_separator_stays_inside_tmp_dir(monkeypatch, tmp_path):
    path = download(monkeypatch, tmp_path, "https://files.invalid/..%2F..%2Freport.pdf")
    assert path.parent == tmp_path
    assert path.name == "report.pdf"
