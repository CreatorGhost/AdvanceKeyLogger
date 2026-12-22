"""Embed a config into the build tree as ``config/_embedded_config.yaml``."""

from __future__ import annotations

from pathlib import Path

EMBEDDED_CONFIG_NAME = "_embedded_config.yaml"


def write_embedded_config(
    source_tree: str | Path,
    config_yaml: str,
    *,
    relative_path: str = f"config/{EMBEDDED_CONFIG_NAME}",
) -> Path:
    """Write *config_yaml* into *source_tree* and return the path."""
    tree = Path(source_tree)
    target = tree / relative_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(config_yaml, encoding="utf-8")
    return target


def embedded_config_path(base_dir: str | Path | None = None) -> Path:
    """Return the expected embedded config path for an installed payload."""
    root = Path(base_dir) if base_dir else Path(__file__).resolve().parent.parent
    return root / "config" / EMBEDDED_CONFIG_NAME
