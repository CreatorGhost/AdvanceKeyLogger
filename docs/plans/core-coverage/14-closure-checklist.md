# Package 14 — Closure Checklist (before real E2E testing)

Status snapshot: 2026-12-22. Everything in packages 0–13 is implemented and
tested at the unit/integration level. This checklist lists the remaining
cleanups and tests to close so the build is clean before starting the real
UTM Windows VM testing.

---

## 0. Already closed (verified)

- `pytest -q` → **431 passed, 15 skipped** (skips: 4 macOS audio — pyobjc
  AVFoundation not in venv; 11 `SAFE_TEST_DOCKER` legacy CTF tests).
- Every non-test module compiles and imports (0 failures); no unreferenced
  modules.
- Command registry: 23 specs, 23 bound handlers, 0 missing.
- All 13 routers registered; all templates/JS/nav assets exist; all 14
  dashboard pages return 200 in the container.
- Live container smoke: login → listener key/start → one-click deploy
  (Linux + Windows bundles) → Carrier embed/verify/download → settings PUT →
  profile create → covert `/collect` beacon stored → Linux agent registered,
  captures delivered, fleet `get_status` / `shell` / `list_dir` executed.
- Fixes landed: listener `allow_open_registration` default `true`; fleet
  capability flags derived from capture toggles; `tests/e2e/` scripts +
  `fixtures_gen.py` + README; `scripts/verify-docker-dashboard.sh`
  parameterized (`AKL_DASHBOARD_PORT` / `AKL_LISTENER_PORT`) and cleanup
  order fixed — passes on 18081/18001.
- `.gitignore` covers `tests/e2e/fixtures/`, `test-reports/`, `.commandcode/`,
  `.impeccable/`.

---

## A. Remaining code cleanups

### A1. CI is red on lint / format / types (must close)
`.github/workflows/ci.yml` runs `ruff check .`, `ruff format --check .`,
`mypy . --ignore-missing-imports`, `pytest tests/` on Python 3.10–3.12.

| Gate | Current |
|---|---|
| `ruff check .` | **240 errors** — E501 59, I001 42, F401 42, SIM105 23, UP035 19, UP045 12, UP006 8, F841 7, E402 4, SIM102 3, UP015 3, others 6. 126 auto-fixable. |
| `ruff format --check .` | **206 files** would be reformatted (58 already formatted). |
| `mypy .` | **204 errors in 65 files**. |
| New modules only (`build/`, `carrier/`, new routes, `server/covert.py`, `server/manager.py`, `fleet/commands.py`) | ruff-clean |

Fix order:
```bash
venv/bin/ruff check --fix .
venv/bin/ruff format .
venv/bin/ruff check .            # fix remaining E501 / SIM105 / F841 / E402 / B007 / B017
venv/bin/python -m mypy . --ignore-missing-imports   # fix or add targeted per-module overrides
venv/bin/python -m pytest -q     # must stay 431 passed
```
Do not weaken the CI gates; fix the code or add narrow, justified `# type: ignore`
/ `per-file-ignores` entries.

### A2. Dependency extras drift
`pyproject.toml` `[all]` = redis, websockets, nuitka. `requirements.txt`
also has `setproctitle`, `fake-useragent`, `sounddevice`, `numpy`, and the
macOS pyobjc frameworks. `Dockerfile.agent` installs `.[all]`, so optional
stealth/audio extras are missing there (guarded imports make it work).
Align: add `stealth = ["setproctitle", "fake-useragent"]`,
`audio = ["sounddevice", "numpy"]`, include in `[all]`, or document that
`requirements.txt` is the full set.

### A3. Stale docs
- `docs/dashboard.md` — page table missing: `/deploy`, `/payload`,
  `/listener`, `/carrier`, `/harvest`, `/agents/{id}`, plus new APIs
  (`/api/dashboard/deploy/*`, `/presets`, `/carriers/*`, `/listener/*`,
  `/settings` config/profiles, `/harvest/*`, `/alerts`, `/agents/{id}/timeline`).
- `FUTURE_ROADMAP_CHECKLIST.md` lines ~192–197 still reference the deleted
  `plugins/__init__.py` — mark removed or delete the section.
- `docs/fleet-management.md` — command list should show all 23 actions.
- `docs/build-obfuscation.md` — mention `build/presets.py`, `iso.py`,
  `ps_launcher.py`, and that Nuitka builds match the build host OS.
- `README.md` — confirm CLI table matches (`--no-persist` missing) and the
  `/deploy` / `/carrier` pages are mentioned in the Quick Start.

### A4. Small code nits
- `main.py --list-captures` / `--list-transports` print `Service starting...`
  before listing (logging setup happens first) — cosmetic.
- `fleet/run_agent.py` is a legacy standalone entrypoint using the old config
  shape — document it as a CLI helper or remove.
- `scripts/verify-docker-ctf.sh` + `docker-compose.test.yml` are legacy CTF
  harness — keep, but note in `tests/e2e/README.md` (already noted).
