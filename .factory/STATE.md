# FACTORY EXECUTION STATE

- **Current Phase:** `FASE 6 — EMPAQUETADO Y ENTREGA`
- **Iteration:** `IT-003`
- **Baseline Commit:** `5d646c7`
- **Active Environment:** `/tmp/babelpipe-venv` (`Python 3.12.16`; workspace hosted on `exfat`, venv kept in `/tmp`)
- **Verification Summary (2026-12-08):**
  - `pytest tests/ -q`: `394 passed, 2 skipped, 2 warnings` (hardware tests `tests/integration_hardware/test_hardware_pipewire_and_models.py` skipped cleanly when `--hardware` is omitted)
  - `ruff check .`: `All checks passed!`
  - `mypy client server shared`: `Success: no issues found in 40 source files`
  - `python scripts/check-licenses.py`: `ok=true` (`137` locked packages, `0` violations)
  - `bash scripts/package.sh --check`: `exit 0` (`VERIFICACIÓN CORRECTA — AC-13 cubierto`)
  - `bash scripts/check-pipewire.sh --dry-run`: `exit 0`

## Error Ledger
1. **`uv sync` in workspace `.venv`:** Fails on `exfat` filesystem (`Operation not permitted` on symlinks). Resolution: use `UV_PROJECT_ENVIRONMENT=/tmp/babelpipe-venv`.
2. **`websockets` DEBUG Bearer token leak (`SEC-001`):** Attaching `_BearerRedactingFilter` solely to root `"websockets"` logger did not intercept records emitted directly to child loggers `"websockets.client"` / `"websockets.server"`. Resolution: attach filter to `"websockets"`, `"websockets.client"`, `"websockets.server"`, `"websockets.asyncio.client"`, `"websockets.asyncio.server"` and redact rendered message.
3. **`pip-audit` offline DNS error:** Sandbox blocks outbound DNS/HTTPS to `pypi.org`; documented transparently as unresolved online SCA step.
4. **Hardware / GTK4 / Inference extras absent on build host:** Host lacks `pactl`, active PipeWire user daemon, `Gtk 4.0` GI typelib, and `inference` packages (`silero_vad`, `faster_whisper`, `ctranslate2`, `kokoro`, `misaki`, `openai`, `pywhispercpp`). Therefore all validation on this host is `VERIFIED_MOCK`; hardware/real-model acceptance requires running `pytest tests/ --hardware -v` on a prepared workstation.
