# USER GUIDE — BABELPIPE

**Target Platform:** Linux with PipeWire + WirePlumber (`Python 3.12` / `uv`)

---

## 1. Installation

### Minimal Client Environment
```bash
uv sync --frozen
```
*(If the repository resides on a filesystem without symlink support such as `exfat`, set `UV_PROJECT_ENVIRONMENT=/tmp/babelpipe-venv` before running `uv sync`.)*

### Optional Extras
- **Server inference stack (VAD/STT/MT/TTS):**
  ```bash
  uv sync --frozen --extra inference
  ```
- **Desktop UI (GTK4 via PyGObject; requires system `libgtk-4` / GI typelibs):**
  ```bash
  uv sync --frozen --extra ui
  ```
- **Optional `whisper.cpp` adapter (`WhisperCppSTT`):** install manually via `uv pip install pywhispercpp` when needed.

### Pre-flight System Check
```bash
bash scripts/check-pipewire.sh
# Or dry-run in environments without PipeWire:
bash scripts/check-pipewire.sh --dry-run
```

---

## 2. Configuration (`CLI > env > config.toml > defaults`)

1. Copy `.env.example` to `.env` and `config.toml.example` to `config.toml`.
2. Configure canonical environment variables:
   - Server connection / daemon: `BABELPIPE_SERVER_HOST`, `BABELPIPE_SERVER_PORT`, `BABELPIPE_SERVER_TOKEN`, `BABELPIPE_SERVER_TLS`, `BABELPIPE_SERVER_CERT_PATH`, `BABELPIPE_SERVER_KEY_PATH`
   - Languages & pipeline: `BABELPIPE_PIPELINE_SOURCE_LANG`, `BABELPIPE_PIPELINE_TARGET_LANG`, `BABELPIPE_PIPELINE_DUCK_LEVEL`, `BABELPIPE_PIPELINE_ECHO_CANCEL`, `BABELPIPE_PIPELINE_PTT_ENABLED`
   - Audio devices: `BABELPIPE_AUDIO_RX_SINK`, `BABELPIPE_AUDIO_RX_TARGET`, `BABELPIPE_AUDIO_TX_MASTER`, `BABELPIPE_AUDIO_TX_MIC`
   - Models: `BABELPIPE_MODEL_VAD`, `BABELPIPE_MODEL_STT`, `BABELPIPE_MODEL_TRANSLATOR`, `BABELPIPE_MODEL_TTS`

> **Security Note:** Remote hosts (non-loopback) **require** `tls=true` (`wss://`) and a non-empty `BABELPIPE_SERVER_TOKEN` passed via `Authorization: Bearer`. Query tokens (`?token=`) are disabled by default.  
> **Migration Note:** Legacy variables (`BABELPIPE_HOST`, `BABELPIPE_PORT`, `BABELPIPE_TOKEN`) still resolve with a `DeprecationWarning`, with canonical `BABELPIPE_SERVER_*` taking precedence.

---

## 3. Running Server & Client Modes

### Start Inference Server
```bash
uv run babelpipe-server
```
- Deterministic local smoke test mode (no weights required): set `BABELPIPE_MODEL_VAD=energy`, `BABELPIPE_MODEL_STT=deterministic`, `BABELPIPE_MODEL_TRANSLATOR=deterministic`, `BABELPIPE_MODEL_TTS=deterministic`.

### Client Subcommands (`uv run babelpipe-client <mode>`)

| Mode | Purpose | Example |
| :--- | :--- | :--- |
| **`setup`** | Creates idempotent PipeWire virtual nodes (`Translator_Rx_Sink`, `Translator_Tx_Mic`) | `uv run babelpipe-client setup` |
| **`teardown`** | Removes BabelPipe virtual PipeWire nodes cleanly | `uv run babelpipe-client teardown` |
| **`video`** | Unidirectional RX translation (dubbing + audio ducking + subtitles) | `uv run babelpipe-client video` |
| **`call`** | Bidirectional RX+TX translation (dubbing + virtual microphone + AEC + PTT) | `uv run babelpipe-client call` |
| **`diagnostics`** | Inspects PipeWire health, GTK4 availability, installed inference packages & `/healthz` | `uv run babelpipe-client diagnostics --json` |
| **`benchmark`** | Runs deterministic in-process Profile A latency/jitter/memory benchmark | `uv run babelpipe-client benchmark --clauses 10` |

*(Legacy flags `--setup`, `--run`, and `--teardown` remain supported for existing scripts.)*

---

## 4. Verification & Troubleshooting

- **Run automated software tests (unit, E2E, security, performance, packaging):**
  ```bash
  uv run pytest tests/ -q
  ```
- **Run hardware + real model validation on a Linux PipeWire workstation:**
  ```bash
  uv run pytest tests/ --hardware -v
  ```
- **Privacy Guarantee:** By default BabelPipe stores zero audio PCM or conversation transcripts on disk (`PRIVACY_POLICY.md`). Operational `state.json` is written with permissions `0o600`.
