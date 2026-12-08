# TEST STRATEGY — BABELPIPE

## 1. TEST TAXONOMY & ISOLATION
```text
tests/
  conftest.py             # Auto-generates deterministic WAV fixtures on session start + --mock/--hardware flags
  fixtures/               # Generated synthetic WAVs (gitignored)
  unit/                   # Pure logic, protocol, DSP, config, state, language_intel, UI headless
  integration/            # Component-to-component integration (real server/main.py, client/net, PipeWire mock, audio)
  integration_mock/       # Explicit mock-inference integration & fault-injection suites
  integration_hardware/   # Hardware-only tests (skipped unless --hardware / PipeWire+models present; NEVER faked)
  e2e/                    # Full video mode, call mode, bidirectional, real WS->Orchestrator->WS
  performance/            # Latency P50/P90/P95/P99, throughput, memory stability, jitter
  security/               # Auth, TLS, SSRF, malformed frames, rate-limit, session isolation, secret/license scans
  packaging/              # Package script checks, entry points, bundle structure
```

## 2. VERIFICATION TIERS
- **VERIFIED_MOCK:** Verified deterministically using `MockAudioTransport` / `Deterministic*` adapters without audio hardware or downloaded weights.
- **VERIFIED_HARDWARE:** Verified on real PipeWire/ALSA devices and/or real neural weights (`silero-vad`, `faster-whisper`, `opus-mt`, `kokoro`).
- **VERIFIED_PRODUCTION:** Full end-to-end production path verified with real hardware + real models + real WS gateway.

## 3. MANDATORY REGRESSION SCENARIOS
1. WebSocket -> `SessionManager` -> `PipelineOrchestrator` -> WebSocket (both deterministic and adapter-injected).
2. Two simultaneous independent sessions (no buffer/context leakage).
3. Two simultaneous languages (RX `en->es`, TX `es->en`).
4. Concurrent RX and TX streams in `call` mode.
5. Reconnection mid-clause (`session_id` + `last_seq`, no duplicate subtitles, <=1 chunk loss).
6. TTS clause cancellation on newer clause / user interrupt.
7. Queue saturation & non-blocking backpressure (`OVERRUN`).
8. Device change / PipeWire error recovery.
9. Server loss & exponential backoff reconnection.
10. Audio delivery anti-overlap & clipping protection.
11. AEC echo attenuation >= 20 dB (deterministic model in mock, WebRTC module config verified).
12. PTT gating (`PTT_IDLE` sends silence only; `PTT_ACTIVE` sends voice + flag).
13. Zero cross-session audio or transcript leakage.
