from fastapi.testclient import TestClient

from app.main import app


def test_keyword_aliases_only_include_explicit_spellings():
    response = TestClient(app).get("/keywords/aliases")
    assert response.status_code == 200
    entries = response.json()
    aliases = {item["keyword"]: item["aliases"] for item in entries}
    assert len(aliases) == len(entries)
    assert aliases["CoderDojo"] == ["コーダー道場"]
    assert aliases["Raspberry Pi"] == ["ラズベリーパイ", "ラズパイ"]
    assert aliases["WordPress"] == ["ワードプレス"]
    assert "子ども向け" not in aliases
    assert all(set(item) == {"keyword", "aliases"} for item in entries)
