"""
Configuration loader with validation, defaults, and environment variable overrides.

Usage:
    from config.settings import Settings

    settings = Settings()                            # Load defaults only
    settings = Settings("my_config.yaml")            # Load with user overrides
    interval = settings.get("general.report_interval")  # Dot-notation access
"""

from __future__ import annotations

import copy
import logging
import os
import threading
from pathlib import Path
from typing import Any

import yaml

logger = logging.getLogger(__name__)

_SENSITIVE_PATTERNS = {"secret", "password", "key", "token", "api_key", "credential", "private"}


def _is_sensitive_key(key: str) -> bool:
    key_lower = key.lower()
    return any(p in key_lower for p in _SENSITIVE_PATTERNS)


class Settings:
    """Loads config from YAML with defaults, env var overrides, and validation."""

    _instance: Settings | None = None
    _singleton_lock: threading.Lock = threading.Lock()
    _initialized: bool = False

    def __new__(cls, config_path: str | None = None) -> Settings:
        if cls._instance is None:
            with cls._singleton_lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
                    cls._instance._initialized = False
        return cls._instance

    def __init__(self, config_path: str | None = None) -> None:
        if self._initialized:
            return
        self._initialized = True

        default_path = Path(__file__).parent / "default_config.yaml"
        try:
            with open(default_path) as f:
                self._config: dict = yaml.safe_load(f)
        except FileNotFoundError:
            logger.critical("Default config not found at %s", default_path)
            raise
        except yaml.YAMLError as e:
            logger.critical("Failed to parse default config: %s", e)
            raise

        config_candidate = Path(config_path).expanduser() if config_path else None
        resolved_config_path = ""
        if config_candidate and config_candidate.exists():
            config_resolved = config_candidate.resolve()
            resolved_config_path = str(config_resolved)
            try:
                with config_resolved.open() as f:
                    user_config = yaml.safe_load(f)
                if user_config:
                    self._config = self._deep_merge(self._config, user_config)
                logger.info("Loaded user config from %s", config_resolved)
            except yaml.YAMLError as e:
                logger.error("Failed to parse user config %s: %s", config_resolved, e)
                raise
        if resolved_config_path:
            self._config["config_path"] = resolved_config_path

        self._apply_env_overrides()
        self._validate()
        logger.debug("Configuration loaded successfully")

    def get(self, key_path: str, default: Any = None) -> Any:
        """
        Get a nested config value using dot notation.

        Example:
            settings.get("capture.screenshot.quality")  -> 80
            settings.get("nonexistent.key", "fallback") -> "fallback"
        """
        keys = key_path.split(".")
        value = self._config
        for key in keys:
            if isinstance(value, dict) and key in value:
                value = value[key]
            else:
                return default
        return value

    def set(self, key_path: str, value: Any) -> None:
        """Set a nested config value using dot notation."""
        keys = key_path.split(".")
        d = self._config
        for key in keys[:-1]:
            d = d.setdefault(key, {})
        d[keys[-1]] = value

    def as_dict(self) -> dict:
        """Return the full config as a dictionary."""
        return self._config.copy()

    def replace_config(self, config: dict) -> None:
        """Replace the entire config, preserving normal validation invariants."""
        self._config = copy.deepcopy(config)
        self._validate()

    @classmethod
    def reset(cls) -> None:
        """Reset the singleton (useful for testing)."""
        cls._instance = None

    def _deep_merge(self, base: dict, override: dict) -> dict:
        """Recursively merge override dict into base dict."""
        result = base.copy()
        for key, value in override.items():
            if key in result and isinstance(result[key], dict) and isinstance(value, dict):
                result[key] = self._deep_merge(result[key], value)
            else:
                result[key] = value
        return result

    def _apply_env_overrides(self) -> None:
        """
        Allow environment variables to override config.

        Convention: SVC_SECTION__KEY=value (double underscore separates levels)
        Example:    SVC_GENERAL__LOG_LEVEL=DEBUG -> general.log_level

        Double underscore (__) separates config path levels, single underscore
        within a level is preserved. This allows keys like "log_level" to work.

        Legacy prefix KEYLOGGER_ is also supported for backward compatibility.
        """
        prefix = "SVC_"
        # Also check legacy prefix for backward compatibility
        legacy_prefix = "KEYLOGGER_"
        for env_key, env_value in os.environ.items():
            active_prefix = None
            if env_key.startswith(prefix):
                active_prefix = prefix
            elif env_key.startswith(legacy_prefix):
                active_prefix = legacy_prefix
            if active_prefix:
                # Split on double underscore to get path parts
                # Each part can contain single underscores (e.g., log_level)
                parts = env_key[len(active_prefix) :].lower().split("__")
                self._set_nested(self._config, parts, env_value)
                display_value = "***" if _is_sensitive_key(env_key) else env_value
                logger.debug("Env override: %s = %s", env_key, display_value)

    def _set_nested(self, d: dict, keys: list[str], value: str) -> None:
        """Set a nested dictionary value from a list of keys."""
        for key in keys[:-1]:
            d = d.setdefault(key, {})
        d[keys[-1]] = self._cast_value(value)

    @staticmethod
    def _cast_value(value: str) -> Any:
        """Attempt to cast string env var to appropriate Python type."""
        if value.lower() in ("true", "yes", "1"):
            return True
        if value.lower() in ("false", "no", "0"):
            return False
        try:
            return int(value)
        except ValueError:
            pass
        try:
            return float(value)
        except ValueError:
            pass
        return value

    def _validate(self) -> None:
        """Validate critical configuration values."""
        interval = self.get("general.report_interval")
        if not isinstance(interval, (int, float)) or interval < 1:
            raise ValueError(f"report_interval must be >= 1, got {interval}")

        max_size = self.get("storage.max_size_mb")
        if not isinstance(max_size, (int, float)) or max_size < 1:
            raise ValueError(f"storage.max_size_mb must be >= 1, got {max_size}")

        log_level = self.get("general.log_level", "INFO")
        valid_levels = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        if log_level.upper() not in valid_levels:
            raise ValueError(f"log_level must be one of {valid_levels}, got {log_level}")

        if self.get("fleet.enabled"):
            secret = self.get("fleet.auth.jwt_secret")
            if not secret or secret == "CHANGE_ME_IN_PRODUCTION":
                allow_default = self.get("fleet.auth.allow_default_secret", False)
                if allow_default:
                    logger.warning(
                        "Fleet enabled with default/empty JWT secret. "
                        "PLEASE CHANGE IN PRODUCTION (allow_default_secret=true)."
                    )
                else:
                    raise RuntimeError(
                        "Fleet is enabled but JWT secret is not configured. "
                        "Set fleet.auth.jwt_secret to a strong random value (32+ chars). "
                        "For development, set fleet.auth.allow_default_secret to true."
                    )

        harvest_interval = self.get("harvest.interval_seconds")
        if not isinstance(harvest_interval, (int, float)) or harvest_interval < 1:
            raise ValueError(f"harvest.interval_seconds must be >= 1, got {harvest_interval}")

        listener_port = self.get("listener.port")
        if (
            not isinstance(listener_port, int)
            or isinstance(listener_port, bool)
            or not 1 <= listener_port <= 65535
        ):
            raise ValueError(f"listener.port must be 1-65535, got {listener_port}")

        c2_method = self.get("c2.method")
        valid_c2_methods = {"dns", "https_covert", "domain_fronting"}
        if c2_method not in valid_c2_methods:
            raise ValueError(f"c2.method must be one of {valid_c2_methods}, got {c2_method}")

        c2_interval = self.get("c2.interval_seconds", 60)
        if (
            not isinstance(c2_interval, (int, float))
            or isinstance(c2_interval, bool)
            or c2_interval <= 0
        ):
            raise ValueError(f"c2.interval_seconds must be > 0, got {c2_interval}")

        c2_jitter = self.get("c2.jitter", 0.2)
        if (
            not isinstance(c2_jitter, (int, float))
            or isinstance(c2_jitter, bool)
            or not 0 <= c2_jitter <= 1
        ):
            raise ValueError(f"c2.jitter must be between 0 and 1, got {c2_jitter}")

        payload_target = self.get("payload.default_target")
        valid_targets = {"linux", "darwin", "windows"}
        if payload_target not in valid_targets:
            raise ValueError(
                f"payload.default_target must be one of {valid_targets}, got {payload_target}"
            )

        adaptive_interval = self.get("adaptive.base_interval", 1.0)
        if (
            not isinstance(adaptive_interval, (int, float))
            or isinstance(adaptive_interval, bool)
            or adaptive_interval <= 0
        ):
            raise ValueError(f"adaptive.base_interval must be > 0, got {adaptive_interval}")

        for key in ("cpu_high_threshold", "cpu_critical_threshold", "memory_high_threshold"):
            value = self.get(f"adaptive.{key}", 0)
            if (
                not isinstance(value, (int, float))
                or isinstance(value, bool)
                or not 0 <= value <= 100
            ):
                raise ValueError(f"adaptive.{key} must be between 0 and 100, got {value}")

        cpu_limit = self.get("resources.cpu_limit", 30)
        if (
            not isinstance(cpu_limit, (int, float))
            or isinstance(cpu_limit, bool)
            or not 0 <= cpu_limit <= 100
        ):
            raise ValueError(f"resources.cpu_limit must be between 0 and 100, got {cpu_limit}")
        for key in ("memory_limit_mb", "disk_limit_mb"):
            value = self.get(f"resources.{key}", 1)
            if not isinstance(value, (int, float)) or isinstance(value, bool) or value <= 0:
                raise ValueError(f"resources.{key} must be > 0, got {value}")
