# ADVERSARIAL SECURITY AUDIT REPORT

- **Audit Status:** `PASS WITH OFFLINE SCA LIMITATION (0 CRITICAL / 0 HIGH in local SAST & security tests)`
- **Auditor Role:** `[SECURITY_AUDITOR]`
- **Target State:** `Post-remediation (P0/P1/P2 completed, 2026-12-08)`
- **Summary Counts:**
  - `CRITICAL`: 0 (1 `HIGH` finding discovered during remediation — child-logger Bearer leak in `websockets` DEBUG logs — fixed and verified in `tests/security/test_security_hardening.py`)
  - `HIGH`: 0 open (`1` remediated: `SEC-001`)
  - `MEDIUM`: 1 (`pip-audit` cannot reach `pypi.org` inside offline sandbox; documented residual gap for CI/online run)
  - `LOW`: 0 open (`query_token` disabled by default; documented legacy opt-in only)

---

## 1. ATTACK SURFACE & THREAT MODEL (STRIDE)

- **External Entry Points:** WebSocket `ws(s)://host:8765/ws/translate` (16-byte binary frames + Pydantic v2 JSON control messages), HTTP `GET /healthz`, CLI modes (`setup`, `teardown`, `video`, `call`, `diagnostics`, `benchmark`), shell scripts (`check-pipewire.sh`, `setup-nodes.sh`, `package.sh`), config files (`.env`, `config.toml`), and local model paths.
- **Authentication & Transport Security:**
  - `Authorization: Bearer <token>` verified via `hmac.compare_digest`.
  - `WSClient` defaults to `send_query_token=False` (no token in URI query string by default).
  - `ServerSettings.allow_query_token` defaults to `False` (query `?token=` rejected unless explicitly enabled for legacy opt-in).
  - Non-loopback remote hosts reject non-TLS (`ws://` / `tls=False`) and missing tokens on both `ClientSettings`, `WSClientSettings`, and `ServerSettings`.
- **Threat Mitigations (STRIDE):**
  - **Spoofing:** `hmac.compare_digest`, mandatory Bearer token and TLS on remote hosts.
  - **Tampering:** Strict `protocol.py` binary frame bounds (`MAX_FRAME_BYTES=8192`, `sample_rate==16000`) and Pydantic `extra="forbid"` schemas.
  - **Repudiation:** Session UUIDs (`SessionManager`), sanitized audit events without transcripts or tokens.
  - **Information Disclosure:** Zero persistence of audio PCM or transcripts by default; `SecretStr` across settings; `_BearerRedactingFilter` attached to `"websockets"`, `"websockets.client"`, `"websockets.server"`, `"websockets.asyncio.client"`, `"websockets.asyncio.server"`; `state.json` `0o600` in `0o700` dir; GTK plain-text `set_label()` only (0 `set_markup`).
  - **Denial of Service:** Bounded queues, `max_size=16384`, `max_sessions=32`, sliding-window rate limit (`200/s`), `ResilientTranslator` timeout & circuit breaker, `VoiceDeliveryEngine` cancellation & queue cap.
  - **Elevation of Privilege:** Zero `shell=True`, `eval`, `exec`, `os.system`, or `sudo` in app code; strict regex validation for PipeWire node/sink names (`[A-Za-z0-9_.-]{1,128}`).

---

## 2. FINDINGS & REMEDIATION LOG

| ID | Severidad | Categoría | Ubicación | Estado | Detalle |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **SEC-001** | HIGH | Information Disclosure | `client/net/ws_client.py`, `server/main.py` | `CLOSED` (fixed & verified) | Child loggers (`websockets.client`, `websockets.server`) leaked `Authorization: Bearer <token>` when `DEBUG` logging was enabled because Python `logging` skips parent logger filters on propagated records. Fixed by attaching `_BearerRedactingFilter` directly to `websockets`, `websockets.client`, `websockets.server`, `websockets.asyncio.client`, and `websockets.asyncio.server` and redacting rendered `%`-formatted messages. Verified by `test_operational_logs_never_contain_secret_or_transcript`. |
| **SEC-002** | MEDIUM | Supply Chain / SCA | Environment (`pip-audit`) | `OPEN (ENV LIMITATION)` | Running `/tmp/babelpipe-venv/bin/pip-audit` fails in the offline execution sandbox (`Temporary failure in name resolution` on `pypi.org`). Must be executed in an online environment / CI runner with PyPI access prior to public binary release. |
| **SEC-003** | LOW | Legacy Token Transport | `server/config.py`, `client/net/ws_client.py` | `MITIGATED` | Legacy `?token=` query transport is disabled by default (`allow_query_token=False`, `send_query_token=False`) and gated behind explicit opt-in. |

---

## 3. VERIFIED AUTOMATED CHECKS (2026-12-08)

| Tool / Command | Scope | Exit Code | Observed Result |
| :--- | :--- | :--- | :--- |
| `/tmp/babelpipe-venv/bin/python -m pytest tests/security/test_security_hardening.py -v` | Secrets, `set_markup`, `shell=True`, DEBUG Bearer/transcript leak, remote TLS | `0` | `4 passed in 1.22s` |
| `/tmp/babelpipe-venv/bin/python -m pytest tests/ -q` | Full test suite (`client`, `server`, `shared`, `packaging`, `performance`, `security`) | `0` | `394 passed, 2 skipped, 2 warnings in 19.29s` (2 hardware tests skipped cleanly without `--hardware`) |
| `/tmp/babelpipe-venv/bin/ruff check .` | Lint across repository | `0` | `All checks passed!` |
| `/tmp/babelpipe-venv/bin/mypy client server shared` | Strict typecheck | `0` | `Success: no issues found in 40 source files` |
| `/tmp/babelpipe-venv/bin/python scripts/check-licenses.py` | Prohibited dependency / license gate (`uv.lock`) | `0` | `"ok": true`, `locked_packages_count: 137`, `violations: []` |
| `bash scripts/package.sh --check` | Packaging, docs, entry points, license gate | `0` | `VERIFICACIÓN CORRECTA — AC-13 cubierto` |
| `/tmp/babelpipe-venv/bin/pip-audit` | Dependency CVE lookup against PyPI | `1` | Offline sandbox DNS failure (`Temporary failure in name resolution` for `pypi.org`) |

---

## 4. RELEASE SIGN-OFF GATES

- **CRITICAL open findings:** `0` (`PASS`)
- **HIGH open findings:** `0` (`PASS` — `SEC-001` fixed & regression-tested)
- **License gate (`scripts/check-licenses.py`):** `PASS` (`0` violations across `137` locked packages)
- **Offline SCA caveat (`pip-audit`):** Documented honestly in `.factory/SECURITY_AUDIT.md` and `SECURITY_REPORT.md` — requires online CI run before production distribution.
