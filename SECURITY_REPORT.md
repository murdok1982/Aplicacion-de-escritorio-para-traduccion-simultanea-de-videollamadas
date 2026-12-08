# SECURITY REPORT — BABELPIPE

**Report Date:** 2026-12-08  
**Audit Source:** [.factory/SECURITY_AUDIT.md](file:///run/media/fsociety/Extension/Proyectos%20de%20github/Aplicacion-de-escritorio-para-traduccion-simultanea-de-videollamadas/.factory/SECURITY_AUDIT.md)  
**Overall Security Posture (SAST / Local AppSec):** `0 CRITICAL open` | `0 HIGH open` (`SEC-001` remediated) | `1 MEDIUM (offline pip-audit sandbox limit)` | `0 LOW open`

---

## 1. Security Controls Implemented & Verified

1. **Transport & Authentication Hardening:**
   - Default WebSocket authentication uses `Authorization: Bearer <token>` header validated via `hmac.compare_digest`.
   - URI query tokens are disabled by default on both client (`send_query_token=False` in `client/net/ws_client.py`) and server (`allow_query_token=False` in `server/config.py` / `server/main.py`).
   - Non-loopback remote hosts fail validation if TLS is disabled or no Bearer token is provided (`test_config_rejects_remote_without_tls_and_token` passes).
2. **Secret Protection & Log Redaction (`SEC-001` Closed):**
   - `token` and `llm_api_key` use Pydantic `SecretStr` and are excluded from `repr`, exceptions, `to_toml()`, and sanitized validation errors.
   - During adversarial security testing (`tests/security/test_security_hardening.py`), `SEC-001` revealed that Python's `logging` framework skips filters on parent logger `"websockets"` when child loggers (`websockets.client`, `websockets.server`) log `DEBUG` wire headers directly. `_BearerRedactingFilter` is now attached directly to `"websockets"`, `"websockets.client"`, `"websockets.server"`, `"websockets.asyncio.client"`, and `"websockets.asyncio.server"`, formatting and redacting rendered messages (`Authorization: Bearer ***`).
3. **Privacy-by-Design:**
   - Zero conversation audio or transcripts are persisted on disk by default (`PRIVACY_POLICY.md`).
   - `state.json` stores only operational metadata with file mode `0o600` inside a `0o700` directory (`client/state.py`).
   - `SessionManager` (`server/session.py`) isolates per-UUID buffers and clears inbound/outbound queues upon disconnect/close.
   - `LanguageIntelEngine.sanitize_untrusted_text` strips ASCII control characters and prompt-injection tags (`<system>`, `<|...|>`).
4. **Injection, SSRF & UI Hardening:**
   - `LLMTranslator._validate_base_url` blocks cloud metadata endpoints, link-local ranges, `file://` schemes, embedded credentials, and non-allowlisted public hosts (`test_translator.py`).
   - Zero `shell=True`, `eval`, `exec`, `os.system`, or `sudo` calls in application code. PipeWire node names are restricted to `[A-Za-z0-9_.-]{1,128}`.
   - Zero `set_markup` calls in GTK overlay/panel code; all external subtitle text is bound via plain-text `set_label()`.
   - Zero CORS wildcard headers.

---

## 2. Automated Security Checks Executed (2026-12-08)

| Check | Command | Exit Code | Outcome |
| :--- | :--- | :--- | :--- |
| Security Hardening Tests | `/tmp/babelpipe-venv/bin/python -m pytest tests/security/test_security_hardening.py -v` | `0` | `4 passed in 1.22s` |
| Static Pattern & Secret Scan | `grep -rniE "(AKIA...\|PRIVATE KEY\|ghp_\|TODO\|FIXME\|shell=True\|set_markup\|Access-Control-Allow-Origin)" client server shared scripts` | `0` | 0 leaked secrets, 0 `set_markup`, 0 `shell=True` calls, 0 actionable `TODO`/`FIXME` |
| Supply-Chain License Gate | `/tmp/babelpipe-venv/bin/python scripts/check-licenses.py` | `0` | `locked_packages_count: 137`, `violations: []` |
| PyPI CVE Scan (`pip-audit`) | `/tmp/babelpipe-venv/bin/pip-audit` | `1` | **Blocked by offline sandbox** (`Temporary failure in name resolution` on `pypi.org`). Requires online CI execution in `.github/workflows/ci.yml`. |
