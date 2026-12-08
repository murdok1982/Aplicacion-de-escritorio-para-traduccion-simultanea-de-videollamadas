# DEPENDENCY & LICENSE COMPLIANCE REPORT — BABELPIPE

**Report Date:** 2026-12-08  
**Project License:** `MIT` (`pyproject.toml`)  
**Automated Gate:** `scripts/check-licenses.py` (integrated into `scripts/package.sh --check` and `.github/workflows/ci.yml`)

---

## 1. Automated License Gate Verification (`2026-12-08`)

Executed command:
```bash
/tmp/babelpipe-venv/bin/python scripts/check-licenses.py
```

Observed JSON output:
- `"ok": true`
- `"locked_packages_count": 137`
- `"violations": []`
- Vetoed package names explicitly scanned and absent (`0` matches in `pyproject.toml` and `uv.lock`):
  - `nllb`, `nllb-200` (CC-BY-NC-4.0)
  - `xtts`, `xtts-v2` (CPML non-commercial)
  - `f5-tts` (CC-BY-NC)
  - `piper`, `piper-tts` (GPL-3.0)
  - `espeak`, `espeak-ng`, `espeakng-loader` (GPL-3.0)
  - `phonemizer`, `phonemizer-fork` (GPL-3.0)

---

## 2. Dependency Exclusion Configuration (`pyproject.toml`)

```toml
[tool.uv]
exclude-dependencies = ["phonemizer-fork", "phonemizer", "espeakng-loader"]
```

- Ensures optional `misaki` G2P extras never pull copyleft `espeak` / `phonemizer` packages into `uv.lock`.

---

## 3. Core & Optional Dependencies (`pyproject.toml`)

- **Core dependencies:** `websockets>=13,<14`, `pydantic>=2.9,<3`, `soxr>=0.5,<0.6`, `numpy>=2,<3`, `soundfile>=0.12,<0.13`
- **Optional `inference` extra:** `silero-vad>=5.1,<6`, `faster-whisper>=1.1,<2`, `ctranslate2>=4.5,<5`, `openai>=1.5,<2`, `kokoro>=0.9,<0.10`, `misaki>=0.9,<1` *(plus documented manual option `pywhispercpp`)*
- **Optional `ui` extra:** `PyGObject>=3.50,<4`

---

## 4. `NOTICE` Attributions Verified

`scripts/check-licenses.py` confirmed all required upstream attributions in `NOTICE`:
- `Opus-MT` (`CC BY 4.0`)
- `Kokoro` (`Apache-2.0`)
- `Qwen3-TTS` (`Apache-2.0`)
- `Silero VAD` (`MIT`)
- `faster-whisper` (`MIT`)
- `CTranslate2` (`MIT`)
- `Misaki` (`MIT`)

---

## 5. Supply-Chain Vulnerability Scan (`pip-audit`) Status

- Command attempted in build sandbox: `/tmp/babelpipe-venv/bin/pip-audit`
- Result: Exit code `1` due to offline sandbox restriction (`Temporary failure in name resolution` connecting to `pypi.org`).
- Action required prior to public distribution: Run `uv run pip-audit` in CI (`.github/workflows/ci.yml` step `Dependency vulnerability audit`) or an online build runner.
