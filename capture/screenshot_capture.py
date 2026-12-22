"""
Screenshot capture module.

Captures screenshots on-demand and stores them on disk.

Backend selection:
  - macOS with pyobjc-framework-Quartz → native Quartz CoreGraphics backend
    (proper Retina/HiDPI support, faster capture)
  - All other platforms / missing pyobjc  → PIL ImageGrab (default)
"""

from __future__ import annotations

import hashlib
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any

from PIL import ImageGrab

from capture import register_capture
from capture.base import BaseCapture
from stealth.image_scrubber import ImageScrubber
from utils.system_info import get_platform

_logger = logging.getLogger(__name__)

_USE_NATIVE_MACOS = False
if get_platform() == "darwin":
    try:
        from capture.macos_screenshot_backend import QUARTZ_AVAILABLE, QuartzScreenshotBackend

        if QUARTZ_AVAILABLE:
            _USE_NATIVE_MACOS = True
            _logger.debug("Native macOS Quartz screenshot backend available")
    except ImportError:
        pass


@register_capture("screenshot")
class ScreenshotCapture(BaseCapture):
    """Capture screenshots and save to disk."""

    def __init__(self, config: dict[str, Any], global_config: dict[str, Any] | None = None):
        super().__init__(config, global_config)
        self._format = str(config.get("format", "png")).lower()
        self._quality = int(config.get("quality", 80))
        self._capture_region = str(config.get("capture_region", "full")).lower()
        self._max_count = int(config.get("max_count", 100))
        data_dir = (
            self.global_config.get("general", {}).get("data_dir") if self.global_config else None
        )
        self._output_dir = Path(data_dir or "./data") / "screenshots"
        self._output_dir.mkdir(parents=True, exist_ok=True)
        self._counter = 0
        self._buffer: list[dict[str, Any]] = []
        self._lock = threading.Lock()
        self._use_native = _USE_NATIVE_MACOS
        self._native_backend: QuartzScreenshotBackend | None = None  # noqa: F821
        if self._use_native:
            self._native_backend = QuartzScreenshotBackend()
        self._image_scrubber = ImageScrubber()
        self._scrub_images = False
        self._adaptive_policy: Any = None
        self._resource_manager: Any = None
        stealth_cfg = (
            (global_config or {}).get("stealth", {}) if isinstance(global_config, dict) else {}
        )
        self.set_stealth_config(stealth_cfg)

    def set_stealth_config(self, stealth_cfg: dict[str, Any] | None) -> None:
        """Enable metadata scrubbing when stealth is high or maximum."""
        cfg = stealth_cfg or {}
        enabled = bool(cfg.get("enabled", False))
        level = str(cfg.get("level", "off")).lower()
        self._scrub_images = enabled and level in {"high", "maximum"}

    def set_adaptive_policy(self, policy: Any) -> None:
        """Apply the latest AdaptivePolicy produced by AdaptiveEngine."""
        self._adaptive_policy = policy

    def set_resource_manager(self, manager: Any) -> None:
        """Attach a ResourceManager used to guard screenshot capture."""
        self._resource_manager = manager

    def start(self) -> None:
        self._output_dir.mkdir(parents=True, exist_ok=True)
        self._running = True
        backend_name = "native macOS Quartz" if self._use_native else "PIL ImageGrab"
        self.logger.info("Screenshot capture started (%s backend)", backend_name)

    def stop(self) -> None:
        self._running = False
        self.logger.info("Screenshot capture stopped")

    def collect(self) -> list[dict[str, Any]]:
        with self._lock:
            if not self._buffer:
                return []
            items = list(self._buffer)
            self._buffer.clear()
        return items

    def _pil_capture(self, output_path: Path, fmt: str, quality: int) -> None:
        image = ImageGrab.grab()
        save_kwargs: dict[str, Any] = {}
        if fmt in {"jpg", "jpeg"}:
            save_kwargs["quality"] = quality
        image.save(str(output_path), **save_kwargs)

    def capture(self, output_path: Path, fmt: str = "png", quality: int = 80) -> bool:
        """Capture a screenshot to ``output_path`` using the configured backend."""
        try:
            if self._use_native and self._native_backend is not None:
                ok = bool(self._native_backend.capture(output_path, fmt, quality))
            else:
                self._pil_capture(output_path, fmt, quality)
                ok = True
        except Exception as exc:
            self.logger.error("capture() failed: %s", exc)
            return False
        if (
            ok
            and self._scrub_images
            and not self._image_scrubber.clean_existing_file(str(output_path))
        ):
            self.logger.warning("Image metadata scrub failed: %s", output_path)
        return ok

    def _guarded_capture(self, filepath: Path, fmt: str, quality: int) -> bool:
        if self._resource_manager is None:
            return self.capture(filepath, fmt, quality)
        with self._resource_manager.budget("screenshot") as budget:
            if budget is None:
                self.logger.debug("Screenshot skipped: resource budget paused")
                return False
            return self.capture(filepath, fmt, quality)

    def take_screenshot(self) -> Path | None:
        try:
            if not self._running:
                return None
            policy = self._adaptive_policy
            if policy is not None and not bool(getattr(policy, "screenshot_enabled", True)):
                self.logger.debug(
                    "Screenshot skipped by adaptive policy: %s",
                    getattr(policy, "throttle_reason", "throttled"),
                )
                return None
            quality = int(getattr(policy, "screenshot_quality", self._quality) or self._quality)
            with self._lock:
                if self._max_count > 0 and self._counter >= self._max_count:
                    self.logger.warning(
                        "Screenshot limit reached (%d). Stopping capture.",
                        self._max_count,
                    )
                    self._running = False
                    return None
                index = self._counter
                self._counter += 1
            if self._capture_region != "full":
                self.logger.warning(
                    "capture_region '%s' not supported, using full screen",
                    self._capture_region,
                )
            # Use non-sequential naming to avoid obvious forensic indicators
            name_hash = hashlib.sha256(
                f"{index}-{time.time()}-{os.urandom(4).hex()}".encode()
            ).hexdigest()[:12]
            filename = f"img_{name_hash}.{self._format}"
            filepath = self._output_dir / filename

            if not self._guarded_capture(filepath, self._format, quality):
                return None

            file_size = filepath.stat().st_size
            with self._lock:
                self._buffer.append(
                    {
                        "type": "screenshot",
                        "path": str(filepath),
                        "timestamp": time.time(),
                        "size": file_size,
                    }
                )
            return filepath
        except Exception as exc:
            self.logger.error("Screenshot failed: %s", exc)
            return None
