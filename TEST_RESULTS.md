# TEST RESULTS REPORT — BABELPIPE

**Report Date:** 2026-12-08  
**Python / Venv:** Python `3.12.16` (`/tmp/babelpipe-venv`)  
**Total Test Files:** 32 modules under `tests/` (`unit/`, `integration/`, `integration_mock/`, `integration_hardware/`, `e2e/`, `security/`, `performance/`, `packaging/`).

---

## 1. Latest Executed Gates Summary

| Check | Exact Command | Exit Code | Observed Output |
| :--- | :--- | :--- | :--- |
| Full Pytest Suite | `/tmp/babelpipe-venv/bin/python -m pytest tests/ -q` | `0` | **`394 passed, 2 skipped, 2 warnings in 19.29s`** |
| Clean-Checkout Fixture Recovery | `rm -f tests/fixtures/*.wav` prior to `pytest` | `0` | `tests/conftest.py::ensure_wav_fixtures` auto-regenerated all 7 WAVs before test collection/execution |
| Security Hardening Tests | `/tmp/babelpipe-venv/bin/python -m pytest tests/security/test_security_hardening.py -v` | `0` | **`4 passed in 1.22s`** |
| Ruff Linter | `/tmp/babelpipe-venv/bin/ruff check .` | `0` | **`All checks passed!`** |
| Strict Mypy Typecheck | `/tmp/babelpipe-venv/bin/mypy client server shared` | `0` | **`Success: no issues found in 40 source files`** |
| License Gate | `/tmp/babelpipe-venv/bin/python scripts/check-licenses.py` | `0` | `ok=true`, `locked_packages_count: 137`, `violations: []` |
| Packaging Check | `bash scripts/package.sh --check` | `0` | `VERIFICACIÓN CORRECTA — AC-13 cubierto` |
| PipeWire Dry-Run | `bash scripts/check-pipewire.sh --dry-run` | `0` | `ENTORNO OK — PipeWire listo para BabelPipe.` |

*(The 2 warnings in `pytest` are intentional `DeprecationWarning` assertions in `tests/unit/test_cli_modes.py::test_legacy_env_aliases_precedence_and_warning` verifying legacy `BABELPIPE_PORT` and `BABELPIPE_TOKEN` migration warnings.)*

---

## 2. Skipped Tests Breakdown (`2 skipped`)

Both skipped tests live exclusively in `tests/integration_hardware/test_hardware_pipewire_and_models.py`:
1. `test_real_pipewire_virtual_nodes_and_diagnostics`: skipped because `--hardware` CLI option was not passed (host lacks `pactl` and running PipeWire daemon).
2. `test_real_inference_models_if_configured`: skipped because `--hardware` CLI option was not passed (`silero_vad`, `faster_whisper`, `ctranslate2`, `kokoro`, `misaki`, `openai`, `pywhispercpp` not installed in core env).

**Note on Test Integrity:** Zero tests were weakened, commented out, or skipped silently in `unit`, `integration`, `integration_mock`, `e2e`, `security`, `performance`, or `packaging`.

---

## 3. Classification of Evidence

- **Unit, Mock Integration, Real-Loopback E2E WS->Pipeline (`test_ws_pipeline_e2e.py`), Security, Performance, Packaging:** **`VERIFIED_MOCK`** (`394 passed`).
- **Real PipeWire Audio Graph, GTK4 Windowing & Neural Model Weights:** **`PENDING_HARDWARE`** (must be run via `pytest tests/ --hardware -v` on target workstation).
