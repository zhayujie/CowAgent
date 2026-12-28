"""A file sent by URL must carry its decoded name, not the percent-encoded one."""
from agent.tools.send.send import Send


def send_url(tmp_path, url):
    result = Send({"cwd": str(tmp_path)}).execute({"path": url})
    assert result.status == "success"
    return result.result


def test_percent_encoded_name_is_decoded(tmp_path):
    result = send_url(tmp_path, "https://files.example.com/docs/%E4%BA%A7%E5%93%81%E6%89%8B%E5%86%8C.pdf")
    assert result["file_name"] == "产品手册.pdf"
    assert result["file_type"] == "document"
    assert "产品手册.pdf" in result["message"]
    # The link itself is passed through untouched.
    assert result["url"] == "https://files.example.com/docs/%E4%BA%A7%E5%93%81%E6%89%8B%E5%86%8C.pdf"


def test_space_in_name_is_decoded(tmp_path):
    result = send_url(tmp_path, "https://files.example.com/price%20list.xlsx?sig=abc")
    assert result["file_name"] == "price list.xlsx"


def test_encoded_separator_does_not_leak_into_name(tmp_path):
    result = send_url(tmp_path, "https://files.example.com/a%2Fb%2Freport.pdf")
    assert result["file_name"] == "report.pdf"
