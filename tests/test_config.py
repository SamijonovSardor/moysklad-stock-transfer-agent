from qoldiq import config
from qoldiq.config import Settings


def load(monkeypatch, tmp_path, text: str) -> Settings:
    (tmp_path / ".env").write_text(text, encoding="utf-8")
    monkeypatch.setattr(config, "ROOT", tmp_path)
    for name in ("QOLDIQ_SOURCE", "MOYSKLAD_TOKEN", "QOLDIQ_WINDOW_LONG", "DAILY_TIME", "QOLDIQ_FALLBACK_MODEL",
                 "MANAGER_CHAT_IDS", "QOLDIQ_MODEL"):
        monkeypatch.setenv(name, "")  # recorded, so values loaded from the test .env are removed afterwards
        monkeypatch.delenv(name)
    return Settings.load()


def test_empty_lines_mean_defaults(monkeypatch, tmp_path):
    s = load(monkeypatch, tmp_path, "MOYSKLAD_TOKEN=abc\nQOLDIQ_SOURCE=\nQOLDIQ_WINDOW_LONG=\nDAILY_TIME=\nQOLDIQ_MODEL=\n")
    assert s.source == "moysklad"  # a token is set, so the empty source line must not mean demo
    assert (s.window_long, s.daily_time, s.model) == (60, "09:00", "openai/gpt-6-luna")


def test_demo_without_token_and_explicit_choice(monkeypatch, tmp_path):
    assert load(monkeypatch, tmp_path, "MOYSKLAD_TOKEN=\n").source == "demo"
    assert load(monkeypatch, tmp_path, "MOYSKLAD_TOKEN=abc\nQOLDIQ_SOURCE=Demo\n").source == "demo"


def test_fallback_can_be_switched_off_and_chat_ids_parse(monkeypatch, tmp_path):
    s = load(monkeypatch, tmp_path, "QOLDIQ_FALLBACK_MODEL=\nMANAGER_CHAT_IDS=111, 222\n")
    assert s.fallback_model == ""
    assert s.manager_chat_ids == {111, 222}
    assert load(monkeypatch, tmp_path, "").fallback_model == "deepseek/deepseek-v4.1-flash-1017"
