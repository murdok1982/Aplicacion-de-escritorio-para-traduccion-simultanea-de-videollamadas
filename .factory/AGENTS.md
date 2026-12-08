# BABELPIPE SOFTWARE FACTORY — AGENT COORDINATION CONTRACT

## Roles
- `@architect`: Architecture, data/protocol contracts, ADRs, structural approvals.
- `@repository-auditor`: Codebase forensics, reality-vs-doc verification, traceability.
- `@audio-engineer`: PipeWire, `AudioBackend`, DSP, resampling, ducking, AEC, Voice Delivery.
- `@ai-engineer`: VAD, STT, Language Intelligence, Translation, Neural TTS, cancellation.
- `@backend-engineer`: WebSocket gateway, `SessionManager`, `PipelineOrchestrator`, metrics.
- `@desktop-engineer`: CLI runtime, GTK4 `ControlPanel` & `SubtitleOverlay`, privacy UX.
- `@security-auditor`: STRIDE threat model, AppSec, TLS/auth, SSRF, secrets, privacy, licenses (VETO power).
- `@performance-engineer`: Latency budgets, bounded queues, zero-copy PCM, P50/P90/P95/P99 benchmarks.
- `@qa-verifier`: Unit, mock-integration, hardware-separated, E2E, adversarial, regression verification.
- `@release-engineer`: Packaging (AppImage/Flatpak), CI/CD workflows, reproducible install, release docs.

## Coordination Rules
1. One atomic task per iteration in `.factory/TASKS.md`, logged in `.factory/ITERATION_LOG.md`.
2. Contracts (`.factory/SPEC.md`, `.factory/ARCHITECTURE.md`, `.factory/ADR/*`) must be updated BEFORE changing shared interfaces.
3. No mocks used to claim hardware/production validation: verification states distinguish `VERIFIED_MOCK`, `VERIFIED_HARDWARE`, and `VERIFIED_PRODUCTION`.
4. Zero `TODO`/`FIXME`/placeholders, zero disabled/relaxed tests, zero silent fallbacks masking hardware/model failures.
5. Security veto (`CRITICAL`/`HIGH`) blocks completion until remediated and re-verified.
