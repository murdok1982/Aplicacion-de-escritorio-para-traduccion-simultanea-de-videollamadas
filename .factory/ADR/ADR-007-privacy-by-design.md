# ADR-007: Privacy by Design & Zero-Persistence Guarantees

- **Status:** ACCEPTED
- **Date:** 2026-12-08
- **Owners:** `@architect`, `@security-auditor`

## Context
Live speech translation handles sensitive conversational audio. Storing audio or transcripts or exposing tokens violates user privacy.

## Decision
1. Zero disk persistence of audio PCM or conversational text by default.
2. Strict separation of operational logs from conversational content (no ASR/MT text in `logging` records).
3. Visible privacy indicator state (`LOCAL_PRIVATE`, `MIC_CAPTURE_ACTIVE`, `REMOTE_AUDIO_TX`) surfaced in `ControlPanel` and `SubtitleOverlay`.
4. Local loopback (`127.0.0.1`) runs completely offline without external network calls.
5. Session teardown drains and clears all in-memory PCM/text buffers.
