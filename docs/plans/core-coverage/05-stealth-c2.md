# Package 5 — Stealth / C2 Wiring

**Goal:** activate the stealth subsystems and C2 channels that exist in code but
are never used, and expose their toggles in the payload form.

Depends on: `00-contracts.md` §1 (`c2:`, `stealth.hollowing`, `stealth.etw`).

---

## 1. Stealth

### `stealth/core.py`

- Instantiate `ProcessHollowing` (`stealth/process_hollowing.py`) and
  `EtwEvasion` (`stealth/etw_evasion.py`) when their config toggles are on.
- Activate them inside `activate()` wrapped in `_safe_activate(...)` like the
  other subsystems; degrade gracefully on non-Windows / missing privileges.
- Stop/uninstall in `deactivate()`.
- Include them in `get_status()`.
- Add them to the level presets if appropriate (e.g. `high` enables hollowing,
  `maximum` enables both) — document in the docstring.

### `stealth/detection_awareness.py` / `stealth/resource_profiler.py`

No changes required beyond what `core.py` calls.

---

## 2. C2 channels

### `transport/domain_fronting` (register)

- `c2/domain_fronting.py` defines `DomainFrontedTransport` extending
  `BaseTransport` but is not registered. Add
  `@register_transport("domain_fronting")` in `c2/domain_fronting.py` (or a
  thin wrapper in `transport/`) and make sure `transport/__init__.py` imports
  it in the module list.
- Config under `transport.domain_fronting:` in addition to `c2.domain_fronting`
  — pick one and mirror; `create_transport` reads `config["transport"]`.

### `c2/` beacon loop

- Add `c2/beacon.py`: a small loop that, when `c2.enabled`:
  - picks the configured `c2.method` (`dns` | `https_covert` | `domain_fronting`),
  - sends a beacon every `c2.interval_seconds` (default 60, jittered),
  - polls commands and returns them to the agent (wire to the same
    `command_handlers` registry as FleetAgent where feasible).
- Wire in `main.py`: start the beacon thread when `c2.enabled`; stop on
  shutdown. If the method needs a listener endpoint that does not exist yet
  (DNS/covert server), log a warning and continue — listener side is P2.
- Config validation in `config/settings.py` for the `c2` section.

---

## 3. Payload form

The payload form (Package 2) already lists the toggles; make sure the field
names in `build/config_builder.py` map to the keys above. Add a **C2** section
to the form: enable, method, domain/endpoint, interval.

---

## Acceptance

- Unit tests for `StealthManager` with `hollowing.enabled` / `etw.enabled` on
  Linux → no crash, `failed_subsystems` may list them, `get_status()` includes
  their keys.
- `python main.py --list-transports` includes `domain_fronting`.
- With `c2.enabled: true` and `method: https_covert` pointed at a local mock
  endpoint, the beacon sends requests at the configured interval (test with a
  short interval).
- Tests: extend `tests/test_stealth.py`, add `tests/test_c2_wiring.py`.

## Out of scope (P2)

DNS/HTTPS-covert/domain-fronting **listener** servers, command round-trip over
C2, covert channel file transfer.