- Commit everything: the working tree has ~110 uncommitted files. Create a
  branch (e.g. `feature/core-coverage`), commit, and tag `pre-e2e` so the
  test machine runs a known commit.

### A5. Accepted gaps (document, not blockers)
- Recall store harvest — P2, not implemented.
- Domain fronting — config/transport registered, needs a real CDN to exercise.
- Nuitka binary — `--target` must match the build host OS (container builds
  Linux binaries only); config/script/stub/launcher/ISO work for any target.
- Rootkit — needs root + kernel headers in a Linux VM; not exercised in the
  unprivileged operator/victim containers.
- Chrome ABE COM bypass — Windows-only; validated by unit tests/mocks, real
  check happens on the Windows VM.

---

## B. Remaining tests to close before real testing

| # | Test | How | Gate |
|---|---|---|---|
| B1 | Docker operator smoke | `AKL_DASHBOARD_PORT=18081 AKL_LISTENER_PORT=18001 bash scripts/verify-docker-dashboard.sh` | passes, container removed after |
| B2 | E2E pytest suite (`tests/e2e/test_operator_api.py`) | TestClient against `create_app` (or the running container): presets, one-click Linux+Windows, bundle zip contents, carrier trailer/metadata/lsb/polyglot round-trip, settings PUT, profiles CRUD, covert `/collect` + beacon list, alerts | new tests pass |
| B3 | Linux victim E2E (`tests/e2e/test_linux_agent_e2e.py`, marker `docker`) | operator + victim containers: register, capture arrives, `get_status`/`shell`/`list_dir`/`file_upload`/`harvest` complete | passes in CI/container |
| B4 | DNS responder test | `server/covert.py` `DNSResponder` on loopback UDP (enabled via `c2.dns.enabled`), send a `DNSTunnel` beacon, assert TXT response + stored beacon | new test passes |
| B5 | Nuitka live build | in the operator container: POST one-click/build with `artifacts:["binary"]`, poll job, run the produced binary `--list-captures` | binary builds and runs |
| B6 | Windows CI job | `.github/workflows/windows-e2e.yml` on `windows-latest`: start operator in-process, run agent, assert register + `get_status` + `shell` + `list_dir` + `file_upload` + `self_destruct` | workflow green |
| B7 | Python matrix | run `pytest` on 3.10 and 3.11 (local or CI) | green on 3.10–3.12 |
| B8 | Legacy CTF skips | run `docker compose -f docker-compose.test.yml --profile testing run --rm test-simulator` with `SAFE_TEST_DOCKER=1` (or document as legacy) | 11 skips resolved or documented |
| B9 | CI overall | push branch → all jobs green (ruff, format, mypy, pytest) | green |

---

## C. Definition of done (gate before real testing)

- [ ] Branch created, all work committed, tag `pre-e2e`.
- [ ] `ruff check .` clean, `ruff format --check .` clean, `mypy .` clean (or documented overrides).
- [ ] `pytest -q` ≥ 431 passed, 0 failed; remaining skips explained.
- [ ] `scripts/verify-docker-dashboard.sh` passes on non-default ports.
- [ ] `tests/e2e/` pytest suite passes; Windows CI workflow green.
- [ ] Nuitka binary built + run once in the container.
- [ ] Docs updated (A3), extras aligned (A2), accepted gaps listed (A5).
- [ ] Operator stack rebuilt from the committed code and healthy.

After this gate, start the real E2E run in `13-e2e-test-plan.md`
(UTM Windows 11 ARM64 VM + dashboard walkthrough).

---

## D. Prompt for Command Code

```
Close docs/plans/core-coverage/14-closure-checklist.md. Do not change features.
1. Create branch feature/core-coverage and commit all current work; tag pre-e2e.
2. Make the CI gates pass: ruff check --fix, ruff format, fix remaining ruff
   errors, fix mypy errors (narrow ignores only if needed). pytest must stay
   green (431+ passed).
3. Align pyproject extras with requirements.txt (stealth/audio extras) and
   document the full set.
4. Update stale docs: docs/dashboard.md (new pages + APIs), fleet-management
   command list, build-obfuscation (presets/iso/ps_launcher, host-OS target
   note), FUTURE_ROADMAP_CHECKLIST plugins/ reference, README --no-persist.
5. Add tests/e2e pytest suite: test_operator_api.py (presets, oneclick,
   bundle, carrier modes, settings, profiles, covert collect), test_linux_
   agent_e2e.py (docker marker), DNS responder loopback test.
6. Add .github/workflows/windows-e2e.yml (windows-latest) covering register,
   get_status, shell, list_dir, file_upload, self_destruct.
7. Run: ruff check ., ruff format --check ., mypy ., pytest -q,
   AKL_DASHBOARD_PORT=18081 AKL_LISTENER_PORT=18001 scripts/verify-docker-
   dashboard.sh, and a live Nuitka binary build in the operator container.
Report results and anything left.
```
