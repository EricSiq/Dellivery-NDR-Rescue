from scripts.check_secrets import findings, TEST_URL


def test_secret_scan_reports_without_exposing_values():
    token = b"gsk_" + b"a" * 35
    assert list(findings("example.py", token)) == ["groq-key"]
    assert list(findings("sample_conversations.jsonl", b"")) == ["sensitive-file"]
    assert list(findings(".env.example", TEST_URL)) == []
    assert list(findings(".env", b"")) == ["sensitive-file"]
    url = b"postgresql://user:" + b"secret@host/db"
    assert list(findings("config.py", url)) == ["credential-url"]
