# E2E Test Harness

Full plan and case matrix: [`docs/plans/core-coverage/13-e2e-test-plan.md`](../../docs/plans/core-coverage/13-e2e-test-plan.md).

## Contents

| Path | Purpose |
|---|---|
| `test_operator_api.py` | TestClient E2E: presets, one-click Linux/Windows, bundles, carriers, settings/profiles, covert beacons, alerts |
| `test_dns_responder.py` | DNSResponder loopback beacon + command round-trip |
| `test_linux_agent_e2e.py` | Docker-marked Linux victim E2E (register, captures, commands) |
| `windows_ci_smoke.py` | Windows CI operator + FleetAgent smoke (register, get_status, shell, list_dir, file_upload, self_destruct) |
| `windows/windows_setup.ps1` | VM prep: Python 3.12 ARM64, `C:\akl` venv, deps, pywin32 |
| `windows/seed_fixtures.ps1` | Fake SSH key, AWS creds, `.env`, notes files for harvest tests |
| `windows/windows_smoke.ps1` | Start agent in desktop session, simulate typing/clipboard, tail log |
| `fixtures_gen.py` | Generate EXIF JPEG, PNG, MP4, sample upload/payload files |

## Quick flow

```bash
# 1. Operator (Docker) — see repo README / docker-compose.yml
docker compose up -d --build

# 2. Fixtures
python tests/e2e/fixtures_gen.py tests/e2e/fixtures

# 3. Windows VM (UTM, Windows 11 ARM64, Shared Network):
#    copy repo to C:\akl and windows/ to C:\akl-test\windows\
powershell -ExecutionPolicy Bypass -File C:\akl-test\windows\windows_setup.ps1
powershell -ExecutionPolicy Bypass -File C:\akl-test\windows\seed_fixtures.ps1
powershell -ExecutionPolicy Bypass -File C:\akl-test\windows\windows_smoke.ps1
```

## Automated tests

```bash
pytest -q tests/e2e                 # operator API + DNS responder (no Docker/VM)
python tests/e2e/windows_ci_smoke.py  # Windows CI smoke (also runs on mac/Linux)

# Docker-marked Linux victim E2E (against a running operator stack):
AKL_RUN_DOCKER_E2E=1 AKL_E2E_ADMIN_PASS=... \
  pytest -q -m docker tests/e2e/test_linux_agent_e2e.py
```

## Existing smoke scripts

- `scripts/verify-docker-dashboard.sh` — operator container smoke (listener, key,
  preview, build, download). Parameterized via `AKL_DASHBOARD_PORT` /
  `AKL_LISTENER_PORT` (defaults 8080/8000) and uses an isolated compose project.
- `scripts/verify-docker-ctf.sh` + `docker-compose.test.yml` — legacy CTF
  compose harness (kept for reference; skips its 11 legacy tests unless
  `SAFE_TEST_DOCKER=1` is set).

## Notes

- Agent needs an interactive desktop session for keylogger / screenshot /
  clipboard; a Windows Service (Session 0) may not see input.
- Default listener accepts unknown senders (`listener.allow_open_registration:
  true`); disable it and add client keys to test the allow-list path.
- VM detection is on by default (`vm_response: ignore`); disable it for
  non-stealth tests.
