# ADR-006: Cross-Platform Audio Roadmap (Linux PipeWire First)

- **Status:** ACCEPTED
- **Date:** 2026-12-08
- **Owners:** `@architect`, `@desktop-engineer`

## Context
BabelPipe targets Linux + PipeWire/WirePlumber as its primary production platform, while planning clean abstractions for Windows (WASAPI) and macOS (CoreAudio).

## Decision
- Only Linux + PipeWire is declared supported (`COMPATIBILITY_MATRIX.md`).
- `WindowsAudioBackend` and `MacOSAudioBackend` expose typed `AudioBackend` stubs raising `NotImplementedError("... not implemented on this platform")` so no false cross-platform support is ever claimed.
- Non-fatal server events (`OVERRUN`, `DUPLICATE`, `ECHO_DETECTED`) continue using `ErrorMessage` with non-fatal codes (preserving original ADR-006 protocol decision).
