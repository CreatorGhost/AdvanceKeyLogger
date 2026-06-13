#!/usr/bin/env bash
# Generate the Docker test server key and sync the agent config public key.

set -euo pipefail

SERVER_CONFIG="${1:-config/server_config.test.yaml}"
AGENT_TEMPLATE="${2:-config/test_config.yaml}"
AGENT_OUTPUT="${3:-config/test_config.generated.yaml}"
KEY_OUTPUT="${4:-config/server_keys.yaml}"
PYTHON_BIN="${PYTHON:-python3}"

if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
    PYTHON_BIN="python"
fi

public_key=$("$PYTHON_BIN" -m server.run --generate-keys --config "$SERVER_CONFIG")

"$PYTHON_BIN" - "$public_key" "$AGENT_TEMPLATE" "$AGENT_OUTPUT" "$KEY_OUTPUT" <<'PY'
from __future__ import annotations

import base64
import re
import sys
from pathlib import Path

public_key = next(
    (line.strip() for line in reversed(sys.argv[1].splitlines()) if line.strip()),
    "",
)
agent_template = Path(sys.argv[2])
agent_output = Path(sys.argv[3])
key_output = Path(sys.argv[4])

try:
    raw = base64.b64decode(public_key, validate=True)
except Exception as exc:
    raise SystemExit(f"invalid generated server public key: {exc}") from exc

if len(raw) != 32:
    raise SystemExit("invalid generated server public key length")

text = agent_template.read_text(encoding="utf-8")
updated, count = re.subn(
    r'(?m)^(\s*server_public_key:\s*).*$',
    lambda match: f'{match.group(1)}"{public_key}"',
    text,
    count=1,
)
if count != 1:
    raise SystemExit(f"server_public_key entry not found in {agent_template}")

agent_output.write_text(updated, encoding="utf-8")
key_output.write_text(f'public_key: "{public_key}"\n', encoding="utf-8")
PY

printf 'Wrote Docker test agent config to %s\n' "$AGENT_OUTPUT"
