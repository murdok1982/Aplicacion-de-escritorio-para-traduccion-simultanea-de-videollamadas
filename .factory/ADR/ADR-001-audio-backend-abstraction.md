# ADR-001: Audio Backend Abstraction

- **Status:** ACCEPTED
- **Date:** 2026-12-08
- **Owners:** `@architect`, `@audio-engineer`

## Context
Audio operations were split between `PipeWireGraph` (`client/audio/pipewire_graph.py`) and `AudioTransport` (`client/audio/transport.py`), lacking unified device enumeration, default device selection, loopback configuration, volume control, and health checking. Future desktop platforms (Windows/macOS) also require explicit interface boundaries without faking support.

## Decision
Introduce a formal `AudioBackend` ABC in `client/audio/backend.py` defining:
`enumerate_devices()`, `get_default_input()`, `get_default_output()`, `create_virtual_input()`, `create_virtual_output()`, `capture()`, `playback()`, `set_volume()`, `configure_loopback()`, `start()`, `stop()`, `health_check()`.
- `PipeWireBackend` implements this contract for Linux/PipeWire using `PipeWireGraph` + `PipeWireAudioTransport` + `pw-dump` / `pactl`.
- `WindowsAudioBackend` (WASAPI) and `MacOSAudioBackend` (CoreAudio) are declared as explicit platform-gated classes raising `NotImplementedError` on unsupported OSes.
- Existing `AudioTransport` remains preserved for backward compatibility and is wrapped/implemented cleanly.
