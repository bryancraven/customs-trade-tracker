import importlib
import sys
from pathlib import Path

import pytest


REPO_PARENT = Path(__file__).resolve().parents[1]
if str(REPO_PARENT) not in sys.path:
    sys.path.insert(0, str(REPO_PARENT))


def _load_config(monkeypatch, **env):
    relevant_keys = [
        "GMAIL_ADDRESS",
        "GMAIL_APP_PASSWORD",
        "EMAIL_RECIPIENTS",
        "ENABLE_TAIWAN",
        "ENABLE_KOREA",
        "LOG_DIR",
        "TEST_MODE",
        "TEST_EMAIL",
    ]
    for key in relevant_keys:
        monkeypatch.delenv(key, raising=False)
    for key, value in env.items():
        monkeypatch.setenv(key, value)

    if "config" in sys.modules:
        return importlib.reload(sys.modules["config"])
    return importlib.import_module("config")


def test_validate_accepts_minimal_valid_configuration(tmp_path, monkeypatch):
    cfg = _load_config(
        monkeypatch,
        GMAIL_ADDRESS="alerts@example.com",
        GMAIL_APP_PASSWORD="app-password",
        EMAIL_RECIPIENTS="ops@example.com",
        LOG_DIR=str(tmp_path / "logs"),
    )

    assert cfg.validate() is True
    assert Path(cfg.LOG_DIR) == tmp_path / "logs"


def test_validate_rejects_when_all_country_scrapers_are_disabled(monkeypatch):
    cfg = _load_config(
        monkeypatch,
        GMAIL_ADDRESS="alerts@example.com",
        GMAIL_APP_PASSWORD="app-password",
        EMAIL_RECIPIENTS="ops@example.com",
        ENABLE_TAIWAN="0",
        ENABLE_KOREA="0",
    )

    with pytest.raises(ValueError, match="Both ENABLE_TAIWAN and ENABLE_KOREA are disabled"):
        cfg.validate()


def test_default_log_dir_stays_inside_repo(monkeypatch):
    cfg = _load_config(
        monkeypatch,
        GMAIL_ADDRESS="alerts@example.com",
        GMAIL_APP_PASSWORD="app-password",
        EMAIL_RECIPIENTS="ops@example.com",
    )

    assert Path(cfg.LOG_DIR) == REPO_PARENT / "logs"
