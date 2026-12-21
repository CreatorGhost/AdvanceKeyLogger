"""Tests for the configuration system."""

from __future__ import annotations

from pathlib import Path

import pytest

from config.settings import Settings


class TestSettings:
    """Tests for Settings loader."""

    def test_load_defaults(self):
        """Settings loads default config when no user config provided."""
        settings = Settings()
        assert settings.get("general.report_interval") == 30
        assert settings.get("general.log_level") == "INFO"
        assert settings.get("storage.max_size_mb") == 500

    def test_dot_notation_access(self):
        """Nested values accessible via dot notation."""
        settings = Settings()
        assert settings.get("capture.screenshot.quality") == 80
        assert settings.get("capture.screenshot.format") == "png"
        assert settings.get("compression.format") == "zip"

    def test_default_value_for_missing_key(self):
        """Returns default when key doesn't exist."""
        settings = Settings()
        assert settings.get("nonexistent.key") is None
        assert settings.get("nonexistent.key", "fallback") == "fallback"

    def test_user_config_overrides(self, sample_config: Path):
        """User config overrides default values."""
        settings = Settings(str(sample_config))
        assert settings.get("general.report_interval") == 10
        assert settings.get("general.log_level") == "DEBUG"
        # Non-overridden values should still be present
        assert settings.get("capture.screenshot.quality") == 80

    def test_set_value(self):
        """Can set config values programmatically."""
        settings = Settings()
        settings.set("general.report_interval", 60)
        assert settings.get("general.report_interval") == 60

    def test_as_dict(self):
        """as_dict returns the full config."""
        settings = Settings()
        d = settings.as_dict()
        assert isinstance(d, dict)
        assert "general" in d
        assert "capture" in d
        assert "storage" in d

    def test_singleton_pattern(self):
        """Settings is a singleton — same instance returned."""
        s1 = Settings()
        s2 = Settings()
        assert s1 is s2

    def test_reset_singleton(self):
        """reset() allows creating a fresh instance."""
        s1 = Settings()
        s1.set("general.report_interval", 999)
        Settings.reset()
        s2 = Settings()
        assert s2.get("general.report_interval") == 30

    def test_validation_bad_interval(self, tmp_path: Path):
        """Validation rejects invalid report_interval."""
        bad_config = tmp_path / "bad.yaml"
        bad_config.write_text("general:\n  report_interval: -5\n")
        with pytest.raises(ValueError, match="report_interval"):
            Settings(str(bad_config))

    def test_validation_bad_storage_size(self, tmp_path: Path):
        """Validation rejects invalid storage size."""
        bad_config = tmp_path / "bad.yaml"
        bad_config.write_text("storage:\n  max_size_mb: 0\n")
        with pytest.raises(ValueError, match="max_size_mb"):
            Settings(str(bad_config))

    def test_env_override(self, monkeypatch):
        """Environment variables override config values."""
        # Double underscore separates config path levels, single underscore is preserved
        # KEYLOGGER_GENERAL__LOG_LEVEL -> general.log_level
        monkeypatch.setenv("KEYLOGGER_GENERAL__LOG_LEVEL", "ERROR")
        settings = Settings()
        assert settings.get("general.log_level") == "ERROR"

    def test_env_override_nested(self, monkeypatch):
        """Environment variables work for deeply nested keys with underscores."""
        # KEYLOGGER_CAPTURE__SCREENSHOT__MAX_COUNT -> capture.screenshot.max_count
        monkeypatch.setenv("KEYLOGGER_CAPTURE__SCREENSHOT__MAX_COUNT", "50")
        settings = Settings()
        assert settings.get("capture.screenshot.max_count") == 50

    def test_cast_values(self):
        """_cast_value converts strings to proper types."""
        assert Settings._cast_value("true") is True
        assert Settings._cast_value("false") is False
        assert Settings._cast_value("42") == 42
        assert Settings._cast_value("3.14") == 3.14
        assert Settings._cast_value("hello") == "hello"

    def test_new_contract_sections_present(self):
        """Default config includes the Package 0 contract sections."""
        settings = Settings()
        assert settings.get("payload_id") == ""
        assert settings.get("service.auto_install") is False
        assert settings.get("service.level") == "user"
        assert settings.get("harvest.enabled") is False
        assert settings.get("harvest.interval_seconds") == 3600
        assert settings.get("harvest.exfil") is True
        assert settings.get("c2.enabled") is False
        assert settings.get("c2.method") == "dns"
        assert settings.get("c2.domain_fronting.cdn_provider") == "cloudflare"
        assert settings.get("fleet.enrollment.required") is False
        assert settings.get("stealth.hollowing.enabled") is False
        assert settings.get("stealth.etw.enabled") is False
        assert settings.get("payload.default_target") == "linux"
        assert settings.get("listener.port") == 8000
        assert settings.get("listener.key_store_path") == "./server_data/keys/"
        assert settings.get("self_destruct.kill_date") == ""

    def test_validation_bad_listener_port(self, tmp_path: Path):
        bad = tmp_path / "bad.yaml"
        bad.write_text("listener:\n  port: 70000\n")
        with pytest.raises(ValueError, match="listener.port"):
            Settings(str(bad))

    def test_validation_bad_c2_method(self, tmp_path: Path):
        bad = tmp_path / "bad.yaml"
        bad.write_text("c2:\n  method: carrier_pigeon\n")
        with pytest.raises(ValueError, match="c2.method"):
            Settings(str(bad))

    def test_validation_bad_payload_target(self, tmp_path: Path):
        bad = tmp_path / "bad.yaml"
        bad.write_text("payload:\n  default_target: solaris\n")
        with pytest.raises(ValueError, match="payload.default_target"):
            Settings(str(bad))

    def test_validation_bad_harvest_interval(self, tmp_path: Path):
        bad = tmp_path / "bad.yaml"
        bad.write_text("harvest:\n  interval_seconds: 0\n")
        with pytest.raises(ValueError, match="harvest.interval_seconds"):
            Settings(str(bad))
