"""AST-based string literal encryption for hardened builds.

Note: this is obfuscation only — the Fernet key is embedded in the generated
``config/_strkey.py`` module and is extractable from the artifact.
"""

from __future__ import annotations

import ast
import logging
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_PATTERNS = (
    r"https?://",
    r"(?i:keylogger)",
    r"(?i:advancekeylogger)",
    r"system-helper",
    r"system_helper",
    r"/etc/",
    r"security-keys",
    r"(?i:c2[._-]?domain)",
    r"/api/v\d",
)

_STRKEY_MODULE = '''"""Generated string-decryption helper."""
from __future__ import annotations

from cryptography.fernet import Fernet

_KEY = b"{key}"
_FERNET = Fernet(_KEY)


def sdec(token: bytes) -> str:
    return _FERNET.decrypt(token).decode("utf-8")
'''


class _StringEncryptor(ast.NodeTransformer):
    def __init__(self, cipher, pattern: re.Pattern[str]) -> None:
        self._cipher = cipher
        self._pattern = pattern
        self._skip_ids: set[int] = set()
        self.changed = False
        self.count = 0

    def _mark_docstring(self, node: ast.AST) -> None:
        body = getattr(node, "body", None)
        if (
            isinstance(body, list)
            and body
            and isinstance(body[0], ast.Expr)
            and isinstance(body[0].value, ast.Constant)
            and isinstance(body[0].value.value, str)
        ):
            self._skip_ids.add(id(body[0].value))

    def visit_Module(self, node: ast.Module) -> ast.AST:
        self._mark_docstring(node)
        return self.generic_visit(node)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.AST:
        self._mark_docstring(node)
        return self.generic_visit(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> ast.AST:
        self._mark_docstring(node)
        return self.generic_visit(node)

    def visit_ClassDef(self, node: ast.ClassDef) -> ast.AST:
        self._mark_docstring(node)
        return self.generic_visit(node)

    def visit_JoinedStr(self, node: ast.JoinedStr) -> ast.AST:
        return node

    def visit_Constant(self, node: ast.Constant) -> ast.AST:
        if (
            isinstance(node.value, str)
            and id(node) not in self._skip_ids
            and len(node.value) >= 4
            and self._pattern.search(node.value)
        ):
            token = self._cipher.encrypt(node.value.encode("utf-8"))
            self.changed = True
            self.count += 1
            return ast.copy_location(
                ast.Call(
                    func=ast.Name(id="_sdec", ctx=ast.Load()),
                    args=[ast.Constant(value=token)],
                    keywords=[],
                ),
                node,
            )
        return node


def _insert_helper_import(module: ast.Module) -> None:
    """Insert ``from config._strkey import sdec as _sdec`` after docstring/futures."""
    index = 0
    body = module.body
    if (
        body
        and isinstance(body[0], ast.Expr)
        and isinstance(body[0].value, ast.Constant)
        and isinstance(body[0].value.value, str)
    ):
        index = 1
    while index < len(body):
        stmt = body[index]
        if isinstance(stmt, ast.ImportFrom) and stmt.module == "__future__":
            index += 1
        else:
            break
    import_node = ast.ImportFrom(
        module="config._strkey",
        names=[ast.alias(name="sdec", asname="_sdec")],
        level=0,
    )
    body.insert(index, import_node)


def _write_strkey(tree: Path) -> tuple[Any, str]:
    from cryptography.fernet import Fernet

    key = Fernet.generate_key()
    module_path = tree / "config" / "_strkey.py"
    module_path.parent.mkdir(parents=True, exist_ok=True)
    module_path.write_text(_STRKEY_MODULE.format(key=key.decode("ascii")), encoding="utf-8")
    return Fernet(key), str(module_path)


def encrypt_strings(
    source_tree: str | Path,
    patterns: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Encrypt sensitive string literals in all ``.py`` files in *source_tree*."""
    tree = Path(source_tree)
    pattern = re.compile("|".join(patterns or DEFAULT_PATTERNS))
    cipher, key_path = _write_strkey(tree)
    files_changed = 0
    strings_encrypted = 0

    for path in sorted(tree.rglob("*.py")):
        if path.name in ("__init__.py", "_strkey.py"):
            continue
        if any(part == "__pycache__" for part in path.parts):
            continue
        try:
            source = path.read_text(encoding="utf-8")
            module = ast.parse(source)
        except (OSError, SyntaxError, UnicodeDecodeError):
            continue
        transformer = _StringEncryptor(cipher, pattern)
        new_module = transformer.visit(module)
        if not transformer.changed:
            continue
        _insert_helper_import(new_module)
        ast.fix_missing_locations(new_module)
        try:
            rewritten = ast.unparse(new_module) + "\n"
        except Exception as exc:  # pragma: no cover - defensive
            logger.debug("String encryption skipped for %s: %s", path, exc)
            continue
        path.write_text(rewritten, encoding="utf-8")
        files_changed += 1
        strings_encrypted += transformer.count

    return {
        "files_changed": files_changed,
        "strings_encrypted": strings_encrypted,
        "key_path": key_path,
    }
