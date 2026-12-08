# BABELPIPE PRIVACY POLICY & DATA HANDLING SPECIFICATION

1. **Zero Persistence by Default:** Audio PCM frames, intermediate VAD buffers, ASR transcripts, and translated text are kept strictly in ephemeral volatile memory and NEVER written to disk, databases, or external telemetry by default.
2. **Operational vs. Conversational Log Separation:** Application logs (`babelpipe.*`) record only operational events (connection lifecycle, latency metrics, error codes, state transitions). Transcribed/translated text and PCM bytes MUST NOT be emitted to logs at `INFO`/`WARNING`/`ERROR`/`DEBUG` levels.
3. **Explicit Secret Hygiene:** Authentication tokens and LLM API keys use `SecretStr`, are never written to `config.toml`, `state.json`, exception strings, URIs in logs, or CLI diagnostics.
4. **Local-First Operation:** BabelPipe supports 100% offline/local inference on `127.0.0.1` without sending audio outside the host.
5. **Visible Privacy Indicator:** Both `ControlPanel` and `SubtitleOverlay` expose an explicit privacy indicator distinguishing:
   - `LOCAL_PRIVATE`: Local loopback inference (`127.0.0.1`/`localhost`), mic idle or active.
   - `MIC_CAPTURE_ACTIVE`: Microphone is actively capturing audio.
   - `REMOTE_AUDIO_TX`: Audio is being transmitted to a remote LAN/TLS server.
6. **Session Buffer Zeroing & Cleanup:** On session close, cancellation, or reset, all audio queues are drained, session buffers are cleared/overwritten, and temporary objects are released immediately.
