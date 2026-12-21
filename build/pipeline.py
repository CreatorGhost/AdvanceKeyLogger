"""Payload build pipeline: Nuitka compilation with optional hardening."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import logging
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from build.embed import write_embedded_config
from build.nuitka_config import INCLUDE_PACKAGES, build_nuitka_command
from build.string_encryptor import encrypt_strings

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
_VALID_TARGETS = {"linux", "darwin", "windows"}
_VALID_LEVELS = {"standard", "hardened", "maximum"}
_COPY_DIRS = [*INCLUDE_PACKAGES]
_COPY_FILES = ["main.py", "agent_controller.py", "pyproject.toml"]


def _copy_source_tree(dest: Path) -> None:
    """Copy the runtime source tree into *dest* for an isolated build."""
    dest.mkdir(parents=True, exist_ok=True)
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo", ".pytest_cache", "tests")
    for dirname in _COPY_DIRS:
        src = PROJECT_ROOT / dirname
        if src.is_dir():
            shutil.copytree(src, dest / dirname, ignore=ignore, dirs_exist_ok=True)
    for filename in _COPY_FILES:
        src = PROJECT_ROOT / filename
        if src.is_file():
            shutil.copy2(src, dest / filename)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _find_artifact(output_dir: Path, output_name: str) -> Path | None:
    candidates = [
        output_dir / output_name,
        output_dir / f"{output_name}.bin",
        output_dir / f"{output_name}.exe",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    matches = (
        [p for p in output_dir.iterdir() if p.is_file() and p.name.startswith(output_name)]
        if output_dir.exists()
        else []
    )
    return matches[0] if matches else None


def build_payload(
    config_path: str,
    target: str,
    level: str,
    output_dir: str,
    output_name: str = "system_service",
    embed: bool = True,
) -> dict[str, Any]:
    """Compile a single-file binary with Nuitka.

    Returns ``{"artifact_path", "size", "sha256", "kind": "binary"}`` on
    success, or ``{"error": "..."}`` when Nuitka is unavailable/fails.
    """
    if importlib.util.find_spec("nuitka") is None:
        return {"error": "nuitka not installed"}

    target = target.lower()
    if target not in _VALID_TARGETS:
        return {"error": f"invalid target: {target}"}
    if level not in _VALID_LEVELS:
        return {"error": f"invalid level: {level}"}

    cfg_file = Path(config_path).expanduser()
    if not cfg_file.is_file():
        return {"error": f"config not found: {cfg_file}"}

    out_dir = Path(output_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    config_yaml = cfg_file.read_text(encoding="utf-8")

    upx_dir: str | None = None
    if level == "maximum":
        upx_bin = shutil.which("upx")
        if upx_bin:
            upx_dir = str(Path(upx_bin).parent)
        else:
            logger.info("UPX not found; maximum-level UPX packing skipped")

    try:
        with tempfile.TemporaryDirectory(prefix="akl_build_") as tmp:
            tree = Path(tmp) / "src"
            _copy_source_tree(tree)
            if embed:
                write_embedded_config(tree, config_yaml)
            if level in ("hardened", "maximum"):
                stats = encrypt_strings(tree)
                logger.info(
                    "String encryption: %d strings in %d files",
                    stats["strings_encrypted"],
                    stats["files_changed"],
                )

            cmd = build_nuitka_command(
                str(cfg_file),
                target,
                level,
                str(out_dir),
                output_name,
                tree=tree,
                upx_dir=upx_dir,
            )
            proc = subprocess.run(
                cmd,
                cwd=str(tree),
                capture_output=True,
                text=True,
                timeout=1800,
            )
            if proc.returncode != 0:
                detail = (proc.stderr or proc.stdout or "")[-2000:]
                return {"error": "nuitka build failed", "details": detail}

            artifact = _find_artifact(out_dir, output_name)
            if artifact is None:
                return {"error": "nuitka build produced no artifact"}

            if level in ("hardened", "maximum"):
                strip_bin = shutil.which("strip")
                if strip_bin:
                    subprocess.run(
                        [strip_bin, "--strip-all", str(artifact)],
                        capture_output=True,
                        check=False,
                    )

            return {
                "artifact_path": str(artifact),
                "size": artifact.stat().st_size,
                "sha256": _sha256(artifact),
                "kind": "binary",
            }
    except subprocess.TimeoutExpired:
        return {"error": "nuitka build timed out"}
    except Exception as exc:  # pragma: no cover - defensive
        logger.error("Build pipeline error: %s", exc, exc_info=True)
        return {"error": f"build failed: {exc}"}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Build a payload binary")
    parser.add_argument("--config", required=True, help="Path to config YAML")
    parser.add_argument("--target", default="linux", choices=sorted(_VALID_TARGETS))
    parser.add_argument("--level", default="standard", choices=sorted(_VALID_LEVELS))
    parser.add_argument("--output", default="dist", help="Output directory")
    parser.add_argument("--name", default="system_service", help="Output binary name")
    parser.add_argument("--no-embed", action="store_true", help="Do not embed config in binary")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    result = build_payload(
        config_path=args.config,
        target=args.target,
        level=args.level,
        output_dir=args.output,
        output_name=args.name,
        embed=not args.no_embed,
    )
    print(json.dumps(result))
    return 0 if "error" not in result else 1


if __name__ == "__main__":
    raise SystemExit(main())
